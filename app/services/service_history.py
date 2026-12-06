"""Service history of an asset: every repair and replacement - what was done, when, by whom, whether it was under
warranty, and what it cost. Follows the asset across replacements (a replaced unit's history stays with the new
serial) and includes work on the parts inside it."""
from ..db import all_, one
from ..util import parse_dt
from . import assets as A
from . import tickets as T
from . import vendor_rma as V


def lineage(asset_id):
    """This asset and every earlier unit it replaced (oldest first)."""
    chain, cur, seen = [], asset_id, set()
    while cur and cur not in seen:
        seen.add(cur)
        chain.insert(0, cur)
        prev = one("SELECT id FROM assets WHERE replaced_by_asset_id = ?", (cur,))
        cur = prev["id"] if prev else None
    return chain


def history(asset_id):
    ids = lineage(asset_id)
    ids += [r["id"] for r in all_(f"SELECT id FROM assets WHERE parent_asset_id IN ({','.join('?' * len(ids))})", ids)]
    marks = ",".join("?" * len(ids))
    tickets = all_(f"SELECT * FROM tickets WHERE asset_id IN ({marks}) OR replacement_asset_id IN ({marks})"
                   " ORDER BY id", (*ids, *ids))
    out = []
    for t in tickets:
        rmas = all_("SELECT r.*, v.name vendor, v.kind vkind FROM vendor_rmas r JOIN vendors v ON v.id = r.vendor_id"
                    " WHERE r.ticket_id = ? ORDER BY r.id", (t["id"],))
        item = A.get_asset(t["asset_id"]) if t["asset_id"] else None
        done, by = [], "Our shop"
        for r in rmas:
            by = r["vendor"] + (" (OEM)" if r["vkind"] == "brand_service" else " (vendor)")
            parts = all_("SELECT note FROM vendor_rma_events WHERE rma_id = ? AND note LIKE 'Part replaced:%'", (r["id"],))
            if parts:
                done += [p["note"] for p in parts]
            elif r["outcome"] == "replaced" or r["replacement_serial"]:
                done.append(f"Unit replaced by {r['vendor']} - new serial {r['replacement_serial']}")
            elif r["outcome"] == "rejected" or r["status"] == "rejected":
                done.append(f"Claim rejected by {r['vendor']}: {r['reject_reason'] or '-'}")
            elif r["outcome"] == "credited":
                done.append(f"Credit note from {r['vendor']}; customer served from our stock")
            elif r["status"] in ("repaired", "returning", "received_back", "delivered_to_customer", "closed"):
                done.append(f"Repaired by {r['vendor']}")
            else:
                done.append(f"With {r['vendor']}: {V.STATUS_LABELS.get(r['status'], r['status'])}")
        # parts our shop changed inside the device while this ticket was open (vendor part swaps are listed above)
        shop_parts = all_("SELECT detail FROM asset_events WHERE asset_id = ? AND event = 'part_replaced'"
                          " AND created_at >= ? AND created_at <= COALESCE(?, '9999') AND detail NOT LIKE '%(oem_rma%'",
                          (t["asset_id"] or 0, t["created_at"], t["closed_at"]))
        done += [f"Part replaced by our shop - {p['detail']}" for p in shop_parts]
        if t["replacement_asset_id"] and not any("replaced" in d.lower() and "unit" in d.lower() for d in done):
            done.append(f"Unit replaced - new serial {A.get_asset(t['replacement_asset_id'])['serial']}")
        if not done:
            done.append({"repaired": "Repaired", "delivered": "Repaired", "closed": "Repaired",
                         "declined": "Customer declined the estimate - returned unrepaired",
                         "cancelled": "Cancelled"}.get(t["status"], T.STATUS_LABELS.get(t["status"], t["status"])))
        invs = all_("SELECT * FROM invoices WHERE ticket_id = ? AND status != 'cancelled'", (t["id"],))
        cost = one("SELECT COALESCE(SUM(amount), 0) s FROM ticket_costs WHERE ticket_id = ?", (t["id"],))["s"]
        end = t["closed_at"] or (one("SELECT max(created_at) m FROM ticket_events WHERE ticket_id = ? AND status = 'delivered'",
                                     (t["id"],)) or {"m": None})["m"]
        days = (parse_dt(end) - parse_dt(t["created_at"])).days if end else None
        out.append({"t": t, "serial": item["serial"] if item else "-", "is_part": bool(item and item["parent_asset_id"]),
                    "part_type": item["part_type"] if item else None, "problem": t["subject"],
                    "reported": t["created_at"][:10], "finished": end[:10] if end else None, "days": days,
                    "under_warranty": t["coverage"] not in ("chargeable", "unknown"),
                    "cover": T.COVERAGE_LABELS.get(t["coverage"], t["coverage"]), "by": by, "done": done,
                    "charged": round(sum(i["total"] or 0 for i in invs), 2), "our_cost": round(cost, 2),
                    "status": T.STATUS_LABELS.get(t["status"], t["status"])})
    return list(reversed(out))


def summary(asset_id):
    h = history(asset_id)
    return {"jobs": len(h), "under_warranty": sum(1 for x in h if x["under_warranty"]),
            "charged": round(sum(x["charged"] for x in h), 2), "our_cost": round(sum(x["our_cost"] for x in h), 2),
            "replacements": sum(1 for x in h if any("replaced" in d.lower() for d in x["done"]))}
