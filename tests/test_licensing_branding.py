from datetime import date, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app import licensing, util
from app.db import commit, get_db, set_setting
from app.services import assets as A
from app.services import invoicing


@pytest.fixture
def vendor(monkeypatch):
    """A throwaway vendor key pair; returns a function that issues keys."""
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    monkeypatch.setenv("LICENSE_PUBLIC_KEY", pub.decode())
    priv = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    from tools.license_tool import sign

    def issue(**kw):
        payload = {"lid": "L1", "licensee": "Sharma IT", "edition": "business", "issued": date.today().isoformat(),
                   "expires": (date.today() + timedelta(days=365)).isoformat()}
        payload.update(kw)
        return sign(payload, priv)
    return issue


def test_trial_by_default_then_ends(app):
    s = licensing.status()
    assert s["state"] == "trial" and s["days_left"] == licensing.TRIAL_DAYS
    util.NOW_OVERRIDE = util.now() + timedelta(days=licensing.TRIAL_DAYS + 1)
    assert licensing.status()["state"] == "trial_ended"
    cid = A.create_customer("X", "9000000001")
    with pytest.raises(licensing.LicenseError):
        invoicing.create_invoice(cid, [{"brand": "HP", "model": "Z", "unit_price": 1, "serials": "Z1"}])


def test_activate_valid_key_and_limits(app, vendor):
    licensing.activate(vendor(edition="starter", max_assets=2))
    s = licensing.status()
    assert s["state"] == "licensed" and s["licensee"] == "Sharma IT" and s["max_assets"] == 2
    assert not licensing.has_feature("telegram") and licensing.has_feature("whatsapp")
    cid = A.create_customer("X", "9000000001")
    invoicing.create_invoice(cid, [{"brand": "HP", "model": "Z", "qty": 2, "unit_price": 1, "serials": "Z1 Z2"}])
    with pytest.raises(licensing.LicenseError):
        invoicing.create_invoice(cid, [{"brand": "HP", "model": "Z", "unit_price": 1, "serials": "Z3"}])


def test_tampered_key_rejected(app, vendor):
    key = vendor()
    head, body, sig = key.split(".")
    import base64
    import json

    data = json.loads(base64.urlsafe_b64decode(body + "=="))
    data["edition"] = "enterprise"
    forged = base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    with pytest.raises(licensing.LicenseError):
        licensing.activate(f"{head}.{forged}.{sig}")


def test_machine_binding(app, vendor):
    with pytest.raises(licensing.LicenseError):
        licensing.activate(vendor(machine="DEADBEEF00000000"))
    licensing.activate(vendor(machine=licensing.machine_id()))
    assert licensing.status()["state"] == "licensed"


def test_expiry_grace_then_expired(app, vendor):
    licensing.activate(vendor(expires=(date.today() - timedelta(days=3)).isoformat()))
    assert licensing.status()["state"] == "grace" and licensing.can_write()
    set_setting("license_key", vendor(expires=(date.today() - timedelta(days=40)).isoformat()))
    assert licensing.status()["state"] == "expired" and not licensing.can_write()


def test_enterprise_white_label_and_health_gate(client, app, vendor):
    licensing.activate(vendor(edition="starter"))
    A.create_customer("X", "9000000001")
    commit()
    r = client.post("/api/health", json={"serial": "NA"}, headers={"X-API-Key": "test-key"})
    assert r.status_code == 403
    licensing.activate(vendor(edition="enterprise"))
    commit()
    assert licensing.has_feature("white_label") and licensing.has_feature("health")


def test_branding_shows_everywhere(app, staff, vendor):
    licensing.activate(vendor(white_label=True))
    commit()
    r = staff.post("/branding", data={"brand_name": "Sharma IT Solutions", "brand_color": "#0a7d4f",
                                      "brand_sidebar_color": "#0b2e1f", "brand_product_name": "Sharma Care",
                                      "support_phone": "+91 98220 00000", "hide_powered_by": "1"})
    assert r.status_code == 302
    page = staff.get("/").data.decode()
    assert "Sharma IT Solutions" in page and "#0a7d4f" in page and "Powered by" not in page
    assert b"Sharma IT Solutions" in staff.get("/support").data
    from app.services import notify

    assert "Sharma IT Solutions" in notify.render(notify.CUSTOMER_TEMPLATES, "sale_registered", {})
    assert staff.post("/branding", data={"brand_color": "red"}).status_code == 302  # rejected with a message
    assert get_db().execute("SELECT value FROM settings WHERE key = 'brand_color'").fetchone()["value"] == "#0a7d4f"


def test_powered_by_stays_without_white_label(app, staff):
    staff.post("/branding", data={"brand_name": "Trial Co", "brand_color": "#1f6feb",
                                  "brand_sidebar_color": "#111827", "hide_powered_by": "1"})
    assert "Powered by" in staff.get("/").data.decode()


def test_pwa_files(client):
    m = client.get("/manifest.webmanifest").get_json()
    assert m["display"] == "standalone" and m["icons"]
    assert client.get("/sw.js").status_code == 200
    assert client.get("/offline").status_code == 200


def test_licence_page(app, staff):
    assert staff.get("/license").status_code == 200
    r = staff.post("/license", data={"key": "garbage"})
    assert r.status_code == 302


def test_failed_notifications_are_retried(app, acme):
    from app.services import notify

    get_db().execute("UPDATE notifications SET status = 'failed'")
    notify.retry_failed()
    row = get_db().execute("SELECT status, attempts FROM notifications LIMIT 1").fetchone()
    assert row["status"] == "dry_run" and row["attempts"] == 2
