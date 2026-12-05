"""v1.3: payments, customer portal, bench work, signatures, reports, data import, low stock, backups, self-check."""
import io
import sqlite3
from datetime import datetime, timedelta

import pytest

from app import util
from app.db import all_, commit, init_db, one, run, set_setting
from app.services import assets as A
from app.services import backup, importer, intake, invoicing, payments, portal, reports, stock_alerts, system
from app.services import tickets as T
from app.services import users as U
from app.services import workshop as W

PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAMgAAABkCAIAAABM5OhcAAAA" + "A" * 400 + "=")


def _inv(acme):
    return one("SELECT * FROM invoices WHERE customer_id = ?", (acme,))


# ---------- payments ----------

def test_payments_balance_and_receipt(app, acme):
    inv = _inv(acme)
    assert payments.state(inv) == "unpaid" and payments.balance(inv) == inv["total"]
    payments.record(inv["id"], 50000, "upi", "UPI-123")
    assert payments.state(inv) == "part_paid"
    with pytest.raises(ValueError, match="Only"):
        payments.record(inv["id"], inv["total"], "cash")
    with pytest.raises(ValueError):
        payments.record(inv["id"], -5, "cash")
    payments.record(inv["id"], payments.balance(inv), "bank")
    assert payments.state(inv) == "paid" and not payments.outstanding()
    msgs = all_("SELECT * FROM notifications WHERE event = 'payment_received'")
    assert len(msgs) == 2 and "received by UPI" in msgs[0]["body"]


def test_upi_link_and_reminders(app, acme):
    inv = _inv(acme)
    assert payments.upi_link(inv) is None
    set_setting("upi_id", "shop@okhdfc")
    link = payments.upi_link(inv)
    assert link.startswith("upi://pay?pa=shop%40okhdfc") and f"am={inv['total']:.2f}" in link
    run("UPDATE invoices SET invoice_date = ? WHERE id = ?", ((util.today() - timedelta(days=10)).isoformat(), inv["id"]))
    assert payments.reminders() == 1
    assert payments.reminders() == 0  # same round: not sent twice
    body = one("SELECT body FROM notifications WHERE event = 'payment_reminder'")["body"]
    assert "/p/" in body


# ---------- customer portal ----------

def test_portal_page_issue_register_and_invoice(app, client, acme):
    url = portal.url_for_customer(acme)
    tok = url.rsplit("/", 1)[1]
    commit()
    r = client.get(f"/p/{tok}")
    assert r.status_code == 200 and b"SNA1" in r.data and b"Manufacturer warranty" in r.data
    assert r.headers["Cache-Control"] == "no-store"
    assert client.get("/p/not-a-real-token-at-all").status_code == 404
    a = A.get_asset_by_serial("SNA1")
    r = client.post(f"/p/{tok}", data={"action": "issue", "asset_id": a["id"], "problem": "Battery drains fast",
                                       "photos": (io.BytesIO(b"\xff\xd8\xff fake jpg"), "battery.jpg")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert b"created" in r.data
    t = one("SELECT * FROM tickets WHERE channel = 'portal'")
    assert t and t["asset_id"] == a["id"] and W.files(t["id"])[0]["actor"] == "customer"
    r = client.post(f"/p/{tok}", data={"action": "register", "brand": "HP", "model": "M126nw", "serial": "VNC12345",
                                       "category": "printer", "purchase_date": "2025-01-10"}, follow_redirects=True)
    assert b"registered" in r.data
    reg = A.get_asset_by_serial("VNC12345")
    assert reg["customer_id"] == acme and reg["serial_source"] == "customer_registered"
    inv = _inv(acme)
    set_setting("upi_id", "shop@okhdfc")
    commit()
    r = client.get(f"/p/{tok}/invoice/{inv['id']}")
    assert r.status_code == 200 and b"Pay with any UPI app" in r.data
    other = A.create_customer("Other", "9000000009")
    oinv = invoicing.create_invoice(other, [{"brand": "X", "model": "Y", "category": "mouse", "qty": 1, "unit_price": 10}])
    commit()
    assert client.get(f"/p/{tok}/invoice/{oinv}").status_code == 404  # never another customer's invoice


def test_portal_quote_approval(app, client, acme):
    a = A.get_asset_by_serial("SNA2")
    tid = T.create(acme, "Screen cracked", a["id"])
    for s in ("received", "diagnosed"):
        T.set_status(tid, s)
    T.set_status(tid, "awaiting_approval", quote_amount=8500)
    tok = portal.token_for(acme)
    commit()
    r = client.get(f"/p/{tok}")
    assert b"Waiting for your decision" in r.data
    client.post(f"/p/{tok}", data={"action": "approve", "ticket_id": tid})
    assert T.get(tid)["status"] == "approved"


def test_bot_portal_command(app, acme):
    r = intake.process({"channel": "whatsapp", "address": "9876543210", "text": "PORTAL"})
    assert "/p/" in r["reply"]
    r = intake.process({"channel": "whatsapp", "address": "9111111111", "text": "portal"})
    assert "could not find" in r["reply"]


def test_rotating_link_cancels_old_one(app, acme):
    old = portal.token_for(acme)
    new = portal.token_for(acme, rotate=True)
    assert old != new and portal.customer_by_token(old) is None and portal.customer_by_token(new)["id"] == acme


# ---------- bench work ----------

def test_assign_timer_and_workload(app, acme):
    U.ensure_owner()
    U.create("ravi", "service123", "service")
    tid = T.create(acme, "No display", A.get_asset_by_serial("SNA1")["id"])
    W.assign(tid, "ravi", util.today().isoformat())
    assert T.get(tid)["assigned_to"] == "ravi"
    assert one("SELECT * FROM notifications WHERE event = 'ticket_assigned'")
    with pytest.raises(ValueError):
        W.assign(tid, "nobody")
    util.NOW_OVERRIDE = datetime(2026, 12, 1, 10, 0, 0)
    W.start_timer(tid, "ravi")
    tid2 = T.create(acme, "Keyboard", A.get_asset_by_serial("SNA2")["id"])
    util.NOW_OVERRIDE = datetime(2026, 12, 1, 10, 45, 0)
    W.start_timer(tid2, "ravi")  # starting another job stops the first timer
    assert W.total_minutes(tid) == 45 and W.running_timer(tid2, "ravi")
    util.NOW_OVERRIDE = datetime(2026, 12, 1, 11, 0, 0)
    assert W.stop_timer(tid2, "ravi") == 15
    W.add_time(tid, "ravi", 30, "cleaned fan")
    assert W.total_minutes(tid) == 75
    with pytest.raises(ValueError):
        W.add_time(tid, "ravi", 0)
    assert [r["id"] for r in W.my_jobs("ravi")] == [tid]
    assert any(w["who"] == "ravi" for w in W.workload())


def test_photos_signatures_and_jobsheet(app, staff, acme):
    tid = T.create(acme, "Hinge broken", A.get_asset_by_serial("SNA1")["id"])
    commit()
    r = staff.post(f"/tickets/{tid}/files", data={"files": (io.BytesIO(b"\x89PNG fake"), "lid.png"), "label": "lid"},
                   content_type="multipart/form-data", follow_redirects=True)
    assert b"1 file(s) added" in r.data
    r = staff.post(f"/tickets/{tid}/files", data={"files": (io.BytesIO(b"MZ"), "virus.exe")},
                   content_type="multipart/form-data", follow_redirects=True)
    assert b"Photos" in r.data and len(W.files(tid)) == 1
    assert staff.get(f"/tickets/{tid}/sign/intake").status_code == 200
    r = staff.post(f"/tickets/{tid}/sign/intake", data={"signer": "Ramesh", "signature": ""}, follow_redirects=True)
    assert b"sign in the box" in r.data
    r = staff.post(f"/tickets/{tid}/sign/intake", data={"signer": "Ramesh", "signature": PNG}, follow_redirects=True)
    assert b"Signature saved" in r.data
    f = [x for x in W.files(tid) if x["kind"] == "signature_intake"][0]
    assert staff.get(f"/tickets/{tid}/files/{f['id']}").status_code == 200
    assert staff.get(f"/tickets/{tid}/files/9999").status_code == 404
    page = staff.get(f"/tickets/{tid}/jobsheet").data
    assert b"Ramesh" in page and b"Photos at receipt" in page


def test_bench_screens(app, staff, acme):
    tid = T.create(acme, "Slow", A.get_asset_by_serial("SNA1")["id"])
    commit()
    staff.post(f"/tickets/{tid}/assign", data={"assigned_to": "admin", "due_date": "2026-12-31"})
    staff.post(f"/tickets/{tid}/timer", data={"action": "start"})
    page = staff.get(f"/tickets/{tid}").data
    assert b"Stop timer" in page and b"Who, when, time and proof" in page
    assert b"Slow" in staff.get("/my-jobs").data
    T.set_status(tid, "received")
    commit()
    assert b"Slow" in staff.get("/board").data


# ---------- reports, import, low stock ----------

def test_reports_and_csv(app, staff, acme):
    inv = _inv(acme)
    payments.record(inv["id"], 1000, "cash")
    commit()
    s = reports.summary(util.today().replace(day=1).isoformat(), util.today().isoformat())
    assert s["sales"]["n"] == 1 and s["collected"]["total"] == 1000
    r = staff.get("/reports")
    assert r.status_code == 200 and b"Collected" in r.data
    r = staff.get("/reports/payments.csv")
    assert r.status_code == 200 and b"cash" in r.data and r.mimetype == "text/csv"
    assert staff.get("/reports/nope.csv").status_code == 404


def test_import_customers_and_devices(app):
    data = (importer.TEMPLATE + "Bad Row Ltd,,,,,,,,SER-NO-MODEL,,,\n,,,,,,,,,,,\n").encode()
    res = importer.import_file(data, "x.csv")
    assert res["customers"] == 2 and res["devices"] == 2 and len(res["errors"]) == 1
    assert "brand and model" in res["errors"][0]
    hp = A.get_asset_by_serial("VNC5X12345")
    assert hp["purchase_date"] == "2024-01-15" and A.coverage_on(hp["id"]) == "amc"
    res2 = importer.import_file(importer.TEMPLATE.encode(), "x.csv")
    assert res2["customers"] == 0 and len(res2["errors"]) == 2  # same serials already there, no duplicate customers
    assert one("SELECT count(*) n FROM customers WHERE name = 'Acme Pvt Ltd'")["n"] == 1


def test_import_screen(app, staff):
    r = staff.post("/import", data={"file": (io.BytesIO(importer.TEMPLATE.encode()), "c.csv")},
                   content_type="multipart/form-data")
    assert b"device(s) added" in r.data
    assert b"name,phone" in staff.get("/import/template.csv").data


def test_low_stock_alert(app):
    pid = A.get_or_create_product("Kingston", "8GB DDR4", "ram", 36)
    A.receive_stock(pid, ["K1"], "Redington")
    run("UPDATE products SET reorder_level = 3 WHERE id = ?", (pid,))
    assert [r["qty"] for r in stock_alerts.low_stock()] == [1]
    assert stock_alerts.check() == 1
    stock_alerts.check()
    assert len(all_("SELECT * FROM notifications WHERE event = 'low_stock' AND channel = 'google_chat'")) == 1


# ---------- reliability ----------

def test_backup_verify_restore(app, acme):
    name = backup.make_backup("test")
    assert backup.list_backups()[0]["name"] == name
    path = backup.backup_dir() / name
    ok, msg, plain = backup.verify_file(path)
    assert ok, msg
    A.create_customer("Added after backup", "9000011111")
    commit()
    safety = backup.restore(path)
    assert safety and one("SELECT id FROM customers WHERE name = 'Added after backup'") is None
    assert one("SELECT id FROM customers WHERE id = ?", (acme,))
    bad = backup.backup_dir() / "hwtrack-bad.db.gz"
    bad.write_bytes(b"not a database")
    with pytest.raises(ValueError):
        backup.restore(bad)


def test_backup_prune_and_auto(app):
    for _ in range(4):
        backup.make_backup("t")
    assert backup.prune(keep=2) >= 2 and len(backup.list_backups()) == 2
    set_setting("backup_last_at", util.now_s())
    assert backup.auto_backup() is None  # recent backup: nothing to do
    set_setting("backup_last_at", (util.now() - timedelta(hours=30)).strftime("%Y-%m-%d %H:%M:%S"))
    assert backup.auto_backup()


def test_backup_offsite_copy(app, tmp_path):
    app.config["BACKUP_COPY_TO"] = str(tmp_path / "usb")
    name = backup.make_backup("t")
    assert (tmp_path / "usb" / name).exists()


def test_self_check_and_jobs(app):
    from app.services import jobs

    res = jobs.run_all()
    assert res["backup"]  # first run makes a backup
    checks = {n: lvl for n, lvl, _ in system.checks()}
    assert checks["Database"] == "ok" and checks["Backups"] == "ok" and checks["Scheduler"] == "ok"
    assert system.overall([("a", "ok", ""), ("b", "warn", "")]) == "warn"


def test_error_page_records_reference(app, staff, monkeypatch):
    monkeypatch.setattr(reports, "summary", lambda *a: 1 / 0)
    r = staff.get("/reports")
    assert r.status_code == 500 and b"reference" in r.data
    e = one("SELECT * FROM app_errors")
    assert e and "ZeroDivisionError" in e["error"] and e["ref"].encode() in r.data


def test_upgrade_is_repeatable(app, tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    init_db(conn)
    init_db(conn)  # running twice is safe
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tickets)")}
    assert {"assigned_to", "due_date"} <= cols
    conn.close()


def test_system_and_feedback_screens(app, staff, client):
    staff.post("/system/backup")
    page = staff.get("/system").data
    assert b"Health checks" in page and b"hwtrack-" in page
    name = backup.list_backups()[0]["name"]
    assert staff.get(f"/system/backups/{name}").status_code == 200
    assert staff.get("/system/backups/../../etc/passwd").status_code == 404
    r = staff.post("/feedback", data={"kind": "bug", "page": "/tickets", "message": "Button too small"},
                   follow_redirects=True)
    assert b"Thank you" in r.data and one("SELECT * FROM feedback")["kind"] == "bug"


def test_new_role_rules(app, client, acme):
    U.ensure_owner()
    U.create("ravi", "service123", "service")
    U.create("meena", "sales1234", "sales")
    U.create("mgr", "manager12", "manager")
    commit()
    inv = _inv(acme)
    client.post("/login", data={"user": "ravi", "password": "service123"})
    client.post(f"/invoices/{inv['id']}/payments", data={"amount": "100", "method": "cash"})
    assert not payments.for_invoice(inv["id"])  # service cannot take money
    assert client.get("/system").status_code == 302
    client.get("/logout")
    client.post("/login", data={"user": "meena", "password": "sales1234"})
    client.post(f"/invoices/{inv['id']}/payments", data={"amount": "100", "method": "cash"})
    assert len(payments.for_invoice(inv["id"])) == 1
    client.get("/logout")
    client.post("/login", data={"user": "mgr", "password": "manager12"})
    assert client.get("/system").status_code == 200
    backup.make_backup("t")
    commit()
    name = backup.list_backups()[0]["name"]
    assert client.get(f"/system/backups/{name}").status_code == 302  # owner only
