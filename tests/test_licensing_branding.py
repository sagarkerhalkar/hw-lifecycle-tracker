from datetime import date, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app import licensing, util
from app.db import commit, get_db
from app.licensing import ACT_PREFIX, PREFIX, sign_payload
from app.services import assets as A
from app.services import invoicing


class Vendor:
    """A throwaway vendor: issues licence keys and activation codes like tools/license_tool.py does."""

    def __init__(self, tmp_path, monkeypatch):
        key = Ed25519PrivateKey.generate()
        self.pub = key.public_key().public_bytes(serialization.Encoding.PEM,
                                                 serialization.PublicFormat.SubjectPublicKeyInfo)
        self.priv = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption())
        monkeypatch.setenv("LICENSE_PUBLIC_KEY", self.pub.decode())
        import tools.license_tool as lt

        (tmp_path / "vendor").mkdir()
        (tmp_path / "vendor" / "private_key.pem").write_bytes(self.priv)
        (tmp_path / "public.pem").write_bytes(self.pub)
        monkeypatch.setattr(lt, "PRIVATE", tmp_path / "vendor" / "private_key.pem")
        monkeypatch.setattr(lt, "LEDGER", tmp_path / "vendor" / "ledger.json")
        monkeypatch.setattr(lt, "VENDOR_DIR", tmp_path / "vendor")
        monkeypatch.setattr(lt, "PUBLIC", tmp_path / "public.pem")
        self.lt = lt

    def key(self, **kw):
        payload = self.lt.issue_payload("Sharma IT", kw.pop("edition", "business"))
        payload.update(kw)
        ledger = self.lt._ledger()
        ledger["licences"][payload["lid"]] = payload
        self.lt._save(ledger)
        return sign_payload(PREFIX, payload, self.priv)

    def activation_for_request(self, request, force=False):
        ledger = self.lt._ledger()
        code = self.lt.activation_for(request, ledger, self.priv, force)
        self.lt._save(ledger)
        return code

    def install(self, **kw):
        """Enter a key and activate this machine offline, as a dealer would."""
        key = self.key(**kw)
        licensing.enter_key(key)
        licensing.apply_activation(self.activation_for_request(licensing.request_code()))
        commit()
        return key


@pytest.fixture
def vendor(tmp_path, monkeypatch):
    return Vendor(tmp_path, monkeypatch)


def test_trial_by_default_then_ends(app):
    s = licensing.status()
    assert s["state"] == "trial" and s["days_left"] == licensing.TRIAL_DAYS
    util.NOW_OVERRIDE = util.now() + timedelta(days=licensing.TRIAL_DAYS + 1)
    assert licensing.status()["state"] == "trial_ended"
    cid = A.create_customer("X", "9000000001")
    with pytest.raises(licensing.LicenseError):
        invoicing.create_invoice(cid, [{"brand": "HP", "model": "Z", "unit_price": 1, "serials": "Z1"}])


def test_offline_activation_flow(app, vendor):
    key = vendor.key()
    p, ok, msg = licensing.enter_key(key)
    assert not ok and "offline" in msg
    s = licensing.status()
    assert s["state"] == "activation_pending" and licensing.can_write()
    req = licensing.request_code()
    assert req.startswith("HWR1.")
    licensing.apply_activation(vendor.activation_for_request(req))
    s = licensing.status()
    assert s["state"] == "licensed" and s["activated"] and s["licensee"] == "Sharma IT"


def test_server_count_is_enforced(app, vendor):
    key = vendor.key(servers=1)
    licensing.enter_key(key)
    vendor.activation_for_request(licensing.request_code())
    import base64
    import json

    lid = licensing.decode(key)["lid"]
    other = "HWR1." + base64.urlsafe_b64encode(json.dumps({"lid": lid, "machine": "OTHERSERVER00001"}).encode()).decode()
    with pytest.raises(ValueError, match="already active"):
        vendor.activation_for_request(other)
    vendor.activation_for_request(licensing.request_code())  # same server again is fine (reinstall)


def test_codes_for_other_machines_or_licences_are_rejected(app, vendor):
    key = vendor.key()
    licensing.enter_key(key)
    lid = licensing.decode(key)["lid"]
    wrong_machine = sign_payload(ACT_PREFIX, {"lid": lid, "machine": "DEADBEEF00000000"}, vendor.priv)
    with pytest.raises(licensing.LicenseError, match="for server"):
        licensing.apply_activation(wrong_machine)
    wrong_lid = sign_payload(ACT_PREFIX, {"lid": "XXXX", "machine": licensing.machine_id()}, vendor.priv)
    with pytest.raises(licensing.LicenseError, match="different licence"):
        licensing.apply_activation(wrong_lid)


def test_tampered_key_rejected(app, vendor):
    head, body, sig = vendor.key().split(".")
    import base64
    import json

    data = json.loads(base64.urlsafe_b64decode(body + "=="))
    data["edition"] = "enterprise"
    forged = base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    with pytest.raises(licensing.LicenseError):
        licensing.enter_key(f"{head}.{forged}.{sig}")


def test_unactivated_blocks_sales_but_never_service(app, vendor, acme):
    licensing.enter_key(vendor.key())
    util.NOW_OVERRIDE = util.now() + timedelta(days=licensing.ACTIVATION_GRACE_DAYS + 1)
    assert licensing.status()["state"] == "not_activated"
    with pytest.raises(licensing.LicenseError):
        invoicing.create_invoice(acme, [{"brand": "HP", "model": "Z", "unit_price": 1, "serials": "NEW1"}])
    # repairs keep working: replace a disk in a customer's PC
    pc = A.get_asset_by_serial("SNA1")
    new = A.replace_part(pc["id"], "NEWDISK1", "ssd", old_serial="OLDDISK1", source="purchased", warranty_rule="parent")
    assert A.get_asset(new)["parent_asset_id"] == pc["id"]


def test_no_limit_on_devices_or_parts(app, vendor):
    vendor.install(edition="starter")
    cid = A.create_customer("Big buyer", "9000000002")
    serials = " ".join(f"BULK{i:04d}" for i in range(600))
    invoicing.create_invoice(cid, [{"brand": "Logi", "model": "M100", "category": "laptop", "qty": 600,
                                    "unit_price": 1, "serials": serials}])
    assert get_db().execute("SELECT count(*) n FROM assets").fetchone()["n"] == 600


def test_expiry_grace_then_expired(app, vendor):
    vendor.install(expires=(date.today() - timedelta(days=3)).isoformat())
    assert licensing.status()["state"] == "grace" and licensing.can_write()
    key = vendor.key(expires=(date.today() - timedelta(days=40)).isoformat())
    licensing.enter_key(key)
    licensing.apply_activation(vendor.activation_for_request(licensing.request_code()))
    assert licensing.status()["state"] == "expired" and not licensing.can_write()


def test_online_activation_and_move_with_licence_server(app, vendor, monkeypatch):
    import tools.license_server as ls

    monkeypatch.setattr(ls, "PUBLIC", vendor.lt.PUBLIC)
    client = ls.app.test_client()
    monkeypatch.setattr(licensing, "_server", lambda path, payload: client.post(path, json=payload).get_json())
    app.config["LICENSE_SERVER_URL"] = "https://licence.example"
    p, ok, msg = licensing.enter_key(vendor.key(servers=1))
    assert ok and licensing.status()["state"] == "licensed"
    assert licensing.check_online() == "ok"
    licensing.deactivate()
    assert licensing.status()["state"] == "activation_pending"
    ok, _ = licensing.activate_online()
    assert ok
    # vendor revokes -> next check marks it revoked
    ledger = vendor.lt._ledger()
    ledger["licences"][p["lid"]]["revoked"] = True
    vendor.lt._save(ledger)
    assert licensing.check_online() == "revoked" and licensing.status()["state"] == "revoked"


def test_edition_features(client, app, vendor):
    vendor.install(edition="starter")
    commit()
    r = client.post("/api/health", json={"serial": "NA"}, headers={"X-API-Key": "test-key"})
    assert r.status_code == 403 and not licensing.has_feature("telegram")
    vendor.install(edition="enterprise")
    assert licensing.has_feature("white_label") and licensing.has_feature("health")


def test_branding_shows_everywhere(app, staff, vendor):
    vendor.install(white_label=True)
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


def test_licence_page_actions(app, staff, vendor):
    assert staff.get("/license").status_code == 200
    assert staff.post("/license", data={"action": "key", "key": "garbage"}).status_code == 302
    key = vendor.key()
    staff.post("/license", data={"action": "key", "key": key})
    page = staff.get("/license").data.decode()
    assert "HWR1." in page  # request code shown for offline activation


def test_failed_notifications_are_retried(app, acme):
    from app.services import notify

    get_db().execute("UPDATE notifications SET status = 'failed'")
    notify.retry_failed()
    row = get_db().execute("SELECT status, attempts FROM notifications LIMIT 1").fetchone()
    assert row["status"] == "dry_run" and row["attempts"] == 2
