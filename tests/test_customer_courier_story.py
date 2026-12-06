"""The owner's own story, end to end.

Customer bought a laptop / assembled CPU -> complaint on WhatsApp -> customer couriers it (to the shop, or a brand
laptop straight to the OEM) and sends the docket number -> app tracks it -> delivered at shop / OEM (customer,
engineer and owner told) -> shop or OEM repairs (same serial) or replaces (new serial, warranty rule) -> courier back
to the customer tracked -> delivered (customer, engineer, owner told) -> warranty status and costing at every step.
"""
import pytest

from app.db import all_, commit, one
from app.services import assets as A
from app.services import costing, intake, invoicing, payments
from app.services import shipping as S
from app.services import tickets as T
from app.services import users as U
from app.services import vendor_portal as VP
from app.services import vendor_rma as V

PHONE = "9822012345"


@pytest.fixture
def shop(app):
    U.ensure_owner()
    owner = U.by_name("admin")
    U.update(owner["id"], email="owner@shop.example")
    U.create("ravi", "ravi123", "service", "Ravi", phone="9811111111")
    cid = A.create_customer("Priya Shah", PHONE, "priya@example.com", address="Baner, Pune")
    # an OEM laptop: we only know the laptop's own serial
    invoicing.create_invoice(cid, [{"brand": "Dell", "model": "Inspiron 15", "category": "laptop", "qty": 1,
                                    "unit_price": 55000, "serials": "DELLLAP01", "warranty_months": 12}])
    # an assembled CPU: we know every part's serial
    invoicing.create_invoice(cid, [{"brand": "Shop", "model": "Assembled i5 PC", "category": "desktop", "qty": 1,
                                    "unit_price": 48000, "serials": "ASM0001", "warranty_months": 36}])
    pc = A.get_asset_by_serial("ASM0001")
    A.add_component(pc["id"], "ram", "Kingston", "16GB DDR4", "KRAM0001", 36)
    A.add_component(pc["id"], "ssd", "Samsung", "980 500GB", "SSSD0001", 60)
    commit()
    return {"cid": cid}


def _say(text):
    return intake.process({"channel": "whatsapp", "address": PHONE, "text": text})


def _staff_msgs(event):
    return all_("SELECT * FROM notifications WHERE event = ? AND audience = 'staff'", (event,))


def _deliver(awb):
    s = one("SELECT * FROM shipments WHERE awb = ?", (awb,))
    S.record_event(s["id"], "delivered", "Delivered")


def test_assembled_cpu_to_shop_repaired_and_back(app, shop):
    r = _say("ASM0001 PC not starting, no display")
    t = T.get(r["ticket_id"])
    assert "Please courier it to" in r["reply"] and "DOCKET" in r["reply"]
    assert "OEM" not in r["reply"]  # assembled by us: it comes to the shop
    assert "Warranty: manufacturer warranty until" in r["reply"]
    from app.services import workshop as W

    W.assign(t["id"], "ravi")
    r = _say("DOCKET 1234567890123")
    assert "tracking docket 1234567890123" in r["reply"]
    assert T.get(t["id"])["status"] == "in_transit"
    docket_alerts = _staff_msgs("customer_docket")
    assert {m["recipient"] for m in docket_alerts} == {"919811111111", "owner@shop.example"}
    _deliver("1234567890123")
    assert T.get(t["id"])["status"] == "received"
    assert one("SELECT * FROM notifications WHERE event = 'received' AND audience = 'customer'")
    arrived = _staff_msgs("arrived_at_shop")
    assert len(arrived) == 2 and "Engineer: ravi" in arrived[0]["body"]
    # shop decides: repair (a loose RAM stick) - same serial
    T.set_status(t["id"], "diagnosed", "RAM reseated, tested 2 hours", "ravi")
    T.set_status(t["id"], "repaired", None, "ravi")
    msg = one("SELECT body FROM notifications WHERE event = 'repaired' AND audience = 'customer'")["body"]
    assert "same unit, serial ASM0001" in msg and "Warranty: manufacturer warranty until" in msg
    costing.add_cost(t["id"], "courier", 250, "return courier", "ravi")
    # courier back to the customer
    S.create(t["id"], "return", "D55555555", "dtdc", actor="ravi")
    _deliver("D55555555")
    assert T.get(t["id"])["status"] == "delivered"
    back = _staff_msgs("delivered_back")
    assert {m["recipient"] for m in back} == {"919811111111", "owner@shop.example"}
    assert "Warranty:" in back[0]["body"]
    s = costing.summary(t["id"])
    assert s["our_cost"] == 250 and s["invoiced"] == 0 and s["margin"] == -250  # warranty job: our cost


def test_oem_laptop_sent_directly_to_oem_replaced_and_back(app, shop):
    r = _say("DELLLAP01 screen flickering and laptop hangs")
    t = T.get(r["ticket_id"])
    assert "send it directly to the brand's service centre" in r["reply"]
    from app.services import workshop as W

    W.assign(t["id"], "ravi")  # the engineer who follows up with the OEM
    r = _say(f"Docket 7788990011 OEM {t['number']}")
    assert "to Dell Service Centre" in r["reply"]
    rma = one("SELECT * FROM vendor_rmas WHERE ticket_id = ?", (t["id"],))
    assert rma["route"] == "direct" and rma["return_to"] == "customer" and rma["status"] == "dispatched"
    assert not one("SELECT * FROM notifications WHERE event = 'direct_service'")  # they already sent it
    assert T.get(t["id"])["status"] == "sent_to_oem"
    _deliver("7788990011")
    assert V.get(rma["id"])["status"] == "at_vendor"
    assert one("SELECT * FROM notifications WHERE event = 'arrived_at_oem' AND audience = 'customer'")
    assert _staff_msgs("arrived_at_oem")
    # the OEM decides on its own page: replace, new serial, fresh 12-month warranty, charges us nothing
    vendor = V.get_vendor(rma["vendor_id"])
    VP.act(vendor, rma["id"], "replaced", {"replacement_serial": "dellnew99", "replacement_warranty": "fresh",
                                            "replacement_warranty_months": "12"})
    VP.act(vendor, rma["id"], "ship_back", {"awb": "6655443322", "courier": "bluedart"})
    assert V.get(rma["id"])["status"] == "returning"
    _deliver("6655443322")
    assert V.get(rma["id"])["status"] == "delivered_to_customer"
    t = T.get(t["id"])
    assert t["status"] == "delivered"
    new = A.get_asset_by_serial("DELLNEW99")
    assert new["customer_id"] == shop["cid"] and A.coverage_on(new["id"]) == "oem"
    from app.util import today

    assert (A.warranty_end_date(new["id"]) - today()).days in range(360, 370)  # fresh 12 months from today
    assert A.get_asset_by_serial("DELLLAP01")["status"] == "replaced"
    delivered = one("SELECT body FROM notifications WHERE event = 'delivered' AND audience = 'customer'")["body"]
    assert "Warranty: manufacturer warranty until" in delivered
    assert len(_staff_msgs("delivered_back")) == 2


def test_shop_replaces_from_stock_out_of_warranty_with_costing(app, shop, staff):
    lap = A.get_asset_by_serial("DELLLAP01")
    A.receive_stock(lap["product_id"], ["STOCKLAP7"], "Redington")
    r = _say("DELLLAP01 laptop fell down, body broken")
    tid = r["ticket_id"]
    T.set_status(tid, "received")
    T.set_status(tid, "diagnosed", "Physical damage - not covered")
    T.set_status(tid, "awaiting_approval", quote_amount=11800)
    T.set_status(tid, "approved")
    T.set_status(tid, "replaced", None, "ravi", new_serial="STOCKLAP7", warranty_rule="fresh", warranty_months=6)
    msg = one("SELECT body FROM notifications WHERE event = 'replaced' AND audience = 'customer'")["body"]
    assert "new serial is STOCKLAP7" in msg and "Warranty: manufacturer warranty until" in msg
    costing.add_cost(tid, "parts", 9000, "stock laptop cost")
    inv_id = T.create_service_invoice(tid, 10000, "Replacement laptop (physical damage)", 18, "meena")
    payments.record(inv_id, 11800, "upi")
    s = costing.summary(tid)
    assert s["our_cost"] == 9000 and s["invoiced"] == 11800 and s["paid"] == 11800 and s["due"] == 0
    assert s["margin"] == 1000  # 10000 excl. tax - 9000 cost
    page = staff.get(f"/tickets/{tid}").data
    assert b"Warranty &amp; costing" in page and b"Margin" in page
    with pytest.raises(ValueError):
        A.replace_asset(A.get_asset_by_serial("STOCKLAP7")["id"], "ANOTHER1", warranty="fresh")  # months missing


def test_replacement_not_covered(app, shop):
    lap = A.get_asset_by_serial("DELLLAP01")
    nid = A.replace_asset(lap["id"], "NOWARR01", warranty="none")
    assert A.coverage_on(nid) == "chargeable" and A.warranty_text(nid).startswith("not covered")


def test_docket_edge_cases(app, shop):
    assert "open ticket" in _say("DOCKET 1234567890")["reply"]  # no complaint yet
    t1 = _say("ASM0001 no display")["ticket_id"]
    t2 = _say("DELLLAP01 keyboard not working")["ticket_id"]
    assert "more than one open ticket" in _say("DOCKET 1234567890")["reply"]
    assert "serviced by our shop" in _say(f"DOCKET 1234567890 OEM {T.get(t1)['number']}")["reply"]
    r = _say(f"DOCKET 1234567890 {T.get(t2)['number']}")
    assert "tracking docket" in r["reply"]
    assert "already being tracked" in _say(f"DOCKET 1234567890 {T.get(t2)['number']}")["reply"]
    assert "like this" in _say("DOCKET please")["reply"]
