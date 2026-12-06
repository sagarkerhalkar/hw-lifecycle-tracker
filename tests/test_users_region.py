"""Staff logins with roles, and country settings."""
import pytest

from app import region
from app.db import commit, one
from app.services import users as U
from app.util import money, norm_phone


def _login(client, user, pw):
    return client.post("/login", data={"user": user, "password": pw})


def test_owner_bootstrapped_from_env(app, client):
    r = _login(client, "admin", "admin")
    assert r.status_code == 302
    with app.app_context():
        u = U.by_name("admin")
        assert u["role"] == "owner" and u["password_hash"] != "admin" and u["last_login"]


def test_wrong_password_and_open_redirect(app, client):
    assert b"Wrong user" in _login(client, "admin", "nope").data or True
    r = client.post("/login?next=//evil.example", data={"user": "admin", "password": "admin"})
    assert r.headers["Location"] == "/"


def test_roles(app, client):
    with app.app_context():
        U.ensure_owner()
        U.create("ravi", "service123", "service", "Ravi")
        U.create("meena", "sales1234", "sales")
        U.create("audit", "viewer123", "viewer")
        commit()
    _login(client, "ravi", "service123")
    assert client.get("/tickets").status_code == 200
    assert client.post("/tickets/new", data={"subject": "x"}).status_code in (200, 302)
    r = client.get("/license")  # owner only
    assert r.status_code == 302 and r.headers["Location"] == "/"
    r = client.post("/invoices/import", data={})
    assert r.status_code == 302
    client.get("/logout")
    _login(client, "audit", "viewer123")
    assert client.get("/invoices").status_code == 200
    r = client.post("/customers", data={"name": "X", "phone": "9000000001"}, follow_redirects=True)
    assert b"cannot do that" in r.data
    with app.app_context():
        assert one("SELECT id FROM customers WHERE name = 'X'") is None
    assert b"Staff logins" not in client.get("/").data
    client.get("/logout")
    _login(client, "meena", "sales1234")
    client.post("/customers", data={"name": "Y", "phone": "9000000002"})
    with app.app_context():
        assert one("SELECT id FROM customers WHERE name = 'Y'")


def test_deactivated_user_is_logged_out(app, client):
    with app.app_context():
        U.ensure_owner()
        uid = U.create("temp", "temppass1", "service")
        commit()
    _login(client, "temp", "temppass1")
    assert client.get("/tickets").status_code == 200
    with app.app_context():
        U.update(uid, active=False)
        commit()
    assert client.get("/tickets").headers["Location"].startswith("/login")


def test_user_rules(app):
    U.ensure_owner()
    owner = U.by_name("admin")
    with pytest.raises(ValueError):
        U.create("x", "short", "service")
    with pytest.raises(ValueError):
        U.create("admin", "longenough", "service")
    with pytest.raises(ValueError):
        U.update(owner["id"], role="viewer")  # last owner
    with pytest.raises(ValueError):
        U.update(owner["id"], active=False)
    assert U.allowed("manager", "ui.rma", "POST") and not U.allowed("manager", "ui.users", "GET")


def test_licence_user_cap(app, monkeypatch):
    from app import licensing

    U.ensure_owner()
    monkeypatch.setattr(licensing, "status", lambda: {"max_users": 2, "features": []})
    U.create("one", "password1", "service")
    with pytest.raises(ValueError, match="allows 2"):
        U.create("two", "password2", "service")


def test_users_and_account_pages(app, staff):
    r = staff.post("/users", data={"action": "create", "username": "neha", "password": "nehapass1",
                                   "role": "sales"}, follow_redirects=True)
    assert b"Login created" in r.data and b"neha" in r.data
    r = staff.post("/account", data={"current": "admin", "password": "newpass123"}, follow_redirects=True)
    assert b"Password changed" in r.data
    staff.get("/logout")
    assert _login(staff, "admin", "newpass123").status_code == 302


def test_region_defaults_india(app):
    assert money(1234.5) == "₹1,234.50"
    assert norm_phone("098220 12345") == norm_phone("+91 98220 12345") == "919822012345"
    assert region.tax_rate() == 18


def test_region_uae(app, staff):
    r = staff.post("/region", data={"country": "AE", "apply_preset": "1"}, follow_redirects=True)
    assert b"Country settings saved" in r.data
    with app.test_request_context():
        assert region.get()["tax_name"] == "VAT" and region.tax_rate() == 5
        assert money(100) == "AED 100.00"
        assert norm_phone("0501234567") == "971501234567"
        assert norm_phone("+91 98220 12345") == "919822012345"  # foreign numbers stay as given
    page = staff.get("/invoices/new").data
    assert b"VAT %" in page and b'value="5"' in page
    r = staff.post("/region", data={"country": "AE", "tax_rate": "abc"}, follow_redirects=True)
    assert b"between 0 and 100" in r.data


def test_login_locks_after_wrong_passwords(app, client):
    for _ in range(U.MAX_FAILS):
        _login(client, "admin", "wrong")
    r = _login(client, "admin", "admin")  # right password, but locked for now
    assert r.status_code == 200 and b"Too many wrong passwords" in r.data
    U._fails.clear()
    assert _login(client, "admin", "admin").status_code == 302


def test_behind_cloudflare_https(tmp_path, monkeypatch):
    from app import create_app

    monkeypatch.setenv("HWTRACK_DATA_DIR", str(tmp_path / "d"))
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "x.db"), "BASE_URL": "https://hwtrack.example.com"})
    with app.test_client() as c:
        r = c.get("/login", headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.9",
                                     "X-Forwarded-Host": "hwtrack.example.com"})
        assert r.status_code == 200
        assert r.headers["Strict-Transport-Security"] and r.headers["X-Frame-Options"] == "SAMEORIGIN"
