"""Two-sided repairs: the customer's ticket and the vendor RMA, kept in step."""
from datetime import timedelta

import pytest

from app import util
from app.db import all_, commit, one, run
from app.services import assets as A
from app.services import intake, invoicing
from app.services import shipping as S
from app.services import tickets as T
from app.services import vendor_rma as V


@pytest.fixture
def setup(app):
    """Acme (a company) bought a PC with RAM from Redington stock, a laptop and a monitor."""
    red = V.save_vendor("Redington", "distributor", "rma@redington.example", sla_days=10)
    dell = V.save_vendor("Dell Service", "brand_service", "case@dell.example", sla_days=7)
    ram = A.get_or_create_product("Kingston", "16GB DDR4", "ram", 36)
    mon = A.get_or_create_product("LG", "24MP400", "monitor", 36)
    A.receive_stock(ram, ["KRAM0001", "KRAM0002"], "Redington", "RD/101")
    A.receive_stock(mon, ["LGMON001", "LGMON002"], "Redington", "RD/102")
    cid = A.create_customer("Acme Corp", "9876543210", "it@acme.example")
    invoicing.create_invoice(cid, [
        {"brand": "Custom", "model": "Office PC", "category": "desktop", "qty": 1, "unit_price": 40000,
         "serials": "PCACME01", "warranty_months": 12},
        {"product_id": ram, "qty": 1, "unit_price": 3500, "serials": "KRAM0001", "parent_serial": "PCACME01"},
        {"brand": "Dell", "model": "Latitude 3440", "category": "laptop", "qty": 1, "unit_price": 55000,
         "serials": "DLLAP001", "warranty_months": 12},
        {"product_id": mon, "qty": 1, "unit_price": 9000, "serials": "LGMON001"},
    ])
    return {"cid": cid, "red": red, "dell": dell}


def _ticket(serial, text="not working"):
    r = intake.process({"channel": "whatsapp", "address": "9876543210", "text": f"{serial} {text}"})
    tid = r["ticket_id"]
    T.set_status(tid, "received", "dropped at shop")
    T.set_status(tid, "diagnosed", "fault confirmed")
    return tid


def _customer_msgs(event):
    return all_("SELECT * FROM notifications WHERE event = ? AND audience = 'customer'", (event,))


def test_ram_in_company_pc_replaced_by_distributor(app, setup):
    pc = A.get_asset_by_serial("PCACME01")
    tid = _ticket("PCACME01", "keeps restarting, memory error")
    ram = A.get_asset_by_serial("KRAM0001")
    assert ram["parent_asset_id"] == pc["id"] and ram["supplier"] == "Redington"

    rid = V.create(ram["id"], setup["red"], tid, "Memtest errors")
    r = V.get(rid)
    assert r["cover_case"] == "both" and r["vendor_warranty_end"] and r["customer_warranty_end"]
    assert r["data_consent"] == "na" and r["device_asset_id"] == pc["id"]

    run("UPDATE vendor_rmas SET vendor_rma_no = 'RD-RMA-555' WHERE id = ?", (rid,))
    V.set_status(rid, "approved", "RMA number received")
    sid = V.add_shipment(rid, "to_oem", "D11223344")
    r = V.get(rid)
    assert r["status"] == "dispatched" and r["expected_back"]
    assert T.get(tid)["status"] == "sent_to_oem" and T.get(tid)["oem_rma"] == "RD-RMA-555"
    assert A.get_asset(ram["id"])["status"] == "with_supplier"
    assert "service partner" in _customer_msgs("sent_to_oem")[-1]["body"]

    S.record_event(sid, "delivered", "Delivered to Redington RMA desk")
    assert V.get(rid)["status"] == "at_vendor"
    assert _customer_msgs("shipment_update") == []  # vendor shipments stay internal

    V.set_status(rid, "replaced", "New stick issued", replacement_serial="KRAM9999")
    assert "replacement has been approved" in _customer_msgs("vendor_update")[-1]["body"]
    back = V.add_shipment(rid, "from_oem", "D55667788")
    assert V.get(rid)["status"] == "returning"
    S.record_event(back, "delivered", "Back at shop")
    r = V.get(rid)
    assert r["status"] == "received_back"

    new = A.get_asset_by_serial("KRAM9999")
    assert new["parent_asset_id"] == pc["id"] and new["status"] == "in_use"
    assert A.warranty_end_date(new["id"]) == A.warranty_end_date(ram["id"])
    assert A.get_asset(ram["id"])["status"] == "with_supplier"
    assert T.get(tid)["status"] == "repaired"
    assert A.part_history(pc["id"])[0]["new_serial"] == "KRAM9999"
    V.set_status(rid, "closed")
    assert V.days_at_vendor(V.get(rid)) == 0


def test_ssd_needs_data_consent_before_dispatch(app, setup):
    pc = A.get_asset_by_serial("PCACME01")
    ssd = A.get_asset(A.add_component(pc["id"], "ssd", "Samsung", "980 1TB", "S6SSD0001", 60))
    tid = _ticket("S6SSD0001", "disk not detected")
    rid = V.create(ssd["id"], setup["red"], tid, "Not detected in BIOS", vendor_rma_no="RD-1",
                   purchase_date=util.today().isoformat())
    assert V.get(rid)["data_consent"] == "pending"
    assert _customer_msgs("data_consent")
    with pytest.raises(ValueError, match="consent"):
        V.add_shipment(rid, "to_oem", "D99990000")
    num = T.get(tid)["number"]
    reply = intake.process({"channel": "whatsapp", "address": "9876543210", "text": f"WIPE OK {num}"})
    assert "noted" in reply["reply"]
    assert V.get(rid)["data_consent"] == "wipe_ok"
    V.add_shipment(rid, "to_oem", "D99990000")
    assert V.get(rid)["status"] == "dispatched"


def test_laptop_whole_unit_replaced_by_brand(app, setup):
    lap = A.get_asset_by_serial("DLLAP001")
    tid = _ticket("DLLAP001", "no display")
    rid = V.create(lap["id"], setup["dell"], tid, "No display, board suspected", vendor_rma_no="DELL-CASE-77",
                   purchase_date=util.today().isoformat(), vendor_months=12)
    V.set_status(rid, "dispatched", "Handed to Dell", consent_override=True)
    V.set_status(rid, "at_vendor")
    V.set_status(rid, "replaced", replacement_serial="DLLAP999")
    V.set_status(rid, "received_back")
    t = T.get(tid)
    new = A.get_asset_by_serial("DLLAP999")
    assert t["status"] == "replaced" and t["replacement_asset_id"] == new["id"]
    assert new["customer_id"] == setup["cid"] and A.get_asset(lap["id"])["status"] == "replaced"
    assert A.warranty_end_date(new["id"]) == A.warranty_end_date(lap["id"])


def test_monitor_advance_replacement_refills_stock(app, setup):
    mon = A.get_asset_by_serial("LGMON001")
    tid = _ticket("LGMON001", "lines on screen")
    rid = V.create(mon["id"], setup["red"], tid, "Vertical lines", mode="advance_replacement",
                   advance_serial="LGMON002")
    assert T.get(tid)["status"] == "replaced"
    given = A.get_asset_by_serial("LGMON002")
    assert given["customer_id"] == setup["cid"] and given["status"] == "in_use"
    faulty = A.get_asset(mon["id"])
    assert faulty["customer_id"] is None and faulty["status"] == "with_supplier"
    assert _customer_msgs("advance_replacement")
    V.set_status(rid, "approved")
    V.set_status(rid, "dispatched")
    V.set_status(rid, "at_vendor")
    V.set_status(rid, "replaced", replacement_serial="LGMON777")
    V.set_status(rid, "received_back")
    assert A.get_asset_by_serial("LGMON777")["status"] == "in_stock"  # vendor's unit goes on our shelf
    assert T.get(tid)["status"] == "replaced"  # customer side was already done


def test_vendor_rejects_then_customer_quote(app, setup):
    lap = A.get_asset_by_serial("DLLAP001")
    tid = _ticket("DLLAP001", "liquid spill, dead")
    rid = V.create(lap["id"], setup["dell"], tid, vendor_rma_no="DELL-9", purchase_date=util.today().isoformat())
    V.set_status(rid, "dispatched", consent_override=True)
    V.set_status(rid, "at_vendor")
    V.set_status(rid, "rejected", reject_reason="Liquid damage - not covered")
    assert one("SELECT * FROM notifications WHERE event = 'vendor_rejected' AND audience = 'team'")
    assert "did not accept" in _customer_msgs("vendor_rejected")[-1]["body"]
    T.set_status(tid, "awaiting_approval", quote_amount=12500)  # allowed straight from "with service partner"
    assert T.get(tid)["status"] == "awaiting_approval"


def test_credit_note_and_replace_from_stock(app, setup):
    pc = A.get_asset_by_serial("PCACME01")
    tid = _ticket("PCACME01", "memory error")
    ram = A.get_asset_by_serial("KRAM0001")
    rid = V.create(ram["id"], setup["red"], tid, vendor_rma_no="RD-2")
    V.set_status(rid, "dispatched")
    V.set_status(rid, "at_vendor")
    V.credit_and_replace(rid, "KRAM0002", "CN-4411", 3200)
    r = V.get(rid)
    assert r["status"] == "credited" and r["credit_amount"] == 3200
    assert A.get_asset_by_serial("KRAM0002")["parent_asset_id"] == pc["id"]
    assert T.get(tid)["status"] == "repaired"


def test_cover_gap_is_flagged(app, setup):
    lap = A.get_asset_by_serial("DLLAP001")
    tid = _ticket("DLLAP001", "battery")
    old_purchase = (util.today() - timedelta(days=500)).isoformat()
    rid = V.create(lap["id"], setup["dell"], tid, purchase_date=old_purchase, vendor_months=12)
    assert V.get(rid)["cover_case"] == "customer_only"
    assert one("SELECT * FROM notifications WHERE event = 'cover_gap'")


def test_overdue_vendor_alerts_team_vendor_and_customer_once(app, setup):
    tid = _ticket("PCACME01", "memory error")
    ram = A.get_asset_by_serial("KRAM0001")
    rid = V.create(ram["id"], setup["red"], tid, vendor_rma_no="RD-3")
    V.set_status(rid, "dispatched")
    util.NOW_OVERRIDE = util.now() + timedelta(days=12)
    fired = dict(V.checks())
    assert fired.get("vendor_overdue") == V.get(rid)["number"]
    vendor_mail = one("SELECT * FROM notifications WHERE event = 'vendor_reminder'")
    assert vendor_mail["recipient"] == "rma@redington.example" and "RD-3" in vendor_mail["body"]
    assert _customer_msgs("vendor_delay")
    assert V.checks() == []  # once per expected date


def test_no_vendor_response_alert(app, setup):
    ram = A.get_asset_by_serial("KRAM0001")
    V.create(ram["id"], setup["red"], None, "spare from stock check")
    util.NOW_OVERRIDE = util.now() + timedelta(days=3)
    assert ("vendor_no_response", "VRMA-00001") in V.checks()


def test_one_open_rma_per_item(app, setup):
    ram = A.get_asset_by_serial("KRAM0001")
    V.create(ram["id"], setup["red"])
    with pytest.raises(ValueError, match="already has an open"):
        V.create(ram["id"], setup["red"])


def test_scorecard(app, setup):
    tid = _ticket("PCACME01", "memory error")
    rid = V.create(A.get_asset_by_serial("KRAM0001")["id"], setup["red"], tid, vendor_rma_no="RD-4")
    V.set_status(rid, "dispatched")
    V.set_status(rid, "at_vendor")
    V.set_status(rid, "repaired")
    V.set_status(rid, "received_back")
    row = next(v for v in V.scorecard() if v["name"] == "Redington")
    assert row["total"] == 1 and row["tat"] is not None and row["rejected"] == 0


def test_screens_and_forms(app, staff, setup):
    tid = _ticket("PCACME01", "memory error")
    commit()
    pc = A.get_asset_by_serial("PCACME01")
    ram = A.get_asset_by_serial("KRAM0001")
    page = staff.get(f"/tickets/{tid}").data.decode()
    assert "Send to vendor" in page and "KRAM0001" in page and "Received and inspected" in page
    r = staff.post(f"/tickets/{tid}", data={"action": "inspect", "accessories": ["Power cable"],
                                            "condition_notes": "Side panel scratched, seal intact"})
    assert r.status_code == 302 and "scratched" in T.get(tid)["condition_notes"]
    assert b"SERVICE JOB SHEET" in staff.get(f"/tickets/{tid}/jobsheet").data
    r = staff.post(f"/tickets/{tid}", data={"action": "rma", "asset_id": ram["id"], "vendor_id": setup["red"],
                                            "fault": "memory errors", "mode": "repair_return"})
    rid = one("SELECT id FROM vendor_rmas")["id"]
    assert r.headers["Location"].endswith(f"/rmas/{rid}")
    staff.post(f"/rmas/{rid}", data={"action": "rma_no", "vendor_rma_no": "RD-77"})
    staff.post(f"/rmas/{rid}", data={"action": "shipment", "direction": "to_oem", "awb": "D12312312"})
    assert V.get(rid)["status"] == "dispatched"
    page = staff.get(f"/rmas/{rid}").data.decode()
    assert "Customer side" in page and "Vendor side" in page and "What the customer has been told" in page
    for url in ["/rmas", "/rmas?view=overdue", "/rmas?view=all", "/vendors", f"/assets/{pc['id']}"]:
        assert staff.get(url).status_code == 200, url
    staff.post("/vendors", data={"name": "Ingram Micro", "kind": "distributor", "sla_days": "14"})
    assert V.vendor_by_name("ingram micro")["sla_days"] == 14
