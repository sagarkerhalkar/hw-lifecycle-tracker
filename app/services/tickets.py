"""Service tickets (repair / replacement) with an explicit status workflow.

Every status change is logged as a ticket event, updates the asset, and fires the matching
customer notification on their channel.
"""
from datetime import timedelta

from flask import current_app

from ..db import all_, one, run
from ..util import money, next_number, now, now_s
from . import assets as A
from . import notify

STATUS_LABELS = {
    "new": "New",
    "pickup_scheduled": "Pickup scheduled",
    "in_transit": "In transit to service centre",
    "received": "Received at service centre",
    "diagnosed": "Diagnosed",
    "awaiting_approval": "Waiting for your approval",
    "approved": "Approved",
    "declined": "Declined - returning unrepaired",
    "sent_to_oem": "With service partner",
    "repaired": "Repaired",
    "replaced": "Replaced",
    "return_shipped": "On the way back to you",
    "delivered": "Delivered",
    "closed": "Closed",
    "cancelled": "Cancelled",
}

TRANSITIONS = {
    "new": ["pickup_scheduled", "in_transit", "received", "sent_to_oem", "awaiting_approval", "cancelled"],
    "pickup_scheduled": ["in_transit", "received", "cancelled"],
    "in_transit": ["received"],
    "received": ["diagnosed", "sent_to_oem"],
    "diagnosed": ["awaiting_approval", "sent_to_oem", "repaired", "replaced"],
    "awaiting_approval": ["approved", "declined"],
    "approved": ["in_transit", "received", "sent_to_oem", "repaired", "replaced"],
    "declined": ["return_shipped", "delivered"],
    "sent_to_oem": ["repaired", "replaced", "awaiting_approval"],
    "repaired": ["return_shipped", "delivered"],
    "replaced": ["return_shipped", "delivered"],
    "return_shipped": ["delivered"],
    "delivered": ["closed"],
    "closed": [],
    "cancelled": [],
}

OPEN_STATUSES = [s for s in STATUS_LABELS if s not in ("closed", "cancelled")]

# These steps already send a richer message from the shipment module, so no extra status message.
SILENT_STATUSES = {"new", "pickup_scheduled", "in_transit", "return_shipped"}

# Which customer message each status sends.
STATUS_EVENT = {
    "received": "received", "diagnosed": "diagnosed", "awaiting_approval": "quote_sent",
    "sent_to_oem": "sent_to_oem", "repaired": "repaired", "replaced": "replaced",
    "delivered": "delivered", "closed": "closed",
}

COVERAGE_LABELS = {"amc": "AMC", "extended": "Extended warranty", "oem": "Manufacturer warranty",
                   "dealer": "Shop warranty", "chargeable": "Not covered (chargeable)", "unknown": "To be checked"}

SLA_HOURS_BY_TIER = {"premium": 24, "standard": None}


def get(ticket_id):
    return one("SELECT * FROM tickets WHERE id = ?", (ticket_id,))


def get_by_number(number):
    return one("SELECT * FROM tickets WHERE upper(number) = upper(?)", (number.strip(),))


def context(t, **extra):
    asset = one("SELECT a.serial, p.brand, p.model FROM assets a LEFT JOIN products p ON p.id = a.product_id"
                " WHERE a.id = ?", (t["asset_id"],)) if t["asset_id"] else None
    customer = A.get_customer(t["customer_id"]) if t["customer_id"] else None
    ctx = {
        "ticket": t["number"], "subject": t["subject"], "status": t["status"],
        "status_label": STATUS_LABELS.get(t["status"], t["status"]),
        "coverage": COVERAGE_LABELS.get(t["coverage"], t["coverage"]),
        "asset": f"{asset['brand']} {asset['model']} ({asset['serial']})" if asset else "your device",
        "serial": asset["serial"] if asset else "-",
        "customer": customer["name"] if customer else "unknown customer",
        "channel": t["channel"], "sla_due": t["sla_due"], "oem_rma": t["oem_rma"] or "-",
        "amount": money(t["quote_amount"]) if t["quote_amount"] else "-",
        "warranty": A.warranty_text(t["replacement_asset_id"] or t["asset_id"]),
    }
    ctx.update(extra)
    return ctx


def event(ticket_id, status=None, note=None, actor="system"):
    run("INSERT INTO ticket_events(ticket_id, status, note, actor, created_at) VALUES(?,?,?,?,?)",
        (ticket_id, status, note, actor, now_s()))


def open_ticket_for_asset(asset_id):
    if not asset_id:
        return None
    q = ",".join("?" * len(OPEN_STATUSES))
    return one(f"SELECT * FROM tickets WHERE asset_id = ? AND status IN ({q}) ORDER BY id DESC LIMIT 1",
               (asset_id, *OPEN_STATUSES))


def create(customer_id, subject, asset_id=None, description=None, ttype="repair", channel="staff",
           priority="normal", actor="staff", notify_customer=True):
    customer = A.get_customer(customer_id) if customer_id else None
    hours = SLA_HOURS_BY_TIER.get(customer["sla_tier"] if customer else "standard") \
        or current_app.config["REPAIR_SLA_HOURS"]
    coverage = A.coverage_on(asset_id) if asset_id else "unknown"
    number = next_number("ticket", "TKT-", 5)
    ts = now_s()
    tid = run(
        "INSERT INTO tickets(number, customer_id, asset_id, type, channel, subject, description, priority, coverage,"
        " sla_due, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (number, customer_id, asset_id, ttype, channel, subject[:200], description, priority, coverage,
         (now() + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S"), ts, ts),
    )
    event(tid, "new", f"Created via {channel}: {subject}", actor)
    if asset_id:
        run("UPDATE assets SET status = 'in_service' WHERE id = ?", (asset_id,))
        A.asset_event(asset_id, "ticket_opened", f"{number}: {subject}", actor)
    t = get(tid)
    if notify_customer:
        notify.customer_event(customer_id, "ticket_created", context(t), tid, dedupe_key=f"tc:{tid}")
    notify.staff_event("ticket_created", context(t), tid, dedupe_key=f"tc-team:{tid}")
    return tid


def set_status(ticket_id, new_status, note=None, actor="staff", force=False, **fields):
    t = get(ticket_id)
    if not t:
        raise ValueError("Ticket not found")
    if not force and new_status not in TRANSITIONS.get(t["status"], []):
        raise ValueError(f"Cannot move {t['number']} from '{t['status']}' to '{new_status}'")

    extra = {}
    if new_status == "diagnosed" and t["asset_id"]:
        fields.setdefault("coverage", A.coverage_on(t["asset_id"]))
    if new_status == "awaiting_approval":
        if not fields.get("quote_amount") and not t["quote_amount"]:
            raise ValueError("Enter the quote amount before asking for approval")
    if new_status == "replaced":
        new_serial = fields.pop("new_serial", None)
        done_id = fields.get("replacement_asset_id") or t["replacement_asset_id"]
        rule, months = fields.pop("warranty_rule", None) or "carry", fields.pop("warranty_months", None)
        if new_serial and t["asset_id"]:
            fields["replacement_asset_id"] = A.replace_asset(t["asset_id"], new_serial, actor, ticket_id, rule, months)
            extra["new_serial"] = new_serial.upper()
        elif done_id:  # already swapped (vendor RMA or advance replacement from stock)
            extra["new_serial"] = A.get_asset(done_id)["serial"]
        else:
            raise ValueError("Replacement needs the new unit's serial number")

    sets = {"status": new_status, "updated_at": now_s(), **fields}
    if new_status in ("closed", "cancelled"):
        sets["closed_at"] = now_s()
    cols = ", ".join(f"{k} = ?" for k in sets)
    run(f"UPDATE tickets SET {cols} WHERE id = ?", (*sets.values(), ticket_id))
    event(ticket_id, new_status, note, actor)

    asset_id = t["asset_id"]
    if asset_id:
        if new_status in ("delivered", "closed", "cancelled"):
            target = fields.get("replacement_asset_id") or t["replacement_asset_id"]
            run("UPDATE assets SET status = 'in_use' WHERE id = ? AND status = 'in_service'", (asset_id,))
            if target:
                run("UPDATE assets SET status = 'in_use' WHERE id = ?", (target,))
        A.asset_event(asset_id, f"ticket_{new_status}", f"{t['number']}: {STATUS_LABELS[new_status]}"
                      + (f" - {note}" if note else ""), actor)

    t = get(ticket_id)
    if new_status in SILENT_STATUSES:
        return t
    ev = STATUS_EVENT.get(new_status, "status_changed")
    notify.customer_event(t["customer_id"], ev, context(t, note=note or STATUS_LABELS[new_status], **extra),
                          ticket_id, dedupe_key=f"st:{ticket_id}:{new_status}")
    return t


def add_note(ticket_id, note, actor="staff"):
    event(ticket_id, None, note, actor)
    run("UPDATE tickets SET updated_at = ? WHERE id = ?", (now_s(), ticket_id))


def customer_decision(ticket_id, approve, actor="customer"):
    t = get(ticket_id)
    if t["status"] != "awaiting_approval":
        return t
    t = set_status(ticket_id, "approved" if approve else "declined",
                   "Customer approved the quote" if approve else "Customer declined the quote", actor)
    notify.staff_event("quote_approved" if approve else "quote_declined", context(t), ticket_id,
                      dedupe_key=f"qd:{ticket_id}")
    if approve and t["quote_amount"] and current_app.config.get("AUTO_INVOICE_ON_APPROVAL", True) and not one(
            "SELECT id FROM invoices WHERE ticket_id = ? AND status != 'cancelled'", (ticket_id,)):
        from .. import region
        from . import payments

        rate = region.tax_rate()
        inv_id = create_service_invoice(ticket_id, round(t["quote_amount"] / (1 + rate / 100), 2),
                                        f"Repair estimate - {t['number']}: {t['subject']}", rate, "system")
        inv = one("SELECT * FROM invoices WHERE id = ?", (inv_id,))
        notify.customer_event(t["customer_id"], "pay_request", context(
            t, amount=money(inv["total"]), pay_url=payments.best_pay_url(inv)), ticket_id, dedupe_key=f"payreq:{inv_id}")
    return t


def create_service_invoice(ticket_id, amount, description=None, gst_rate=18, actor="staff"):
    from . import invoicing

    t = get(ticket_id)
    return invoicing.create_invoice(
        t["customer_id"], [{"description": description or f"Repair charges - {t['number']}", "qty": 1,
                            "unit_price": amount, "gst_rate": gst_rate}],
        kind="service", ticket_id=ticket_id, actor=actor)


def timeline(ticket_id):
    """Events and messages merged in time order for the ticket page."""
    items = [dict(kind="event", at=e["created_at"], actor=e["actor"], status=e["status"], text=e["note"])
             for e in all_("SELECT * FROM ticket_events WHERE ticket_id = ?", (ticket_id,))]
    items += [dict(kind="message", at=m["created_at"], actor=m["display_name"] or m["address"], status=None,
                   text=m["body"], direction=m["direction"], channel=m["channel"], media=m["media_ref"])
              for m in all_("SELECT * FROM messages WHERE ticket_id = ?", (ticket_id,))]
    # Same-second ties: customer's message first, then our actions, then our replies.
    rank = lambda x: 0 if x.get("direction") == "in" else (1 if x["kind"] == "event" else 2)  # noqa: E731
    return sorted(items, key=lambda x: (x["at"], rank(x)))
