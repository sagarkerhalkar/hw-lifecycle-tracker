"""Delete records safely, with a recycle bin.

Deleting in a warranty system is risky: an invoice made the customer's assets and warranty, a ticket owns its
couriers and vendor RMAs. So every delete here:

1. checks what depends on the record and refuses with a plain reason when deleting would break history
   (an invoice with payments, a customer with invoices, a ticket whose unit was already replaced...);
2. removes the record together with the rows that only belong to it, and puts linked records back the way they
   were (a stock unit sold on the deleted invoice goes back into stock);
3. keeps a full copy in the recycle bin, so the owner or a manager can restore it for RECYCLE_DAYS days.
"""
import json
import sqlite3

from flask import current_app

from ..db import all_, get_db, one, run
from ..util import now_s

RECYCLE_DAYS = 90

KINDS = {
    "user": "Staff login", "customer": "Customer", "invoice": "Invoice", "payment": "Payment",
    "product": "Product", "plan": "Warranty / AMC plan", "contract": "Warranty / AMC contract",
    "vendor": "Vendor", "rma": "Vendor RMA", "shipment": "Shipment", "ticket": "Ticket", "asset": "Asset",
}


class Blocked(ValueError):
    """The record cannot be deleted; the message says why and what to do instead."""


class Plan:
    """Everything one delete will change, worked out before anything is touched."""

    def __init__(self, kind, label):
        self.kind, self.label = kind, label
        self.blockers, self.rows, self.updates, self.notes = [], [], [], []
        self._seen = set()

    def take(self, table, where, args=()):
        """Rows removed with the record. Call parents before children: they are deleted in reverse order."""
        got = []
        for r in all_(f"SELECT rowid AS _rid, * FROM {table} WHERE {where}", args):
            if (table, r["_rid"]) not in self._seen:
                self._seen.add((table, r["_rid"]))
                self.rows.append((table, dict(r)))
                got.append(dict(r))
        return got

    def set(self, table, where, args=(), **cols):
        """Rows kept, but changed (a reference cleared, a stock unit put back)."""
        for r in all_(f"SELECT rowid AS _rid, {', '.join(cols)} FROM {table} WHERE {where}", args):
            old = {c: r[c] for c in cols}
            if old != cols:
                self.updates.append((table, r["_rid"], old, dict(cols)))

    def block(self, reason):
        self.blockers.append(reason)


# ---------- what each kind removes ----------

def _asset_blockers(p, aid, inside_delete=()):
    """Reasons an asset (and the parts inside it) must stay. inside_delete: asset ids removed in the same delete."""
    a = one("SELECT serial FROM assets WHERE id = ?", (aid,))
    s = a["serial"] if a else f"#{aid}"
    for t in all_("SELECT number FROM tickets WHERE asset_id = ? OR replacement_asset_id = ?", (aid, aid)):
        p.block(f"{s} has ticket {t['number']} - delete the ticket first")
    for r in all_("SELECT number FROM vendor_rmas WHERE ? IN (asset_id, device_asset_id, replacement_asset_id, "
                  "COALESCE(advance_asset_id, 0))", (aid,)):
        p.block(f"{s} is in vendor RMA {r['number']}")
    if one("SELECT 1 FROM part_replacements WHERE ? IN (parent_asset_id, COALESCE(old_asset_id, 0), new_asset_id)",
           (aid,)):
        p.block(f"{s} has part replacements in its service history")
    for o in all_("SELECT serial FROM assets WHERE replaced_by_asset_id = ?", (aid,)):
        p.block(f"{s} was given as the replacement for {o['serial']}")
    for c in all_("SELECT id, serial, invoice_id FROM assets WHERE parent_asset_id = ?", (aid,)):
        if c["id"] not in inside_delete:
            p.block(f"part {c['serial']} (another invoice) is fitted inside {s}")
        else:
            _asset_blockers(p, c["id"], inside_delete)


def _take_asset(p, aid, keep=()):
    """The asset, the parts inside it (except `keep`: they are dealt with separately) and its own records."""
    p.take("assets", "id = ?", (aid,))
    for c in all_("SELECT id FROM assets WHERE parent_asset_id = ?", (aid,)):
        if c["id"] not in keep:
            _take_asset(p, c["id"], keep)
    for table in ("contract_assets", "warranties", "asset_events", "health_readings"):
        p.take(table, "asset_id = ?", (aid,))


def _was_stock(aid):
    return one("SELECT 1 FROM asset_events WHERE asset_id = ? AND event = 'received_in_stock'", (aid,)) is not None


def _unhold(p, aid):
    """An item sent to a vendor or opened on a ticket goes back to its normal state."""
    a = one("SELECT status, customer_id FROM assets WHERE id = ?", (aid,))
    if a and a["status"] in ("with_supplier", "in_service"):
        p.set("assets", "id = ?", (aid,), status="in_use" if a["customer_id"] else "in_stock")


def plan_user(uid, actor):
    u = one("SELECT * FROM users WHERE id = ?", (uid,))
    if not u:
        return None
    p = Plan("user", f"Staff login {u['username']} ({u['role']})")
    if u["username"].lower() == (actor or "").lower():
        p.block("You cannot delete your own login")
    if u["role"] == "owner" and not one("SELECT 1 FROM users WHERE role = 'owner' AND active = 1 AND id != ?", (uid,)):
        p.block("Keep at least one active owner")
    p.take("users", "id = ?", (uid,))
    p.set("tickets", "assigned_to = ? COLLATE NOCASE", (u["username"],), assigned_to=None)
    return p


def plan_customer(cid, actor=None):
    c = one("SELECT * FROM customers WHERE id = ?", (cid,))
    if not c:
        return None
    p = Plan("customer", f"Customer {c['name']} ({c['phone'] or c['email'] or 'no phone'})")
    for table, what in (("invoices", "invoice"), ("assets", "device"), ("tickets", "ticket"),
                        ("contracts", "AMC / warranty contract"), ("payments", "payment")):
        n = one(f"SELECT count(*) n FROM {table} WHERE customer_id = ?", (cid,))["n"]
        if n:
            p.block(f"{c['name']} has {n} {what}{'s' if n > 1 else ''}")
    if p.blockers:
        p.block("To remove a duplicate, use Merge on the customer page: everything moves to the right customer")
    p.take("customers", "id = ?", (cid,))
    for ident in p.take("channel_identities", "customer_id = ?", (cid,)):
        p.take("conversations", "channel = ? AND address = ?", (ident["channel"], ident["address"]))
    p.set("messages", "customer_id = ?", (cid,), customer_id=None)
    p.set("notifications", "customer_id = ?", (cid,), customer_id=None)
    return p


def plan_invoice(iid, actor=None):
    inv = one("SELECT * FROM invoices WHERE id = ?", (iid,))
    if not inv:
        return None
    p = Plan("invoice", f"Invoice {inv['number']} ({inv['invoice_date']}, total {inv['total']})")
    n = one("SELECT count(*) n FROM payments WHERE invoice_id = ?", (iid,))["n"]
    if n:
        p.block(f"{inv['number']} has {n} payment(s) recorded - delete them on the invoice page first, "
                "or use Cancel invoice to keep the record")
    p.take("invoices", "id = ?", (iid,))
    p.take("invoice_lines", "invoice_id = ?", (iid,))
    contracts = p.take("contracts", "invoice_id = ?", (iid,))
    sold = [a["id"] for a in all_("SELECT id FROM assets WHERE invoice_id = ? ORDER BY id", (iid,))]
    stock = {aid for aid in sold if _was_stock(aid)}  # came in through Stock inward: goes back on the shelf
    for aid in sold:
        _asset_blockers(p, aid, inside_delete=sold)
    for aid in sorted(stock):
        p.set("assets", "id = ?", (aid,), customer_id=None, invoice_id=None, status="in_stock", parent_asset_id=None)
        p.take("warranties", "asset_id = ? AND source = 'invoice'", (aid,))
    for aid in sold:
        if aid in stock:
            continue
        parent = one("SELECT parent_asset_id FROM assets WHERE id = ?", (aid,))["parent_asset_id"]
        if parent in sold and parent not in stock:
            continue  # removed together with its device
        _take_asset(p, aid, keep=stock)
    back_to_stock = len(stock)
    for k in contracts:
        p.take("contract_assets", "contract_id = ?", (k["id"],))
        p.take("warranties", "contract_id = ?", (k["id"],))
    if back_to_stock:
        p.notes.append(f"{back_to_stock} unit(s) went back into stock")
    return p


def plan_payment(pid, actor=None):
    pay = one("SELECT p.*, i.number FROM payments p JOIN invoices i ON i.id = p.invoice_id WHERE p.id = ?", (pid,))
    if not pay:
        return None
    p = Plan("payment", f"Payment {pay['amount']} ({pay['method']}) on {pay['number']}")
    p.take("payments", "id = ?", (pid,))
    return p


def plan_product(pid, actor=None):
    pr = one("SELECT * FROM products WHERE id = ?", (pid,))
    if not pr:
        return None
    p = Plan("product", f"Product {pr['brand']} {pr['model']}")
    n = one("SELECT count(*) n FROM assets WHERE product_id = ?", (pid,))["n"]
    if n:
        p.block(f"{n} serial(s) in stock or sold use this product")
    if one("SELECT 1 FROM invoice_lines WHERE product_id = ?", (pid,)):
        p.block("It is on invoices")
    p.take("products", "id = ?", (pid,))
    return p


def plan_plan(pid, actor=None):
    pl = one("SELECT * FROM plans WHERE id = ?", (pid,))
    if not pl:
        return None
    p = Plan("plan", f"Plan {pl['name']}")
    n = one("SELECT count(*) n FROM contracts WHERE plan_id = ?", (pid,))["n"]
    if n:
        p.block(f"{n} contract(s) were sold on this plan - delete those contracts first")
    if one("SELECT 1 FROM invoice_lines WHERE plan_id = ?", (pid,)):
        p.block("It is on invoices")
    p.take("plans", "id = ?", (pid,))
    return p


def plan_contract(kid, actor=None):
    k = one("SELECT k.*, p.name plan, c.name customer FROM contracts k JOIN plans p ON p.id = k.plan_id "
            "JOIN customers c ON c.id = k.customer_id WHERE k.id = ?", (kid,))
    if not k:
        return None
    p = Plan("contract", f"{k['plan']} for {k['customer']} ({k['start_date']} to {k['end_date']})")
    p.take("contracts", "id = ?", (kid,))
    p.take("contract_assets", "contract_id = ?", (kid,))
    p.take("warranties", "contract_id = ?", (kid,))
    if k["invoice_id"]:
        p.notes.append("its invoice is kept - cancel or delete it separately if needed")
    return p


def plan_vendor(vid, actor=None):
    v = one("SELECT * FROM vendors WHERE id = ?", (vid,))
    if not v:
        return None
    p = Plan("vendor", f"Vendor {v['name']}")
    n = one("SELECT count(*) n FROM vendor_rmas WHERE vendor_id = ?", (vid,))["n"]
    if n:
        p.block(f"{v['name']} has {n} RMA(s) - they are your repair history and stay")
    p.take("vendors", "id = ?", (vid,))
    return p


def _rma_into(p, r):
    if r["outcome"] or r["replacement_asset_id"] or r["advance_asset_id"]:
        p.block(f"{r['number']} already has an outcome ({r['outcome'] or 'replacement given'}) - it is history now")
    p.take("vendor_rmas", "id = ?", (r["id"],))
    p.take("vendor_rma_events", "rma_id = ?", (r["id"],))
    for s in p.take("shipments", "vendor_rma_id = ?", (r["id"],)):
        p.take("shipment_events", "shipment_id = ?", (s["id"],))
    _unhold(p, r["asset_id"])


def plan_rma(rid, actor=None):
    r = one("SELECT * FROM vendor_rmas WHERE id = ?", (rid,))
    if not r:
        return None
    p = Plan("rma", f"Vendor RMA {r['number']}")
    _rma_into(p, r)
    return p


def plan_shipment(sid, actor=None):
    s = one("SELECT * FROM shipments WHERE id = ?", (sid,))
    if not s:
        return None
    p = Plan("shipment", f"Shipment AWB {s['awb']} ({s['direction']})")
    p.take("shipments", "id = ?", (sid,))
    p.take("shipment_events", "shipment_id = ?", (sid,))
    return p


def plan_ticket(tid, actor=None):
    t = one("SELECT * FROM tickets WHERE id = ?", (tid,))
    if not t:
        return None
    p = Plan("ticket", f"Ticket {t['number']} - {t['subject']}")
    for inv in all_("SELECT number FROM invoices WHERE ticket_id = ?", (tid,)):
        p.block(f"Service invoice {inv['number']} was made for it - delete that invoice first")
    if t["replacement_asset_id"]:
        p.block("A replacement unit was already given on this ticket - close it instead")
    if one("SELECT 1 FROM part_replacements WHERE ticket_id = ?", (tid,)):
        p.block("Parts were already replaced on this ticket - close it instead")
    p.take("tickets", "id = ?", (tid,))
    for r in all_("SELECT * FROM vendor_rmas WHERE ticket_id = ?", (tid,)):
        _rma_into(p, r)
    for s in p.take("shipments", "ticket_id = ?", (tid,)):
        p.take("shipment_events", "shipment_id = ?", (s["id"],))
    for table in ("ticket_events", "ticket_time", "ticket_files", "ticket_costs"):
        p.take(table, "ticket_id = ?", (tid,))
    p.set("messages", "ticket_id = ?", (tid,), ticket_id=None)
    p.set("notifications", "ticket_id = ?", (tid,), ticket_id=None)
    if t["asset_id"] and not one("SELECT 1 FROM tickets WHERE asset_id = ? AND id != ? AND status NOT IN "
                                 "('closed', 'cancelled', 'delivered')", (t["asset_id"], tid)):
        _unhold(p, t["asset_id"])
    return p


def plan_asset(aid, actor=None):
    a = one("SELECT * FROM assets WHERE id = ?", (aid,))
    if not a:
        return None
    p = Plan("asset", f"Asset {a['serial']}")
    if a["invoice_id"]:
        inv = one("SELECT number FROM invoices WHERE id = ?", (a["invoice_id"],))
        p.block(f"It was sold on invoice {inv['number'] if inv else a['invoice_id']} - delete or correct the invoice")
    elif a["customer_id"] and a["status"] != "in_stock":
        p.notes.append("it belonged to a customer")
    _asset_blockers(p, aid, inside_delete=[c["id"] for c in all_(
        "WITH RECURSIVE k(id) AS (SELECT id FROM assets WHERE parent_asset_id = ? UNION ALL "
        "SELECT a.id FROM assets a JOIN k ON a.parent_asset_id = k.id) SELECT id FROM k", (aid,))])
    _take_asset(p, aid)
    return p


PLANNERS = {"user": plan_user, "customer": plan_customer, "invoice": plan_invoice, "payment": plan_payment,
            "product": plan_product, "plan": plan_plan, "contract": plan_contract, "vendor": plan_vendor,
            "rma": plan_rma, "shipment": plan_shipment, "ticket": plan_ticket, "asset": plan_asset}


# ---------- doing it ----------

def check(kind, rid, actor=None):
    """(plan or None, blockers) - lets a page show the reasons before anyone clicks."""
    p = PLANNERS[kind](rid, actor)
    return p, (p.blockers if p else ["Not found"])


def delete(kind, rid, actor):
    """Delete one record. Returns (recycle-bin id, message). Raises Blocked with the reasons."""
    if kind not in PLANNERS:
        raise Blocked("Unknown record type")
    p = PLANNERS[kind](rid, actor)
    if not p:
        raise Blocked("Already deleted")
    if p.blockers:
        raise Blocked("Cannot delete: " + "; ".join(dict.fromkeys(p.blockers)) + ".")
    for table, rowid, _old, new in p.updates:
        run(f"UPDATE {table} SET {', '.join(f'{c} = ?' for c in new)} WHERE rowid = ?", (*new.values(), rowid))
    for table, row in reversed(p.rows):
        run(f"DELETE FROM {table} WHERE rowid = ?", (row["_rid"],))
    data = {"rows": [[t, r] for t, r in p.rows], "updates": [[t, rid_, old, new] for t, rid_, old, new in p.updates]}
    bin_id = run("INSERT INTO deleted_records(kind, record_id, label, data, deleted_by, deleted_at)"
                 " VALUES(?,?,?,?,?,?)", (kind, rid, p.label, json.dumps(data, default=str), actor, now_s()))
    note = f" ({'; '.join(p.notes)})" if p.notes else ""
    _log(p, actor)
    return bin_id, f"Deleted {p.label}{note}. You can restore it from the Recycle bin for {RECYCLE_DAYS} days."


def _log(p, actor):
    """Leave a trace on what is still there (the ticket or the asset), so history shows who removed what."""
    from . import tickets as T

    for table, row in p.rows:
        if table == "shipments" and row.get("ticket_id") and p.kind in ("shipment", "rma"):
            if one("SELECT 1 FROM tickets WHERE id = ?", (row["ticket_id"],)):
                T.event(row["ticket_id"], None, f"Shipment AWB {row['awb']} deleted by {actor}", actor)
        if table == "vendor_rmas" and p.kind == "rma" and row.get("ticket_id"):
            T.event(row["ticket_id"], None, f"Vendor RMA {row['number']} deleted by {actor}", actor)


def _columns(table):
    return {r["name"] for r in all_(f"PRAGMA table_info({table})")}


def restore(bin_id, actor):
    rec = one("SELECT * FROM deleted_records WHERE id = ?", (bin_id,))
    if not rec or rec["restored_at"]:
        raise Blocked("Nothing to restore")
    data = json.loads(rec["data"])
    db = get_db()
    for table, rowid, _old, new in data["updates"]:  # something changed since (a unit sold again): do not undo it
        cur = one(f"SELECT {', '.join(new)} FROM {table} WHERE rowid = ?", (rowid,))
        if cur and any(cur[c] != v for c, v in new.items()):
            raise Blocked(f"Cannot restore {rec['label']}: a linked record has changed since it was deleted")
    try:
        for table, row in data["rows"]:
            cols = [c for c in row if c != "_rid" and c in _columns(table)]
            run(f"INSERT INTO {table}({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                [row[c] for c in cols])
        for table, rowid, old, _new in data["updates"]:
            run(f"UPDATE {table} SET {', '.join(f'{c} = ?' for c in old)} WHERE rowid = ?", (*old.values(), rowid))
    except sqlite3.IntegrityError as exc:
        db.rollback()
        raise Blocked(f"Cannot restore {rec['label']}: a newer record now uses the same number or serial "
                      f"({exc})") from None
    run("UPDATE deleted_records SET restored_at = ?, restored_by = ? WHERE id = ?", (now_s(), actor, bin_id))
    return f"Restored {rec['label']}"


def recent(limit=200):
    return all_("SELECT id, kind, record_id, label, deleted_by, deleted_at, restored_at, restored_by "
                "FROM deleted_records ORDER BY id DESC LIMIT ?", (limit,))


def purge(days=RECYCLE_DAYS):
    """Empty the bin of anything older than `days` (and the photos of deleted tickets)."""
    import shutil

    from . import workshop

    old = all_("SELECT id, kind, data FROM deleted_records WHERE restored_at IS NULL "
               "AND deleted_at < datetime('now', ?)", (f"-{int(days)} days",))
    for rec in old:
        for table, row in json.loads(rec["data"])["rows"]:
            if table == "tickets":
                try:
                    shutil.rmtree(workshop.files_dir(row["id"]), ignore_errors=True)
                except Exception:  # never let a file problem stop the clean-up
                    current_app.logger.warning("could not remove files of deleted ticket %s", row["id"])
    run("DELETE FROM deleted_records WHERE deleted_at < datetime('now', ?)", (f"-{int(days)} days",))
    return len(old)


# ---------- merging duplicate customers ----------

MERGE_TABLES = ("channel_identities", "invoices", "assets", "tickets", "contracts", "payments", "messages",
                "notifications")


def merge_customers(src_id, dst_id, actor):
    """Move everything of a duplicate customer to the right one, then delete the duplicate (restorable record)."""
    if src_id == dst_id:
        raise Blocked("Choose a different customer to merge into")
    src = one("SELECT * FROM customers WHERE id = ?", (src_id,))
    dst = one("SELECT * FROM customers WHERE id = ?", (dst_id,))
    if not src or not dst:
        raise Blocked("Customer not found")
    moved = 0
    for table in MERGE_TABLES:
        if table == "channel_identities":  # the same number on both: keep the target's link
            run("DELETE FROM channel_identities WHERE customer_id = ? AND (channel, address) IN "
                "(SELECT channel, address FROM channel_identities WHERE customer_id = ?)", (src_id, dst_id))
        n = one(f"SELECT count(*) n FROM {table} WHERE customer_id = ?", (src_id,))["n"]
        run(f"UPDATE {table} SET customer_id = ? WHERE customer_id = ?", (dst_id, src_id))
        moved += n
    fill = {c: src[c] for c in ("email", "gstin", "address", "city", "pincode", "phone")
            if c in src.keys() and src[c] and not dst[c]}
    if fill:
        run(f"UPDATE customers SET {', '.join(f'{c} = ?' for c in fill)} WHERE id = ?", (*fill.values(), dst_id))
    bin_id, _ = delete("customer", src_id, actor)
    run("UPDATE deleted_records SET kind = 'customer_merge', label = ? WHERE id = ?",
        (f"Customer {src['name']} merged into {dst['name']}", bin_id))
    return f"Merged {src['name']} into {dst['name']}: {moved} record(s) moved."
