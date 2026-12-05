"""Routes 3 and 4: via the shop, or the customer going directly to the brand's service centre."""
from datetime import timedelta

import pytest

from app import util
from app.db import all_, one, run
from app.services import assets as A
from app.services import intake, invoicing
from app.services import shipping as S
from app.services import tickets as T
from app.services import vendor_rma as V


@pytest.fixture
def setup(app):
    hp = V.save_vendor("HP Service Centre", "brand_service", "care@hp.example", phone="1800-000-111",
                       address="MG Road, Pune", sla_days=7)
    cid = A.create_customer("Priya Shah", "9822012345", "priya@example.com")
    invoicing.create_invoice(cid, [
        {"brand": "HP", "model": "ProBook 440", "category": "laptop", "qty": 1, "unit_price": 62000,
         "serials": "HPPB4401", "warranty_months": 12},
        {"brand": "Epson", "model": "L3250", "category": "printer", "qty": 1, "unit_price": 14000,
         "serials": "EPL32501", "warranty_months": 12},
    ])
    return {"cid": cid, "hp": hp}


def _ticket(serial, text="not working"):
    return intake.process({"channel": "whatsapp", "address": "9822012345", "text": f"{serial} {text}"})["ticket_id"]


def _msgs(event):
    return all_("SELECT * FROM notifications WHERE event = ? AND audience = 'customer'", (event,))


def test_direct_route_couriered_both_ways(app, setup):
    lap = A.get_asset_by_serial("HPPB4401")
    tid = _ticket("HPPB4401", "screen flickering")
    rid = V.create(lap["id"], setup["hp"], tid, "Display flicker", route="direct", vendor_rma_no="HP-CASE-77")
    r = V.get(rid)
    assert r["route"] == "direct" and r["return_to"] == "customer" and r["data_consent"] == "na"
    assert r["status"] == "approved"
    direct = _msgs("direct_service")
    assert len(direct) == 1 and "MG Road" in direct[0]["body"] and "HP-CASE-77" in direct[0]["body"]

    # leg 5: the customer ships it to the centre - we log the AWB and track it
    V.add_shipment(rid, "customer_to_vendor", "1234567890123", "delhivery")
    assert V.get(rid)["status"] == "dispatched"
    t = T.get(tid)
    assert t["status"] == "sent_to_oem" and A.get_asset(lap["id"])["status"] == "with_supplier"
    s = one("SELECT * FROM shipments WHERE vendor_rma_id = ? AND direction = 'customer_to_vendor'", (rid,))
    S.record_event(s["id"], "delivered", "Delivered to HP Service Centre")
    assert V.get(rid)["status"] == "at_vendor"

    V.set_status(rid, "in_repair", "Panel ordered")
    V.set_status(rid, "repaired", "Panel replaced")
    assert _msgs("vendor_update")

    # leg 6: the centre ships it straight back to the customer
    V.add_shipment(rid, "vendor_to_customer", "9988776655", "bluedart")
    assert V.get(rid)["status"] == "returning"
    assert len(_msgs("direct_return")) == 1
    s = one("SELECT * FROM shipments WHERE vendor_rma_id = ? AND direction = 'vendor_to_customer'", (rid,))
    S.record_event(s["id"], "delivered", "Delivered to Priya")
    r = V.get(rid)
    assert r["status"] == "delivered_to_customer" and r["delivered_to_customer_at"]
    assert T.get(tid)["status"] == "delivered"
    assert A.get_asset(lap["id"])["status"] == "in_use"
    # the vendor shipments never sent the customer generic courier messages meant for our own parcels
    assert not all_("SELECT * FROM notifications WHERE audience = 'customer' AND event LIKE 'shipment_%'")


def test_direct_walk_in_and_collect(app, setup):
    pr = A.get_asset_by_serial("EPL32501")
    tid = _ticket("EPL32501", "paper jam")
    rid = V.create(pr["id"], setup["hp"], tid, route="direct")
    V.set_status(rid, "dispatched", "Customer handed it in at the centre")
    assert T.get(tid)["status"] == "sent_to_oem"
    V.set_status(rid, "at_vendor")
    V.set_status(rid, "repaired", "Rollers changed")
    V.set_status(rid, "delivered_to_customer", "Customer collected it")
    assert T.get(tid)["status"] == "delivered"


def test_direct_route_returning_via_shop(app, setup):
    lap = A.get_asset_by_serial("HPPB4401")
    tid = _ticket("HPPB4401", "keyboard dead")
    rid = V.create(lap["id"], setup["hp"], tid, route="direct", return_to="shop")
    V.set_status(rid, "dispatched", "handed in")
    V.set_status(rid, "at_vendor")
    V.set_status(rid, "repaired", "keyboard replaced")
    V.add_shipment(rid, "from_oem", "5544332211", "dtdc")
    s = one("SELECT * FROM shipments WHERE vendor_rma_id = ? AND direction = 'from_oem'", (rid,))
    S.record_event(s["id"], "delivered", "At our shop")
    assert V.get(rid)["status"] == "received_back"
    assert T.get(tid)["status"] == "repaired"  # shop hands it over next, tracked as a normal return


def test_direct_route_overdue_follow_up(app, setup):
    lap = A.get_asset_by_serial("HPPB4401")
    tid = _ticket("HPPB4401")
    rid = V.create(lap["id"], setup["hp"], tid, route="direct", vendor_rma_no="HP-9")
    V.set_status(rid, "dispatched", "handed in")
    old = (util.now() - timedelta(days=20)).strftime("%Y-%m-%d")
    run("UPDATE vendor_rmas SET expected_back = ? WHERE id = ?", (old, rid))
    V.checks()
    assert all_("SELECT * FROM notifications WHERE event = 'vendor_overdue' AND audience = 'team'")
    assert all_("SELECT * FROM notifications WHERE audience = 'vendor' AND event = 'vendor_reminder'")
    assert _msgs("vendor_delay")


def test_direct_route_rules(app, setup):
    lap = A.get_asset_by_serial("HPPB4401")
    with pytest.raises(ValueError):
        V.create(lap["id"], setup["hp"], route="elsewhere")
    with pytest.raises(ValueError):
        V.create(lap["id"], setup["hp"], route="direct", mode="advance_replacement", advance_serial="X")


def test_route_screens(app, staff, setup):
    client = staff
    lap = A.get_asset_by_serial("HPPB4401")
    tid = _ticket("HPPB4401")
    r = client.get(f"/tickets/{tid}")
    assert b"Customer goes directly to the service centre" in r.data
    r = client.post(f"/tickets/{tid}", data={"action": "rma", "asset_id": lap["id"], "vendor_id": setup["hp"],
                                             "route": "direct", "fault": "dead"}, follow_redirects=True)
    assert r.status_code == 200 and b"Route 4" in r.data and b"handed it over in person" in r.data
    rid = one("SELECT id FROM vendor_rmas")["id"]
    client.post(f"/rmas/{rid}", data={"action": "handed_over"})
    assert V.get(rid)["status"] == "dispatched"
