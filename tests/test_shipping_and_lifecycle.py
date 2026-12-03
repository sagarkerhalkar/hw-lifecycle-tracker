from datetime import timedelta

from app import util
from app.db import one
from app.services import assets as A
from app.services import health, intake, jobs
from app.services import shipping as S
from app.services import tickets as T


def test_courier_detection_from_awb_and_receipt_text():
    assert S.detect_courier("EE123456789IN") == ["indiapost"]
    assert S.detect_courier("D12345678")[0] == "dtdc"
    assert S.detect_courier("JPR502541506")[0] == "professional"
    assert "bluedart" in S.detect_courier("79034111122")
    assert S.detect_courier("79034111122", "BLUE DART EXPRESS LTD")[0] == "bluedart"
    parsed = S.parse_receipt_text("DTDC Courier\nConsignment No: D45678901\nTo: Pune")
    assert parsed["courier"] == "dtdc" and parsed["awb_candidates"][0] == "D45678901"


def test_status_text_normalisation():
    assert S.normalise_text("Shipment Out For Delivery") == "out_for_delivery"
    assert S.normalise_text("Undelivered - consignee not available") == "failed_attempt"
    assert S.normalise_text("Delivered to RAVI") == "delivered"
    assert S.normalise_text("RTO initiated") == "rto"
    assert S.normalise_text("Arrived at Mumbai hub") == "in_transit"


def _ticket(acme):
    return intake.process({"channel": "whatsapp", "address": "9876543210", "text": "SNA1 not charging"})["ticket_id"]


def test_pickup_tracking_moves_ticket(app, acme):
    tid = _ticket(acme)
    sid = S.create(tid, "pickup", "79034111122")
    assert T.get(tid)["status"] == "pickup_scheduled"
    S.record_event(sid, "picked_up", "Picked up")
    assert T.get(tid)["status"] == "in_transit"
    S.record_event(sid, "delivered", "Delivered at service centre")
    assert T.get(tid)["status"] == "received"


def test_stuck_and_not_found_alerts_fire_once(app, acme):
    tid = _ticket(acme)
    s1 = S.create(tid, "pickup", "79034111122")
    S.record_event(s1, "in_transit", "Departed hub")
    s2 = S.create(None, "to_oem", "D99887766")
    util.NOW_OVERRIDE = util.now() + timedelta(hours=50)
    fired = dict(S.check_alerts())
    assert fired.get("shipment_stuck") == "79034111122"
    assert fired.get("awb_not_found") == "D99887766"
    assert S.check_alerts() == []  # de-duplicated
    util.NOW_OVERRIDE = util.now() + timedelta(hours=30)
    assert ("customer_delay_notice", "79034111122") in S.check_alerts()


def test_partner_link_updates_without_api(client, acme):
    tid = _ticket(acme)
    sid = S.create(tid, "pickup", "LOCAL123456", "other", tracking_source="manual")
    token = S.get(sid)["update_token"]
    from app.db import commit

    commit()
    r = client.post(f"/u/{token}", data={"status": "picked_up", "note": "Collected by Raju"})
    assert r.status_code == 302
    assert one("SELECT status FROM shipments WHERE id = ?", (sid,))["status"] == "picked_up"
    assert client.get("/track/LOCAL123456").status_code == 200


def test_courier_webhook_push(client, acme):
    tid = _ticket(acme)
    S.create(tid, "pickup", "79034111122")
    from app.db import commit

    commit()
    r = client.post("/webhooks/courier", json={"awb": "79034111122", "status": "Out for delivery"},
                    headers={"X-API-Key": "test-key"})
    assert r.get_json()["updated"] == 1


def test_full_repair_cycle_with_delivery_confirmation(app, acme):
    tid = _ticket(acme)
    for s in ("received", "diagnosed", "repaired"):
        T.set_status(tid, s, "ok")
    sid = S.create(tid, "return", "79034111199")
    assert T.get(tid)["status"] == "return_shipped"
    S.record_event(sid, "delivered", "Delivered")
    assert T.get(tid)["status"] == "delivered"
    r = intake.process({"channel": "whatsapp", "address": "9876543210", "text": "yes received"})
    assert r["intent"] == "delivery_confirmed" and T.get(tid)["status"] == "closed"
    r = intake.process({"channel": "whatsapp", "address": "9876543210", "text": "5"})
    assert r["intent"] == "feedback"
    a = one("SELECT status FROM assets WHERE serial = 'SNA1'")
    assert a["status"] == "in_use"


def test_customer_says_not_received(app, acme):
    tid = _ticket(acme)
    for s in ("received", "diagnosed", "repaired"):
        T.set_status(tid, s)
    sid = S.create(tid, "return", "79034111199")
    S.record_event(sid, "delivered", "Delivered")
    r = intake.process({"channel": "whatsapp", "address": "9876543210", "text": "no"})
    assert r["intent"] == "delivery_disputed"
    assert one("SELECT count(*) n FROM notifications WHERE event = 'delivery_not_received'")["n"] == 1


def test_replacement_inherits_warranty(app, acme):
    tid = _ticket(acme)
    for s in ("received", "diagnosed"):
        T.set_status(tid, s)
    old = A.get_asset_by_serial("SNA1")
    old_end = A.warranty_end_date(old["id"])
    T.set_status(tid, "replaced", new_serial="SNNEW9")
    new = A.get_asset_by_serial("SNNEW9")
    assert A.warranty_end_date(new["id"]) == old_end
    assert one("SELECT status, replaced_by_asset_id FROM assets WHERE id = ?", (old["id"],))["replaced_by_asset_id"] == new["id"]


def test_health_alert_opens_one_ticket(app, acme):
    r1 = health.ingest("SNA1", disk_health=55, battery_pct=90, cpu_temp=60)
    r2 = health.ingest("SNA1", disk_health=50, battery_pct=90, cpu_temp=60)
    assert r1["ticket_id"] and r2["ticket_id"] is None
    assert r1["score"] == 55
    assert health.ingest("SNA2", disk_health=95, battery_pct=90, cpu_temp=60)["problems"] == []


def test_health_api(client, acme):
    from app.db import commit

    commit()
    r = client.post("/api/health", json={"serial": "SNA2", "cpu_temp": 95}, headers={"X-API-Key": "test-key"})
    assert r.status_code == 200 and r.get_json()["ticket_id"]
    assert client.post("/api/health", json={"serial": "SNA2"}).status_code == 401


def test_warranty_reminders_once_per_threshold(app):
    from app.services import invoicing

    cid = A.create_customer("Old", "9000000009")
    pid = A.get_or_create_product("HP", "M404", "printer", 12)
    d = util.today() - timedelta(days=340)
    invoicing.create_invoice(cid, [{"product_id": pid, "unit_price": 1, "serials": "PR1"}], d.isoformat())
    assert jobs.warranty_reminders() == 1
    assert jobs.warranty_reminders() == 0


def test_run_all_jobs(app, acme):
    summary = jobs.run_all()
    assert set(summary) >= {"shipment_events", "shipment_alerts", "warranty_reminders", "sla_alerts"}
