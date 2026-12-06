"""Courier follow-up desk: every parcel on every leg, how long since it last moved, and what to do next.

Legs: customer -> shop, shop -> customer, shop -> vendor, vendor -> shop, customer -> OEM, OEM -> customer.
Automatic checks (every 15 minutes): tracking refresh, stuck / late / not-found alerts to the assigned engineer and
the owner, delay notices to the customer for their own parcels, and a reminder to customers who have not sent the
docket number after a complaint. Staff log every call to a courier as a follow-up note on the parcel.
"""
from datetime import timedelta

from flask import current_app

from ..db import all_, one, run
from ..util import now, now_s, parse_dt, today
from . import notify
from . import shipping as S
from . import tickets as T

LEGS = {
    "pickup": ("Customer", "Shop"), "return": ("Shop", "Customer"), "to_oem": ("Shop", "Vendor / OEM"),
    "from_oem": ("Vendor / OEM", "Shop"), "customer_to_vendor": ("Customer", "OEM / vendor"),
    "vendor_to_customer": ("OEM / vendor", "Customer"), "sale": ("Shop", "Customer"),
}


def open_parcels():
    rows = all_("SELECT s.*, COALESCE(s.ticket_id, r.ticket_id) tid, r.number rma, v.name vendor FROM shipments s"
                " LEFT JOIN vendor_rmas r ON r.id = s.vendor_rma_id LEFT JOIN vendors v ON v.id = r.vendor_id"
                " WHERE s.status NOT IN ('delivered', 'rto') ORDER BY s.id DESC")
    cfg = current_app.config
    out = []
    for s in rows:
        t = T.get(s["tid"]) if s["tid"] else None
        c = one("SELECT name, phone FROM customers WHERE id = ?", (t["customer_id"],)) if t else None
        last = parse_dt(s["last_event_at"]) or parse_dt(s["created_at"])
        quiet_h = int((now() - last).total_seconds() / 3600)
        moved = one("SELECT id FROM shipment_events WHERE shipment_id = ? AND status != 'booked'", (s["id"],))
        late = bool(s["expected_date"] and today().isoformat() > s["expected_date"])
        if s["status"] in ("failed_attempt", "exception"):
            flag, action = "bad", "Call the courier and the receiver; book a re-attempt"
        elif not moved and quiet_h >= cfg["AWB_NOT_FOUND_HOURS"]:
            flag, action = "bad", "No scan yet - check the docket number with the sender"
        elif moved and quiet_h >= cfg["STUCK_HOURS_TEAM"]:
            flag, action = "warn", f"No movement for {quiet_h} h - call {S.courier_name(s['courier'])}"
        elif late:
            flag, action = "warn", "Past expected date - ask the courier for a new date"
        elif s["status"] == "out_for_delivery":
            flag, action = "ok", "Out for delivery today - make sure someone receives it"
        else:
            flag, action = "ok", "Moving - no action needed"
        frm, to = LEGS.get(s["direction"], ("-", "-"))
        vend = s["vendor"]
        out.append({"s": s, "t": t, "customer": c,
                    "leg_from": vend if vend and frm.startswith(("Vendor", "OEM")) else frm,
                    "leg_to": vend if vend and to.startswith(("Vendor", "OEM")) else to,
                    "quiet_h": quiet_h, "late": late, "flag": flag, "action": action,
                    "courier": S.courier_name(s["courier"]), "status": S.STATUSES.get(s["status"], s["status"]),
                    "followups": all_("SELECT * FROM shipment_events WHERE shipment_id = ? AND source = 'follow-up'"
                                      " ORDER BY id DESC LIMIT 3", (s["id"],))})
    order = {"bad": 0, "warn": 1, "ok": 2}
    return sorted(out, key=lambda x: (order[x["flag"]], -x["quiet_h"]))


def recent_deliveries(days=7):
    since = (now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    return all_("SELECT s.*, COALESCE(s.ticket_id, r.ticket_id) tid FROM shipments s LEFT JOIN vendor_rmas r"
                " ON r.id = s.vendor_rma_id WHERE s.status = 'delivered' AND COALESCE(s.delivered_at, s.last_event_at) >= ?"
                " ORDER BY s.id DESC LIMIT 50", (since,))


def add_followup(shipment_id, note, actor="staff", expected_date=None):
    s = S.get(shipment_id)
    if not s:
        raise ValueError("Shipment not found")
    note = (note or "").strip()
    if not note:
        raise ValueError("Write what the courier said")
    run("INSERT INTO shipment_events(shipment_id, status, description, event_time, source, created_at) VALUES(?,?,?,?,?,?)",
        (shipment_id, s["status"], f"Follow-up by {actor}: {note}", now_s(), "follow-up", now_s()))
    if expected_date:
        run("UPDATE shipments SET expected_date = ? WHERE id = ?", (expected_date, shipment_id))
    tid = s["ticket_id"]
    if not tid and s["vendor_rma_id"]:
        rr = one("SELECT ticket_id FROM vendor_rmas WHERE id = ?", (s["vendor_rma_id"],))
        tid = rr["ticket_id"] if rr else None
    if tid:
        T.event(tid, None, f"Courier follow-up on {s['awb']}: {note}" + (f" (new date {expected_date})" if expected_date else ""), actor)


def docket_reminders():
    """Customers asked to courier an item who have not sent a docket number: remind after 2 and 5 days."""
    n = 0
    for t in all_("SELECT * FROM tickets WHERE status IN ('new', 'approved') AND channel NOT IN ('staff', 'health')"):
        has_parcel = one("SELECT id FROM shipments WHERE ticket_id = ? OR vendor_rma_id IN"
                         " (SELECT id FROM vendor_rmas WHERE ticket_id = ?)", (t["id"], t["id"]))
        if has_parcel:
            continue
        start = parse_dt(t["updated_at"] if t["status"] == "approved" else t["created_at"])
        days = (now() - start).days
        for mark in (5, 2):
            if days >= mark:
                ctx = T.context(t, days=days)
                if notify.customer_event(t["customer_id"], "docket_reminder", ctx, t["id"],
                                         dedupe_key=f"dockrem:{t['id']}:{mark}"):
                    n += 1
                    if mark == 5:
                        notify.staff_event("docket_missing", ctx, t["id"], dedupe_key=f"dockmiss:{t['id']}")
                break
    return n
