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


def _brand(asset):
    p = A.get_product(asset["product_id"]) if asset and asset["product_id"] else None
    return (p["brand"] if p else "Brand").strip()


def brand_vendor(asset, customer=None):
    """The brand's service centre nearest the customer - or a new vendor entry to fill in if none is listed."""
    brand = _brand(asset)
    v = V.nearest_centre(brand, customer)
    if v:
        return v
    vid = V.save_vendor(f"{brand} Service Centre", "brand_service", sla_days=10, brands=brand,
                        notes="Added automatically when a customer sent an item directly - please add contact details")
    return V.get_vendor(vid)


def oem_cover(asset):
    return bool(asset) and A.coverage_on(asset["id"]) in ("oem", "extended") and can_go_direct(asset)


def shop_address():
    from ..branding import company_name
    from ..branding import get as brand

    addr = (brand().get("company_address") or "").strip()
    return f"{company_name()}{', ' + addr if addr else ''}"


def centre_line(v):
    addr = v["address"] or ""
    bits = [v["name"], addr] + [x for x in (v["city"], v["pincode"]) if x and x not in addr]
    if v["phone"]:
        bits.append("Ph " + v["phone"])
    return ", ".join(b for b in bits if b)


def instructions(t):
    """Text added to the ticket reply - where to send the item depends on who covers it:
    manufacturer warranty on a brand item -> the brand's nearest service centre;
    shop warranty / AMC -> our shop;
    not covered -> estimate and payment first, then our shop."""
    asset = A.get_asset(t["asset_id"]) if t["asset_id"] else None
    c = A.get_customer(t["customer_id"]) if t["customer_id"] else None
    shop = (f"\nPlease courier it to: {shop_address()}."
            f"\nThen send the docket number here, for example: DOCKET 1234567890 {t['number']}")
    if oem_cover(asset):
        brand = _brand(asset)
        v = V.nearest_centre(brand, c)
        if v:
            return (f"\nIt is under {brand} warranty. Please courier it to your nearest {brand} service centre:\n"
                    f"{centre_line(v)}\nThen send the docket number here: DOCKET 1234567890 OEM {t['number']}\n"
                    "We will follow up with them and keep you updated.")
        notify.team_event("no_service_centre", {"brand": brand, "ticket": t["number"],
                                                "city": (c["city"] or c["pincode"] or c["address"] or "-") if c else "-"},
                          t["id"], dedupe_key=f"nosc:{t['id']}")
        return (f"\nIt is under {brand} warranty. We will send you the address of your nearest {brand} service "
                "centre shortly. You may also send it to us:" + shop)
    if asset and A.coverage_on(asset["id"]) == "chargeable":
        return ("\nThis item is no longer under warranty, so the repair is chargeable. We will send you an estimate "
                "and a payment link; after payment please courier it to us." + shop.replace("Please courier it to",
                                                                                           "Address"))
    if can_go_direct(asset):
        return shop + ("\nIt is a brand product: if you send it to the brand's service centre instead, send "
                       f"DOCKET 1234567890 OEM {t['number']}")
    return shop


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
            v = brand_vendor(asset, c)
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
    if t["status"] in ("new", "approved"):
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
