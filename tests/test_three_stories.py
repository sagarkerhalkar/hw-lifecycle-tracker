"""The owner's three stories, end to end (docs/TESTING.md, Part B2).

1 Sagar: Dell laptop under OEM warranty -> nearest Dell service centre -> OEM replaces the RAM (or the laptop) ->
  back to Sagar; every courier leg followed and shared live with the shop and the customer.
2 Sagar: Samsung SSD out of warranty -> estimate, payment link, payment -> couriered to the shop -> data recovered /
  repaired -> back to Sagar.
3 Ravi: assembled CPU under the shop's own warranty -> to the shop -> shop repairs what it can, the HDD goes to the
  shop's HDD vendor and comes back replaced -> back to Ravi. His LG monitor (OEM) goes to the nearest LG centre.
"""
import hashlib
import hmac
import json

import pytest

from app.db import all_, commit, one, set_setting
from app.services import assets as A
from app.services import intake, payments
from app.services import shipping as S
from app.services import tickets as T
from app.services import users as U
from app.services import vendor_portal as VP
from app.services import vendor_rma as V
from app.services import workshop as W

SAGAR, RAVI = "919890011223", "919867055443"


@pytest.fixture
def shop(app):
    from app.seed import _three_stories
    from app.util import today

    U.ensure_owner()
    U.update(U.by_name("admin")["id"], email="owner@shop.example")
    U.create("amit", "amit12", "service", "Amit", phone="9811111111")
    _three_stories(today())
    commit()


def say(phone, text):
    return intake.process({"channel": "whatsapp", "address": phone, "text": text})


def scan(awb, status, text="scan"):
    s = one("SELECT * FROM shipments WHERE awb = ?", (awb,))
    S.record_event(s["id"], status, text)


def customer_msgs(event):
    return all_("SELECT * FROM notifications WHERE audience = 'customer' AND event = ?", (event,))


def staff_msgs(event):
    return all_("SELECT * FROM notifications WHERE audience = 'staff' AND event = ?", (event,))


def test_story1_laptop_to_nearest_oem_part_replaced(app, shop):
    r = say(SAGAR, "DLINSP3530S1 laptop not booting")
    tid = r["ticket_id"]
    assert "nearest Dell service centre" in r["reply"] and "Dell Service Centre Pune" in r["reply"]
    assert "Mumbai" not in r["reply"]  # Sagar is in Pune
    W.assign(tid, "amit")
    r = say(SAGAR, f"DOCKET 7788990011 OEM {T.get(tid)['number']}")
    rma = one("SELECT * FROM vendor_rmas WHERE ticket_id = ?", (tid,))
    assert V.get_vendor(rma["vendor_id"])["name"] == "Dell Service Centre Pune" and rma["route"] == "direct"
    # live courier updates go to Sagar for his own parcel
    scan("7788990011", "picked_up")
    scan("7788990011", "in_transit", "Pune hub")
    ups = customer_msgs("shipment_update")
    assert len(ups) == 2 and "to the service centre" in ups[0]["body"] and "Track:" in ups[0]["body"]
    scan("7788990011", "delivered")
    assert V.get(rma["id"])["status"] == "at_vendor"
    assert customer_msgs("arrived_at_oem") and len(staff_msgs("arrived_at_oem")) == 2  # amit + owner
    # Dell replaces the RAM inside the laptop: laptop keeps its serial and warranty
    dell = V.get_vendor(rma["vendor_id"])
    VP.act(dell, rma["id"], "part_replaced", {"part_type": "ram", "part_serial": "DELLRAM8G01"})
    lap = A.get_asset_by_serial("DLINSP3530S1")
    assert lap["status"] != "replaced" and A.get_asset_by_serial("DELLRAM8G01")["parent_asset_id"] == lap["id"]
    assert V.get(rma["id"])["status"] == "repaired"
    upd = customer_msgs("vendor_update")[-1]["body"]
    assert "RAM replaced" in upd and "serial DLINSP3530S1 unchanged" in upd
    VP.act(dell, rma["id"], "ship_back", {"awb": "6655443322", "courier": "bluedart"})
    scan("6655443322", "out_for_delivery")
    assert any("out for delivery" in m["body"].lower() for m in customer_msgs("shipment_update"))
    scan("6655443322", "delivered")
    assert T.get(tid)["status"] == "delivered"
    assert "manufacturer warranty until" in customer_msgs("delivered")[-1]["body"]
    assert len(staff_msgs("delivered_back")) == 2
    from app.services import service_history as SH

    hist = SH.history(lap["id"])
    assert hist and any("RAM" in (h.get("work") or "") or "RAM" in str(h) for h in hist)


def test_story1b_oem_replaces_the_whole_laptop(app, shop):
    tid = say(SAGAR, "DLINSP3530S1 screen broken from inside")["ticket_id"]
    say(SAGAR, f"DOCKET 1112223334 OEM {T.get(tid)['number']}")
    rma = one("SELECT * FROM vendor_rmas WHERE ticket_id = ?", (tid,))
    scan("1112223334", "delivered")
    dell = V.get_vendor(rma["vendor_id"])
    VP.act(dell, rma["id"], "replaced", {"replacement_serial": "DLNEWLAP99", "replacement_warranty": "carry"})
    VP.act(dell, rma["id"], "ship_back", {"awb": "5554443332"})
    scan("5554443332", "delivered")
    new = A.get_asset_by_serial("DLNEWLAP99")
    old = A.get_asset_by_serial("DLINSP3530S1")
    assert old["status"] == "replaced" and new["customer_id"] == old["customer_id"]
    assert A.warranty_end_date(new["id"]) == A.warranty_end_date(old["id"])  # remaining warranty carried over


def test_story2_ssd_out_of_warranty_pay_then_repair(app, shop, monkeypatch):
    r = say(SAGAR, "S6PNNS0T1TB001 SSD not detected, need my data back")
    tid = r["ticket_id"]
    assert "no longer under warranty" in r["reply"] and "payment link" in r["reply"]
    assert T.get(tid)["coverage"] == "chargeable"
    # estimate before the item is sent, approval on WhatsApp -> invoice + payment link at once
    T.set_status(tid, "awaiting_approval", "Data recovery and repair", "amit", quote_amount=2360)
    num = T.get(tid)["number"]
    say(SAGAR, f"APPROVE {num}")
    inv = one("SELECT * FROM invoices WHERE ticket_id = ?", (tid,))
    assert inv and round(inv["total"]) == 2360
    pay = customer_msgs("pay_request")[-1]["body"]
    assert "Please pay" in pay and f"/invoice/{inv['id']}" in pay  # portal page with UPI / gateway
    # Razorpay: link created by the API, payment confirmed by the signed webhook
    app.config.update(RAZORPAY_KEY_ID="rzp_test", RAZORPAY_KEY_SECRET="s", RAZORPAY_WEBHOOK_SECRET="whsec")

    class Resp:
        status_code = 200

        def json(self):
            return {"id": "plink_1", "short_url": "https://rzp.io/i/abc"}

    class Http:
        def post(self, *a, **k):
            assert k["json"]["amount"] == 236000 and k["json"]["reference_id"] == inv["number"]
            return Resp()

    assert payments.gateway_link(inv, http=Http()) == "https://rzp.io/i/abc"
    body = json.dumps({"event": "payment_link.paid", "payload": {
        "payment_link": {"entity": {"id": "plink_1", "reference_id": inv["number"]}},
        "payment": {"entity": {"id": "pay_XYZ", "amount": 236000}}}}).encode()
    sig = hmac.new(b"whsec", body, hashlib.sha256).hexdigest()
    assert payments.razorpay_webhook(body, "bad") == "bad signature"
    assert payments.razorpay_webhook(body, sig) == "recorded"
    assert payments.razorpay_webhook(body, sig) == "already recorded"
    got = customer_msgs("payment_received")[-1]["body"]
    assert "Next: please courier" in got and "Laxmi Road" in got
    # Sagar couriers the SSD to the shop
    say(SAGAR, f"DOCKET 3344556677 {num}")
    assert T.get(tid)["status"] == "in_transit"
    scan("3344556677", "delivered")
    assert T.get(tid)["status"] == "received"
    T.set_status(tid, "diagnosed", "Controller fault, data recovered to a new drive", "amit")
    T.set_status(tid, "repaired", None, "amit")
    S.create(tid, "return", "D99887766", "dtdc", actor="amit")
    scan("D99887766", "delivered")
    assert T.get(tid)["status"] == "delivered"
    assert "not covered" in customer_msgs("delivered")[-1]["body"]


def test_story3_assembled_cpu_shop_and_part_vendors(app, shop, staff):
    r = say(RAVI, "ASMRAVI0001 PC restarting, hard disk making noise")
    tid = r["ticket_id"]
    assert "shop warranty until" in r["reply"] and "Laxmi Road" in r["reply"] and "OEM" not in r["reply"]
    W.assign(tid, "amit")
    say(RAVI, f"DOCKET 2233445566 {T.get(tid)['number']}")
    scan("2233445566", "delivered")
    assert T.get(tid)["status"] == "received"
    T.set_status(tid, "diagnosed", "HDD failing, SMPS unstable; SSD and board fine", "amit")
    pc = A.get_asset_by_serial("ASMRAVI0001")
    hdd = A.get_asset_by_serial("ZFL2TBR01")
    psu = A.get_asset_by_serial("ANTVP550R01")
    # the ticket page suggests the right vendor for each part
    assert V.vendor_for_part("hdd")["name"] == "Rashi Peripherals - HDD RMA"
    assert V.vendor_for_part("psu")["name"] == "Supertron - SMPS service"
    page = staff.get(f"/tickets/{tid}").data
    assert b"Rashi Peripherals" in page
    r_hdd = V.create(hdd["id"], V.vendor_for_part("hdd")["id"], tid, "Clicking noise", vendor_rma_no="RASHI-77")
    r_psu = V.create(psu["id"], V.vendor_for_part("psu")["id"], tid, "Unstable 12V", vendor_rma_no="SUP-12")
    V.record_consent(r_hdd, "wipe_ok")  # a hard disk holds data: Ravi agreed
    V.add_shipment(r_hdd, "to_oem", "R10000001", "dtdc")
    V.add_shipment(r_psu, "to_oem", "S30000003", "dtdc")
    assert T.get(tid)["status"] == "sent_to_oem"
    scan("R10000001", "delivered")
    scan("S30000003", "delivered")
    rashi = V.get_vendor(V.get(r_hdd)["vendor_id"])
    VP.act(rashi, r_hdd, "replaced", {"replacement_serial": "ZFL2TBNEW02", "replacement_warranty": "carry"})
    VP.act(rashi, r_hdd, "ship_back", {"awb": "R20000002"})
    scan("R20000002", "delivered")
    assert V.get(r_hdd)["status"] == "received_back"
    assert T.get(tid)["status"] == "sent_to_oem"  # the SMPS is still out: the PC is not finished yet
    parts = {p["serial"] for p in A.components(pc["id"])}
    assert "ZFL2TBNEW02" in parts and "ZFL2TBR01" not in parts
    sup = V.get_vendor(V.get(r_psu)["vendor_id"])
    VP.act(sup, r_psu, "repaired", {"note": "Capacitors replaced"})
    assert "Capacitors replaced" in customer_msgs("vendor_update")[-1]["body"]
    VP.act(sup, r_psu, "ship_back", {"awb": "S40000004"})
    scan("S40000004", "delivered")
    assert T.get(tid)["status"] == "repaired"  # last part back: the job is done
    T.add_note(tid, "New HDD fitted, SMPS refitted, tested 4 hours", "amit")
    S.create(tid, "return", "D55500011", "dtdc", actor="amit")
    scan("D55500011", "delivered")
    assert T.get(tid)["status"] == "delivered"
    assert "shop warranty until" in customer_msgs("delivered")[-1]["body"]


def test_story3_monitor_goes_to_nearest_lg_centre(app, shop):
    r = say(RAVI, "LG24MP400R01 monitor no display")
    assert "LG Service Centre Mumbai" in r["reply"] and "DOCKET 1234567890 OEM" in r["reply"]


def test_no_centre_listed_tells_the_team(app, shop):
    from app.services import invoicing

    cid = A.get_customer_by_phone(SAGAR)["id"] if hasattr(A, "get_customer_by_phone") else one(
        "SELECT id FROM customers WHERE phone = ?", (SAGAR,))["id"]
    invoicing.create_invoice(cid, [{"brand": "Acer", "model": "Aspire 7", "category": "laptop", "qty": 1,
                                    "unit_price": 50000, "serials": "ACERA7001", "warranty_months": 12}])
    r = say(SAGAR, "ACERA7001 keyboard dead")
    assert "address of your nearest Acer service centre shortly" in r["reply"]
    assert all_("SELECT * FROM notifications WHERE event = 'no_service_centre'")


def test_shop_address_setting_used(app, shop):
    set_setting("company_address", "Plot 9, MG Road, Nashik 422001")
    r = say(RAVI, "ASMRAVI0001 no power")
    assert "MG Road, Nashik" in r["reply"]
