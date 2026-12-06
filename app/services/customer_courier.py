"""The customer sends the item themselves and tells us the docket (AWB) number.

Flow (the shop's own process):
  1. Complaint on WhatsApp / Telegram / any channel -> ticket. The reply says where to send the item and how to send
     the docket number back.
  2. Customer couriers it to the shop - or, for a brand item, directly to the brand's service centre (OEM).
  3. Customer sends "DOCKET 1234567890" (add "OEM" when sent to the brand). The app detects the courier and tracks it.
  4. Delivered at the shop -> ticket "Received"; delivered at the OEM -> RMA "Received by vendor". The customer, the
     assigned engineer and the owner are told.
  5. Shop or OEM repairs (same serial) or replaces (new serial, warranty by the chosen rule).
  6. Courier back to the customer is tracked; on delivery the customer, engineer and owner are told.
"""
import re

from ..db import all_, one
from . import assets as A
from . import notify
from . import shipping as S
from . import tickets as T
from . import vendor_rma as V

OEM_WORDS = re.compile(r"\b(oem|brand|service\s*cent(er|re)|company|direct(ly)?|asc)\b", re.I)
DOCKET_RE = re.compile(r"\b(?=[A-Z0-9-]*\d)([A-Z0-9][A-Z0-9-]{5,24})\b", re.I)
KEYWORDS = re.compile(r"^\s*(docket|awb|courier|tracking|consignment|pod)\b", re.I)
SKIP_TOKENS = {"DOCKET", "AWB", "COURIER", "TRACKING", "OEM", "BRAND", "NUMBER", "NO", "CONSIGNMENT"}


def looks_like_docket(text):
    return bool(KEYWORDS.match(text or ""))


def parse(text):
    """-> (awb, to_oem). The ticket number, if any, is not taken as the docket."""
    clean = re.sub(r"\bTKT-?\s?\d{1,6}\b", " ", text or "", flags=re.I)
    clean = KEYWORDS.sub(" ", clean)
    awb = None
    for m in DOCKET_RE.finditer(clean):
        tok = m.group(1).replace("-", "").upper()
        if tok not in SKIP_TOKENS and sum(ch.isdigit() for ch in tok) >= 5:
            awb = tok
            break
    return awb, bool(OEM_WORDS.search(text or ""))


def can_go_direct(asset):
    """A brand item (not one we assembled - those have their parts recorded) may go straight to the brand."""
    return bool(asset) and not asset["parent_asset_id"] and not A.components(asset["id"])


def brand_vendor(asset):
    """The brand's service centre for this item - found among the vendors, or added as a new vendor to fill in."""
    p = A.get_product(asset["product_id"]) if asset and asset["product_id"] else None
    brand = (p["brand"] if p else "Brand").strip()
    v = one("SELECT * FROM vendors WHERE kind = 'brand_service' AND lower(name) LIKE ? ORDER BY id",
            (f"%{brand.lower()}%",))
    if v:
        return v
    vid = V.save_vendor(f"{brand} Service Centre", "brand_service", sla_days=10,
                        notes="Added automatically when a customer sent an item directly - please add contact details")
    return V.get_vendor(vid)


def instructions(t):
    """Text added to the ticket reply: where to send the item and how to send the docket number back."""
    from ..branding import company_name
    from ..branding import get as brand

    addr = (brand().get("company_address") or "").strip()
    asset = A.get_asset(t["asset_id"]) if t["asset_id"] else None
    text = (f"\nPlease courier it to: {company_name()}{', ' + addr if addr else ''}."
            f"\nThen send the docket number here, for example: DOCKET 1234567890 {t['number']}")
    if can_go_direct(asset):
        text += ("\nIt is a brand product: you may also send it directly to the brand's service centre - then send "
                 f"DOCKET 1234567890 OEM {t['number']}")
    return text


def _pick_ticket(customer, text):
    m = re.search(r"\bTKT-?\s?(\d{1,6})\b", text or "", re.I)
    if m:
        t = one("SELECT * FROM tickets WHERE number = ? AND customer_id = ?", (f"TKT-{int(m.group(1)):05d}", customer["id"]))
        return t, None
    rows = all_("SELECT * FROM tickets WHERE customer_id = ? AND status IN ('new', 'pickup_scheduled', 'diagnosed',"
                " 'received', 'approved', 'awaiting_approval') ORDER BY id DESC", (customer["id"],))
    if len(rows) == 1:
        return rows[0], None
    if not rows:
        return None, ("We could not find an open ticket for you. Please tell us the problem first, "
                      "then send the docket number.")
    listing = ", ".join(r["number"] for r in rows[:6])
    return None, (f"You have more than one open ticket ({listing}). Please send it again with the ticket number, "
                  f"e.g. DOCKET 1234567890 {rows[0]['number']}")


def handle(ctx):
    """Intake handler for 'DOCKET ...' messages."""
    c = ctx["customer"]
    if not c:
        return {"reply": "We could not find your account for this number. "
                         "Please send your complaint first, then the docket number."}
    awb, to_oem = parse(ctx["text"])
    if not awb:
        return {"reply": "Please send the docket number like this: DOCKET 1234567890 (add OEM if you sent it to the brand's "
                         "service centre).", "customer_id": c["id"]}
    t, problem = _pick_ticket(c, ctx["text"])
    if not t:
        return {"reply": problem, "customer_id": c["id"]}
    if one("SELECT id FROM shipments WHERE awb = ? AND (ticket_id = ? OR vendor_rma_id IN"
           " (SELECT id FROM vendor_rmas WHERE ticket_id = ?))", (awb, t["id"], t["id"])):
        return {"reply": f"Docket {awb} is already being tracked for {t['number']}.", "ticket_id": t["id"],
                "customer_id": c["id"]}
    courier = S.courier_name(S.detect_courier(awb)[0])
    asset = A.get_asset(t["asset_id"]) if t["asset_id"] else None
    if to_oem:
        if not can_go_direct(asset):
            return {"reply": f"{t['number']}: this item is serviced by our shop - please send it to us and send the "
                             "docket number without 'OEM'.", "ticket_id": t["id"], "customer_id": c["id"]}
        r = one("SELECT * FROM vendor_rmas WHERE ticket_id = ? AND status NOT IN ('closed') ORDER BY id DESC", (t["id"],))
        if not r:
            v = brand_vendor(asset)
            rid = V.create(asset["id"], v["id"], t["id"], t["subject"], route="direct", actor="customer",
                           customer_message=False)
        else:
            rid, v = r["id"], V.get_vendor(r["vendor_id"])
        V.add_shipment(rid, "customer_to_vendor", awb, None, "customer")
        _mark_sent_by_customer(awb)
        _staff_tell(t, "customer_docket", {"awb": awb, "courier": courier, "to": v["name"]})
        return {"reply": f"Thank you. We are tracking docket {awb} ({courier}) to {v['name']} for {t['number']}. "
                         f"We will follow up with them and keep you updated here. Track: {S.track_url(awb)}",
                "ticket_id": t["id"], "customer_id": c["id"], "intent": "docket"}
    S.create(t["id"], "pickup", awb, None, actor="customer")
    _mark_sent_by_customer(awb)
    if t["status"] == "new":
        T.set_status(t["id"], "in_transit", f"Customer sent it by {courier}, docket {awb}", "customer")
    _staff_tell(t, "customer_docket", {"awb": awb, "courier": courier, "to": "our shop"})
    return {"reply": f"Thank you. We are tracking docket {awb} ({courier}) for {t['number']} and will tell you when it "
                     f"reaches us. Track: {S.track_url(awb)}", "ticket_id": t["id"], "customer_id": c["id"],
            "intent": "docket"}


def _mark_sent_by_customer(awb):
    from ..db import run

    run("UPDATE shipments SET sent_by = 'customer' WHERE awb = ? AND sent_by IS NULL", (awb,))


def _staff_tell(t, event, extra):
    notify.staff_event(event, T.context(T.get(t["id"]), **extra), t["id"], dedupe_key=f"{event}:{t['id']}:{extra.get('awb')}")
