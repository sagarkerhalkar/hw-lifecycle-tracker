"""Vendor RMA: the vendor side of a repair, linked to the customer's ticket.

Customer side (ticket)                    Vendor side (this module)
  received, diagnosed  ------------------>  requested -> approved | rejected
  "With service partner" <---------------   dispatched (AWB) -> at_vendor -> in_repair
                                            repaired | replaced | credited | rejected
  repaired / replaced  <-----------------   returning (AWB) -> received_back -> closed

Modes:
  repair_return        the customer's own unit or part goes to the vendor and comes back (or its replacement)
  advance_replacement  the customer gets a unit from our stock now; whatever the vendor returns refills our stock

Routes (the four repair routes; 1 and 2 need no vendor, 2 may raise an advance-replacement RMA):
  via_shop  (route 3)  shop -> vendor -> shop -> customer
  direct    (route 4)  customer -> service centre directly; centre -> customer directly (return_to='customer')
                       or centre -> shop -> customer. The shop follows up; every leg is tracked by AWB.

Both warranties are worked out when the RMA is raised: the customer's (from our sale) and the vendor's
(from our purchase, recorded at stock inward), so a cover gap is flagged before anything is promised.
"""
import re
from datetime import timedelta

from flask import current_app

from ..db import all_, one, run
from ..util import next_number, now, now_s, parse_date, parse_dt, today, warranty_end
from . import assets as A
from . import notify
from . import tickets as T

STATUS_LABELS = {
    "requested": "RMA requested",
    "approved": "Approved by vendor",
    "rejected": "Rejected by vendor",
    "dispatched": "Dispatched to vendor",
    "at_vendor": "Received by vendor",
    "in_repair": "Under repair at vendor",
    "repaired": "Repaired by vendor",
    "replaced": "Replaced by vendor",
    "credited": "Credit note from vendor",
    "returning": "Shipped back by vendor",
    "received_back": "Received back at our shop",
    "delivered_to_customer": "Delivered to customer by service centre",
    "closed": "Closed",
}
TRANSITIONS = {
    "requested": ["approved", "rejected"],
    "approved": ["dispatched", "rejected"],
    "dispatched": ["at_vendor"],
    "at_vendor": ["in_repair", "repaired", "replaced", "credited", "rejected"],
    "in_repair": ["repaired", "replaced", "credited", "rejected"],
    "repaired": ["returning", "received_back", "delivered_to_customer"],
    "replaced": ["returning", "received_back", "delivered_to_customer"],
    "rejected": ["returning", "received_back", "delivered_to_customer", "closed"],
    "credited": ["closed"],
    "returning": ["received_back", "delivered_to_customer"],
    "received_back": ["closed"],
    "delivered_to_customer": ["closed"],
    "closed": [],
}
OPEN = [s for s in STATUS_LABELS if s != "closed"]
AT_VENDOR = ("dispatched", "at_vendor", "in_repair")
OUTCOMES = ("repaired", "replaced", "credited", "rejected")
DATE_FIELD = {"requested": "requested_at", "approved": "approved_at", "dispatched": "dispatched_at",
              "at_vendor": "vendor_received_at", "repaired": "outcome_at", "replaced": "outcome_at",
              "credited": "outcome_at", "rejected": "outcome_at", "returning": "shipped_back_at",
              "received_back": "received_back_at", "delivered_to_customer": "delivered_to_customer_at",
              "closed": "closed_at"}
DATA_PARTS = {"hdd", "ssd", "laptop", "desktop", "workstation", "server", "storage", "external_drive", "tablet",
              "phone", "pendrive"}
VENDOR_KINDS = ("distributor", "brand_service", "assembler", "other")


# ---------- vendors ----------

def get_vendor(vid):
    return one("SELECT * FROM vendors WHERE id = ?", (vid,)) if vid else None


def vendor_by_name(name):
    return one("SELECT * FROM vendors WHERE lower(name) = lower(?)", ((name or "").strip(),)) if name else None


def _csv(v):
    return ",".join(x.strip().lower() for x in (v or "").replace(";", ",").split(",") if x.strip()) or None


def save_vendor(name, kind="distributor", email=None, phone=None, rma_portal=None, sla_days=10, address=None,
                notes=None, vid=None, city=None, pincode=None, brands=None, part_types=None):
    """A distributor, a part vendor (e.g. HDD or SMPS repairs) or a brand's service centre.

    brands:     brands a service centre handles ("dell, alienware") - used to find the nearest centre
    part_types: parts this vendor repairs / replaces for us ("hdd, psu") - suggested when a part goes out
    """
    fields = (name.strip(), kind, email, phone, rma_portal, int(sla_days or 10), address, notes,
              (city or "").strip() or None, (pincode or "").strip() or None, _csv(brands), _csv(part_types))
    if vid:
        run("UPDATE vendors SET name=?, kind=?, email=?, phone=?, rma_portal=?, sla_days=?, address=?, notes=?,"
            " city=?, pincode=?, brands=?, part_types=? WHERE id=?", (*fields, vid))
        return vid
    existing = vendor_by_name(name)
    if existing:
        return existing["id"]
    return run("INSERT INTO vendors(name, kind, email, phone, rma_portal, sla_days, address, notes, city, pincode,"
               " brands, part_types, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (*fields, now_s()))


def _pin(text):
    m = re.search(r"\b(\d{6})\b", text or "")
    return m.group(1) if m else None


def nearest_centre(brand, customer=None):
    """The brand's service centre closest to the customer: same PIN code, then same PIN area (first 3 digits = same
    sorting district), then region (first 2), then same city; any centre for the brand if nothing is closer."""
    b = (brand or "").strip().lower()
    if not b:
        return None
    rows = all_("SELECT * FROM vendors WHERE kind = 'brand_service' AND (','||COALESCE(brands,'')||',' LIKE ?"
                " OR lower(name) LIKE ?)", (f"%,{b},%", f"%{b}%"))
    if not rows:
        return None
    pin = (customer and (customer["pincode"] or _pin(customer["address"]))) or None
    city = (customer["city"] or "").strip().lower() if customer and customer["city"] else None

    def score(v):
        vp = v["pincode"] or _pin(v["address"])
        if pin and vp:
            for n, s in ((6, 0), (3, 1), (2, 2)):
                if vp[:n] == pin[:n]:
                    return s
        if city and (v["city"] or "").strip().lower() == city:
            return 1
        return 9
    return min(rows, key=lambda v: (score(v), v["id"]))


def vendor_for_part(part_type, supplier=None):
    """Who repairs this kind of part for us (Vendors page 'part types'), else the supplier we bought it from."""
    if part_type:
        v = one("SELECT * FROM vendors WHERE ','||COALESCE(part_types,'')||',' LIKE ? ORDER BY id",
                (f"%,{part_type.lower()},%",))
        if v:
            return v
    return vendor_by_name(supplier) if supplier else None


def scorecard():
    """Per vendor: open RMAs, average turnaround (dispatch -> back), rejection rate."""
    rows = all_("SELECT v.*, count(r.id) total, sum(r.status != 'closed') open_n,"
                " sum(r.outcome = 'rejected') rejected,"
                " avg(CASE WHEN r.received_back_at IS NOT NULL AND r.dispatched_at IS NOT NULL"
                "     THEN julianday(r.received_back_at) - julianday(r.dispatched_at) END) tat,"
                " sum(r.status IN ('dispatched','at_vendor','in_repair') AND r.expected_back < ?) overdue"
                " FROM vendors v LEFT JOIN vendor_rmas r ON r.vendor_id = v.id GROUP BY v.id ORDER BY v.name",
                (today().isoformat(),))
    return rows


# ---------- warranty on both sides ----------

def vendor_cover(asset, months=None, purchase_date=None):
    """Vendor's warranty to us: from our purchase (stock inward) date + the product's warranty months."""
    product = A.get_product(asset["product_id"])
    received = parse_date(purchase_date) if purchase_date else None
    if not received and asset["supplier"]:
        ev = one("SELECT created_at FROM asset_events WHERE asset_id = ? AND event = 'received_in_stock'"
                 " ORDER BY id LIMIT 1", (asset["id"],))
        received = parse_date((ev or asset)["created_at"])
    months = int(months) if months not in (None, "") else (product["default_warranty_months"] if product else 0)
    if not received or not months:
        return received, None
    return received, warranty_end(received, months)


def customer_cover_end(asset):
    end = A.warranty_end_date(asset["id"])
    if not end and asset["parent_asset_id"]:
        end = A.warranty_end_date(asset["parent_asset_id"])
    return end


def cover_case(customer_end, vendor_end, on=None):
    on = on or today()
    c = bool(customer_end and customer_end >= on)
    v = bool(vendor_end and vendor_end >= on)
    if vendor_end is None:
        return "unknown" if c else "none"
    return {(True, True): "both", (True, False): "customer_only", (False, True): "vendor_only",
            (False, False): "none"}[(c, v)]


COVER_TEXT = {"both": "Both covered - free for everyone",
              "customer_only": "Customer covered, vendor NOT - may be at our cost",
              "vendor_only": "Vendor covers it, customer's cover ended",
              "none": "Neither covers it - chargeable",
              "unknown": "Vendor cover unknown - add purchase date"}


# ---------- create & move ----------

def get(rid):
    return one("SELECT * FROM vendor_rmas WHERE id = ?", (rid,))


def for_ticket(ticket_id):
    return all_("SELECT r.*, v.name vendor, a.serial FROM vendor_rmas r JOIN vendors v ON v.id = r.vendor_id"
                " JOIN assets a ON a.id = r.asset_id WHERE r.ticket_id = ? ORDER BY r.id", (ticket_id,))


def event(rid, status=None, note=None, actor="system"):
    run("INSERT INTO vendor_rma_events(rma_id, status, note, actor, created_at) VALUES(?,?,?,?,?)",
        (rid, status, note, actor, now_s()))


def context(r, **extra):
    v = get_vendor(r["vendor_id"])
    a = A.get_asset(r["asset_id"])
    t = T.get(r["ticket_id"]) if r["ticket_id"] else None
    ctx = dict(T.context(t) if t else {"ticket": "-"})
    ctx.update(rma=r["number"], vendor=v["name"], vendor_rma=r["vendor_rma_no"] or r["number"], serial=a["serial"],
               expected=r["expected_back"] or "-", dispatched=(r["dispatched_at"] or "-")[:10],
               received=(r["received_back_at"] or "-")[:10], reason=r["reject_reason"] or "-",
               customer_end=r["customer_warranty_end"] or "-", vendor_end=r["vendor_warranty_end"] or "-")
    from . import vendor_portal

    ctx["portal_url"] = vendor_portal.url_for_vendor(v["id"])
    ctx.update(extra)
    return ctx


def create(asset_id, vendor_id, ticket_id=None, fault=None, mode="repair_return", vendor_rma_no=None,
           sla_days=None, purchase_date=None, purchase_ref=None, vendor_months=None, advance_serial=None,
           actor="staff", route="via_shop", return_to=None, customer_message=True):
    """Raise an RMA with a vendor for one faulty unit or part."""
    if route not in ("via_shop", "direct"):
        raise ValueError("Route must be via_shop or direct")
    if route == "direct" and mode == "advance_replacement":
        raise ValueError("Advance replacement goes through the shop - choose 'via shop'")
    return_to = return_to or ("customer" if route == "direct" else "shop")
    a = A.get_asset(asset_id)
    if not a:
        raise ValueError("Item not found")
    if one("SELECT id FROM vendor_rmas WHERE asset_id = ? AND status != 'closed'", (asset_id,)):
        raise ValueError(f"{a['serial']} already has an open vendor RMA")
    v = get_vendor(vendor_id)
    if not v:
        raise ValueError("Choose a vendor")
    received, v_end = vendor_cover(a, vendor_months, purchase_date)
    c_end = customer_cover_end(a)
    if v_end is None and v["kind"] == "brand_service" and c_end:
        v_end = c_end  # the brand's own service centre honours the brand warranty the customer holds
    case = cover_case(c_end, v_end)
    part_type = (a["part_type"] or (A.get_product(a["product_id"]) or {"category": ""})["category"] or "").lower()
    # direct route: the customer hands the item over themselves - they are reminded to back up instead
    consent = "pending" if part_type in DATA_PARTS and route == "via_shop" else "na"
    ts = now_s()
    rid = run(
        "INSERT INTO vendor_rmas(number, ticket_id, asset_id, device_asset_id, vendor_id, vendor_rma_no, mode, route,"
        " return_to, status, fault, purchase_ref, purchase_date, vendor_warranty_end, customer_warranty_end, cover_case,"
        " data_consent, sla_days, requested_at, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (next_number("vendor-rma", "VRMA-", 5), ticket_id, asset_id, a["parent_asset_id"], vendor_id, vendor_rma_no,
         mode, route, return_to, "requested", fault, purchase_ref or a["purchase_ref"], received.isoformat() if received else None,
         v_end.isoformat() if v_end else None, c_end.isoformat() if c_end else None, case, consent,
         int(sla_days or v["sla_days"] or 10), ts, ts, ts))
    event(rid, "requested", f"RMA raised with {v['name']} for {a['serial']}" + (f": {fault}" if fault else ""), actor)
    A.asset_event(asset_id, "vendor_rma", f"RMA raised with {v['name']}", actor)
    r = get(rid)
    if case == "customer_only":
        notify.team_event("cover_gap", context(r), ticket_id, dedupe_key=f"gap:{rid}")
    if consent == "pending" and ticket_id:
        t = T.get(ticket_id)
        notify.customer_event(t["customer_id"], "data_consent", T.context(t), ticket_id, dedupe_key=f"consent:{rid}")
    if vendor_rma_no:
        set_status(rid, "approved", f"Vendor RMA number {vendor_rma_no}", actor)
    if route == "direct" and ticket_id and customer_message:
        t = T.get(ticket_id)
        notify.customer_event(t["customer_id"], "direct_service", T.context(
            t, vendor=v["name"], vendor_address=v["address"] or "", vendor_phone=f"({v['phone']})" if v["phone"] else "",
            vendor_rma=vendor_rma_no or "our ticket number " + t["number"]), ticket_id, dedupe_key=f"direct:{rid}")
        T.add_note(ticket_id, f"Route: customer goes directly to {v['name']}; return to {return_to}", actor)
    if mode == "advance_replacement":
        if not advance_serial:
            raise ValueError("Advance replacement needs the stock serial given to the customer")
        _advance_replace(get(rid), advance_serial, actor)
    return rid


def _replace_for_customer(r, new_serial, source, actor):
    """Put a new unit / part in the customer's hands in place of the RMA item. Returns the new asset id."""
    a = A.get_asset(r["asset_id"])
    rule, months = r["replacement_warranty"] or "carry", r["replacement_warranty_months"]
    if a["parent_asset_id"]:
        part_rule = {"carry": "inherit", "longer": "inherit", "fresh": "months", "none": "parent"}[rule]
        return A.replace_part(a["parent_asset_id"], new_serial, a["part_type"], old_part_id=a["id"], source=source,
                              warranty_rule=part_rule, months=months, ticket_id=r["ticket_id"], actor=actor,
                              note=f"Vendor RMA {r['number']}")
    return A.replace_asset(a["id"], new_serial, actor, r["ticket_id"], rule, months)


def _advance_replace(r, stock_serial, actor):
    stock = A.get_asset_by_serial(stock_serial)
    if not stock or stock["status"] != "in_stock":
        raise ValueError(f"{stock_serial} is not in stock")
    new_id = _replace_for_customer(r, stock_serial, "stock", actor)
    # the faulty unit now belongs to us and is with the vendor's process
    run("UPDATE assets SET status = 'with_supplier', customer_id = NULL WHERE id = ?", (r["asset_id"],))
    run("UPDATE vendor_rmas SET advance_asset_id = ? WHERE id = ?", (new_id, r["id"]))
    event(r["id"], None, f"Advance replacement: customer given {stock_serial} from stock", actor)
    if r["ticket_id"]:
        t = T.get(r["ticket_id"])
        a = A.get_asset(r["asset_id"])
        if t["status"] in ("diagnosed", "approved"):
            if a["parent_asset_id"]:
                T.set_status(t["id"], "repaired", f"{(a['part_type'] or 'part').upper()} swapped from stock "
                             f"({stock_serial}) while the faulty one goes to the vendor", actor)
            else:
                run("UPDATE tickets SET replacement_asset_id = ? WHERE id = ?", (new_id, t["id"]))
                T.set_status(t["id"], "replaced", f"Replaced from stock with {stock_serial}", actor, force=True)
        notify.customer_event(t["customer_id"], "advance_replacement", T.context(t, new_serial=stock_serial),
                              t["id"], dedupe_key=f"adv:{r['id']}")


def set_status(rid, new_status, note=None, actor="staff", force=False, **fields):
    r = get(rid)
    if not r:
        raise ValueError("RMA not found")
    if fields.get("replacement_serial"):
        fields["replacement_serial"] = fields["replacement_serial"].strip().upper()
    if fields.get("replacement_warranty"):
        if fields["replacement_warranty"] not in A.REPLACEMENT_WARRANTY:
            raise ValueError("Unknown warranty rule for the replacement")
        if fields["replacement_warranty"] in ("fresh", "longer") and not fields.get("replacement_warranty_months"):
            raise ValueError("Enter the warranty months for the replacement")
    if r["route"] == "direct" and r["status"] == "requested" and new_status == "dispatched":
        force = True  # walk-in at the brand's centre: the case number often comes only at the counter
    if not force and new_status not in TRANSITIONS.get(r["status"], []):
        raise ValueError(f"Cannot move {r['number']} from '{STATUS_LABELS[r['status']]}' to '{STATUS_LABELS[new_status]}'")
    if new_status == "replaced" and not (fields.get("replacement_serial") or r["replacement_serial"]):
        raise ValueError("Enter the serial of the replacement the vendor is sending")
    if new_status == "rejected" and not (fields.get("reject_reason") or r["reject_reason"]):
        raise ValueError("Enter the vendor's reason for rejecting")
    if new_status == "dispatched" and r["data_consent"] == "pending" and not fields.pop("consent_override", False):
        raise ValueError("Waiting for the customer's data backup / wipe consent")
    sets = {"status": new_status, "updated_at": now_s(), **fields}
    if new_status in OUTCOMES:
        sets["outcome"] = new_status
    if DATE_FIELD.get(new_status):
        sets[DATE_FIELD[new_status]] = now_s()
    if new_status == "dispatched":
        sets["expected_back"] = (today() + timedelta(days=int(r["sla_days"] or 10))).isoformat()
    cols = ", ".join(f"{k} = ?" for k in sets)
    run(f"UPDATE vendor_rmas SET {cols} WHERE id = ?", (*sets.values(), rid))
    event(rid, new_status, note, actor)
    r = get(rid)
    _after(r, new_status, note, actor)
    return r


def _ticket_move(t, status, note, actor, **fields):
    try:
        T.set_status(t["id"], status, note, actor, **fields)
    except ValueError:
        T.add_note(t["id"], note or STATUS_LABELS.get(status, status), actor)


def _after(r, status, note, actor):
    """Keep the customer's side and the item's record in step with the vendor side."""
    a = A.get_asset(r["asset_id"])
    t = T.get(r["ticket_id"]) if r["ticket_id"] else None
    customer_side = t is not None and r["mode"] == "repair_return"
    if status == "dispatched" and r["route"] == "direct":
        run("UPDATE assets SET status = 'with_supplier' WHERE id = ?", (a["id"],))
        A.asset_event(a["id"], "sent_to_vendor", f"{r['number']}: customer handed it to "
                      f"{get_vendor(r['vendor_id'])['name']} directly", actor)
        if t and t["status"] in ("new", "received", "diagnosed", "approved"):
            _ticket_move(t, "sent_to_oem", f"With {get_vendor(r['vendor_id'])['name']} (direct). Expected back by "
                         f"{r['expected_back']}", actor, oem_rma=r["vendor_rma_no"] or r["number"])
    elif status == "dispatched":
        if r["mode"] == "repair_return":
            run("UPDATE assets SET status = 'with_supplier' WHERE id = ?", (a["id"],))
        A.asset_event(a["id"], "sent_to_vendor", f"{r['number']} dispatched to {get_vendor(r['vendor_id'])['name']}", actor)
        if customer_side and t["status"] in ("diagnosed", "approved"):
            _ticket_move(t, "sent_to_oem", f"Expected back by {r['expected_back']}", actor,
                         oem_rma=r["vendor_rma_no"] or r["number"])
    elif status in ("repaired", "replaced") and customer_side:
        word = "repair is done" if status == "repaired" else "a replacement has been approved"
        if note and note not in STATUS_LABELS.values():
            word = note if status == "repaired" else f"{word} - {note}"
        back = "it will be sent back to you directly" if r["return_to"] == "customer" else "it is on the way back to us"
        notify.customer_event(t["customer_id"], "vendor_update", T.context(t, note=f"{word}; {back}"),
                              t["id"], dedupe_key=f"vu:{r['id']}:{status}")
    elif status == "rejected":
        notify.team_event("vendor_rejected", context(r), r["ticket_id"], dedupe_key=f"vr:{r['id']}")
        if customer_side:
            notify.customer_event(t["customer_id"], "vendor_rejected", T.context(t, reason=r["reject_reason"]),
                                  t["id"], dedupe_key=f"vrc:{r['id']}")
    elif status == "received_back":
        _received_back(r, a, t, actor)
    elif status == "delivered_to_customer":
        _received_back(r, a, t, actor)  # same record keeping as if it came through the shop
        t = T.get(t["id"]) if t else None
        if t:
            _ticket_move(t, "delivered", "Delivered to the customer by the service centre", actor)
            from .shipping import set_delivery_confirmation

            s = one("SELECT * FROM shipments WHERE vendor_rma_id = ? AND direction = 'vendor_to_customer'"
                    " ORDER BY id DESC LIMIT 1", (r["id"],))
            if s:
                set_delivery_confirmation(T.get(t["id"]), s)
    elif status == "credited":
        A.asset_event(a["id"], "vendor_credit", f"Credit note {r['credit_note_no'] or ''} {r['credit_amount'] or ''}", actor)


def _received_back(r, a, t, actor):
    outcome = r["outcome"]
    if r["mode"] == "advance_replacement":
        # whatever comes back refills our stock
        if outcome == "replaced":
            A.receive_stock(a["product_id"], [r["replacement_serial"]], get_vendor(r["vendor_id"])["name"],
                            f"RMA {r['number']}", actor=actor, source="rma")
            rep = A.get_asset_by_serial(r["replacement_serial"])
            run("UPDATE vendor_rmas SET replacement_asset_id = ? WHERE id = ?", (rep["id"], r["id"]))
            run("UPDATE assets SET status = 'replaced', replaced_by_asset_id = ? WHERE id = ?", (rep["id"], a["id"]))
        elif outcome == "repaired":
            run("UPDATE assets SET status = 'in_stock', parent_asset_id = NULL WHERE id = ?", (a["id"],))
            A.asset_event(a["id"], "received_in_stock", f"Repaired unit back from vendor ({r['number']})", actor)
        elif outcome == "rejected":
            run("UPDATE assets SET status = 'scrapped' WHERE id = ?", (a["id"],))
        return
    # repair_return: the customer's item (or its replacement) is back with us for testing
    if outcome == "replaced":
        new_id = _replace_for_customer(r, r["replacement_serial"], "oem_rma", actor)
        run("UPDATE vendor_rmas SET replacement_asset_id = ? WHERE id = ?", (new_id, r["id"]))
    else:
        run("UPDATE assets SET status = 'in_service' WHERE id = ?", (a["id"],))
    A.asset_event(a["id"], "back_from_vendor", f"{r['number']}: {STATUS_LABELS.get(outcome, outcome)}", actor)
    if not t:
        return
    waiting = all_("SELECT number FROM vendor_rmas WHERE ticket_id = ? AND id != ? AND status NOT IN"
                   " ('closed', 'received_back', 'delivered_to_customer', 'credited')", (t["id"], r["id"]))
    if a["parent_asset_id"] and (waiting or t["status"] != "sent_to_oem"):
        # one part of a bigger job (e.g. the HDD of a PC whose SMPS is still out): the engineer finishes the job
        T.add_note(t["id"], f"{(a['part_type'] or 'part').upper()} back from vendor ({r['number']}: "
                            f"{STATUS_LABELS.get(outcome, outcome)}" + (f", new serial {r['replacement_serial']}" if
                                                                       outcome == "replaced" else "") + ")"
                   + (f" - still waiting for {', '.join(w['number'] for w in waiting)}" if waiting else ""), actor)
        return
    if outcome == "repaired":
        _ticket_move(t, "repaired", "Repaired by service partner, tested at our shop", actor)
    elif outcome == "replaced":
        if a["parent_asset_id"]:
            _ticket_move(t, "repaired", f"{(a['part_type'] or 'part').upper()} replaced under warranty by service "
                         f"partner - new serial {r['replacement_serial']}", actor)
        else:
            run("UPDATE tickets SET replacement_asset_id = ? WHERE id = ?",
                (get(r["id"])["replacement_asset_id"], t["id"]))
            T.set_status(t["id"], "replaced", f"Replaced by service partner - new serial {r['replacement_serial']}",
                         actor, force=True)
    elif outcome == "rejected":
        T.add_note(t["id"], "Item back from vendor, claim rejected - send the customer a quote or return as is", actor)


def credit_and_replace(rid, stock_serial, credit_note_no=None, credit_amount=None, actor="staff"):
    """Vendor gives credit instead of a unit: the customer gets one from our stock."""
    r = set_status(rid, "credited", f"Credit note {credit_note_no or ''}".strip(), actor,
                   credit_note_no=credit_note_no, credit_amount=credit_amount)
    if stock_serial and r["mode"] == "repair_return":
        new_id = _replace_for_customer(r, stock_serial, "stock", actor)
        run("UPDATE vendor_rmas SET replacement_asset_id = ?, replacement_serial = ? WHERE id = ?",
            (new_id, stock_serial.upper(), rid))
        if r["ticket_id"]:
            t = T.get(r["ticket_id"])
            a = A.get_asset(r["asset_id"])
            if a["parent_asset_id"]:
                _ticket_move(t, "repaired", f"Vendor gave credit; part replaced from stock ({stock_serial})", actor)
            else:
                run("UPDATE tickets SET replacement_asset_id = ? WHERE id = ?", (new_id, t["id"]))
                T.set_status(t["id"], "replaced", f"Vendor gave credit; replaced from stock ({stock_serial})",
                             actor, force=True)
    return get(rid)


def record_consent(rid, value, actor="customer"):
    run("UPDATE vendor_rmas SET data_consent = ?, updated_at = ? WHERE id = ?", (value, now_s(), rid))
    event(rid, None, {"backup_done": "Customer confirmed data backup", "wipe_ok": "Customer agreed data may be erased"}
          .get(value, value), actor)


# ---------- shipments to / from the vendor ----------

def add_shipment(rid, direction, awb, courier=None, actor="staff"):
    from . import shipping as S

    r = get(rid)
    sid = S.create(None, direction, awb, courier, None, actor)
    run("UPDATE shipments SET vendor_rma_id = ?, ticket_id = ? WHERE id = ?", (rid, r["ticket_id"], sid))
    if direction in ("to_oem", "customer_to_vendor") and r["status"] in ("requested", "approved"):
        who = "Customer shipped to the centre" if direction == "customer_to_vendor" else "Sent"
        set_status(rid, "dispatched", f"{who}: AWB {awb}", actor, force=r["status"] == "requested")
    if direction in ("from_oem", "vendor_to_customer") and r["status"] in ("repaired", "replaced", "rejected"):
        set_status(rid, "returning", f"AWB {awb}" + (" straight to the customer" if direction == "vendor_to_customer"
                                                     else ""), actor)
        if direction == "vendor_to_customer" and r["ticket_id"]:
            from .shipping import track_url

            t = T.get(r["ticket_id"])
            notify.customer_event(t["customer_id"], "direct_return", T.context(
                t, vendor=get_vendor(r["vendor_id"])["name"], awb=awb.upper(), track_url=track_url(awb.upper())),
                t["id"], dedupe_key=f"dret:{rid}")
    return sid


def on_shipment(s, status):
    """Courier scans move the RMA: delivered to vendor -> at vendor; delivered back to us -> received back."""
    if status != "delivered" or not s["vendor_rma_id"]:
        return
    r = get(s["vendor_rma_id"])
    if s["direction"] in ("to_oem", "customer_to_vendor") and r["status"] == "dispatched":
        set_status(r["id"], "at_vendor", "Courier: delivered to the service centre", "tracking")
        if r["ticket_id"]:
            t = T.get(r["ticket_id"])
            ctx = T.context(t, vendor=get_vendor(r["vendor_id"])["name"], awb=s["awb"])
            if s["direction"] == "customer_to_vendor":
                notify.customer_event(t["customer_id"], "arrived_at_oem", ctx, t["id"], dedupe_key=f"atoem:{s['id']}")
            notify.staff_event("arrived_at_oem", ctx, t["id"], dedupe_key=f"atoem:{s['id']}")
    if s["direction"] == "from_oem" and r["status"] == "returning":
        set_status(r["id"], "received_back", "Courier: delivered back to our shop", "tracking")
    if s["direction"] == "vendor_to_customer" and r["status"] == "returning":
        set_status(r["id"], "delivered_to_customer", "Courier: delivered to the customer", "tracking")
        if r["ticket_id"]:
            notify.staff_event("delivered_back", T.context(T.get(r["ticket_id"]), awb=s["awb"]), r["ticket_id"],
                               dedupe_key=f"dback:{s['id']}")


# ---------- scheduled checks ----------

def checks():
    fired = []
    cutoff = (now() - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
    for r in all_("SELECT * FROM vendor_rmas WHERE status = 'requested' AND vendor_rma_no IS NULL AND requested_at < ?",
                  (cutoff,)):
        days = (now() - parse_dt(r["requested_at"])).days
        if notify.team_event("vendor_no_response", context(r, days=days), r["ticket_id"], dedupe_key=f"vnr:{r['id']}"):
            fired.append(("vendor_no_response", r["number"]))
    ext = int(current_app.config.get("VENDOR_DELAY_EXTENSION_DAYS", 7))
    q = ",".join("?" * len(AT_VENDOR))
    for r in all_(f"SELECT * FROM vendor_rmas WHERE status IN ({q}) AND expected_back < ?",
                  (*AT_VENDOR, today().isoformat())):
        ctx = context(r)
        if notify.team_event("vendor_overdue", ctx, r["ticket_id"], dedupe_key=f"vod:{r['id']}:{r['expected_back']}"):
            fired.append(("vendor_overdue", r["number"]))
            notify.vendor_event(get_vendor(r["vendor_id"]), "vendor_reminder", ctx, r["ticket_id"],
                                dedupe_key=f"vrem:{r['id']}:{r['expected_back']}")
            t = T.get(r["ticket_id"]) if r["ticket_id"] else None
            if t and r["mode"] == "repair_return":
                notify.customer_event(t["customer_id"], "vendor_delay",
                                      T.context(t, expected=(today() + timedelta(days=ext)).isoformat()),
                                      t["id"], dedupe_key=f"vdel:{r['id']}")
    day_ago = (now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")  # back at shop, not sent on
    for r in all_("SELECT r.* FROM vendor_rmas r JOIN tickets t ON t.id = r.ticket_id WHERE r.mode = 'repair_return'"
                  " AND r.received_back_at < ? AND t.status IN ('sent_to_oem', 'repaired', 'replaced')", (day_ago,)):
        if notify.team_event("back_not_returned", context(r), r["ticket_id"], dedupe_key=f"bnr:{r['id']}"):
            fired.append(("back_not_returned", r["number"]))
    return fired


def days_at_vendor(r):
    if not r["dispatched_at"]:
        return None
    end = parse_dt(r["received_back_at"]) if r["received_back_at"] else now()
    return (end - parse_dt(r["dispatched_at"])).days


def customer_view(r):
    """What the customer has been told about this repair (their messages on the ticket)."""
    if not r["ticket_id"]:
        return []
    return all_("SELECT * FROM notifications WHERE ticket_id = ? AND audience = 'customer' ORDER BY id", (r["ticket_id"],))


PART_NAMES = {"ram": "RAM", "ssd": "SSD", "hdd": "hard disk", "motherboard": "motherboard", "display": "display panel",
              "battery": "battery", "keyboard": "keyboard", "psu": "power supply (SMPS)", "gpu": "graphics card",
              "fan": "fan", "charger": "charger", "other": "part"}


def part_replaced(rid, part_type, part_serial=None, note=None, actor="staff"):
    """The vendor / OEM fixed the unit by changing a part inside it (e.g. the RAM in a laptop). The unit keeps its
    serial and warranty; the new part is recorded inside it (with its serial when the vendor gives one)."""
    r = get(rid)
    part_type = (part_type or "other").lower()
    if part_type not in PART_NAMES:
        raise ValueError("Choose which part was replaced")
    a = A.get_asset(r["asset_id"])
    old = one("SELECT id FROM assets WHERE parent_asset_id = ? AND part_type = ? AND status NOT IN"
              " ('replaced', 'removed', 'scrapped', 'retired') ORDER BY id LIMIT 1", (a["id"], part_type))
    serial = (part_serial or "").strip().upper() or None
    A.replace_part(a["id"], serial, part_type, old_part_id=old["id"] if old else None, source="oem_rma",
                   warranty_rule="parent", ticket_id=r["ticket_id"], actor=actor,
                   note=f"Replaced by {get_vendor(r['vendor_id'])['name']} on {r['number']}")
    words = f"{PART_NAMES[part_type]} replaced inside your {('device')} - serial {a['serial']} unchanged" + (
        f" (new {PART_NAMES[part_type]} {serial})" if serial else "")
    set_status(rid, "repaired", note or words, actor)
    event(rid, None, f"Part replaced: {PART_NAMES[part_type]}" + (f" {serial}" if serial else ""), actor)
    return f"{PART_NAMES[part_type].capitalize()} replaced, unit serial unchanged"
