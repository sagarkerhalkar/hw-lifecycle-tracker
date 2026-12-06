"""Shipments and courier tracking - including couriers that give you no API.

Order of tracking sources for each shipment:
  1. courier webhook / API push  (POST /webhooks/courier)
  2. multi-carrier tracking API by AWB (AfterShip or TrackCourier.io, if a key is configured)
  3. delivery-partner update link  (/u/<token>, no login, works from any phone)
  4. customer confirmation over WhatsApp / Telegram ("YES" / "NO")
All sources are normalised to the same statuses, and the same alerts fire.
"""
import re
import secrets
from datetime import timedelta

import requests
from flask import current_app

from ..db import all_, one, run
from ..util import now, now_s, parse_dt, today
from . import notify
from . import tickets as T

STATUSES = {
    "booked": "Booked",
    "picked_up": "Picked up",
    "in_transit": "In transit",
    "out_for_delivery": "Out for delivery",
    "delivered": "Delivered",
    "failed_attempt": "Delivery attempt failed",
    "rto": "Returning to sender (RTO)",
    "exception": "Exception - needs attention",
}
FINAL = {"delivered", "rto"}

# name, AWB pattern (heuristic - several Indian couriers share digit-only formats),
# receipt keywords, AfterShip slug, TrackCourier.io slug
COURIERS = {
    "indiapost": ("India Post", r"^[A-Z]{2}\d{9}IN$", ["INDIA POST", "SPEED POST"], "india-post", "indiapost"),
    "dtdc": ("DTDC", r"^[DEVWIZ]\d{8,10}$", ["DTDC"], "dtdc", "dtdc"),
    "professional": ("The Professional Couriers", r"^[A-Z]{3}\d{6,10}$", ["PROFESSIONAL COURIER", "TPC"],
                     "professional-couriers", "professional"),
    "bluedart": ("Blue Dart", r"^\d{8,11}$", ["BLUE DART", "BLUEDART"], "bluedart", "bluedart"),
    "delhivery": ("Delhivery", r"^\d{12,15}$", ["DELHIVERY"], "delhivery", "delhivery"),
    "xpressbees": ("XpressBees", r"^\d{12,16}$", ["XPRESSBEES", "XPRESS BEES"], "xpressbees", "xpressbees"),
    "stcourier": ("ST Courier", r"^\d{11}$", ["ST COURIER"], "st-courier", "stcourier"),
    "anjani": ("Shree Anjani", r"^\d{10}$", ["ANJANI"], None, "anjani"),
    "other": ("Other / local courier", r"^[A-Z0-9-]{6,25}$", [], None, None),
}

AFTERSHIP_TAGS = {
    "Pending": "booked", "InfoReceived": "booked", "InTransit": "in_transit", "OutForDelivery": "out_for_delivery",
    "AvailableForPickup": "out_for_delivery", "AttemptFail": "failed_attempt", "Delivered": "delivered",
    "Exception": "exception", "Expired": "exception",
}


def courier_name(slug):
    return COURIERS.get(slug, (slug or "Unknown",))[0]


def detect_courier(awb, text_hint=None):
    """Candidate couriers for an AWB, best first. A receipt text hint (OCR) wins over the format."""
    awb = (awb or "").strip().upper()
    if text_hint:
        hint = text_hint.upper()
        for slug, (_, _, words, _, _) in COURIERS.items():
            if any(w in hint for w in words):
                return [slug]
    return [slug for slug, (_, pattern, *_rest) in COURIERS.items()
            if slug != "other" and re.match(pattern, awb)] or ["other"]


def normalise_text(text):
    t = (text or "").lower()
    rules = [
        (("undelivered", "not delivered", "attempt", "failed", "consignee not available", "door locked"), "failed_attempt"),
        (("rto", "return to origin", "returned to", "return initiated"), "rto"),
        (("out for delivery", "ofd", "out-for-delivery"), "out_for_delivery"),
        (("delivered",), "delivered"),
        (("picked", "pickup done", "pickup completed", "collected"), "picked_up"),
        (("transit", "arrived", "departed", "dispatched", "reached", "forwarded", "connected", "bagged"), "in_transit"),
        (("exception", "lost", "damaged", "held", "on hold", "misroute"), "exception"),
        (("booked", "manifest", "info received", "pending", "soft data", "created"), "booked"),
    ]
    for words, status in rules:
        if any(w in t for w in words):
            return status
    return None


# ---------- create & update ----------

def create(ticket_id, direction, awb, courier=None, expected_date=None, actor="staff", tracking_source="auto"):
    awb = re.sub(r"\s+", "", awb or "").upper()
    if not awb:
        raise ValueError("AWB / docket number is required")
    courier = courier or detect_courier(awb)[0]
    sid = run(
        "INSERT INTO shipments(ticket_id, direction, courier, awb, expected_date, tracking_source, update_token,"
        " last_event, last_event_at, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (ticket_id, direction, courier, awb, expected_date, tracking_source, secrets.token_urlsafe(12),
         "Booked", now_s(), now_s()),
    )
    run("INSERT INTO shipment_events(shipment_id, status, description, event_time, source, created_at)"
        " VALUES(?,?,?,?,?,?)", (sid, "booked", f"AWB registered by {actor}", now_s(), actor, now_s()))
    if ticket_id:
        t = T.get(ticket_id)
        ctx = T.context(t, courier=courier_name(courier), awb=awb, track_url=track_url(awb))
        if direction == "pickup" and t["status"] == "new":
            T.set_status(ticket_id, "pickup_scheduled", f"Pickup AWB {awb} ({courier_name(courier)})", actor)
            notify.customer_event(t["customer_id"], "pickup_scheduled", ctx, ticket_id, dedupe_key=f"pk:{sid}")
        elif direction == "return" and t["status"] in ("repaired", "replaced", "declined"):
            T.set_status(ticket_id, "return_shipped", f"Return AWB {awb} ({courier_name(courier)})", actor)
            notify.customer_event(t["customer_id"], "shipment_update",
                                  dict(ctx, direction="return", status_label="dispatched",
                                       detail=f"Track live: {track_url(awb)}"), ticket_id, dedupe_key=f"rt:{sid}")
        else:
            T.add_note(ticket_id, f"{direction} shipment AWB {awb} ({courier_name(courier)}) added", actor)
    return sid


def track_url(awb):
    return f"{current_app.config['BASE_URL'].rstrip('/')}/track/{awb}"


def get(sid):
    return one("SELECT * FROM shipments WHERE id = ?", (sid,))


def record_event(sid, status, description=None, location=None, event_time=None, source="manual"):
    """Add a tracking event; on a status change, move the ticket along and notify people."""
    s = get(sid)
    if not s or status not in STATUSES:
        return False
    event_time = event_time or now_s()
    if one("SELECT id FROM shipment_events WHERE shipment_id = ? AND status = ? AND event_time = ?",
           (sid, status, event_time)):
        return False
    run("INSERT INTO shipment_events(shipment_id, status, description, location, event_time, source, created_at)"
        " VALUES(?,?,?,?,?,?,?)", (sid, status, description, location, event_time, source, now_s()))
    changed = status != s["status"]
    run("UPDATE shipments SET status = ?, last_event = ?, last_event_at = ?, delivered_at = ? WHERE id = ?",
        (status, description or STATUSES[status], event_time,
         event_time if status == "delivered" else s["delivered_at"], sid))
    if changed and (s["ticket_id"] or s["vendor_rma_id"]):
        _on_status_change(get(sid), status, description)
    return changed


def _try_status(ticket_id, new_status, note):
    try:
        T.set_status(ticket_id, new_status, note, actor="tracking")
    except ValueError:
        pass


def _on_status_change(s, status, description):
    if s["vendor_rma_id"]:
        from . import vendor_rma

        vendor_rma.on_shipment(s, status)
        if s["direction"] in ("customer_to_vendor", "vendor_to_customer") and status in (
                "picked_up", "in_transit", "out_for_delivery", "failed_attempt", "rto"):
            r = vendor_rma.get(s["vendor_rma_id"])
            if r["ticket_id"]:  # the customer's own parcel: live updates, as for parcels to and from our shop
                tk = T.get(r["ticket_id"])
                notify.customer_event(tk["customer_id"], "shipment_update", T.context(
                    tk, awb=s["awb"], courier=courier_name(s["courier"]), status_label=STATUSES[status],
                    direction="to the service centre" if s["direction"] == "customer_to_vendor" else "return",
                    detail=description or "", track_url=track_url(s["awb"])), tk["id"],
                    dedupe_key=f"sh:{s['id']}:{status}")
        if status in ("failed_attempt", "rto", "exception"):
            notify.team_event("delivery_failed", {"awb": s["awb"], "courier": courier_name(s["courier"]),
                                                  "ticket": "vendor RMA", "status_label": STATUSES[status]},
                              s["ticket_id"], dedupe_key=f"df:{s['id']}:{status}")
        return  # vendor-side movements are internal - the customer gets plain updates from the RMA instead
    t = T.get(s["ticket_id"])
    ctx = T.context(t, awb=s["awb"], courier=courier_name(s["courier"]), direction=s["direction"],
                    status_label=STATUSES[status], detail=description or "", track_url=track_url(s["awb"]))
    if s["direction"] == "pickup":
        if status in ("picked_up", "in_transit") and t["status"] == "pickup_scheduled":
            _try_status(t["id"], "in_transit", f"Courier: {STATUSES[status]}")
        if status == "delivered" and t["status"] in ("new", "pickup_scheduled", "in_transit"):
            _try_status(t["id"], "received", "Delivered at our shop (courier scan)")
            notify.staff_event("arrived_at_shop", T.context(T.get(t["id"]), awb=s["awb"]), t["id"],
                               dedupe_key=f"atshop:{s['id']}")
            return
    if s["direction"] == "return" and status == "delivered":
        _try_status(t["id"], "delivered", "Delivered to customer (courier scan)")
        set_delivery_confirmation(t, s)
        notify.staff_event("delivered_back", T.context(T.get(t["id"]), awb=s["awb"]), t["id"],
                           dedupe_key=f"dback:{s['id']}")
        return
    if status in ("picked_up", "out_for_delivery", "failed_attempt", "rto"):
        notify.customer_event(t["customer_id"], "shipment_update", ctx, t["id"], dedupe_key=f"sh:{s['id']}:{status}")
    if status in ("failed_attempt", "rto", "exception"):
        notify.team_event("delivery_failed", ctx, t["id"], dedupe_key=f"df:{s['id']}:{status}")


def set_delivery_confirmation(t, s):
    """Ask the customer to confirm receipt; their YES / NO comes back through the intake bot."""
    from . import intake

    intake.expect_reply(t["customer_id"], "confirm_delivery", {"shipment_id": s["id"], "ticket_id": t["id"]})


# ---------- automatic tracking providers ----------

def _aftership(s):
    key = current_app.config["AFTERSHIP_API_KEY"]
    slug = COURIERS.get(s["courier"], (None, None, None, None, None))[3]
    if not key:
        return None
    base = "https://api.aftership.com/tracking/2024-04/trackings"
    headers = {"as-api-key": key, "Content-Type": "application/json"}
    r = requests.get(base, params={"tracking_numbers": s["awb"]}, headers=headers, timeout=20)
    trackings = (r.json().get("data") or {}).get("trackings") if r.ok else None
    if not trackings:
        body = {"tracking_number": s["awb"]}
        if slug:
            body["slug"] = slug
        requests.post(base, json=body, headers=headers, timeout=20)  # registered; results arrive on next poll
        return []
    events = []
    for cp in trackings[0].get("checkpoints") or []:
        status = AFTERSHIP_TAGS.get(cp.get("tag")) or normalise_text(cp.get("message"))
        if status:
            events.append((status, cp.get("message"), cp.get("location") or cp.get("city"),
                           (cp.get("checkpoint_time") or "")[:19].replace("T", " ") or None))
    return events


def _trackcourier(s):
    key = current_app.config["TRACKCOURIER_API_KEY"]
    slug = COURIERS.get(s["courier"], (None, None, None, None, None))[4]
    if not key or not slug:
        return None
    r = requests.get("https://api.trackcourier.io/v1/track", params={"courier": slug, "tracking_number": s["awb"]},
                     headers={"X-API-Key": key}, timeout=20)
    if not r.ok:
        return []
    data = r.json().get("data") or {}
    events = []
    for ev in data.get("events") or data.get("checkpoints") or []:
        text = ev.get("description") or ev.get("status") or ev.get("message")
        status = normalise_text(ev.get("status")) or normalise_text(text)
        if status:
            events.append((status, text, ev.get("location"), (ev.get("time") or ev.get("date") or "")[:19] or None))
    if not events and data.get("status"):
        status = normalise_text(str(data["status"]).replace("_", " "))
        if status:
            events.append((status, str(data["status"]), None, None))
    return events


PROVIDERS = [("aftership", _aftership), ("trackcourier", _trackcourier)]


def refresh(sid):
    """Ask the configured providers for news on one shipment. Returns number of new events."""
    s = get(sid)
    run("UPDATE shipments SET last_checked_at = ? WHERE id = ?", (now_s(), sid))
    added = 0
    for name, fn in PROVIDERS:
        try:
            events = fn(s)
        except Exception:  # provider down - try the next one, alerts still run on timestamps
            continue
        if events is None:
            continue
        for status, text, loc, at in sorted(events, key=lambda e: e[3] or ""):
            if record_event(sid, status, text, loc, at, source=name):
                added += 1
        if events:
            break
    return added


def due_for_refresh():
    rows = all_("SELECT * FROM shipments WHERE status NOT IN ('delivered', 'rto')")
    due = []
    for s in rows:
        gap = timedelta(hours=1 if s["status"] == "out_for_delivery" else 3)
        last = parse_dt(s["last_checked_at"])
        if not last or now() - last >= gap:
            due.append(s)
    return due


def check_alerts():
    """Stuck / not-found / delayed rules. Safe to run repeatedly - alerts are de-duplicated."""
    cfg = current_app.config
    fired = []
    for s in all_("SELECT * FROM shipments WHERE status NOT IN ('delivered', 'rto')"):
        t = T.get(s["ticket_id"]) if s["ticket_id"] else None
        if not t and s["vendor_rma_id"]:
            rr = one("SELECT ticket_id FROM vendor_rmas WHERE id = ?", (s["vendor_rma_id"],))
            t = T.get(rr["ticket_id"]) if rr and rr["ticket_id"] else None
        base = T.context(t) if t else {"ticket": "-", "customer": "-"}
        tid = t["id"] if t else None
        if s["vendor_rma_id"] and s["direction"] not in ("customer_to_vendor", "vendor_to_customer"):
            t = None  # shop <-> vendor parcels: staff alerts only; the customer gets plain updates from the RMA
        ctx = dict(base, awb=s["awb"], courier=courier_name(s["courier"]), last_event=s["last_event"] or "-",
                   expected=s["expected_date"] or "-")
        created = parse_dt(s["created_at"])
        last = parse_dt(s["last_event_at"]) or created
        only_booked = not one("SELECT id FROM shipment_events WHERE shipment_id = ? AND status != 'booked'", (s["id"],))
        hours_since_created = (now() - created).total_seconds() / 3600
        hours_quiet = (now() - last).total_seconds() / 3600

        if only_booked and hours_since_created >= cfg["AWB_NOT_FOUND_HOURS"] and s["tracking_source"] != "manual":
            if notify.staff_event("awb_not_found", dict(ctx, hours=int(hours_since_created)), tid,
                                 dedupe_key=f"nf:{s['id']}"):
                fired.append(("awb_not_found", s["awb"]))
        if not only_booked and hours_quiet >= cfg["STUCK_HOURS_TEAM"]:
            if notify.staff_event("shipment_stuck", dict(ctx, hours=int(hours_quiet)), tid,
                                 dedupe_key=f"stuck:{s['id']}:{s['last_event_at']}"):
                fired.append(("shipment_stuck", s["awb"]))
        if not only_booked and hours_quiet >= cfg["STUCK_HOURS_CUSTOMER"] and t:
            if notify.customer_event(t["customer_id"], "shipment_delayed", ctx, t["id"],
                                     dedupe_key=f"stuck-c:{s['id']}:{s['last_event_at']}"):
                fired.append(("customer_delay_notice", s["awb"]))
        if s["expected_date"] and today().isoformat() > s["expected_date"]:
            if notify.staff_event("shipment_delayed", ctx, tid, dedupe_key=f"late:{s['id']}"):
                fired.append(("shipment_delayed", s["awb"]))
                if t:
                    notify.customer_event(t["customer_id"], "shipment_delayed", ctx, t["id"],
                                          dedupe_key=f"late-c:{s['id']}")
    return fired


# ---------- receipt photo -> AWB ----------

def read_receipt(image_bytes):
    """OCR a courier receipt / POD photo. Needs Tesseract (optional); returns awb candidates + courier guess."""
    try:
        import io

        import pytesseract
        from PIL import Image

        text = pytesseract.image_to_string(Image.open(io.BytesIO(image_bytes)))
    except Exception as exc:
        return {"text": "", "awb_candidates": [], "courier": None, "error": f"OCR unavailable: {exc}"}
    return parse_receipt_text(text)


def parse_receipt_text(text):
    upper = (text or "").upper()
    courier = None
    for slug, (_, _, words, _, _) in COURIERS.items():
        if any(w in upper for w in words):
            courier = slug
            break
    candidates = []
    # Prefer numbers printed next to an AWB / docket / consignment label.
    for m in re.finditer(r"(?:AWB|WAYBILL|DOCKET|CONSIGNMENT|CN|TRACKING)\s*(?:NO|NUMBER|#)?[\s.:#-]*([A-Z0-9]{8,20})", upper):
        candidates.append(m.group(1))
    for tok in re.findall(r"\b[A-Z]{0,3}\d{8,15}[A-Z]{0,2}\b", upper):
        if tok not in candidates:
            candidates.append(tok)
    if courier is None and candidates:
        courier = detect_courier(candidates[0])[0]
    return {"text": text, "awb_candidates": candidates[:5], "courier": courier, "error": None}
