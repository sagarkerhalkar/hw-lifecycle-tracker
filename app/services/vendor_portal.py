"""Vendor / OEM / service-centre page: one private link per vendor, no login.

The distributor or brand service centre sees only the RMAs sent to them and updates each stage themselves:
accept with their case number, received, under repair, repaired, replaced (new serial), rejected (reason),
shipped back (AWB). Every update lands on our RMA, the customer's ticket and the customer's WhatsApp exactly as if
our staff had entered it, and the team is told. Customer contact details are shown only when the vendor must
ship straight to the customer.
"""
import secrets

from flask import current_app

from ..db import all_, one, run
from ..util import now_s
from . import notify
from . import vendor_rma as V

ACTIONS = {
    "accept": "Accept - give your RMA / case number",
    "received": "We received the item",
    "in_repair": "Under repair",
    "repaired": "Repaired - same unit",
    "part_replaced": "Repaired by replacing a part (unit keeps its serial)",
    "replaced": "Replaced - new serial number",
    "rejected": "Rejected - not covered",
    "ship_back": "Shipped back - AWB number",
    "note": "Add a note",
}


def token_for(vendor_id, rotate=False):
    v = V.get_vendor(vendor_id)
    if not v:
        raise ValueError("Vendor not found")
    if v["portal_token"] and not rotate:
        return v["portal_token"]
    tok = secrets.token_urlsafe(18)
    run("UPDATE vendors SET portal_token = ? WHERE id = ?", (tok, vendor_id))
    return tok


def url_for_vendor(vendor_id, rotate=False):
    return f"{current_app.config['BASE_URL'].rstrip('/')}/v/{token_for(vendor_id, rotate)}"


def vendor_by_token(token):
    if not token or len(token) < 16:
        return None
    return one("SELECT * FROM vendors WHERE portal_token = ?", (token,))


def rmas(vendor_id, show_closed=False):
    sql = ("SELECT r.*, a.serial, a.part_type, p.brand, p.model, p.category, t.number ticket,"
           " c.name cust_name, c.phone cust_phone, c.address cust_address FROM vendor_rmas r"
           " JOIN assets a ON a.id = r.asset_id LEFT JOIN products p ON p.id = a.product_id"
           " LEFT JOIN tickets t ON t.id = r.ticket_id LEFT JOIN customers c ON c.id = t.customer_id"
           " WHERE r.vendor_id = ?")
    if not show_closed:
        sql += " AND r.status NOT IN ('closed', 'received_back', 'delivered_to_customer', 'credited')"
    return all_(sql + " ORDER BY r.id DESC LIMIT 200", (vendor_id,))


def allowed_actions(r):
    s = r["status"]
    out = ["note"]
    if s in ("requested", "approved") and not r["vendor_rma_no"]:
        out.insert(0, "accept")
    if s in ("dispatched", "approved") or (s == "requested" and r["route"] == "direct"):
        out.insert(0, "received")
    if s in ("at_vendor",):
        out[:0] = ["in_repair", "repaired", "part_replaced", "replaced", "rejected"]
    if s == "in_repair":
        out[:0] = ["repaired", "part_replaced", "replaced", "rejected"]
    if s in ("repaired", "replaced", "rejected"):
        out.insert(0, "ship_back")
    if s == "requested":
        out.append("rejected")
    return out


def act(vendor, rid, action, form):
    r = one("SELECT * FROM vendor_rmas WHERE id = ? AND vendor_id = ?", (rid, vendor["id"]))
    if not r:
        raise ValueError("This RMA is not assigned to you")
    if action not in allowed_actions(r):
        raise ValueError("That step is not possible at this stage - refresh the page")
    who = f"{vendor['name']} (vendor page)"
    note = (form.get("note") or "").strip() or None
    if action == "accept":
        no = (form.get("vendor_rma_no") or "").strip()
        if not no:
            raise ValueError("Enter your RMA / case number")
        run("UPDATE vendor_rmas SET vendor_rma_no = ?, updated_at = ? WHERE id = ?", (no, now_s(), rid))
        V.event(rid, None, f"Vendor RMA number: {no}", who)
        if r["status"] == "requested":
            V.set_status(rid, "approved", f"Accepted by vendor, case {no}", who)
        msg = f"Accepted with case number {no}"
    elif action == "received":
        if r["status"] in ("requested", "approved"):
            V.set_status(rid, "dispatched", "Handed over to the vendor", who, force=True)
        V.set_status(rid, "at_vendor", note or "Received by the vendor", who)
        msg = "Marked as received"
    elif action == "replaced":
        serial = (form.get("replacement_serial") or "").strip()
        if not serial:
            raise ValueError("Enter the serial number of the replacement")
        rule = form.get("replacement_warranty") or "carry"
        months = int(form.get("replacement_warranty_months") or 0) or None
        V.set_status(rid, "replaced", note or f"Replaced with {serial.upper()}", who, replacement_serial=serial,
                     replacement_warranty=rule, replacement_warranty_months=months)
        msg = f"Replacement {serial.upper()} recorded"
    elif action == "part_replaced":
        msg = V.part_replaced(rid, form.get("part_type"), form.get("part_serial"), note, who)
    elif action == "rejected":
        reason = (form.get("reject_reason") or "").strip()
        if not reason:
            raise ValueError("Enter the reason for rejection")
        V.set_status(rid, "rejected", reason, who, reject_reason=reason)
        msg = "Rejection recorded"
    elif action == "ship_back":
        awb = (form.get("awb") or "").strip()
        if not awb:
            raise ValueError("Enter the AWB / docket number")
        direction = "vendor_to_customer" if r["return_to"] == "customer" else "from_oem"
        V.add_shipment(rid, direction, awb, form.get("courier") or None, who)
        msg = f"Shipment {awb.upper()} recorded - we will track it"
    elif action == "note":
        if not note:
            raise ValueError("Write the note first")
        V.event(rid, None, f"Vendor: {note}", who)
        msg = "Note sent"
    else:  # in_repair, repaired
        V.set_status(rid, action, note or V.STATUS_LABELS[action], who)
        msg = V.STATUS_LABELS[action]
    charge = (form.get("charge") or "").strip()
    if charge and action in ("repaired", "part_replaced", "replaced", "rejected") and r["ticket_id"]:
        from . import costing

        costing.add_cost(r["ticket_id"], "oem", charge, f"{vendor['name']} charge on {r['number']}", who)
        msg += f"; charge {charge} recorded"
    notify.staff_event("vendor_portal_update", {"vendor": vendor["name"], "rma": r["number"],
                                                "update": msg + (f" - {note}" if note and action != "note" else "")},
                       r["ticket_id"])
    return msg
