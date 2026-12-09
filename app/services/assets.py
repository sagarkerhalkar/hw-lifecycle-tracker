"""Customers, channel identities, products, assets (devices, parts, stock, tags, lots) and warranties."""
import re

from ..db import all_, one, run
from ..util import next_number, norm_address, norm_phone, now_s, parse_date, today, warranty_end

# Order matters: the best cover wins when several are active on the same day.
COVERAGE_PRIORITY = ["amc", "extended", "oem", "part", "dealer"]

# Category -> (kind, how each unit is tracked). Change per product on the Products page.
SYSTEM_TYPES = ["laptop", "desktop", "workstation", "server", "printer", "monitor", "ups", "network", "tablet",
                "phone", "projector", "storage"]
PART_TYPES = ["hdd", "ssd", "ram", "gpu", "cpu", "motherboard", "psu", "battery", "display", "keyboard_internal",
              "fan", "wifi_card", "nic", "raid_card", "optical_drive", "other_part"]
ACCESSORY_TYPES = ["mouse", "keyboard", "headset", "webcam", "speaker", "docking", "external_drive", "pendrive",
                   "charger", "cable", "adapter", "toner", "cartridge", "other_accessory"]
QUANTITY_DEFAULT = {"cable", "adapter", "toner", "cartridge", "pendrive", "other_accessory"}
TAG_DEFAULT = {"mouse", "keyboard", "headset", "webcam", "speaker", "charger"}
INACTIVE = ("replaced", "removed", "with_supplier", "scrapped", "retired")


def category_defaults(category):
    c = (category or "").lower()
    if c in PART_TYPES:
        return "component", c, "serial"
    if c in ACCESSORY_TYPES:
        return "accessory", c, ("quantity" if c in QUANTITY_DEFAULT else "tag" if c in TAG_DEFAULT else "serial")
    return "system", None, "serial"


# ---------- customers & identities ----------

def create_customer(name, phone=None, email=None, gstin=None, address=None,
                    preferred_channel="whatsapp", sla_tier="standard", verified=1, city=None, pincode=None):
    if not pincode and address:
        m = re.search(r"\b(\d{6})\b", address)
        pincode = m.group(1) if m else None
    cid = run(
        "INSERT INTO customers(name, phone, email, gstin, address, preferred_channel, sla_tier, verified, city, pincode,"
        " created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (name, norm_phone(phone) or None, (email or "").lower() or None, gstin, address,
         preferred_channel, sla_tier, verified, (city or "").strip() or None, (pincode or "").strip() or None, now_s()),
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

def get_or_create_product(brand, model, category="laptop", warranty_months=12, tracking=None):
    row = one("SELECT * FROM products WHERE brand = ? AND model = ?", (brand, model))
    if row:
        return row["id"]
    kind, part_type, default_tracking = category_defaults(category)
    return run(
        "INSERT INTO products(brand, model, category, default_warranty_months, kind, part_type, tracking, created_at)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (brand, model, category, warranty_months, kind, part_type, tracking or default_tracking, now_s()),
    )


def get_product(pid):
    return one("SELECT * FROM products WHERE id = ?", (pid,)) if pid else None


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


def next_tag():
    """Our own asset tag for items without a usable maker's serial. Print it as a barcode label."""
    return next_number("asset-tag", "AT-", 6)


def create_asset(serial, product_id, customer_id, invoice_id=None, purchase_date=None,
                 location=None, assigned_user=None, actor="system", parent_asset_id=None, kind=None,
                 part_type=None, tracking=None, qty=1, serial_source=None, status="in_use", supplier=None,
                 purchase_ref=None, warranty_months=None, slot=None, description=None, sale=True):
    """Create (or sell from stock) one tracked item. Warranty starts when it reaches a customer.

    sale=False for service work (parts fitted during a repair) - never blocked by the licence state.
    """
    from ..licensing import check_can_add

    if sale:
        check_can_add()
    product = get_product(product_id)
    serial = (serial or "").strip().upper() or next_tag()
    existing = get_asset_by_serial(serial)
    if existing:
        if existing["status"] == "in_stock" and customer_id:
            return sell_from_stock(existing["id"], customer_id, invoice_id, purchase_date, actor, parent_asset_id,
                                   warranty_months)
        raise ValueError(f"Serial {serial} already exists (asset #{existing['id']}, {existing['status']})")
    pk, ppart, ptrack = (product["kind"], product["part_type"], product["tracking"]) if product else ("system", None, "serial")
    kind = kind or ("component" if parent_asset_id and pk == "system" else pk)
    purchase_date = purchase_date or today().isoformat()
    aid = run(
        "INSERT INTO assets(serial, product_id, customer_id, invoice_id, purchase_date, location, assigned_user, status,"
        " kind, part_type, tracking, qty, parent_asset_id, slot, supplier, purchase_ref, serial_source, description,"
        " created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (serial, product_id, customer_id, invoice_id, purchase_date, location, assigned_user, status, kind,
         part_type or ppart, tracking or ("tag" if serial.startswith("AT-") else ptrack if ptrack != "quantity" else "serial"),
         qty, parent_asset_id, slot, supplier, purchase_ref, serial_source, description, now_s()),
    )
    where = f" in {get_asset(parent_asset_id)['serial']}" if parent_asset_id else ""
    origin = f"invoice #{invoice_id}" if invoice_id else (serial_source or "manual entry")
    asset_event(aid, "created" if status != "in_stock" else "received_in_stock", f"From {origin}{where}", actor)
    if parent_asset_id:
        asset_event(parent_asset_id, "part_added", f"{(part_type or ppart or kind).upper()} {serial} fitted", actor)
    months = warranty_months if warranty_months is not None else (product["default_warranty_months"] if product else 0)
    if customer_id and status != "in_stock" and months:
        add_warranty(aid, "oem", purchase_date, int(months), source="invoice")
    return aid


def get_asset(aid):
    return one("SELECT * FROM assets WHERE id = ?", (aid,)) if aid else None


def sell_from_stock(aid, customer_id, invoice_id=None, sale_date=None, actor="system", parent_asset_id=None,
                    warranty_months=None):
    """A unit received earlier from a distributor is sold: it moves to the customer and its warranty starts."""
    a = get_asset(aid)
    sale_date = sale_date or today().isoformat()
    run("UPDATE assets SET customer_id = ?, invoice_id = ?, purchase_date = ?, status = 'in_use',"
        " parent_asset_id = COALESCE(?, parent_asset_id), serial_source = COALESCE(serial_source, 'stock') WHERE id = ?",
        (customer_id, invoice_id, sale_date, parent_asset_id, aid))
    asset_event(aid, "sold", f"Sold from stock on invoice #{invoice_id}" if invoice_id else "Issued from stock", actor)
    product = get_product(a["product_id"])
    months = warranty_months if warranty_months is not None else (product["default_warranty_months"] if product else 0)
    if months:
        add_warranty(aid, "oem", sale_date, int(months), source="invoice")
    return aid


def receive_stock(product_id, serials, supplier=None, purchase_ref=None, received_date=None, actor="staff",
                  source="import"):
    """Goods inward: record serials from the distributor's invoice / packing list before they are sold."""
    created, skipped = [], []
    for s in serials:
        s = s.strip().upper()
        if not s:
            continue
        if get_asset_by_serial(s):
            skipped.append(s)
            continue
        created.append(create_asset(s, product_id, None, None, received_date, actor=actor, status="in_stock",
                                    supplier=supplier, purchase_ref=purchase_ref, serial_source=source))
    return created, skipped


def in_stock(product_id=None, limit=500):
    sql = ("SELECT a.*, p.brand, p.model, p.category FROM assets a LEFT JOIN products p ON p.id = a.product_id"
           " WHERE a.status = 'in_stock'")
    args = ()
    if product_id:
        sql += " AND a.product_id = ?"
        args = (product_id,)
    return all_(sql + " ORDER BY a.id LIMIT ?", (*args, limit))


def create_lot(product_id, customer_id, invoice_id, qty, sale_date, label, actor="system", warranty_months=None):
    """Small items not worth a serial each (cables, adapters, toner): one record for the whole quantity."""
    return create_asset(f"LOT-{label}", product_id, customer_id, invoice_id, sale_date, actor=actor, kind="lot",
                        tracking="quantity", qty=int(qty), serial_source="lot", warranty_months=warranty_months)


def add_warranty(asset_id, wtype, start, months=None, end=None, source=None, contract_id=None, notes=None):
    start_d = parse_date(start)
    end_d = parse_date(end) if end else warranty_end(start_d, months)
    wid = run(
        "INSERT INTO warranties(asset_id, type, start_date, end_date, source, contract_id, notes) VALUES(?,?,?,?,?,?,?)",
        (asset_id, wtype, start_d.isoformat(), end_d.isoformat(), source, contract_id, notes),
    )
    asset_event(asset_id, "warranty_added", f"{wtype.upper()} warranty {start_d} to {end_d}")
    return wid


def warranty_text(asset_id):
    """Plain words for a customer: what covers this unit today and until when."""
    if not asset_id:
        return "not known"
    cov = coverage_on(asset_id)
    end = warranty_end_date(asset_id)
    if cov == "chargeable":
        return f"not covered (ended {end.isoformat()})" if end else "not covered"
    labels = {"amc": "AMC", "extended": "extended warranty", "oem": "manufacturer warranty", "part": "part warranty",
              "dealer": "shop warranty"}
    return f"{labels.get(cov, cov)} until {end.isoformat()}" if end else labels.get(cov, cov)


def warranties_for(asset_id):
    return all_("SELECT * FROM warranties WHERE asset_id = ? ORDER BY start_date", (asset_id,))


def warranty_end_date(asset_id):
    row = one("SELECT max(end_date) AS e FROM warranties WHERE asset_id = ?", (asset_id,))
    return parse_date(row["e"]) if row and row["e"] else None


def coverage_on(asset_id, on=None):
    """Which cover applies on a date: 'amc', 'extended', 'oem', 'part', 'dealer' or 'chargeable'.

    A part with no cover of its own is covered by the device it is fitted in (e.g. RAM in a PC under warranty).
    """
    on = (on or today()).isoformat()
    rows = all_(
        "SELECT type FROM warranties WHERE asset_id = ? AND start_date <= ? AND end_date >= ?",
        (asset_id, on, on),
    )
    active = {r["type"] for r in rows}
    for t in COVERAGE_PRIORITY:
        if t in active:
            return t
    a = get_asset(asset_id)
    if a and a["parent_asset_id"] and a["status"] not in INACTIVE:
        return coverage_on(a["parent_asset_id"], parse_date(on))
    return "chargeable"


REPLACEMENT_WARRANTY = {
    "carry": "Remaining warranty carries over",
    "longer": "Remaining warranty, or N months - whichever is longer",
    "fresh": "New warranty of N months from today",
    "none": "Not covered (out-of-warranty replacement)",
}


def replace_asset(old_asset_id, new_serial, actor="staff", ticket_id=None, warranty="carry", months=None):
    """Swap a whole unit: the new serial gets warranty by the chosen rule (REPLACEMENT_WARRANTY); contracts (AMC)
    move to it; the old one is closed.

    The new serial can be a unit from our stock (advance replacement) or one sent by the vendor.
    """
    warranty = warranty or "carry"
    if warranty not in REPLACEMENT_WARRANTY:
        raise ValueError("Unknown warranty rule for the replacement")
    if warranty in ("fresh", "longer") and not months:
        raise ValueError("Enter the warranty months for the replacement")
    old = one("SELECT * FROM assets WHERE id = ?", (old_asset_id,))
    new_serial = new_serial.strip().upper()
    stock = get_asset_by_serial(new_serial)
    if stock and stock["status"] != "in_stock":
        raise ValueError(f"Serial {new_serial} is already in use (asset #{stock['id']}, {stock['status']})")
    if stock:
        run("UPDATE assets SET customer_id = ?, invoice_id = ?, purchase_date = ?, status = 'in_use', location = ?,"
            " assigned_user = ?, parent_asset_id = ?, kind = ?, serial_source = 'stock' WHERE id = ?",
            (old["customer_id"], old["invoice_id"], old["purchase_date"], old["location"], old["assigned_user"],
             old["parent_asset_id"], old["kind"], stock["id"]))
        new_id = stock["id"]
    else:
        new_id = run(
            "INSERT INTO assets(serial, product_id, customer_id, invoice_id, purchase_date, location, assigned_user,"
            " kind, part_type, tracking, parent_asset_id, slot, serial_source, created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_serial, old["product_id"], old["customer_id"], old["invoice_id"], old["purchase_date"],
             old["location"], old["assigned_user"], old["kind"], old["part_type"], old["tracking"],
             old["parent_asset_id"], old["slot"], "replacement", now_s()),
        )
    t = today().isoformat()
    if stock:  # a stock unit may carry its own record from goods inward - the rule below decides its cover
        run("DELETE FROM warranties WHERE asset_id = ? AND contract_id IS NULL", (new_id,))
    carried_end = None
    if warranty in ("carry", "longer"):
        for w in warranties_for(old_asset_id):
            if w["end_date"] >= t:
                start = max(w["start_date"], t)
                add_warranty(new_id, w["type"], start, end=w["end_date"], source="replacement",
                             contract_id=w["contract_id"], notes=f"Inherited from {old['serial']}")
                if not w["contract_id"]:
                    carried_end = max(carried_end or "", w["end_date"])
    if warranty == "fresh" or (warranty == "longer" and (not carried_end or
                                                          warranty_end(today(), int(months)).isoformat() > carried_end)):
        add_warranty(new_id, "oem", t, months=int(months), source="replacement",
                     notes=f"{months} months from replacement of {old['serial']}")
    elif warranty == "none":
        for w in warranties_for(old_asset_id):  # contracts (AMC) still apply to the replaced unit
            if w["contract_id"] and w["end_date"] >= t:
                add_warranty(new_id, w["type"], max(w["start_date"], t), end=w["end_date"], source="replacement",
                             contract_id=w["contract_id"], notes=f"Contract moved from {old['serial']}")
    for c in all_("SELECT contract_id FROM contract_assets WHERE asset_id = ?", (old_asset_id,)):
        run("INSERT OR IGNORE INTO contract_assets(contract_id, asset_id) VALUES(?,?)", (c["contract_id"], new_id))
    run("UPDATE assets SET status = 'replaced', replaced_by_asset_id = ? WHERE id = ?", (new_id, old_asset_id))
    ref = f" (ticket #{ticket_id})" if ticket_id else ""
    asset_event(old_asset_id, "replaced", f"Replaced by {new_serial.upper()}{ref}", actor)
    asset_event(new_id, "created", f"Replacement for {old['serial']}{ref}; warranty: {REPLACEMENT_WARRANTY[warranty]}"
                + (f" ({months} months)" if warranty in ("fresh", "longer") else ""), actor)
    return new_id


def customer_assets(customer_id, top_level=True):
    """The customer's devices (parts inside them are listed on each device)."""
    q = ",".join("?" * len(INACTIVE))
    return all_(
        "SELECT a.*, p.brand, p.model, p.category FROM assets a LEFT JOIN products p ON p.id = a.product_id"
        f" WHERE a.customer_id = ? AND a.status NOT IN ({q})"
        + (" AND a.parent_asset_id IS NULL" if top_level else "") + " ORDER BY a.id",
        (customer_id, *INACTIVE),
    )


# ---------- parts inside devices ----------

def components(parent_id, include_history=False):
    q = ",".join("?" * len(INACTIVE))
    sql = ("SELECT a.*, p.brand, p.model, (SELECT max(end_date) FROM warranties w WHERE w.asset_id = a.id) wend"
           " FROM assets a LEFT JOIN products p ON p.id = a.product_id WHERE a.parent_asset_id = ?")
    if include_history:
        return all_(sql + " ORDER BY a.status IN (%s), a.part_type, a.id" % q, (parent_id, *INACTIVE))
    return all_(sql + f" AND a.status NOT IN ({q}) ORDER BY a.part_type, a.id", (parent_id, *INACTIVE))


def add_component(parent_id, part_type, brand, model, serial=None, warranty_months=0, start=None, slot=None,
                  source="manual", actor="staff", sale=None):
    """Record a part inside a device. warranty_months=0 means it is covered by the device's own warranty."""
    parent = get_asset(parent_id)
    pid = get_or_create_product(brand or "Unknown", model or part_type.upper(), part_type, int(warranty_months or 0))
    return create_asset(serial, pid, parent["customer_id"], parent["invoice_id"], start or parent["purchase_date"],
                        actor=actor, parent_asset_id=parent_id, kind="component", part_type=part_type,
                        serial_source=source, warranty_months=int(warranty_months or 0), slot=slot,
                        sale=(source != "service") if sale is None else sale)


def replace_part(parent_id, new_serial, part_type=None, old_part_id=None, old_serial=None, brand=None, model=None,
                 source="stock", warranty_rule="inherit", months=None, ticket_id=None, note=None, actor="staff"):
    """Swap a part inside a device and keep the full trace.

    old part:  known component, or a serial seen for the first time at service (recorded now, then removed)
    new part:  from our stock (serial already received), from the maker's RMA, bought for this job, or the customer's
    warranty:  inherit = new part gets what was left on the old part (warranty replacement)
               months  = fresh cover for a paid part (e.g. 6 or 36 months)
               parent  = no separate cover, the device's warranty covers it
    """
    parent = get_asset(parent_id)
    old = get_asset(old_part_id) if old_part_id else None
    if not old and old_serial:
        old = get_asset_by_serial(old_serial)
        if not old:  # part was never recorded at sale - capture it now so the history is complete
            old = get_asset(add_component(parent_id, part_type or "other_part", brand, model, old_serial,
                                          0, source="service", actor=actor))
    part_type = part_type or (old["part_type"] if old else "other_part")
    if old and not brand:
        p = get_product(old["product_id"])
        brand, model = (p["brand"], p["model"]) if p else (brand, model)

    new_serial = (new_serial or "").strip().upper() or None
    stock_unit = get_asset_by_serial(new_serial) if new_serial else None
    if stock_unit and stock_unit["status"] != "in_stock":
        raise ValueError(f"Serial {new_serial} is already in use (asset #{stock_unit['id']})")
    if stock_unit:
        run("UPDATE assets SET customer_id = ?, parent_asset_id = ?, status = 'in_use', kind = 'component',"
            " part_type = COALESCE(part_type, ?), purchase_date = ?, serial_source = 'stock' WHERE id = ?",
            (parent["customer_id"], parent_id, part_type, today().isoformat(), stock_unit["id"]))
        new_id = stock_unit["id"]
        asset_event(new_id, "fitted", f"Taken from stock, fitted in {parent['serial']}", actor)
    else:
        pid = get_or_create_product(brand or "Unknown", model or part_type.upper(), part_type, 0)
        new_id = create_asset(new_serial, pid, parent["customer_id"], None, today().isoformat(), actor=actor,
                              parent_asset_id=parent_id, kind="component", part_type=part_type,
                              serial_source=source, warranty_months=0, slot=old["slot"] if old else None, sale=False)

    t = today()
    if warranty_rule == "inherit" and old:
        for w in warranties_for(old["id"]):
            if w["end_date"] >= t.isoformat():
                add_warranty(new_id, w["type"], max(w["start_date"], t.isoformat()), end=w["end_date"],
                             source="replacement", contract_id=w["contract_id"], notes=f"Inherited from {old['serial']}")
    elif warranty_rule == "months" and months:
        add_warranty(new_id, "part", t.isoformat(), int(months), source="replacement",
                     notes=f"Replacement part warranty ({months} months)")

    if old:
        run("UPDATE assets SET status = ?, replaced_by_asset_id = ? WHERE id = ?",
            ("with_supplier" if source == "oem_rma" else "replaced", new_id, old["id"]))
        asset_event(old["id"], "removed", f"Removed from {parent['serial']}, replaced by {get_asset(new_id)['serial']}"
                    + (" - sent back to maker/distributor" if source == "oem_rma" else ""), actor)
    new = get_asset(new_id)
    old_txt = f"{old['serial']} -> " if old else "added "
    asset_event(parent_id, "part_replaced", f"{part_type.upper()}: {old_txt}{new['serial']} ({source}, warranty {warranty_rule})"
                + (f" - {note}" if note else ""), actor)
    run("INSERT INTO part_replacements(ticket_id, parent_asset_id, old_asset_id, new_asset_id, source, warranty_rule,"
        " note, actor, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (ticket_id, parent_id, old["id"] if old else None, new_id, source, warranty_rule, note, actor, now_s()))
    return new_id


def part_history(parent_id):
    return all_("SELECT r.*, o.serial old_serial, n.serial new_serial, n.part_type, t.number ticket"
                " FROM part_replacements r LEFT JOIN assets o ON o.id = r.old_asset_id JOIN assets n ON n.id = r.new_asset_id"
                " LEFT JOIN tickets t ON t.id = r.ticket_id WHERE r.parent_asset_id = ? ORDER BY r.id DESC", (parent_id,))
