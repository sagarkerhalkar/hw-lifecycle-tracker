"""Low stock: each product can have a reorder level; the team is told once a day when stock falls below it."""
from ..db import all_
from ..util import today
from . import notify


def low_stock():
    return all_("SELECT p.*, (SELECT count(*) FROM assets a WHERE a.product_id = p.id AND a.status = 'in_stock') qty"
                " FROM products p WHERE p.reorder_level > 0 AND (SELECT count(*) FROM assets a WHERE a.product_id = p.id"
                " AND a.status = 'in_stock') < p.reorder_level ORDER BY p.brand, p.model")


def check():
    rows = low_stock()
    if not rows:
        return 0
    lines = "; ".join(f"{r['brand']} {r['model']}: {r['qty']} left (reorder at {r['reorder_level']})" for r in rows[:15])
    notify.team_event("low_stock", {"count": len(rows), "items": lines}, dedupe_key=f"lowstock:{today()}")
    return len(rows)
