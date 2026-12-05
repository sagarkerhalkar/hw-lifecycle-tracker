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
        notify.customer_event(inv["customer_id"], "payment_received", {
            "invoice": inv["number"], "amount": money(amount), "method": METHODS[method],
            "balance": money(max(due - amount, 0))}, inv["ticket_id"], dedupe_key=f"pay:{pid}")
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
