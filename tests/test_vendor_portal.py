"""The vendor / OEM / service-centre page, and the password rescue command."""
import subprocess
import sys

import pytest

from app.db import all_, commit, one
from app.services import assets as A
from app.services import intake, invoicing
from app.services import shipping as S
from app.services import tickets as T
from app.services import users as U
from app.services import vendor_portal as VP
from app.services import vendor_rma as V


@pytest.fixture
def case(app):
    dell = V.save_vendor("Dell Service", "brand_service", "rma@dell.example", sla_days=7)
    other = V.save_vendor("Other Distributor", "distributor", "rma@other.example")
    cid = A.create_customer("Priya Shah", "9822012345", "priya@example.com", address="Baner, Pune")
    invoicing.create_invoice(cid, [{"brand": "Dell", "model": "Latitude 5440", "category": "laptop", "qty": 1,
                                    "unit_price": 70000, "serials": "DLV1", "warranty_months": 36}])
    tid = intake.process({"channel": "whatsapp", "address": "9822012345", "text": "DLV1 no power"})["ticket_id"]
    a = A.get_asset_by_serial("DLV1")
    rid = V.create(a["id"], dell, tid, "No power")
    V.record_consent(rid, "backup_done")  # a laptop holds data: the customer has confirmed the backup
    commit()
    return {"dell": dell, "other": other, "tid": tid, "rid": rid}


def test_vendor_runs_the_whole_repair_from_their_page(app, client, case):
    tok = VP.token_for(case["dell"])
    commit()
    page = client.get(f"/v/{tok}")
    assert page.status_code == 200 and b"DLV1" in page.data and b"Accept" in page.data
    assert b"Baner" not in page.data  # customer address hidden while the item comes back to the shop
    r = client.post(f"/v/{tok}", data={"rma_id": case["rid"], "action": "accept", "vendor_rma_no": "DL-778899"},
                    follow_redirects=True)
    assert b"DL-778899" in r.data and V.get(case["rid"])["status"] == "approved"
    V.add_shipment(case["rid"], "to_oem", "D99887766", "bluedart")
    commit()
    client.post(f"/v/{tok}", data={"rma_id": case["rid"], "action": "received"})
    assert V.get(case["rid"])["status"] == "at_vendor"
    client.post(f"/v/{tok}", data={"rma_id": case["rid"], "action": "replaced"})  # no serial: refused
    assert V.get(case["rid"])["status"] == "at_vendor"
    client.post(f"/v/{tok}", data={"rma_id": case["rid"], "action": "replaced", "replacement_serial": "dlv2new"})
    assert V.get(case["rid"])["status"] == "replaced" and V.get(case["rid"])["replacement_serial"] == "DLV2NEW"
    client.post(f"/v/{tok}", data={"rma_id": case["rid"], "action": "ship_back", "awb": "D11112222", "courier": "bluedart"})
    assert V.get(case["rid"])["status"] == "returning"
    s = one("SELECT * FROM shipments WHERE vendor_rma_id = ? AND direction = 'from_oem'", (case["rid"],))
    S.record_event(s["id"], "delivered", "At the shop")
    assert V.get(case["rid"])["status"] == "received_back"
    assert A.get_asset_by_serial("DLV2NEW")["customer_id"] == T.get(case["tid"])["customer_id"]
    events = [e["actor"] for e in all_("SELECT actor FROM vendor_rma_events WHERE rma_id = ?", (case["rid"],))]
    assert "Dell Service (vendor page)" in events
    assert len(all_("SELECT * FROM notifications WHERE event = 'vendor_portal_update'")) >= 4
    assert all_("SELECT * FROM notifications WHERE audience = 'customer' AND event = 'vendor_update'")


def test_vendor_sees_only_their_rmas_and_valid_steps(app, client, case):
    tok_other = VP.token_for(case["other"])
    commit()
    assert b"DLV1" not in client.get(f"/v/{tok_other}").data
    r = client.post(f"/v/{tok_other}", data={"rma_id": case["rid"], "action": "accept", "vendor_rma_no": "X"},
                    follow_redirects=True)
    assert b"not assigned to you" in r.data and not V.get(case["rid"])["vendor_rma_no"]
    tok = VP.token_for(case["dell"])
    commit()
    r = client.post(f"/v/{tok}", data={"rma_id": case["rid"], "action": "ship_back", "awb": "X1"}, follow_redirects=True)
    assert b"not possible at this stage" in r.data
    assert client.get("/v/short").status_code == 404
    assert client.get("/v/abcdefghijklmnopqrstuvwxyz").status_code == 404


def test_direct_route_vendor_sees_where_to_ship(app, client, case):
    lap = A.get_asset_by_serial("DLV1")
    V.set_status(case["rid"], "rejected", "test", reject_reason="test")
    V.set_status(case["rid"], "closed")
    rid = V.create(lap["id"], case["dell"], case["tid"], "Again", route="direct")
    tok = VP.token_for(case["dell"])
    commit()
    page = client.get(f"/v/{tok}").data
    assert b"Baner" in page and b"Customer brings" in page
    client.post(f"/v/{tok}", data={"rma_id": rid, "action": "received"})  # walk-in at the centre
    assert V.get(rid)["status"] == "at_vendor"
    client.post(f"/v/{tok}", data={"rma_id": rid, "action": "repaired"})
    client.post(f"/v/{tok}", data={"rma_id": rid, "action": "ship_back", "awb": "5544332211"})
    assert one("SELECT * FROM shipments WHERE vendor_rma_id = ? AND direction = 'vendor_to_customer'", (rid,))


def test_staff_send_link_and_reminder_contains_it(app, staff, case):
    r = staff.post(f"/vendors/{case['dell']}/portal", data={"action": "send"}, follow_redirects=True)
    assert b"emailed to rma@dell.example" in r.data
    msg = one("SELECT * FROM notifications WHERE event = 'vendor_portal_link'")
    assert msg["recipient"] == "rma@dell.example" and "/v/" in msg["body"]
    assert b"Their RMA page" in staff.get("/vendors").data
    assert "/v/" in V.context(V.get(case["rid"]))["portal_url"]


def test_six_character_passwords_and_rescue(app):
    U.ensure_owner()
    U.create("shop1", "abc123", "service")
    with pytest.raises(ValueError, match="at least 6"):
        U.create("shop2", "abc12", "service")
    U.reset_login("admin", "newpw1")
    assert U.authenticate("admin", "newpw1")
    U.reset_login("rescue", "rescue1")
    assert U.by_name("rescue")["role"] == "owner"


def test_set_password_command(tmp_path):
    import os

    env = {**os.environ, "HWTRACK_DATA_DIR": str(tmp_path)}
    out = subprocess.run([sys.executable, "run.py", "--set-password", "admin", "secret6"], capture_output=True,
                         text=True, env=env, timeout=60)
    assert out.returncode == 0 and "Password set for 'admin'" in out.stdout


def test_access_password_on_vendor_and_customer_pages(app, client, staff, case):
    from app.services import portal

    tok = VP.token_for(case["dell"])
    commit()
    r = staff.post(f"/vendors/{case['dell']}/portal", data={"action": "password", "access_password": "dell01"},
                   follow_redirects=True)
    assert b"Vendor access password set" in r.data
    page = client.get(f"/v/{tok}")
    assert page.status_code == 401 and b"access password" in page.data and b"DLV1" not in page.data
    # a vendor action without the password is refused too
    client.post(f"/v/{tok}", data={"rma_id": case["rid"], "action": "accept", "vendor_rma_no": "X1"})
    assert not V.get(case["rid"])["vendor_rma_no"]
    assert b"Wrong password" in client.post(f"/v/{tok}", data={"action": "unlock", "access_password": "nope"}).data
    client.post(f"/v/{tok}", data={"action": "unlock", "access_password": "dell01"})
    assert b"DLV1" in client.get(f"/v/{tok}").data
    with pytest.raises(ValueError):
        from app.services import access

        access.set_password("vendor", case["dell"], "abc")  # shorter than 6
    cid = T.get(case["tid"])["customer_id"]
    ptok = portal.token_for(cid)
    commit()
    staff.post(f"/customers/{cid}/portal", data={"action": "password", "access_password": "priya9"})
    assert client.get(f"/p/{ptok}").status_code == 401
    client.post(f"/p/{ptok}", data={"action": "unlock", "access_password": "priya9"})
    assert b"Hello Priya" in client.get(f"/p/{ptok}").data
    staff.post(f"/customers/{cid}/portal", data={"action": "no_password"})
    from app.db import one as _one

    assert _one("SELECT portal_password_hash h FROM customers WHERE id = ?", (cid,))["h"] is None


def test_access_password_locks_after_wrong_tries(app, client, case):
    from app.services import access

    tok = VP.token_for(case["dell"])
    access.set_password("vendor", case["dell"], "dell01")
    commit()
    for _ in range(U.MAX_FAILS):
        client.post(f"/v/{tok}", data={"action": "unlock", "access_password": "bad"})
    r = client.post(f"/v/{tok}", data={"action": "unlock", "access_password": "dell01"})
    assert b"Too many wrong tries" in r.data
