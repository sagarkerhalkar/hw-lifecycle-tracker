"""Delete options, recycle bin and merging customers (v1.5)."""
import pytest

from app.db import commit, one, run
from app.services import assets as A
from app.services import intake, invoicing, payments, shipping, trash
from app.services import tickets as T
from app.services import users as U
from app.services import vendor_rma as V


def _inv(cid):
    return one("SELECT id FROM invoices WHERE customer_id = ? ORDER BY id DESC", (cid,))["id"]


def test_invoice_delete_removes_devices_and_restore_brings_them_back(app, acme):
    iid = _inv(acme)
    assert A.get_asset_by_serial("SNA1")
    bin_id, msg = trash.delete("invoice", iid, "admin")
    assert "Recycle bin" in msg
    assert not A.get_asset_by_serial("SNA1") and not one("SELECT 1 FROM invoices WHERE id = ?", (iid,))
    assert not one("SELECT 1 FROM warranties")
    trash.restore(bin_id, "admin")
    a = A.get_asset_by_serial("SNA1")
    assert a and a["customer_id"] == acme and one("SELECT count(*) n FROM warranties")["n"] == 2
    with pytest.raises(trash.Blocked):
        trash.restore(bin_id, "admin")  # only once


def test_stock_unit_goes_back_on_the_shelf(app):
    cid = A.create_customer("Shop buyer", "9000000001")
    pid = A.get_or_create_product("HP", "ProBook 440", "laptop", 12)
    A.receive_stock(pid, ["STK1"], supplier="Redington")
    invoicing.create_invoice(cid, [{"product_id": pid, "qty": 1, "unit_price": 50000, "serials": "STK1"}])
    iid = _inv(cid)
    bin_id, msg = trash.delete("invoice", iid, "admin")
    a = A.get_asset_by_serial("STK1")
    assert a["status"] == "in_stock" and a["customer_id"] is None and a["invoice_id"] is None
    assert "back into stock" in msg and not one("SELECT 1 FROM warranties WHERE asset_id = ?", (a["id"],))
    # sold again on a new invoice: the old invoice can no longer be restored over it
    invoicing.create_invoice(cid, [{"product_id": pid, "qty": 1, "unit_price": 49000, "serials": "STK1"}])
    with pytest.raises(trash.Blocked, match="changed"):
        trash.restore(bin_id, "admin")


def test_invoice_with_payment_is_protected(app, acme):
    iid = _inv(acme)
    payments.record(iid, 1000, "upi", "UTR1", notify_customer=False)
    with pytest.raises(trash.Blocked, match="payment"):
        trash.delete("invoice", iid, "admin")
    pid = one("SELECT id FROM payments WHERE invoice_id = ?", (iid,))["id"]
    trash.delete("payment", pid, "admin")
    trash.delete("invoice", iid, "admin")


def test_customer_with_history_must_be_merged_not_deleted(app, acme):
    with pytest.raises(trash.Blocked, match="Merge"):
        trash.delete("customer", acme, "admin")
    r = intake.process({"channel": "whatsapp", "address": "9111100000", "display_name": "Acme IT",
                        "text": "printer jammed"})
    dup = r["customer_id"]
    intake.process({"channel": "whatsapp", "address": "9111100000", "text": "SKIP"})
    tid = one("SELECT id FROM tickets WHERE customer_id = ?", (dup,))["id"]
    msg = trash.merge_customers(dup, acme, "admin")
    assert "Merged" in msg
    assert T.get(tid)["customer_id"] == acme
    assert A.find_customer_by_identity("whatsapp", "9111100000")["id"] == acme
    assert not one("SELECT 1 FROM customers WHERE id = ?", (dup,))
    empty = A.create_customer("Wrong number", "9222200000")
    trash.delete("customer", empty, "admin")


def test_ticket_delete_takes_its_couriers_and_rmas(app, acme):
    a = A.get_asset_by_serial("SNA1")
    tid = T.create(acme, "Fan noise", a["id"])
    shipping.create(tid, "pickup", "AWB100", "bluedart")
    vid = V.save_vendor("Dell Pune", "oem")
    rid = V.create(a["id"], vid, tid, "fan")
    intake.process({"channel": "whatsapp", "address": "9876543210", "text": T.get(tid)["number"]})
    run("UPDATE messages SET ticket_id = ? WHERE address = '9876543210'", (tid,))
    bin_id, _ = trash.delete("ticket", tid, "admin")
    assert not T.get(tid) and not one("SELECT 1 FROM shipments") and not V.get(rid)
    assert one("SELECT count(*) n FROM messages WHERE ticket_id IS NULL")["n"] >= 1  # chats stay in the inbox
    assert A.get_asset(a["id"])["status"] == "in_use"
    trash.restore(bin_id, "admin")
    assert T.get(tid) and V.get(rid) and one("SELECT 1 FROM shipments WHERE awb = 'AWB100'")


def test_ticket_with_replacement_is_history(app, acme):
    a = A.get_asset_by_serial("SNA2")
    tid = T.create(acme, "Dead on arrival", a["id"])
    new_id = A.replace_asset(a["id"], "SNA2-NEW", ticket_id=tid)
    run("UPDATE tickets SET replacement_asset_id = ? WHERE id = ?", (new_id, tid))
    with pytest.raises(trash.Blocked, match="replacement"):
        trash.delete("ticket", tid, "admin")


def test_rma_vendor_product_plan_rules(app, acme):
    a = A.get_asset_by_serial("SNA1")
    vid = V.save_vendor("Rashi", "distributor")
    rid = V.create(a["id"], vid, None, "dead")
    with pytest.raises(trash.Blocked, match="RMA"):
        trash.delete("vendor", vid, "admin")
    trash.delete("rma", rid, "admin")
    trash.delete("vendor", vid, "admin")
    with pytest.raises(trash.Blocked):
        trash.delete("product", a["product_id"], "admin")
    pid = A.get_or_create_product("Logi", "M90", "mouse", 12)
    trash.delete("product", pid, "admin")
    plan = run("INSERT INTO plans(name, kind, months, price) VALUES('AMC 1y', 'amc', 12, 999)")
    kid = invoicing.create_contract(acme, plan, [a["id"]], price=999)
    with pytest.raises(trash.Blocked, match="contract"):
        trash.delete("plan", plan, "admin")
    trash.delete("contract", kid, "admin")
    assert not one("SELECT 1 FROM warranties WHERE contract_id = ?", (kid,))
    trash.delete("plan", plan, "admin")


def test_staff_login_rules(app):
    U.ensure_owner()
    U.create("amit", "Amit123", "service")
    with pytest.raises(trash.Blocked, match="own login"):
        trash.delete("user", U.by_name("admin")["id"], "admin")
    trash.delete("user", U.by_name("amit")["id"], "admin")
    assert not U.by_name("amit")


def test_buttons_permissions_and_recycle_bin_page(app, staff, acme):
    a = A.get_asset_by_serial("SNA1")
    tid = T.create(acme, "Hinge broken", a["id"])
    run("UPDATE tickets SET assigned_to = 'admin' WHERE id = ?", (tid,))
    commit()
    page = staff.get(f"/tickets/{tid}").get_data(as_text=True)
    assert "Delete ticket" in page
    assert "Remove from list" in staff.get("/my-jobs").get_data(as_text=True)
    r = staff.post(f"/my-jobs/{tid}/remove", follow_redirects=True)
    assert "removed from admin" in r.get_data(as_text=True) and T.get(tid)["assigned_to"] is None
    r = staff.post(f"/delete/ticket/{tid}", data={"gone_page": "1"}, follow_redirects=True)
    assert "Deleted Ticket" in r.get_data(as_text=True)
    bin_page = staff.get("/recycle-bin").get_data(as_text=True)
    assert "Hinge broken" in bin_page and "Restore" in bin_page
    rec = one("SELECT id FROM deleted_records ORDER BY id DESC")["id"]
    r = staff.post("/recycle-bin", data={"id": rec}, follow_redirects=True)
    assert "Restored" in r.get_data(as_text=True) and T.get(tid)
    r = staff.post(f"/delete/customer/{acme}", follow_redirects=True)
    assert "Cannot delete" in r.get_data(as_text=True)
    for path in ("/customers", f"/customers/{acme}", "/invoices", "/products", "/contracts", "/vendors", "/rmas",
                 "/shipments", "/tickets", "/assets", "/users", f"/invoices/{_inv(acme)}"):
        assert staff.get(path).status_code == 200, path
    # a service engineer cannot delete
    U.create("ravi", "Ravi123", "service")
    commit()
    staff.get("/logout")
    staff.post("/login", data={"user": "ravi", "password": "Ravi123"})
    r = staff.post(f"/delete/ticket/{tid}", follow_redirects=True)
    assert "cannot do that" in r.get_data(as_text=True) and T.get(tid)
    assert "Delete ticket" not in staff.get(f"/tickets/{tid}").get_data(as_text=True)


def test_purge_empties_old_entries(app, acme):
    trash.delete("invoice", _inv(acme), "admin")
    run("UPDATE deleted_records SET deleted_at = '2000-01-01 00:00:00'")
    assert trash.purge() == 1
    assert not one("SELECT 1 FROM deleted_records")


def test_assembled_pc_invoice_removes_parts_too(app):
    cid = A.create_customer("Ravi", "9867055443")
    pid = A.get_or_create_product("Assembled", "Office PC", "desktop", 12)
    invoicing.create_invoice(cid, [{"product_id": pid, "qty": 1, "unit_price": 40000, "serials": "PC1",
                                    "warranty_by": "shop",
                                    "components": "ssd, Samsung 980 1TB, SSDX1, 60\nhdd, WD Blue 2TB, HDDX1, 24"}])
    assert A.get_asset_by_serial("SSDX1")["parent_asset_id"] == A.get_asset_by_serial("PC1")["id"]
    bin_id, _ = trash.delete("invoice", _inv(cid), "admin")
    assert not A.get_asset_by_serial("PC1") and not A.get_asset_by_serial("SSDX1")
    trash.restore(bin_id, "admin")
    assert A.get_asset_by_serial("HDDX1")["parent_asset_id"] == A.get_asset_by_serial("PC1")["id"]


def test_link_unknown_serial_registers_it_for_the_customer(app, staff, acme):
    tid = T.create(acme, "ssd")
    commit()
    r = staff.post(f"/tickets/{tid}", data={"action": "link_asset", "serial": "ssdx99", "brand": "Kingston",
                                             "model": "A400 480GB"}, follow_redirects=True)
    assert "registered for this customer" in r.get_data(as_text=True)
    t = T.get(tid)
    a = A.get_asset(t["asset_id"])
    assert a["serial"] == "SSDX99" and a["customer_id"] == acme and t["coverage"] == "chargeable"
    assert "Send to vendor" in staff.get(f"/tickets/{tid}").get_data(as_text=True)
    r = staff.post(f"/tickets/{tid}", data={"action": "link_asset", "serial": "SNA1"}, follow_redirects=True)
    assert "Asset linked" in r.get_data(as_text=True) and T.get(tid)["coverage"] == "oem"


def test_sell_from_stock_by_scanning_only_the_serial(app, staff):
    from app.services import invoicing  # noqa: F401

    cid = A.create_customer("Walk-in buyer", "9000000099")
    pid = A.get_or_create_product("Dell", "Vostro 3520", "laptop", 12)
    other = A.get_or_create_product("HP", "250 G9", "laptop", 12)
    A.receive_stock(pid, ["VOS1", "VOS2"], supplier="Redington")
    commit()
    page = staff.get("/invoices/new").get_data(as_text=True)
    assert "2 in stock" in page and "Pick the unit from your stock" in page
    r = staff.get("/stock/lookup?serials=vos1,NEWX").get_json()
    assert r[0]["status"] == "in_stock" and r[0]["product_id"] == pid and not r[1]["found"]
    # product left empty: it is taken from stock
    staff.post("/invoices/new", data={"customer_id": cid, "line_count": 1, "kind_0": "product", "qty_0": 1,
                                      "price_0": 50000, "serials_0": "vos1"})
    a = A.get_asset_by_serial("VOS1")
    assert a["status"] != "in_stock" and a["customer_id"] == cid and a["product_id"] == pid
    # a stock serial on the wrong product is refused with a clear message
    r = staff.post("/invoices/new", data={"customer_id": cid, "line_count": 1, "kind_0": "product", "qty_0": 1,
                                          "product_0": other, "price_0": 1, "serials_0": "VOS2"}, follow_redirects=True)
    assert "in stock as a different product" in r.get_data(as_text=True)
    assert A.get_asset_by_serial("VOS2")["status"] == "in_stock"


def test_invoice_form_can_search_stock(app, staff):
    pid = A.get_or_create_product("Dell", "Inspiron 15", "laptop", 12)
    A.receive_stock(pid, ["DL5440A1", "DL5440A2"], supplier="Redington")
    commit()
    rows = staff.get("/stock/search?q=inspiron").get_json()
    assert {r["serial"] for r in rows} == {"DL5440A1", "DL5440A2"} and rows[0]["product"] == "Dell Inspiron 15"
    assert [r["serial"] for r in staff.get("/stock/search?q=40A2").get_json()] == ["DL5440A2"]
    page = staff.get("/invoices/new").get_data(as_text=True)
    assert "Pick the unit from your stock" in page and "stockdl_N" in page


def test_inbox_shows_why_a_reply_was_not_delivered(app, staff, monkeypatch):
    import app.services.notify as N

    monkeypatch.setattr(N, "_deliver", lambda *a, **k: ("failed", '{"error":{"message":"Error validating access '
                                                                     'token","type":"OAuthException","code":190}}'))
    intake.process({"channel": "whatsapp", "address": "919000011111", "text": "hi", "external_id": "d1"})
    commit()
    page = staff.get("/inbox").get_data(as_text=True)
    assert "NOT delivered" in page and "token has expired or is wrong" in page
