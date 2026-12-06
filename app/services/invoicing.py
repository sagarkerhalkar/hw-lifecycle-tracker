"""Invoicing: manual invoices in the app, plus import from accounting software.

Either way the result is the same: every serial on a sale line becomes an asset with its
OEM warranty, and every extended-warranty / AMC plan line becomes a contract.
"""
import csv
import io
import re

from .. import region
from ..db import all_, one, run
from ..util import financial_year, next_number, now_s, parse_date, today, warranty_end
from . import assets as A
from . import notify


def split_serials(value):
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        items = value
    else:
        items = re.split(r"[\s,;]+", str(value))
    return [s.strip().upper() for s in items if s and s.strip()]


def _invoice_number(kind, d):
    fy = financial_year(d)
    prefix = {"sale": "INV", "service": "SRV", "contract": "AMC"}.get(kind, "INV")
    return next_number(f"{prefix}-{fy}", f"{prefix}/{fy}/")


def create_invoice(customer_id, lines, invoice_date=None, kind="sale", source="manual",
                   external_ref=None, ticket_id=None, notes=None, actor="staff", notify_customer=True):
    """Create an invoice and everything that follows from it. Returns the invoice id.

    Each line: {product_id | (brand, model[, category, warranty_months]), description, qty,
                unit_price, gst_rate, serials, plan_id, warranty_months}
    """
    from ..licensing import LicenseError, can_write, status

    if not lines:
        raise ValueError("An invoice needs at least one line")
    if kind == "sale" and not can_write():
        raise LicenseError(f"{status()['message']}. Enter a licence key on the Licence page to add new sales.")
    if external_ref:
        dup = one("SELECT id FROM invoices WHERE source = ? AND external_ref = ?", (source, external_ref))
        if dup:
            return dup["id"]  # already imported - keeps accounting sync idempotent

    d = parse_date(invoice_date) or today()
    number = _invoice_number(kind, d)
    inv_id = run(
        "INSERT INTO invoices(number, kind, customer_id, invoice_date, source, external_ref, ticket_id, notes, created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (number, kind, customer_id, d.isoformat(), source, external_ref, ticket_id, notes, now_s()),
    )

    subtotal = tax = 0.0
    new_assets = []
    plan_lines = []
    for line_no, ln in enumerate(lines, 1):
        qty = float(ln.get("qty") or 1)
        price = float(ln.get("unit_price") or 0)
        rate = float(ln.get("gst_rate") if ln.get("gst_rate") not in (None, "") else region.tax_rate())
        line_total = round(qty * price, 2)
        subtotal += line_total
        tax += round(line_total * rate / 100, 2)

        product_id = ln.get("product_id")
        if not product_id and ln.get("brand") and ln.get("model"):
            product_id = A.get_or_create_product(
                ln["brand"], ln["model"], ln.get("category") or "laptop", int(ln.get("warranty_months") or 12))
        plan_id = ln.get("plan_id") or None
        serials = split_serials(ln.get("serials"))
        description = ln.get("description") or _describe(product_id, plan_id)

        run(
            "INSERT INTO invoice_lines(invoice_id, product_id, plan_id, description, qty, unit_price, gst_rate, line_total, serials)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (inv_id, product_id, plan_id, description, qty, price, rate, line_total, "\n".join(serials) or None),
        )

        if kind == "sale" and product_id and not plan_id:
            new_assets += _create_line_assets(ln, product_id, customer_id, inv_id, d, int(qty), serials,
                                              description, line_no, actor)
        if plan_id:
            plan_lines.append((plan_id, serials, price))

    for plan_id, serials, price in plan_lines:
        targets = [A.get_asset_by_serial(s)["id"] for s in serials if A.get_asset_by_serial(s)] or new_assets
        if targets:
            create_contract(customer_id, plan_id, targets, d, price=price, invoice_id=inv_id)

    total = round(subtotal + tax, 2)
    run("UPDATE invoices SET subtotal = ?, tax = ?, total = ? WHERE id = ?", (round(subtotal, 2), round(tax, 2), total, inv_id))

    if kind == "sale" and new_assets and notify_customer:
        serial_list = ", ".join(one("SELECT serial FROM assets WHERE id = ?", (a,))["serial"] for a in new_assets)
        ends = sorted(str(A.warranty_end_date(a)) for a in new_assets)
        notify.customer_event(customer_id, "sale_registered", {
            "invoice": number, "serials": serial_list, "warranty_end": ends[-1] if ends else "-"},
            dedupe_key=f"sale:{inv_id}")
    return inv_id


def _create_line_assets(ln, product_id, customer_id, inv_id, d, qty, serials, description, line_no, actor):
    """Turn one sale line into tracked items, by how the product is tracked:

    serial   - one asset per maker's serial (typed, scanned, read from a photo, or already received in stock)
    tag      - items without a usable serial get our own tag numbers (print the labels from the invoice)
    quantity - small items (cables, adapters) become one lot record for the whole quantity
    A line with 'parent_serial' is a part fitted inside that device (HDD / RAM / GPU in a PC).
    """
    product = A.get_product(product_id)
    tracking = ln.get("tracking") or product["tracking"]
    months = int(ln["warranty_months"]) if ln.get("warranty_months") not in (None, "") else None
    parent = A.get_asset_by_serial(ln.get("parent_serial")) if ln.get("parent_serial") else None
    if ln.get("parent_serial") and not parent:
        raise ValueError(f"'{description}': device {ln['parent_serial']} not found - list the device line first")
    source = ln.get("serial_source") or "invoice"

    if tracking == "quantity" and not serials:
        return [A.create_lot(product_id, customer_id, inv_id, qty, d.isoformat(), f"{inv_id:05d}-{line_no}",
                             actor, months)]
    if serials and len(serials) != qty:
        raise ValueError(f"'{description}': qty is {qty} but {len(serials)} serial(s) given")
    if not serials and tracking == "tag":
        serials = [None] * qty  # create_asset issues AT-xxxxxx tags
        source = "auto-tag"
    created = []
    for s in serials:
        aid = A.create_asset(s, product_id, customer_id, inv_id, d.isoformat(), actor=actor,
                             parent_asset_id=parent["id"] if parent else None, serial_source=source,
                             warranty_months=months)
        created.append(aid)
    by = (ln.get("warranty_by") or product["warranty_by"] or "oem").lower()
    if by in ("shop", "dealer") and created:  # e.g. an assembled PC: we give the warranty, not a manufacturer
        marks = ",".join("?" * len(created))
        run(f"UPDATE warranties SET type = 'dealer', notes = 'Shop warranty' WHERE type = 'oem' AND asset_id IN ({marks})",
            created)
    if created and len(created) == 1 and ln.get("components"):
        for comp in parse_components(ln["components"]):
            A.add_component(created[0], comp["part_type"], comp["brand"], comp["model"], comp["serial"],
                            comp["months"], d.isoformat(), source=source, actor=actor)
    if tracking == "tag":
        tags = [A.get_asset(a)["serial"] for a in created]
        run("UPDATE invoice_lines SET serials = ? WHERE invoice_id = ? AND rowid = "
            "(SELECT max(rowid) FROM invoice_lines WHERE invoice_id = ?)", ("\n".join(tags), inv_id, inv_id))
    return created


def parse_components(text):
    """Lines like 'ssd, Samsung 980 1TB, S6B2NJ0R123456, 60' -> parts. Months 0 = covered by the device."""
    out = []
    for raw in (text or "").splitlines():
        parts = [x.strip() for x in raw.split(",")]
        if len(parts) < 2 or not parts[0]:
            continue
        name = parts[1] if len(parts) > 1 else ""
        brand, _, model = name.partition(" ")
        out.append({"part_type": parts[0].lower().replace(" ", "_"), "brand": brand or "Unknown",
                    "model": model or name or parts[0].upper(), "serial": parts[2] if len(parts) > 2 and parts[2] else None,
                    "months": int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0})
    return out


def _describe(product_id, plan_id):
    if plan_id:
        p = one("SELECT name FROM plans WHERE id = ?", (plan_id,))
        return p["name"] if p else "Service plan"
    if product_id:
        p = one("SELECT brand, model FROM products WHERE id = ?", (product_id,))
        return f"{p['brand']} {p['model']}" if p else "Item"
    return "Item"


def create_contract(customer_id, plan_id, asset_ids, sold_on=None, price=None, invoice_id=None):
    """Extended warranty starts the day after the asset's current cover ends; AMC starts on the sale date."""
    plan = one("SELECT * FROM plans WHERE id = ?", (plan_id,))
    sold_on = parse_date(sold_on) or today()
    starts, ends = [], []
    cid = run(
        "INSERT INTO contracts(customer_id, plan_id, start_date, end_date, price, invoice_id, created_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (customer_id, plan_id, sold_on.isoformat(), sold_on.isoformat(),
         plan["price"] if price is None else price, invoice_id, now_s()),
    )
    from datetime import timedelta

    for aid in asset_ids:
        if plan["kind"] == "extended":
            current_end = A.warranty_end_date(aid)
            start = max(sold_on, current_end + timedelta(days=1)) if current_end else sold_on
        else:
            start = sold_on
        end = warranty_end(start, plan["months"])
        A.add_warranty(aid, plan["kind"], start.isoformat(), end=end.isoformat(),
                       source="contract", contract_id=cid, notes=plan["name"])
        run("INSERT OR IGNORE INTO contract_assets(contract_id, asset_id) VALUES(?,?)", (cid, aid))
        starts.append(start)
        ends.append(end)
    run("UPDATE contracts SET start_date = ?, end_date = ? WHERE id = ?",
        (min(starts).isoformat(), max(ends).isoformat(), cid))
    return cid


def assign_serials(line_id, serials, actor="staff"):
    """For invoices synced without serials: map serials to a line afterwards."""
    ln = one("SELECT l.*, i.customer_id, i.invoice_date FROM invoice_lines l JOIN invoices i ON i.id = l.invoice_id"
             " WHERE l.id = ?", (line_id,))
    serials = split_serials(serials)
    existing = split_serials(ln["serials"])
    if len(existing) + len(serials) > int(ln["qty"]):
        raise ValueError("More serials than quantity on this line")
    created = []
    for s in serials:
        created.append(A.create_asset(s, ln["product_id"], ln["customer_id"], ln["invoice_id"], ln["invoice_date"], actor=actor))
    run("UPDATE invoice_lines SET serials = ? WHERE id = ?", ("\n".join(existing + serials), line_id))
    return created


def lines_missing_serials():
    return all_(
        "SELECT l.*, i.number, i.invoice_date, c.name AS customer FROM invoice_lines l"
        " JOIN invoices i ON i.id = l.invoice_id JOIN customers c ON c.id = i.customer_id"
        " JOIN products p ON p.id = l.product_id"
        " WHERE i.kind = 'sale' AND l.plan_id IS NULL AND p.tracking = 'serial'"
        " AND (l.serials IS NULL OR length(l.serials) - length(replace(l.serials, char(10), '')) + 1 < l.qty)"
        " ORDER BY i.invoice_date DESC"
    )


# ---------- accounting import / export ----------

CSV_COLUMNS = ["invoice_no", "date", "customer_name", "customer_phone", "customer_email", "gstin",
               "brand", "model", "category", "qty", "unit_price", "gst_rate", "serials", "warranty_months",
               "parent_serial"]


def _customer_for(name, phone=None, email=None, gstin=None):
    row = None
    if gstin:
        row = one("SELECT * FROM customers WHERE gstin = ?", (gstin,))
    if not row and phone:
        row = A.find_customer_by_identity("whatsapp", phone)
    if not row and email:
        row = A.find_customer_by_identity("email", email)
    if not row:
        row = one("SELECT * FROM customers WHERE lower(name) = lower(?)", (name,))
    if row:
        return row["id"]
    return A.create_customer(name, phone=phone, email=email, gstin=gstin)


def import_rows(rows, source="csv"):
    """Rows in CSV_COLUMNS shape, one per invoice line. Returns list of invoice ids."""
    grouped = {}
    for r in rows:
        key = (r.get("invoice_no") or "").strip()
        if key:
            grouped.setdefault(key, []).append(r)
    ids = []
    for inv_no, items in grouped.items():
        head = items[0]
        cust = _customer_for(head.get("customer_name") or "Unknown", head.get("customer_phone"),
                             head.get("customer_email"), head.get("gstin"))
        lines = [{
            "brand": r.get("brand"), "model": r.get("model"), "category": r.get("category") or "laptop",
            "qty": r.get("qty") or 1, "unit_price": r.get("unit_price") or 0, "gst_rate": r.get("gst_rate") or region.tax_rate(),
            "serials": r.get("serials"), "warranty_months": r.get("warranty_months") or None,
            "parent_serial": r.get("parent_serial") or None,
        } for r in items]
        ids.append(create_invoice(cust, lines, head.get("date"), source=source, external_ref=inv_no, actor=source))
    return ids


def import_csv(text, source="csv"):
    return import_rows(list(csv.DictReader(io.StringIO(text))), source)


def import_zoho(payload):
    """Map a Zoho Books invoice webhook payload. Serials are read from a line custom field named like 'serial'."""
    inv = payload.get("invoice", payload)
    rows = []
    for li in inv.get("line_items", []):
        serials = ""
        for f in li.get("item_custom_fields", []) or []:
            if "serial" in (f.get("label") or "").lower():
                serials = f.get("value") or ""
        name = li.get("name") or li.get("description") or "Item"
        brand, _, model = name.partition(" ")
        rows.append({
            "invoice_no": inv.get("invoice_number"), "date": inv.get("date"),
            "customer_name": inv.get("customer_name"), "customer_email": inv.get("email"),
            "customer_phone": inv.get("phone"), "gstin": inv.get("gst_no"),
            "brand": brand, "model": model or name, "qty": li.get("quantity"), "unit_price": li.get("rate"),
            "gst_rate": li.get("tax_percentage"), "serials": serials,
        })
    return import_rows(rows, source="zoho")


def export_csv(invoice_ids=None):
    """Voucher lines as CSV for import into Tally / other accounting software."""
    sql = ("SELECT i.number, i.invoice_date, i.kind, c.name, c.gstin, l.description, l.qty, l.unit_price,"
           " l.gst_rate, l.line_total, l.serials FROM invoices i JOIN customers c ON c.id = i.customer_id"
           " JOIN invoice_lines l ON l.invoice_id = i.id WHERE i.status = 'issued'")
    args = ()
    if invoice_ids:
        sql += f" AND i.id IN ({','.join('?' * len(invoice_ids))})"
        args = tuple(invoice_ids)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["voucher_no", "date", "type", "party", "party_gstin", "item", "qty", "rate", "gst_rate",
                "amount", "gst_amount", "serials"])
    for r in all_(sql + " ORDER BY i.id", args):
        w.writerow([r["number"], r["invoice_date"], r["kind"], r["name"], r["gstin"] or "", r["description"],
                    r["qty"], r["unit_price"], r["gst_rate"], r["line_total"],
                    round(r["line_total"] * r["gst_rate"] / 100, 2), (r["serials"] or "").replace("\n", " ")])
    return out.getvalue()
