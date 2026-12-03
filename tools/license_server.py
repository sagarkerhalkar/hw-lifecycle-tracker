#!/usr/bin/env python3
"""Vendor licence server (optional) - runs on YOUR server, not the dealer's.

Lets dealer installations activate themselves online, enforces the number of servers per licence,
supports moving to a new server (deactivate), and revocation. Without it, everything still works with
offline activation codes from tools/license_tool.py.

    pip install flask cryptography
    LICENSE_ADMIN_PASSWORD=... python tools/license_server.py --port 8800
    (put it behind HTTPS, e.g. https://licence.yourcompany.in, and set LICENSE_SERVER_URL on dealer servers)

State lives in ~/.hwtrack-vendor/ledger.json (shared with license_tool.py), private key in private_key.pem.
"""
import argparse
import hmac
import json
import os
import sys
from datetime import date
from pathlib import Path

from flask import Flask, Response, jsonify, request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.licensing import decode, decode_request  # noqa: E402
from tools.license_tool import PUBLIC, _ledger, _private, _save, activation_for  # noqa: E402

app = Flask(__name__)


def _key_ok(key):
    try:
        return decode(key, PUBLIC.read_bytes())
    except Exception:
        return None


@app.post("/api/activate")
def api_activate():
    d = request.get_json(force=True)
    lic = _key_ok(d.get("key"))
    if not lic:
        return jsonify({"error": "invalid licence key"}), 400
    try:
        req = decode_request(d.get("request"))
    except Exception:
        return jsonify({"error": "invalid activation request"}), 400
    if req["lid"] != lic["lid"]:
        return jsonify({"error": "request does not match the licence"}), 400
    ledger = _ledger()
    ledger["licences"].setdefault(lic["lid"], lic)  # keys issued elsewhere are trusted by signature
    try:
        code = activation_for(d["request"], ledger, _private())
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 409
    _save(ledger)
    return jsonify({"activation": code})


@app.post("/api/deactivate")
def api_deactivate():
    d = request.get_json(force=True)
    ledger = _ledger()
    ledger["activations"].get(d.get("lid"), {}).pop(d.get("machine"), None)
    _save(ledger)
    return jsonify({"ok": True})


@app.post("/api/check")
def api_check():
    d = request.get_json(force=True)
    ledger = _ledger()
    lic = ledger["licences"].get(d.get("lid"), {})
    active = d.get("machine") in ledger["activations"].get(d.get("lid"), {})
    return jsonify({"revoked": bool(lic.get("revoked")), "active": active, "date": date.today().isoformat()})


def _admin():
    pw = os.environ.get("LICENSE_ADMIN_PASSWORD")
    auth = request.authorization
    return bool(pw) and auth is not None and hmac.compare_digest(auth.password or "", pw)


@app.route("/admin", methods=["GET", "POST"])
def admin():
    if not _admin():
        return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="licences"'})
    ledger = _ledger()
    if request.method == "POST":
        lid = request.form.get("lid")
        if request.form.get("action") == "revoke" and lid in ledger["licences"]:
            ledger["licences"][lid]["revoked"] = True
        if request.form.get("action") == "reset":
            ledger["activations"][lid] = {}
        _save(ledger)
    rows = "".join(
        f"<tr><td>{lid}</td><td>{lic.get('licensee')}</td><td>{lic.get('edition')}</td>"
        f"<td>{len(ledger['activations'].get(lid, {}))}/{lic.get('servers', 1)}</td><td>{lic.get('expires') or 'never'}</td>"
        f"<td>{'REVOKED' if lic.get('revoked') else ''}</td><td><form method=post><input type=hidden name=lid value={lid}>"
        "<button name=action value=reset>Reset servers</button> <button name=action value=revoke>Revoke</button></form></td></tr>"
        for lid, lic in ledger["licences"].items())
    return (f"<h1>Licences</h1><table border=1 cellpadding=6><tr><th>ID</th><th>Licensee</th><th>Edition</th>"
            f"<th>Servers</th><th>Expires</th><th></th><th></th></tr>{rows}</table>"
            f"<pre>{json.dumps(ledger['activations'], indent=2)}</pre>")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8800)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    app.run(host=a.host, port=a.port)
