"""Numbers for the Analytics page: twelve months of trends plus today's position, ready for the SVG charts."""
from datetime import date

from ..db import all_, one
from ..util import today
from . import renewals

PALETTE = ["#2563eb", "#16a34a", "#f59e0b", "#dc2626", "#7c3aed", "#0891b2", "#db2777", "#65a30d"]


def _months(n=12):
    t = today()
    out = []
    for i in range(n - 1, -1, -1):
        y, m = divmod(t.month - 1 - i, 12)
        out.append(date(t.year + y, m + 1, 1))
    return out


def _sum_by_month(sql, months, args=()):
    rows = {r["m"]: r["v"] for r in all_(sql, (months[0].isoformat(), *args))}
    return [round(rows.get(m.strftime("%Y-%m"), 0) or 0, 2) for m in months]


def build(n=12):
    months = _months(n)
    labels = [m.strftime("%b") for m in months]
    d = {"labels": labels}
    d["sales"] = _sum_by_month("SELECT substr(invoice_date, 1, 7) m, SUM(subtotal) v FROM invoices WHERE kind = 'sale'"
                               " AND status != 'cancelled' AND invoice_date >= ? GROUP BY m", months)
    d["service"] = _sum_by_month("SELECT substr(invoice_date, 1, 7) m, SUM(subtotal) v FROM invoices WHERE kind IN"
                                 " ('service', 'contract') AND status != 'cancelled' AND invoice_date >= ? GROUP BY m", months)
    d["collected"] = _sum_by_month("SELECT substr(paid_on, 1, 7) m, SUM(amount) v FROM payments WHERE paid_on >= ?"
                                   " GROUP BY m", months)
    d["opened"] = _sum_by_month("SELECT substr(created_at, 1, 7) m, count(*) v FROM tickets WHERE created_at >= ?"
                                " GROUP BY m", months)
    d["closed"] = _sum_by_month("SELECT substr(closed_at, 1, 7) m, count(*) v FROM tickets WHERE closed_at >= ?"
                                " GROUP BY m", months)
    d["tat"] = _sum_by_month("SELECT substr(closed_at, 1, 7) m, AVG(julianday(closed_at) - julianday(created_at)) v"
                             " FROM tickets WHERE closed_at >= ? GROUP BY m", months)
    since = months[0].isoformat()
    names = {"oem": "Manufacturer", "dealer": "Shop warranty", "amc": "AMC", "extended": "Extended",
             "chargeable": "Paid repair", "unknown": "To check"}
    d["cover_mix"] = [(names.get(r["coverage"], r["coverage"]), r["n"], PALETTE[i % 8]) for i, r in enumerate(
        all_("SELECT coverage, count(*) n FROM tickets WHERE created_at >= ? GROUP BY coverage ORDER BY n DESC", (since,)))]
    d["channel_mix"] = [(r["channel"], r["n"], PALETTE[i % 8]) for i, r in enumerate(
        all_("SELECT channel, count(*) n FROM tickets WHERE created_at >= ? GROUP BY channel ORDER BY n DESC", (since,)))]
    d["faulty"] = [(f"{r['brand']} {r['model']}", r["n"]) for r in all_(
        "SELECT p.brand, p.model, count(*) n FROM tickets t JOIN assets a ON a.id = t.asset_id JOIN products p"
        " ON p.id = a.product_id WHERE t.created_at >= ? GROUP BY p.id ORDER BY n DESC LIMIT 8", (since,))]
    d["vendor_tat"] = [(r["name"], round(r["d"], 1)) for r in all_(
        "SELECT v.name, AVG(julianday(COALESCE(r.outcome_at, r.received_back_at)) - julianday(r.dispatched_at)) d"
        " FROM vendor_rmas r JOIN vendors v ON v.id = r.vendor_id WHERE r.dispatched_at IS NOT NULL"
        " AND COALESCE(r.outcome_at, r.received_back_at) IS NOT NULL GROUP BY v.id ORDER BY d DESC LIMIT 8") if r["d"]]
    d["tech_hours"] = [(r["username"], round((r["m"] or 0) / 60, 1)) for r in all_(
        "SELECT username, SUM(minutes) m FROM ticket_time WHERE started_at >= ? GROUP BY username ORDER BY m DESC",
        (since,))]
    # money still to collect, by age
    buckets = {"0-7 days": 0.0, "8-30 days": 0.0, "31-60 days": 0.0, "60+ days": 0.0}
    from . import payments

    for r in payments.outstanding():
        age = (today() - date.fromisoformat(r["invoice_date"][:10])).days
        k = "0-7 days" if age <= 7 else "8-30 days" if age <= 30 else "31-60 days" if age <= 60 else "60+ days"
        buckets[k] += r["due"]
    d["dues"] = [(k, round(v, 2)) for k, v in buckets.items()]
    ren = renewals.by_month(12)
    d["renew_labels"] = [k[5:] + "/" + k[2:4] for k in ren]
    d["renew_count"] = [v[0] for v in ren.values()]
    d["renew_value"] = [v[1] for v in ren.values()]
    # parcels on the move by leg
    legs = {"pickup": "Customer to shop", "return": "Shop to customer", "to_oem": "Shop to vendor",
            "from_oem": "Vendor to shop", "customer_to_vendor": "Customer to OEM", "vendor_to_customer": "OEM to customer"}
    d["parcels"] = [(legs.get(r["direction"], r["direction"]), r["n"]) for r in all_(
        "SELECT direction, count(*) n FROM shipments WHERE status NOT IN ('delivered', 'rto') GROUP BY direction")]
    # headline numbers (this month vs last month)
    d["kpi"] = {
        "sales": (d["sales"][-1], d["sales"][-2] if n > 1 else 0),
        "service": (d["service"][-1], d["service"][-2] if n > 1 else 0),
        "collected": (d["collected"][-1], d["collected"][-2] if n > 1 else 0),
        "open_tickets": one("SELECT count(*) n FROM tickets WHERE status NOT IN ('closed', 'cancelled', 'delivered')")["n"],
        "assets": one("SELECT count(*) n FROM assets WHERE customer_id IS NOT NULL AND status IN ('in_use', 'in_service')")["n"],
        "covered": one("SELECT count(DISTINCT a.id) n FROM assets a JOIN warranties w ON w.asset_id = a.id WHERE"
                       " a.status IN ('in_use', 'in_service') AND w.end_date >= ?", (today().isoformat(),))["n"],
    }
    return d
