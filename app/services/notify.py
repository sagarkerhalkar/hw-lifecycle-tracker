"""Notification hub: one event -> the right channels, with a full outbox log.

Customer messages go to the customer's preferred channel (WhatsApp / Telegram / email),
plus email for documents. Team alerts go to Google Chat and the team mailbox.
Channels without credentials are logged as 'dry_run' so the app works before setup.
"""
from flask import current_app

from ..db import one, run
from ..util import now_s
from . import assets as A


class _Safe(dict):
    def __missing__(self, key):
        return "-"


CUSTOMER_TEMPLATES = {
    "payment_received": "Thank you - {amount} received by {method} for invoice {invoice}. Balance due: {balance}.{next}",
    "pay_request": "Ticket {ticket}: estimate approved, thank you. Please pay {amount} here: {pay_url} "
                   "- we start as soon as the payment arrives.",
    "payment_reminder": "Friendly reminder: {amount} is due on invoice {invoice} dated {date}. "
                        "View and pay here: {portal_url}",
    "portal_link": "{company}: your own service page - devices, warranty, tickets, invoices and payments, "
                   "all in one place: {portal_url}  (keep this link private)",
    "sale_registered": "Thank you for buying from {company}. Invoice {invoice}. Serial(s): {serials}. "
                       "Warranty valid till {warranty_end}. Message us here any time for support.",
    "ticket_created": "Ticket {ticket} created for {asset}. Issue: {subject}. Warranty: {warranty}. "
                      "Send STATUS {ticket} for an update any time.",
    "pickup_scheduled": "Pickup booked for ticket {ticket}. Courier: {courier}, AWB {awb}. Track live: {track_url}",
    "shipment_update": "Ticket {ticket}: your {direction} shipment (AWB {awb}) is now {status_label}. {detail} "
                       "Track: {track_url}",
    "shipment_delayed": "Ticket {ticket}: shipment AWB {awb} is taking longer than expected. "
                        "We are following up with {courier} and will update you.",
    "received": "We have received your {asset} for ticket {ticket}. Diagnosis will start now.",
    "docket_reminder": "Ticket {ticket}: have you sent your {asset} yet? Once it is couriered, send the docket "
                       "number here: DOCKET 1234567890 {ticket}. If you need us to arrange a pickup, just reply here.",
    "arrived_at_oem": "Ticket {ticket}: your {asset} has been delivered to {vendor}. We are following up with them "
                      "and will update you here.",
    "diagnosed": "Ticket {ticket}: diagnosis done - {note}. Cover: {coverage}.",
    "quote_sent": "Ticket {ticket}: this repair is not under cover. Estimate {amount} incl. {tax_name}. "
                  "Reply APPROVE {ticket} to go ahead or DECLINE {ticket} to get it back unrepaired.",
    "sent_to_oem": "Ticket {ticket}: your {asset} is with our service partner. {note}",
    "vendor_update": "Ticket {ticket}: update from the service centre - {note}. Warranty: {warranty}.",
    "direct_service": "Ticket {ticket}: please take or send your {asset} directly to {vendor}, {vendor_address} "
                      "{vendor_phone}. Quote reference {vendor_rma}. Back up your data first. We will follow up with "
                      "them and keep you updated here.",
    "direct_return": "Ticket {ticket}: {vendor} has sent your {asset} back to you. AWB {awb} - track live: {track_url}",
    "vendor_rejected": "Ticket {ticket}: our service partner did not accept the warranty claim ({reason}). "
                       "We will share your options shortly.",
    "vendor_delay": "Ticket {ticket}: our service partner is taking longer than expected. We are following up; "
                    "new estimate {expected}.",
    "advance_replacement": "Ticket {ticket}: we have issued you a replacement from our stock - serial {new_serial}. "
                           "Your remaining warranty carries over to it.",
    "data_consent": "Ticket {ticket}: your {asset} stores data and must go to our service partner, who may erase it. "
                    "Please back up what you need, then reply BACKUP DONE {ticket} or WIPE OK {ticket}.",
    "repaired": "Ticket {ticket}: repair completed - same unit, serial {serial}. Warranty: {warranty}. "
                "We will send it back to you shortly.",
    "replaced": "Ticket {ticket}: replaced - your new serial is {new_serial}. Warranty: {warranty}. "
                "We will send it to you shortly.",
    "delivered": "Ticket {ticket}: delivered. Warranty: {warranty}. Reply YES if you have received it, or NO if not.",
    "closed": "Ticket {ticket} is closed. How did we do? Reply with a rating from 1 to 5.",
    "warranty_expiring": "Cover for your {asset} (serial {serial}) ends on {end_date}, in {days} days. "
                         "Extend it with {plan} for {price}. Reply RENEW {serial} and we will arrange it.",
    "health_alert": "Health alert on your {asset}: {problem}. "
                    "We have opened ticket {ticket} and will contact you.",
    "status_changed": "Ticket {ticket} status: {status_label}.",
    "staff_message": "Ticket {ticket}: {message}",
    "part_replaced": "Ticket {ticket}: the {part} in your {asset} was replaced. New part serial {new_serial}. "
                     "This is recorded against your device for future warranty claims.",
}

TEAM_TEMPLATES = {
    "docket_missing": "{ticket} ({customer}): no docket number {days} days after the complaint - call the customer.",
    "customer_docket": "{ticket} ({customer}): customer sent {asset} to {to} by {courier}, docket {awb}. Tracking it.",
    "arrived_at_shop": "{ticket} ({customer}): {asset} delivered at our shop (docket {awb}). Engineer: {engineer}.",
    "arrived_at_oem": "{ticket} ({customer}): {asset} delivered at {vendor} (docket {awb}). Follow up with them.",
    "delivered_back": "{ticket} ({customer}): {asset} delivered back to the customer (docket {awb}). Warranty: {warranty}.",
    "ticket_assigned": "Ticket {ticket} assigned to {user}: {subject} (due {due})",
    "low_stock": "Low stock on {count} item(s): {items}",
    "backup_failed": "BACKUP FAILED: {error} - open System in the app",
    "product_registered": "{customer} registered {asset} {serial} (bought from {seller}) on the portal - please verify.",
    "staff_feedback": "Feedback from {user} ({kind}) on {page}: {message}",
    "vendor_portal_update": "{vendor} updated {rma} on their page: {update}",
    "ticket_created": "New ticket {ticket} from {customer} via {channel}: {subject} ({asset}, cover: {coverage})",
    "shipment_stuck": "Shipment stuck: AWB {awb} ({courier}) on ticket {ticket} has no scan for {hours} h. Last: {last_event}",
    "awb_not_found": "AWB {awb} ({courier}) on ticket {ticket} has no tracking data {hours} h after booking - check the number.",
    "shipment_delayed": "Shipment past expected date: AWB {awb} ({courier}), ticket {ticket}, expected {expected}.",
    "delivery_failed": "Delivery problem on AWB {awb} ({courier}), ticket {ticket}: {status_label}. Reschedule with the customer.",
    "delivery_not_received": "Customer says NOT received: AWB {awb}, ticket {ticket} ({customer}). Escalate with {courier}.",
    "sla_risk": "SLA at risk: ticket {ticket} ({customer}) due {sla_due}, status {status}.",
    "health_alert": "Health alert {asset} {serial} ({customer}): {problem}. Ticket {ticket}.",
    "unknown_sender": "Message from unknown {channel} sender {address}: \"{text}\" - link them to a customer in the Inbox.",
    "quote_approved": "Customer APPROVED quote on ticket {ticket} ({amount}).",
    "quote_declined": "Customer DECLINED quote on ticket {ticket}.",
    "renewal_interest": "{customer} wants to renew cover for {serial}. Call them back.",
    "feedback": "Feedback on ticket {ticket}: {rating}/5 from {customer}.",
    "payment_in": "Payment {amount} received by {method} from {customer} on {invoice}. Balance {balance}.",
    "vendor_no_response": "Vendor {vendor} has not issued an RMA number for {rma} ({serial}) in {days} days.",
    "vendor_overdue": "OVERDUE at vendor: {rma} ({serial}) with {vendor} since {dispatched}, expected {expected}. "
                      "Ticket {ticket}.",
    "vendor_rejected": "Vendor {vendor} REJECTED {rma} ({serial}): {reason}. Prepare a quote on ticket {ticket}.",
    "back_not_returned": "{rma} ({serial}) came back from {vendor} on {received} but ticket {ticket} is not returned yet.",
    "cover_gap": "Cover gap on {rma} ({serial}): customer covered till {customer_end}, vendor only till "
                 "{vendor_end}. This repair may be at our cost.",
}

VENDOR_TEMPLATES = {
    "vendor_reminder": "Reminder from {company}: RMA {vendor_rma} (our ref {rma}) for serial {serial} was sent to you on "
                       "{dispatched} and was expected back by {expected}. Please update the status here: {portal_url}",
    "vendor_portal_link": "{company} - your RMA page. See every item we have sent you and update each one "
                          "(case number, received, repaired / replaced, shipped back): {portal_url}  (keep this link private)",
}

# Customer events that also go by email (documents, money).
EMAIL_TOO = {"sale_registered", "quote_sent", "warranty_expiring"}


def _sender(channel):
    from ..channels import email, gchat, telegram, whatsapp

    return {"whatsapp": whatsapp.send, "telegram": telegram.send, "email": email.send,
            "google_chat": gchat.send}.get(channel)


CHANNEL_FEATURE = {"telegram": "telegram", "google_chat": "google_chat"}


def _demo_blocked(customer_id):
    """With demo data loaded, demo customers have made-up phone numbers that may belong to real people: messages to
    them are only recorded. The one demo customer given your own number (run.py --seed --my-number) is reached for
    real. Remove the setting 'demo_data' (or start without demo data) for normal use."""
    from ..db import get_setting

    if not get_setting("demo_data"):
        return False
    return str(customer_id or "") != (get_setting("demo_real_customer") or "")


def g_get(name):
    from flask import g, has_app_context

    return has_app_context() and getattr(g, name, False)


def _deliver(channel, recipient, body, subject=None):
    from ..licensing import has_feature

    if g_get("quiet"):  # demo data being loaded: record, never send (no surprise messages to real phones)
        return "dry_run", "demo data - not sent"
    if channel in CHANNEL_FEATURE and not has_feature(CHANNEL_FEATURE[channel]):
        return "skipped", f"{channel} is not included in this licence edition"
    send = _sender(channel)
    if not send:
        return "skipped", f"No sender for channel {channel}"
    try:
        return send(recipient, body, subject=subject)
    except Exception as exc:  # network or API error - logged, never raised into the request
        return "failed", str(exc)[:500]


def _record_and_send(event, channel, recipient, body, audience, customer_id=None, ticket_id=None,
                     dedupe_key=None, subject=None):
    if dedupe_key and one("SELECT id FROM notifications WHERE dedupe_key = ?", (dedupe_key,)):
        return None
    if audience == "customer" and _demo_blocked(customer_id):
        recipient_note = "demo customer - made-up number, not sent"
    else:
        recipient_note = None
    nid = run(
        "INSERT INTO notifications(event, dedupe_key, customer_id, ticket_id, audience, channel, recipient, body, created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (event, dedupe_key, customer_id, ticket_id, audience, channel, recipient, body, now_s()),
    )
    status, error = ("dry_run", recipient_note) if recipient_note else _deliver(channel, recipient, body, subject)
    run("UPDATE notifications SET status = ?, error = ?, sent_at = ? WHERE id = ?",
        (status, error, now_s() if status in ("sent", "dry_run") else None, nid))
    if audience == "customer":
        run("INSERT INTO messages(channel, direction, address, customer_id, ticket_id, body, handled, created_at,"
            " delivery, delivery_error) VALUES(?,?,?,?,?,?,1,?,?,?)",
            (channel, "out", recipient or "-", customer_id, ticket_id, body, now_s(), status, _plain_error(error)))
    if status == "failed":
        current_app.logger.warning("Message to %s on %s NOT delivered: %s", recipient, channel, _plain_error(error))
    return nid


def _plain_error(error):
    """Turn a channel's raw error into a line a shop owner can act on."""
    if not error:
        return None
    e = str(error)
    hints = [("131030", "this number is not in the test number's recipient list (Meta > API Setup > To)"),
             ("190", "the WhatsApp token has expired or is wrong - make a new one and put it in WHATSAPP_TOKEN"),
             ("OAuthException", "the WhatsApp token has expired or is wrong - make a new one and put it in "
                                "WHATSAPP_TOKEN"),
             ("131047", "more than 24 hours since the customer's last message - set WHATSAPP_FALLBACK_TEMPLATE"),
             ('"code":100,', "WHATSAPP_PHONE_NUMBER_ID is wrong (copy the Phone number ID, not the phone number)"),
             ("chat not found", "this Telegram chat has not started the bot")]
    for code, hint in hints:
        if code in e:
            return f"{hint} ({e[:160]})"
    return e[:300]


def render(templates, event, ctx):
    ctx = _Safe(ctx or {})
    from ..branding import company_name

    ctx.setdefault("company", company_name())
    from .. import region

    ctx.setdefault("tax_name", region.get()["tax_name"])
    return templates.get(event, "{event}: {ticket}").format_map(_Safe(ctx, event=event))


def customer_event(customer_id, event, ctx=None, ticket_id=None, dedupe_key=None):
    """Notify a customer on their preferred channel (falls back to any channel we can reach)."""
    customer = A.get_customer(customer_id) if customer_id else None
    if not customer:
        return []
    body = render(CUSTOMER_TEMPLATES, event, ctx)
    channels = [customer["preferred_channel"]] + [c for c in ("whatsapp", "telegram", "email")
                                                    if c != customer["preferred_channel"]]
    # a ticket opened on WhatsApp or Telegram keeps talking there (the customer chose that chat for this job)
    t = one("SELECT channel FROM tickets WHERE id = ?", (ticket_id,)) if ticket_id else None
    if t and t["channel"] in ("whatsapp", "telegram", "email") and t["channel"] != channels[0]:
        channels.remove(t["channel"])
        channels.insert(0, t["channel"])
    sent, used = [], None
    for ch in channels:
        addr = A.customer_address(customer, ch)
        if addr:
            key = f"{dedupe_key}:{ch}" if dedupe_key else None
            sent.append(_record_and_send(event, ch, addr, body, "customer", customer_id, ticket_id, key,
                                         subject=f"{_brand()}: {event.replace('_', ' ')}"))
            used = ch
            break
    if event in EMAIL_TOO and customer["email"] and used != "email":
        key = f"{dedupe_key}:email" if dedupe_key else None
        sent.append(_record_and_send(event, "email", customer["email"], body, "customer", customer_id, ticket_id, key,
                                     subject=f"{_brand()}: {event.replace('_', ' ')}"))
    return [s for s in sent if s]


def team_event(event, ctx=None, ticket_id=None, dedupe_key=None):
    body = render(TEAM_TEMPLATES, event, ctx)
    out = [_record_and_send(event, "google_chat", "team-space", body, "team", None, ticket_id,
                            f"{dedupe_key}:gchat" if dedupe_key else None)]
    team_email = current_app.config.get("TEAM_EMAIL")
    if team_email:
        out.append(_record_and_send(event, "email", team_email, body, "team", None, ticket_id,
                                    f"{dedupe_key}:email" if dedupe_key else None, subject=f"[Alert] {event}"))
    return [o for o in out if o]


def _brand():
    from ..branding import company_name

    return company_name()


def retry_failed(max_attempts=5):
    """Re-send messages that failed, e.g. while an offline site had no internet. Oldest first."""
    from ..db import all_

    done = 0
    for n in all_("SELECT * FROM notifications WHERE status IN ('failed', 'queued') AND attempts < ?"
                  " ORDER BY id LIMIT 100", (max_attempts,)):
        status, error = _deliver(n["channel"], n["recipient"], n["body"], subject=f"{_brand()}: {n['event']}")
        run("UPDATE notifications SET status = ?, error = ?, attempts = attempts + 1, sent_at = ? WHERE id = ?",
            (status, error, now_s() if status in ("sent", "dry_run") else None, n["id"]))
        done += status == "sent"
    return done


def vendor_event(vendor, event, ctx=None, ticket_id=None, dedupe_key=None):
    """Email a vendor (RMA reminders). Logged like every other message."""
    if not vendor or not vendor["email"]:
        return None
    body = render(VENDOR_TEMPLATES, event, ctx)
    return _record_and_send(event, "email", vendor["email"], body, "vendor", None, ticket_id, dedupe_key,
                            subject=f"RMA reminder - {ctx.get('vendor_rma') or ctx.get('rma')}"
                            if event == "vendor_reminder" else f"Your RMA page - {_brand()}")


def reply(channel, address, text, customer_id=None, ticket_id=None):
    """Direct reply inside a conversation (not deduplicated)."""
    if channel in ("web", "google_chat", "staff"):  # answered in the HTTP response / shown on screen
        run("INSERT INTO messages(channel, direction, address, customer_id, ticket_id, body, handled, created_at)"
            " VALUES(?,?,?,?,?,?,1,?)", (channel, "out", address, customer_id, ticket_id, text, now_s()))
        return None
    return _record_and_send("reply", channel, address, text, "customer", customer_id, ticket_id)


def staff_event(event, ctx=None, ticket_id=None, dedupe_key=None):
    """Tell the team channel, the engineer assigned to the ticket and the owner(s) - each on their own WhatsApp if a
    phone is saved on their login, otherwise by email."""
    from .. import db

    ctx = dict(ctx or {})
    t = db.one("SELECT assigned_to FROM tickets WHERE id = ?", (ticket_id,)) if ticket_id else None
    engineer = t["assigned_to"] if t and t["assigned_to"] else None
    ctx.setdefault("engineer", engineer or "not assigned yet")
    team_id = team_event(event, ctx, ticket_id, dedupe_key)
    body = render(TEAM_TEMPLATES, event, ctx)
    people = db.all_("SELECT * FROM users WHERE active = 1 AND (role = 'owner' OR username = ?)", (engineer or "",))
    sent = 0
    for u in people:
        key = f"{dedupe_key}:u{u['id']}" if dedupe_key else None
        if u["phone"]:
            sent += bool(_record_and_send(event, "whatsapp", u["phone"], body, "staff", None, ticket_id, key))
        elif u["email"]:
            sent += bool(_record_and_send(event, "email", u["email"], body, "staff", None, ticket_id, key,
                                          subject=body[:80]))
    return team_id or sent
