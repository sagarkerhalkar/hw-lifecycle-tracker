"""Money in: payments against invoices, balances, pay links and gentle reminders.

Pay link: in India a UPI link (upi://pay?...) works with every UPI app and needs no payment gateway - set the UPI ID
on the Branding page. Elsewhere set a payment link template, e.g. a Stripe / Razorpay / PayPal link containing
{amount} and {invoice}. Payments are recorded by staff (or by an accounting import) - we never touch card data.
"""
from datetime import date, timedelta
from urllib.parse import quote, urlencode

from flask import current_app

from ..db import all_, get_setting, one, run
from ..util import money, now_s, today
from . import notify

METHODS = {"cash": "Cash", "upi": "UPI", "card": "Card", "bank": "Bank transfer", "cheque": "Cheque",
           "online": "Online (gateway)", "other": "Other"}


def paid(invoice_id):
    return round(one("SELECT COALESCE(SUM(amount), 0) s FROM payments WHERE invoice_id = ?", (invoice_id,))["s"], 2)


def balance(inv):
    if inv["status"] == "cancelled":
        return 0.0
    return round((inv["total"] or 0) - paid(inv["id"]), 2)


def state(inv):
    b = balance(inv)
    if inv["status"] == "cancelled":
        return "cancelled"
    if b <= 0.005:
        return "paid"
    return "part_paid" if paid(inv["id"]) > 0 else "unpaid"


def for_invoice(invoice_id):
    return all_("SELECT * FROM payments WHERE invoice_id = ? ORDER BY paid_on, id", (invoice_id,))


def record(invoice_id, amount, method="cash", reference=None, paid_on=None, actor="staff", notify_customer=True):
    """Record money received. Full payment of a repair estimate before the item reached us tells the customer
    what to do next (courier it and send the docket number)."""
    inv = one("SELECT * FROM invoices WHERE id = ?", (invoice_id,))
    if not inv:
        raise ValueError("Invoice not found")
    if inv["status"] == "cancelled":
        raise ValueError("This invoice is cancelled")
    try:
        amount = round(float(amount), 2)
    except (TypeError, ValueError):
        raise ValueError("Enter the amount received") from None
    if amount <= 0:
        raise ValueError("Amount must be more than zero")
    due = balance(inv)
    if amount > due + 0.005:
        raise ValueError(f"Only {money(due)} is due on {inv['number']}")
    if method not in METHODS:
        raise ValueError("Unknown payment method")
    pid = run("INSERT INTO payments(invoice_id, customer_id, amount, method, reference, paid_on, actor, created_at)"
              " VALUES(?,?,?,?,?,?,?,?)", (invoice_id, inv["customer_id"], amount, method, reference,
                                           paid_on or today().isoformat(), actor, now_s()))
    if notify_customer:
        nxt = ""
        if inv["ticket_id"] and due - amount <= 0.005:
            from . import customer_courier
            from . import tickets as T

            t = T.get(inv["ticket_id"])
            if t and t["status"] in ("new", "awaiting_approval", "approved"):
                nxt = (f" Next: please courier the item to {customer_courier.shop_address()} and send the docket "
                       f"number here: DOCKET 1234567890 {t['number']}")
        notify.customer_event(inv["customer_id"], "payment_received", {
            "invoice": inv["number"], "amount": money(amount), "method": METHODS[method],
            "balance": money(max(due - amount, 0)), "next": nxt}, inv["ticket_id"], dedupe_key=f"pay:{pid}")
        notify.staff_event("payment_in", {"invoice": inv["number"], "amount": money(amount), "method": METHODS[method],
                                          "customer": (one("SELECT name FROM customers WHERE id = ?",
                                                           (inv["customer_id"],)) or {"name": "-"})["name"],
                                          "balance": money(max(due - amount, 0))}, inv["ticket_id"],
                           dedupe_key=f"payin:{pid}")
    return pid


def outstanding(customer_id=None):
    sql = ("SELECT i.*, c.name customer, i.total - COALESCE((SELECT SUM(amount) FROM payments p WHERE p.invoice_id = i.id), 0)"
           " due FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE i.status != 'cancelled'")
    args = ()
    if customer_id:
        sql += " AND i.customer_id = ?"
        args = (customer_id,)
    rows = all_(sql + " ORDER BY i.invoice_date", args)
    return [r for r in rows if r["due"] > 0.005]


def upi_link(inv, amount=None):
    vpa = get_setting("upi_id")
    if not vpa:
        return None
    from ..branding import company_name

    amt = amount if amount is not None else balance(inv)
    q = urlencode({"pa": vpa, "pn": company_name()[:40], "am": f"{amt:.2f}", "cu": "INR",
                   "tn": f"Invoice {inv['number']}"}, quote_via=quote)
    return f"upi://pay?{q}"


def pay_link(inv):
    """Gateway link from the template on the Branding page, if any (any country)."""
    tpl = get_setting("payment_link_template")
    if not tpl:
        return None
    return tpl.replace("{amount}", f"{balance(inv):.2f}").replace("{invoice}", quote(inv["number"]))


def reminders():
    """Remind customers about unpaid invoices: PAYMENT_REMINDER_DAYS after the invoice, then every 7 days, max 3."""
    first = int(current_app.config.get("PAYMENT_REMINDER_DAYS", 0) or 0)
    if first <= 0:
        return 0
    n = 0
    cutoff = (today() - timedelta(days=first)).isoformat()
    from . import portal

    for inv in outstanding():
        if inv["invoice_date"] > cutoff:
            continue
        age = (today() - date.fromisoformat(inv["invoice_date"][:10])).days
        rnd = min((age - first) // 7, 2)
        sent = notify.customer_event(inv["customer_id"], "payment_reminder", {
            "invoice": inv["number"], "amount": money(inv["due"]), "date": inv["invoice_date"],
            "portal_url": portal.url_for_customer(inv["customer_id"])}, inv["ticket_id"],
            dedupe_key=f"payrem:{inv['id']}:{rnd}")
        n += bool(sent)
    return n


# ---------- online payment gateway (Razorpay payment links) ----------

def gateway_enabled():
    cfg = current_app.config
    return bool(cfg.get("RAZORPAY_KEY_ID") and cfg.get("RAZORPAY_KEY_SECRET"))


def gateway_link(inv, http=None):
    """Create (once) a Razorpay payment link for the balance; returns its URL, or None if the gateway is not set up.
    The customer pays by UPI, card, net banking or wallet; the webhook records the payment by itself."""
    if not gateway_enabled():
        return None
    if inv["gateway_url"]:
        return inv["gateway_url"]
    import requests

    from . import assets as A

    http = http or requests
    c = A.get_customer(inv["customer_id"])
    cfg = current_app.config
    from .. import region

    body = {"amount": int(round(balance(inv) * 100)), "currency": region.get()["currency_code"],
            "description": f"Invoice {inv['number']}", "reference_id": inv["number"],
            "customer": {"name": c["name"], "contact": f"+{c['phone']}" if c["phone"] else None,
                         "email": c["email"] or None},
            "notify": {"sms": False, "email": False}, "reminder_enable": False}
    r = http.post("https://api.razorpay.com/v1/payment_links", json=body, timeout=20,
                  auth=(cfg["RAZORPAY_KEY_ID"], cfg["RAZORPAY_KEY_SECRET"]))
    if r.status_code >= 300:
        current_app.logger.error("Razorpay link failed: %s %s", r.status_code, r.text[:300])
        return None
    data = r.json()
    run("UPDATE invoices SET gateway_link_id = ?, gateway_url = ? WHERE id = ?", (data["id"], data["short_url"], inv["id"]))
    return data["short_url"]


def best_pay_url(inv):
    """Gateway link if set up, else the invoice on the customer's portal (UPI QR / pay link there)."""
    from . import portal

    return gateway_link(inv) or f"{portal.url_for_customer(inv['customer_id'])}/invoice/{inv['id']}"


def razorpay_webhook(raw_body, signature):
    """Verify and apply a Razorpay webhook. Returns a short status string."""
    import hashlib
    import hmac
    import json

    secret = current_app.config.get("RAZORPAY_WEBHOOK_SECRET") or ""
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    if not secret or not hmac.compare_digest(expected, signature or ""):
        return "bad signature"
    ev = json.loads(raw_body or b"{}")
    if ev.get("event") not in ("payment_link.paid", "payment.captured"):
        return "ignored"
    pay = ev.get("payload", {}).get("payment", {}).get("entity", {})
    link = ev.get("payload", {}).get("payment_link", {}).get("entity", {})
    inv = None
    if link.get("id"):
        inv = one("SELECT * FROM invoices WHERE gateway_link_id = ?", (link["id"],))
    if not inv and link.get("reference_id"):
        inv = one("SELECT * FROM invoices WHERE number = ?", (link["reference_id"],))
    if not inv or not pay.get("id"):
        return "unknown invoice"
    if one("SELECT id FROM payments WHERE reference = ?", (pay["id"],)):
        return "already recorded"
    amount = min(round(pay.get("amount", 0) / 100, 2), balance(inv))
    if amount <= 0:
        return "nothing due"
    record(inv["id"], amount, "online", pay["id"], actor="razorpay")
    return "recorded"
