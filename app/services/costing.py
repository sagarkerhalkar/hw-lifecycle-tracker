"""Costing for each repair: what it costs us, what the customer is charged, what is paid, and the margin.

Our cost: parts from stock, the OEM / vendor's charge (out of warranty), courier, labour, other.
Customer charge: the service invoices on the ticket (or the approved estimate if not invoiced yet).
Under warranty the customer pays nothing and the cost is ours (or recovered from the vendor).
"""
from ..db import all_, one, run
from ..util import now_s
from . import assets as A
from . import tickets as T

KINDS = {"parts": "Parts", "oem": "OEM / vendor charge", "courier": "Courier", "labour": "Labour", "other": "Other"}


def add_cost(ticket_id, kind, amount, note=None, actor="staff"):
    if kind not in KINDS:
        raise ValueError("Unknown cost type")
    try:
        amount = round(float(amount), 2)
    except (TypeError, ValueError):
        raise ValueError("Enter the amount") from None
    if amount <= 0:
        raise ValueError("Amount must be more than zero")
    cid = run("INSERT INTO ticket_costs(ticket_id, kind, amount, note, actor, created_at) VALUES(?,?,?,?,?,?)",
              (ticket_id, kind, amount, note, actor, now_s()))
    T.event(ticket_id, None, f"Cost added: {KINDS[kind]} {amount:.2f}" + (f" - {note}" if note else ""), actor)
    return cid


def remove_cost(ticket_id, cost_id, actor="staff"):
    c = one("SELECT * FROM ticket_costs WHERE id = ? AND ticket_id = ?", (cost_id, ticket_id))
    if c:
        run("DELETE FROM ticket_costs WHERE id = ?", (cost_id,))
        T.event(ticket_id, None, f"Cost removed: {KINDS.get(c['kind'], c['kind'])} {c['amount']:.2f}", actor)


def costs(ticket_id):
    return all_("SELECT * FROM ticket_costs WHERE ticket_id = ? ORDER BY id", (ticket_id,))


def summary(ticket_id):
    from . import payments as P

    t = T.get(ticket_id)
    aid = t["replacement_asset_id"] or t["asset_id"]
    our = round(sum(c["amount"] for c in costs(ticket_id)), 2)
    invs = all_("SELECT * FROM invoices WHERE ticket_id = ? AND status != 'cancelled'", (ticket_id,))
    invoiced = round(sum(i["total"] or 0 for i in invs), 2)
    tax = round(sum(i["tax"] or 0 for i in invs), 2)
    paid = round(sum(P.paid(i["id"]) for i in invs), 2)
    estimate = t["quote_amount"] if t["status"] not in ("declined",) else None
    charge_net = round(invoiced - tax, 2) if invs else None
    return {
        "cover": T.COVERAGE_LABELS.get(t["coverage"], t["coverage"]),
        "chargeable": t["coverage"] == "chargeable",
        "warranty_now": A.warranty_text(aid) if aid else "-",
        "our_cost": our,
        "by_kind": {k: round(sum(c["amount"] for c in costs(ticket_id) if c["kind"] == k), 2) for k in KINDS},
        "estimate": estimate,
        "invoiced": invoiced,
        "paid": paid,
        "due": round(invoiced - paid, 2),
        "margin": round((charge_net if charge_net is not None else 0) - our, 2),
        "invoices": invs,
    }


def totals(start, end):
    """For reports: repair cost vs service income for tickets created in the period."""
    e = end + " 23:59:59"
    cost = one("SELECT COALESCE(SUM(c.amount), 0) s FROM ticket_costs c JOIN tickets t ON t.id = c.ticket_id"
               " WHERE t.created_at BETWEEN ? AND ?", (start, e))["s"]
    under_warranty = one("SELECT COALESCE(SUM(c.amount), 0) s FROM ticket_costs c JOIN tickets t ON t.id = c.ticket_id"
                         " WHERE t.created_at BETWEEN ? AND ? AND t.coverage != 'chargeable'", (start, e))["s"]
    income = one("SELECT COALESCE(SUM(i.subtotal), 0) s FROM invoices i JOIN tickets t ON t.id = i.ticket_id"
                 " WHERE i.status != 'cancelled' AND t.created_at BETWEEN ? AND ?", (start, e))["s"]
    return {"cost": round(cost, 2), "under_warranty": round(under_warranty, 2), "income": round(income, 2),
            "margin": round(income - cost, 2)}
