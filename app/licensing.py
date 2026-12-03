"""Commercial licensing - one licence per SERVER INSTALLATION, activated online or offline.

Why per server (not per device): a dealer tracks thousands of laptops, RAM sticks, disks, mice and cables.
Counting those would punish the dealer for using the product properly. What they buy is the right to run
the software on N servers, for M staff users and B branches, with an edition's features.

Two signed documents, both checked on the dealer's server with the vendor's PUBLIC key (no internet needed):

  Licence key      HWT1.<payload>.<sig>   who bought what: edition, servers, users, branches, expiry, white-label
  Activation code  HWA1.<payload>.<sig>   ties that licence to ONE server's machine ID

Activation:
  online  - the server sends key + machine ID to the vendor's licence server, which checks the server count
            and returns the activation code automatically.
  offline - the Licence page shows a request code; the vendor runs `license_tool.py activate <request>`
            and sends back the activation code (WhatsApp / email / phone).
Moving to a new server: Deactivate (online) or ask the vendor to reset; then activate on the new machine.
"""
import base64
import hashlib
import json
import os
import platform
import socket
import uuid
from datetime import date, timedelta
from pathlib import Path

from flask import current_app

from .db import get_db, get_setting, set_setting
from .util import today

PREFIX = "HWT1"
ACT_PREFIX = "HWA1"
REQ_PREFIX = "HWR1"
TRIAL_DAYS = 30
GRACE_DAYS = 15
ACTIVATION_GRACE_DAYS = 14

PUBLIC_KEY_FILE = Path(__file__).with_name("license_public_key.txt")

EDITIONS = {
    "starter": {"label": "Starter", "servers": 1, "max_users": 3, "max_branches": 1,
                "features": ["invoicing", "assets", "parts", "stock", "tickets", "shipping", "whatsapp", "email",
                             "web_form"]},
    "business": {"label": "Business", "servers": 1, "max_users": 15, "max_branches": 3,
                 "features": ["invoicing", "assets", "parts", "stock", "tickets", "shipping", "whatsapp", "email",
                              "web_form", "telegram", "google_chat", "health", "amc", "api", "tracking_api"]},
    "enterprise": {"label": "Enterprise", "servers": 2, "max_users": None, "max_branches": None,
                   "features": ["*"]},
}
ALL_FEATURES = sorted({f for e in EDITIONS.values() for f in e["features"] if f != "*"} | {"white_label"})


class LicenseError(ValueError):
    pass


# ---------- encoding & signatures ----------

def b64e(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign_payload(prefix, payload, private_pem):
    """Vendor side (license_tool / license_server): sign a payload with the private key."""
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    body = b64e(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    sig = load_pem_private_key(private_pem, password=None).sign(f"{prefix}.{body}".encode())
    return f"{prefix}.{body}.{b64e(sig)}"


def public_key_pem():
    env = os.environ.get("LICENSE_PUBLIC_KEY")
    if env:
        return env.replace("\\n", "\n").encode()
    if PUBLIC_KEY_FILE.exists():
        return PUBLIC_KEY_FILE.read_bytes()
    return None


def _verify(text, prefix, pem=None):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.serialization import load_pem_public_key

    text = (text or "").strip().replace("\n", "").replace(" ", "")
    parts = text.split(".")
    if len(parts) != 3 or parts[0] != prefix:
        raise LicenseError({"HWT1": "This does not look like a licence key",
                            "HWA1": "This does not look like an activation code"}.get(prefix, "Bad code"))
    pem = pem or public_key_pem()
    if not pem:
        raise LicenseError("No vendor public key is installed in this copy of the software")
    try:
        load_pem_public_key(pem).verify(_b64d(parts[2]), f"{parts[0]}.{parts[1]}".encode())
    except (InvalidSignature, ValueError) as exc:
        raise LicenseError("Signature is not valid - the code was changed or is not from your vendor") from exc
    return json.loads(_b64d(parts[1]))


def decode(key, pem=None):
    return _verify(key, PREFIX, pem)


def decode_activation(code, pem=None):
    return _verify(code, ACT_PREFIX, pem)


# ---------- this machine ----------

def machine_id():
    """Stable ID for this server: hash of host name + network card address + OS. Shown on the Licence page."""
    raw = f"{platform.node()}|{uuid.getnode()}|{platform.system()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16].upper()


def request_code(key=None):
    """Offline activation: this text goes to the vendor, who returns an activation code."""
    p = decode(key or get_setting("license_key"))
    body = {"lid": p["lid"], "machine": machine_id(), "host": socket.gethostname()[:60],
            "os": f"{platform.system()} {platform.release()}"[:60], "date": today().isoformat()}
    return f"{REQ_PREFIX}.{b64e(json.dumps(body, separators=(',', ':')).encode())}"


def decode_request(code):
    parts = (code or "").strip().split(".")
    if len(parts) != 2 or parts[0] != REQ_PREFIX:
        raise LicenseError("This does not look like an activation request")
    return json.loads(_b64d(parts[1]))


# ---------- state ----------

def _install_date():
    d = get_setting("install_date")
    if not d:
        d = today().isoformat()
        set_setting("install_date", d)
        get_db().commit()
    return date.fromisoformat(d)


def _activated(p):
    if p.get("machine"):  # older keys issued for one machine directly
        return p["machine"].upper() == machine_id()
    code = get_setting("license_activation")
    if not code:
        return False
    try:
        a = decode_activation(code)
    except LicenseError:
        return False
    return a.get("lid") == p.get("lid") and a.get("machine") == machine_id()


def status():
    """Current licence state for this installation."""
    key = get_setting("license_key")
    base = {"machine_id": machine_id(), "licensee": None, "days_left": None, "max_users": None,
            "max_branches": None, "servers": None, "expires": None, "activated": False}
    if not key:
        start = _install_date()
        left = (start + timedelta(days=TRIAL_DAYS) - today()).days
        return {**base, "state": "trial" if left >= 0 else "trial_ended", "edition": "trial", "label": "Trial",
                "days_left": max(left, 0),
                # Everything to evaluate, except removing "Powered by" (that needs a paid white-label key).
                "features": [f for f in ALL_FEATURES if f != "white_label"],
                "expires": (start + timedelta(days=TRIAL_DAYS)).isoformat(),
                "message": f"Trial - {max(left, 0)} day(s) left"}
    try:
        p = decode(key)
    except LicenseError as exc:
        return {**base, "state": "invalid", "edition": None, "label": "Invalid", "features": [], "message": str(exc)}
    ed = EDITIONS.get(p.get("edition"), EDITIONS["starter"])
    features = p.get("features") or ed["features"]
    if "*" in features:
        features = ALL_FEATURES
    if p.get("white_label"):
        features = sorted(set(features) | {"white_label"})
    out = {**base, "state": "licensed", "edition": p.get("edition"), "label": ed["label"],
           "licensee": p.get("licensee"), "license_id": p.get("lid"), "servers": p.get("servers", ed["servers"]),
           "max_users": p.get("max_users", ed["max_users"]), "max_branches": p.get("max_branches", ed["max_branches"]),
           "features": features, "expires": p.get("expires"), "support_until": p.get("support_until"),
           "activated": _activated(p), "message": "Licensed and activated on this server"}
    if get_setting("license_revoked") == p.get("lid"):
        out.update(state="revoked", message="This licence was revoked by the vendor")
        return out
    if not out["activated"]:
        entered = date.fromisoformat(get_setting("license_key_entered") or today().isoformat())
        left = (entered + timedelta(days=ACTIVATION_GRACE_DAYS) - today()).days
        if left >= 0:
            out.update(state="activation_pending", days_left=left,
                       message=f"Licence entered - activate this server within {left} day(s)")
        else:
            out.update(state="not_activated", message="Licence is not activated on this server")
        return out
    if p.get("expires"):
        left = (date.fromisoformat(p["expires"]) - today()).days
        out["days_left"] = left
        if left < 0:
            in_grace = -left <= GRACE_DAYS
            out.update(state="grace" if in_grace else "expired",
                       message=(f"Licence expired {-left} day(s) ago - renew within {GRACE_DAYS + left} day(s)"
                                if in_grace else "Licence expired - renew to add new sales"))
        elif left <= 30:
            out["message"] = f"Licensed - renews in {left} day(s)"
    return out


# ---------- actions ----------

def enter_key(key):
    """Save a licence key and try to activate this server online. Returns (payload, activated, message)."""
    p = decode(key)
    if p.get("machine") and p["machine"].upper() != machine_id():
        raise LicenseError(f"This key is for machine {p['machine']}; this server is {machine_id()}")
    old = get_setting("license_key")
    try:
        same = bool(old) and decode(old).get("lid") == p["lid"]
    except LicenseError:
        same = False
    if not same:
        set_setting("license_activation", "")
        set_setting("license_key_entered", today().isoformat())
    set_setting("license_key", key.strip())
    set_setting("license_revoked", "")
    if _activated(p):
        return p, True, "Licence saved - this server is activated"
    ok, msg = activate_online()
    return p, ok, msg


def apply_activation(code):
    """Offline activation: paste the code the vendor sent."""
    a = decode_activation(code)
    key = get_setting("license_key")
    if not key:
        raise LicenseError("Enter the licence key first")
    if a.get("lid") != decode(key).get("lid"):
        raise LicenseError("This activation code belongs to a different licence")
    if a.get("machine") != machine_id():
        raise LicenseError(f"This activation code is for server {a.get('machine')}; this server is {machine_id()}")
    set_setting("license_activation", code.strip())
    return a


def _server(path, payload):
    import requests

    url = current_app.config.get("LICENSE_SERVER_URL", "").rstrip("/")
    r = requests.post(f"{url}{path}", json=payload, timeout=15)
    return r.json()


def activate_online():
    if not current_app.config.get("LICENSE_SERVER_URL"):
        return False, "Saved. Activate offline: send the request code below to your vendor."
    try:
        res = _server("/api/activate", {"key": get_setting("license_key"), "request": request_code()})
    except Exception:
        return False, "Saved, but the licence server could not be reached - activate offline or try again later."
    if res.get("activation"):
        apply_activation(res["activation"])
        return True, "Licence saved and this server activated online"
    return False, f"Not activated: {res.get('error', 'refused by licence server')}"


def deactivate():
    """Free this server's activation (to move the licence to another server)."""
    key = get_setting("license_key")
    if not key:
        return "No licence on this server"
    msg = "Deactivated here. Ask your vendor to reset the activation, then activate the new server."
    if current_app.config.get("LICENSE_SERVER_URL"):
        try:
            _server("/api/deactivate", {"lid": decode(key)["lid"], "machine": machine_id()})
            msg = "Deactivated - you can now activate the licence on the new server."
        except Exception:
            pass
    set_setting("license_activation", "")
    return msg


def has_feature(feature):
    s = status()
    if s["state"] in ("invalid", "revoked", "trial_ended", "expired", "not_activated"):
        return feature in ("invoicing", "assets", "tickets")
    return feature in s["features"]


def can_write():
    """New sales / stock are blocked when the licence is not valid. Service work is never blocked."""
    return status()["state"] in ("trial", "licensed", "grace", "activation_pending")


def check_can_add():
    if not can_write():
        raise LicenseError(f"{status()['message']}. Existing data stays available; service work continues. "
                           "Enter or activate a licence to add new sales and stock.")


def check_online():
    """Optional revocation check against the vendor's licence server. Never blocks when offline."""
    key = get_setting("license_key")
    if not current_app.config.get("LICENSE_SERVER_URL") or not key:
        return "skipped"
    try:
        lid = decode(key).get("lid")
        res = _server("/api/check", {"lid": lid, "machine": machine_id()})
        if res.get("revoked"):
            set_setting("license_revoked", lid)
            return "revoked"
        set_setting("license_last_check", today().isoformat())
        return "ok"
    except Exception:
        return "offline"
