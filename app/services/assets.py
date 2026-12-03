"""Customers, channel identities, products, assets and warranties."""
from ..db import all_, one, run
from ..util import norm_address, norm_phone, now_s, parse_date, today, warranty_end

# Order matters: the best cover wins when several are active on the same day.
COVERAGE_PRIORITY = ["amc", "extended", "oem", "dealer"]


# ---------- customers & identities ----------

def create_customer(name, phone=None, email=None, gstin=None, address=None,
                    preferred_channel="whatsapp", sla_tier="standard", verified=1):
    cid = run(
        "INSERT INTO customers(name, phone, email, gstin, address, preferred_channel, sla_tier, verified, created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (name, norm_phone(phone) or None, (email or "").lower() or None, gstin, address,
         preferred_channel, sla_tier, verified, now_s()),
    )
    if phone:
        add_identity(cid, "whatsapp", phone, name)
    if email:
        add_identity(cid, "email", email, name)
    return cid


def add_identity(customer_id, channel, address, display_name=None):
    address = norm_address(channel, address)
    if not address:
        return
    run(
        "INSERT INTO channel_identities(customer_id, channel, address, display_name) VALUES(?,?,?,?)"
        " ON CONFLICT(channel, address) DO UPDATE SET customer_id = excluded.customer_id",
        (customer_id, channel, address, display_name),
    )


def find_customer_by_identity(channel, address):
    address = norm_address(channel, address)
    row = one(
        "SELECT c.* FROM channel_identities i JOIN customers c ON c.id = i.customer_id"
        " WHERE i.channel = ? AND i.address = ?",
        (channel, address),
    )
    if row:
        return row
    # Fall back to matching the phone / email held on the customer record.
    if channel in ("whatsapp", "sms", "phone"):
        return one("SELECT * FROM customers WHERE phone = ?", (address,))
    if channel == "email":
        return one("SELECT * FROM customers WHERE lower(email) = ?", (address,))
    return None


def get_customer(cid):
    return one("SELECT * FROM customers WHERE id = ?", (cid,))


def customer_address(customer, channel):
    """Where to reach a customer on a given channel, or None."""
    row = one(
        "SELECT address FROM channel_identities WHERE customer_id = ? AND channel = ? ORDER BY id LIMIT 1",
        (customer["id"], channel),
    )
    if row:
        return row["address"]
    if channel == "whatsapp" and customer["phone"]:
        return customer["phone"]
    if channel == "email" and customer["email"]:
        return customer["email"]
    return None


# ---------- products ----------

def get_or_create_product(brand, model, category="laptop", warranty_months=12):
    row = one("SELECT * FROM products WHERE brand = ? AND model = ?", (brand, model))
    if row:
        return row["id"]
    return run(
        "INSERT INTO products(brand, model, category, default_warranty_months, created_at) VALUES(?,?,?,?,?)",
        (brand, model, category, warranty_months, now_s()),
    )


# ---------- assets ----------

def asset_event(asset_id, event, detail=None, actor="system"):
    run(
        "INSERT INTO asset_events(asset_id, event, detail, actor, created_at) VALUES(?,?,?,?,?)",
        (asset_id, event, detail, actor, now_s()),
    )


def get_asset_by_serial(serial):
    if not serial:
        return None
    return one("SELECT * FROM assets WHERE upper(serial) = upper(?)", (serial.strip(),))


def create_asset(serial, product_id, customer_id, invoice_id=None, purchase_date=None,
                 location=None, assigned_user=None, actor="system"):
    from ..licensing import check_asset_limit

    serial = serial.strip().upper()
    check_asset_limit(1)
    existing = get_asset_by_serial(serial)
    if existing:
        raise ValueError(f"Serial {serial} already exists (asset #{existing['id']})")
    purchase_date = purchase_date or today().isoformat()
    aid = run(
        "INSERT INTO assets(serial, product_id, customer_id, invoice_id, purchase_date, location, assigned_user, created_at)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (serial, product_id, customer_id, invoice_id, purchase_date, location, assigned_user, now_s()),
    )
    asset_event(aid, "created", f"Asset created from invoice #{invoice_id}" if invoice_id else "Asset created", actor)
    product = one("SELECT * FROM products WHERE id = ?", (product_id,)) if product_id else None
    if product and product["default_warranty_months"]:
        add_warranty(aid, "oem", purchase_date, product["default_warranty_months"], source="invoice")
    return aid


def add_warranty(asset_id, wtype, start, months=None, end=None, source=None, contract_id=None, notes=None):
    start_d = parse_date(start)
    end_d = parse_date(end) if end else warranty_end(start_d, months)
    wid = run(
        "INSERT INTO warranties(asset_id, type, start_date, end_date, source, contract_id, notes) VALUES(?,?,?,?,?,?,?)",
        (asset_id, wtype, start_d.isoformat(), end_d.isoformat(), source, contract_id, notes),
    )
    asset_event(asset_id, "warranty_added", f"{wtype.upper()} warranty {start_d} to {end_d}")
    return wid


def warranties_for(asset_id):
    return all_("SELECT * FROM warranties WHERE asset_id = ? ORDER BY start_date", (asset_id,))


def warranty_end_date(asset_id):
    row = one("SELECT max(end_date) AS e FROM warranties WHERE asset_id = ?", (asset_id,))
    return parse_date(row["e"]) if row and row["e"] else None


def coverage_on(asset_id, on=None):
    """Which cover applies on a date: 'amc', 'extended', 'oem', 'dealer' or 'chargeable'."""
    on = (on or today()).isoformat()
    rows = all_(
        "SELECT type FROM warranties WHERE asset_id = ? AND start_date <= ? AND end_date >= ?",
        (asset_id, on, on),
    )
    active = {r["type"] for r in rows}
    for t in COVERAGE_PRIORITY:
        if t in active:
            return t
    return "chargeable"


def replace_asset(old_asset_id, new_serial, actor="staff", ticket_id=None):
    """Swap a unit: the new serial inherits remaining warranties and contracts; the old one is closed."""
    old = one("SELECT * FROM assets WHERE id = ?", (old_asset_id,))
    new_id = run(
        "INSERT INTO assets(serial, product_id, customer_id, invoice_id, purchase_date, location, assigned_user, created_at)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (new_serial.strip().upper(), old["product_id"], old["customer_id"], old["invoice_id"],
         old["purchase_date"], old["location"], old["assigned_user"], now_s()),
    )
    t = today().isoformat()
    for w in warranties_for(old_asset_id):
        if w["end_date"] >= t:
            start = max(w["start_date"], t)
            add_warranty(new_id, w["type"], start, end=w["end_date"], source="replacement",
                         contract_id=w["contract_id"], notes=f"Inherited from {old['serial']}")
    for c in all_("SELECT contract_id FROM contract_assets WHERE asset_id = ?", (old_asset_id,)):
        run("INSERT OR IGNORE INTO contract_assets(contract_id, asset_id) VALUES(?,?)", (c["contract_id"], new_id))
    run("UPDATE assets SET status = 'replaced', replaced_by_asset_id = ? WHERE id = ?", (new_id, old_asset_id))
    ref = f" (ticket #{ticket_id})" if ticket_id else ""
    asset_event(old_asset_id, "replaced", f"Replaced by {new_serial.upper()}{ref}", actor)
    asset_event(new_id, "created", f"Replacement for {old['serial']}{ref}; warranty inherited", actor)
    return new_id


def customer_assets(customer_id):
    return all_(
        "SELECT a.*, p.brand, p.model FROM assets a LEFT JOIN products p ON p.id = a.product_id"
        " WHERE a.customer_id = ? AND a.status != 'replaced' ORDER BY a.id",
        (customer_id,),
    )
