"""Commercial licensing.

A licence key is a signed JSON document:  HWT1.<base64url payload>.<base64url Ed25519 signature>

* The vendor signs keys with a PRIVATE key that never leaves the vendor's machine (tools/license_tool.py).
* Every installation verifies keys with the PUBLIC key below - no internet needed, so offline sites work.
* A key can carry: licensee, edition, asset / user limits, features, expiry, support end date, and optionally the
  machine ID it is bound to.
* Without a key the app runs a 30-day trial with all features.
* Optional online check (LICENSE_SERVER_URL) lets the vendor revoke a key; if the server cannot be reached the
  app keeps working (offline grace).
"""
import base64
import hashlib
import json
import os
import platform
import uuid
from datetime import date, timedelta
from pathlib import Path

from flask import current_app

from .db import get_db, get_setting, set_setting
from .util import today

PREFIX = "HWT1"
TRIAL_DAYS = 30
GRACE_DAYS = 15

# Replace with your own public key (tools/license_tool.py keygen writes it to app/license_public_key.txt).
PUBLIC_KEY_FILE = Path(__file__).with_name("license_public_key.txt")

EDITIONS = {
    "starter": {"label": "Starter", "max_assets": 500, "max_users": 3,
                "features": ["invoicing", "assets", "tickets", "shipping", "whatsapp", "email", "web_form"]},
    "business": {"label": "Business", "max_assets": 5000, "max_users": 15,
                 "features": ["invoicing", "assets", "tickets", "shipping", "whatsapp", "email", "web_form",
                              "telegram", "google_chat", "health", "amc", "api", "tracking_api"]},
    "enterprise": {"label": "Enterprise", "max_assets": None, "max_users": None,
                   "features": ["*"]},
}
ALL_FEATURES = sorted({f for e in EDITIONS.values() for f in e["features"] if f != "*"} | {"white_label"})


class LicenseError(ValueError):
    pass


def _b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def b64e(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def public_key_pem():
    env = os.environ.get("LICENSE_PUBLIC_KEY")
    if env:
        return env.replace("\\n", "\n").encode()
    if PUBLIC_KEY_FILE.exists():
        return PUBLIC_KEY_FILE.read_bytes()
    return None


def machine_id():
    """Stable ID for this computer: hash of host name + network card address. Shown on the Licence page."""
    raw = f"{platform.node()}|{uuid.getnode()}|{platform.system()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16].upper()


def decode(key, pem=None):
    """Verify a key's signature and return its payload, or raise LicenseError."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.serialization import load_pem_public_key

    key = (key or "").strip().replace("\n", "").replace(" ", "")
    parts = key.split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise LicenseError("This does not look like a licence key")
    pem = pem or public_key_pem()
    if not pem:
        raise LicenseError("No vendor public key is installed in this copy of the software")
    try:
        load_pem_public_key(pem).verify(_b64d(parts[2]), f"{parts[0]}.{parts[1]}".encode())
    except (InvalidSignature, ValueError) as exc:
        raise LicenseError("Licence key signature is not valid") from exc
    return json.loads(_b64d(parts[1]))


def _install_date():
    d = get_setting("install_date")
    if not d:
        d = today().isoformat()
        set_setting("install_date", d)
        get_db().commit()
    return date.fromisoformat(d)


def status():
    """Current licence state for this installation."""
    key = get_setting("license_key")
    if not key:
        start = _install_date()
        left = (start + timedelta(days=TRIAL_DAYS) - today()).days
        return {"state": "trial" if left >= 0 else "trial_ended", "edition": "trial", "label": "Trial",
                "licensee": None, "days_left": max(left, 0), "max_assets": None, "max_users": None,
                # Everything to evaluate, except removing "Powered by" (that needs a paid white-label key).
                "features": [f for f in ALL_FEATURES if f != "white_label"], "expires": (start + timedelta(days=TRIAL_DAYS)).isoformat(),
                "machine_id": machine_id(), "message": f"Trial - {max(left, 0)} day(s) left"}
    try:
        p = decode(key)
    except LicenseError as exc:
        return {"state": "invalid", "edition": None, "label": "Invalid", "features": [], "max_assets": 0,
                "machine_id": machine_id(), "message": str(exc), "licensee": None, "days_left": 0}
    ed = EDITIONS.get(p.get("edition"), EDITIONS["starter"])
    features = p.get("features") or ed["features"]
    if "*" in features:
        features = ALL_FEATURES
    if p.get("white_label"):
        features = sorted(set(features) | {"white_label"})
    out = {"state": "licensed", "edition": p.get("edition"), "label": ed["label"], "licensee": p.get("licensee"),
           "license_id": p.get("lid"), "max_assets": p.get("max_assets", ed["max_assets"]),
           "max_users": p.get("max_users", ed["max_users"]), "features": features, "expires": p.get("expires"),
           "support_until": p.get("support_until"), "machine_id": machine_id(), "bound_to": p.get("machine"),
           "days_left": None, "message": "Licensed"}
    if p.get("machine") and p["machine"].upper() != machine_id():
        out.update(state="invalid", message=f"This key is for machine {p['machine']}, this machine is {machine_id()}")
        return out
    if get_setting("license_revoked") == p.get("lid"):
        out.update(state="revoked", message="This licence was revoked by the vendor")
        return out
    if p.get("expires"):
        left = (date.fromisoformat(p["expires"]) - today()).days
        out["days_left"] = left
        if left < 0:
            in_grace = -left <= GRACE_DAYS
            out.update(state="grace" if in_grace else "expired",
                       message=(f"Licence expired {-left} day(s) ago - renew within {GRACE_DAYS + left} day(s)"
                                if in_grace else "Licence expired - renew to create new invoices"))
        elif left <= 30:
            out["message"] = f"Licensed - renews in {left} day(s)"
    return out


def activate(key):
    p = decode(key)  # raises if bad
    if p.get("machine") and p["machine"].upper() != machine_id():
        raise LicenseError(f"This key is bound to machine {p['machine']}; this machine is {machine_id()}")
    set_setting("license_key", key.strip())
    set_setting("license_revoked", "")
    return p


def has_feature(feature):
    s = status()
    if s["state"] in ("invalid", "revoked", "trial_ended", "expired"):
        return feature not in ("white_label",) and feature in ("invoicing", "assets", "tickets")
    return feature in s["features"]


def can_write():
    """New invoices / assets are blocked when the licence is not valid. Service work is never blocked."""
    return status()["state"] in ("trial", "licensed", "grace")


def check_asset_limit(adding=1):
    s = status()
    if not can_write():
        raise LicenseError(f"{s['message']}. Existing data stays available; enter a licence key to add new sales.")
    limit = s.get("max_assets")
    if limit:
        n = get_db().execute("SELECT count(*) n FROM assets WHERE status != 'replaced'").fetchone()["n"]
        if n + adding > limit:
            raise LicenseError(f"Your {s['label']} licence covers {limit} assets; upgrade to add more.")


def check_online():
    """Optional revocation check against the vendor's licence server. Never blocks when offline."""
    url = current_app.config.get("LICENSE_SERVER_URL")
    key = get_setting("license_key")
    if not url or not key:
        return "skipped"
    try:
        import requests

        r = requests.post(url, json={"key_id": decode(key).get("lid"), "machine_id": machine_id()}, timeout=10)
        if r.ok and r.json().get("revoked"):
            set_setting("license_revoked", decode(key).get("lid"))
            return "revoked"
        set_setting("license_last_check", today().isoformat())
        return "ok"
    except Exception:
        return "offline"
