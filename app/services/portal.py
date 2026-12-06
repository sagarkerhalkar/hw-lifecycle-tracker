"""Customer self-service portal: one private link per customer, no password to remember.

The link (/p/<token>) shows the customer's devices with warranty / AMC status, open and past tickets, invoices with
balance and a pay link, quotes waiting for approval, and forms to report an issue or register a product bought
elsewhere. Staff can send the link from the customer page; customers can ask the bot for it ("PORTAL" or "MY
DEVICES"). Regenerating the token cancels the old link.
"""
import secrets

from flask import current_app

from ..db import all_, one, run
from . import assets as A


def token_for(customer_id, rotate=False):
    c = A.get_customer(customer_id)
    if not c:
        raise ValueError("Customer not found")
    if c["portal_token"] and not rotate:
        return c["portal_token"]
    tok = secrets.token_urlsafe(18)
    run("UPDATE customers SET portal_token = ? WHERE id = ?", (tok, customer_id))
    return tok


def url_for_customer(customer_id, rotate=False):
    return f"{current_app.config['BASE_URL'].rstrip('/')}/p/{token_for(customer_id, rotate)}"


def customer_by_token(token):
    if not token or len(token) < 16:
        return None
    return one("SELECT * FROM customers WHERE portal_token = ?", (token,))


def devices(customer_id):
    out = []
    # unlike the staff list, a device away for repair (with the vendor) still belongs on the customer's page
    rows = all_("SELECT * FROM assets WHERE customer_id = ? AND parent_asset_id IS NULL"
                " AND status NOT IN ('replaced', 'removed', 'scrapped', 'retired') ORDER BY id", (customer_id,))
    for a in rows:
        p = A.get_product(a["product_id"]) if a["product_id"] else None
        cov = A.coverage_on(a["id"])
        from . import service_history as SH

        out.append({"a": a, "p": p, "cover": cov, "end": A.warranty_end_date(a["id"]),
                    "parts": A.components(a["id"]), "service": SH.history(a["id"]), "service_sum": SH.summary(a["id"])})
    return out


def tickets(customer_id):
    return all_("SELECT t.*, a.serial FROM tickets t LEFT JOIN assets a ON a.id = t.asset_id WHERE t.customer_id = ?"
                " ORDER BY t.id DESC LIMIT 50", (customer_id,))


def register_product(customer_id, serial, brand, model, category, purchase_date, seller=None, warranty_months=None):
    """A product the customer bought elsewhere: recorded for service / AMC offers, marked for staff to verify."""
    serial = (serial or "").strip().upper()
    if len(serial) < 4:
        raise ValueError("Enter the serial number printed on the product")
    if A.get_asset_by_serial(serial):
        raise ValueError("This serial number is already registered - contact us if it is yours")
    if not (brand or "").strip() or not (model or "").strip():
        raise ValueError("Enter the brand and model")
    pid = A.get_or_create_product(brand.strip(), model.strip(), category or "other", int(warranty_months or 12))
    aid = A.create_asset(serial, pid, customer_id, purchase_date=purchase_date or None, actor="customer portal",
                         serial_source="customer_registered", sale=False, warranty_months=warranty_months,
                         description=f"Registered by the customer; bought from {seller or 'another seller'}")
    A.asset_event(aid, "needs_verification", "Registered on the customer portal - check the purchase proof", "portal")
    from . import notify

    c = A.get_customer(customer_id)
    notify.team_event("product_registered", {"customer": c["name"], "serial": serial, "asset": f"{brand} {model}",
                                             "seller": seller or "-"}, dedupe_key=f"reg:{aid}")
    return aid
