"""Renewals: every customer asset whose warranty / AMC is ending - the list to sell AMC and extended warranty from.

Each row shows what covers the asset now, when it ends, the plan to offer and whether the customer was already
reminded (the scheduler reminds automatically at REMINDER_DAYS before the end). "Offer now" sends the offer at once;
a customer answers RENEW <serial> and the team gets the lead.
"""
from ..db import all_, one
from ..util import money, parse_date, today
from . import assets as A
from . import notify

LABELS = {"oem": "Manufacturer warranty", "dealer": "Shop warranty", "extended": "Extended warranty", "amc": "AMC",
          "part": "Part warranty"}


def _plan_for(cover):
    kind = "amc" if cover in ("amc", "dealer") else "extended"
    return (one("SELECT * FROM plans WHERE active = 1 AND kind = ? ORDER BY months LIMIT 1", (kind,))
            or one("SELECT * FROM plans WHERE active = 1 ORDER BY months LIMIT 1"))


def ending(days=90, include_expired_days=30):
    """Assets whose last cover ends within `days` (and those that ended in the last `include_expired_days`)."""
    t0 = today()
    rows = all_("SELECT a.id, a.serial, a.customer_id, c.name customer, c.phone, p.brand, p.model, p.category,"
                " max(w.end_date) end_date FROM assets a JOIN warranties w ON w.asset_id = a.id"
                " JOIN customers c ON c.id = a.customer_id LEFT JOIN products p ON p.id = a.product_id"
                " WHERE a.status IN ('in_use', 'in_service') AND a.parent_asset_id IS NULL GROUP BY a.id")
    out = []
    for r in rows:
        end = parse_date(r["end_date"])
        left = (end - t0).days
        if left > days or left < -include_expired_days:
            continue
        w = one("SELECT type FROM warranties WHERE asset_id = ? ORDER BY end_date DESC LIMIT 1", (r["id"],))
        plan = _plan_for(w["type"] if w else "oem")
        sent = one("SELECT max(created_at) at, count(*) n FROM notifications WHERE event = 'warranty_expiring'"
                   " AND customer_id = ? AND body LIKE ?", (r["customer_id"], f"%{r['serial']}%"))
        lead = one("SELECT id FROM messages WHERE customer_id = ? AND upper(body) LIKE ?",
                   (r["customer_id"], f"RENEW%{r['serial']}%"))
        out.append({"r": r, "end": end, "left": left, "cover": LABELS.get(w["type"], w["type"]) if w else "-",
                    "plan": plan, "value": plan["price"] if plan else 0, "offers": sent["n"], "last_offer": sent["at"],
                    "replied": bool(lead)})
    return sorted(out, key=lambda x: x["left"])


def by_month(months=12):
    """Count and plan value of covers ending per month for the next `months` months (for the chart)."""
    t0 = today()
    rows = ending(days=31 * months, include_expired_days=0)
    buckets = {}
    for i in range(months):
        y, m = divmod(t0.month - 1 + i, 12)
        buckets[f"{t0.year + y}-{m + 1:02d}"] = [0, 0.0]
    for x in rows:
        k = x["end"].strftime("%Y-%m")
        if k in buckets:
            buckets[k][0] += 1
            buckets[k][1] += x["value"] or 0
    return buckets


def offer_now(asset_id):
    a = A.get_asset(asset_id)
    if not a or not a["customer_id"]:
        raise ValueError("Asset has no customer")
    p = A.get_product(a["product_id"]) if a["product_id"] else None
    end = A.warranty_end_date(asset_id)
    w = one("SELECT type FROM warranties WHERE asset_id = ? ORDER BY end_date DESC LIMIT 1", (asset_id,))
    plan = _plan_for(w["type"] if w else "oem")
    ctx = {"asset": f"{p['brand']} {p['model']}" if p else "device", "serial": a["serial"],
           "end_date": end.isoformat() if end else "-", "days": (end - today()).days if end else 0,
           "plan": plan["name"] if plan else "an AMC", "price": money(plan["price"]) if plan else "a special price"}
    return notify.customer_event(a["customer_id"], "warranty_expiring", ctx, dedupe_key=None)
