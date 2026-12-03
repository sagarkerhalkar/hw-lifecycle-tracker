#!/usr/bin/env python3
"""Vendor-side licence tool. Keep your private key OFF this repository.

One licence = the right to run the software on N servers (default 1). Devices, parts and stock are unlimited.

  python tools/license_tool.py keygen
      private key -> ~/.hwtrack-vendor/private_key.pem   (back it up, never share it)
      public key  -> app/license_public_key.txt           (ship this with the software)

  python tools/license_tool.py issue --licensee "Sharma IT Solutions" --edition business --years 1 \
        [--servers 1] [--users 15] [--branches 3] [--white-label] [--email buyer@x.in] [--reseller "Pune Partner"]
      -> licence key to send to the buyer

  python tools/license_tool.py activate HWR1....          (offline activation)
      -> activation code for that server (refuses if the licence already uses all its servers)

  python tools/license_tool.py list                       licences issued and servers activated
  python tools/license_tool.py reset <LICENCE-ID>          free all servers of a licence (dealer moved server)
  python tools/license_tool.py verify <KEY or ACTIVATION>
"""
import argparse
import json
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from app.licensing import ACT_PREFIX, EDITIONS, PREFIX, decode_request, sign_payload  # noqa: E402

VENDOR_DIR = Path.home() / ".hwtrack-vendor"
PRIVATE = VENDOR_DIR / "private_key.pem"
LEDGER = VENDOR_DIR / "ledger.json"
PUBLIC = ROOT / "app" / "license_public_key.txt"


def _ledger():
    return json.loads(LEDGER.read_text()) if LEDGER.exists() else {"licences": {}, "activations": {}}


def _save(ledger):
    VENDOR_DIR.mkdir(mode=0o700, exist_ok=True)
    LEDGER.write_text(json.dumps(ledger, indent=2))


def _private():
    if not PRIVATE.exists():
        sys.exit("No private key - run: python tools/license_tool.py keygen")
    return PRIVATE.read_bytes()


def keygen(force=False):
    if PRIVATE.exists() and not force:
        sys.exit(f"{PRIVATE} already exists - refusing to overwrite (use --force if you really mean it; "
                 "licences issued with the old key will stop working)")
    VENDOR_DIR.mkdir(mode=0o700, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    PRIVATE.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    PRIVATE.chmod(0o600)
    PUBLIC.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                     serialization.PublicFormat.SubjectPublicKeyInfo))
    print(f"Private key: {PRIVATE}  (back it up somewhere safe)")
    print(f"Public key:  {PUBLIC}  (commit / ship this)")


def issue_payload(licensee, edition="business", years=1, perpetual=False, support_years=1, servers=None,
                  users=None, branches=None, white_label=False, email=None, reseller=None):
    ed = EDITIONS[edition]
    return {
        "lid": uuid.uuid4().hex[:12].upper(), "licensee": licensee, "email": email, "edition": edition,
        "servers": servers or ed["servers"],
        "max_users": users if users is not None else ed["max_users"],
        "max_branches": branches if branches is not None else ed["max_branches"],
        "issued": date.today().isoformat(),
        "expires": None if perpetual else (date.today() + timedelta(days=int(365 * years))).isoformat(),
        "support_until": (date.today() + timedelta(days=int(365 * support_years))).isoformat(),
        "white_label": bool(white_label), "reseller": reseller,
    }


def issue(a):
    payload = issue_payload(a.licensee, a.edition, a.years, a.perpetual, a.support_years, a.servers, a.users,
                            a.branches, a.white_label, a.email, a.reseller)
    key = sign_payload(PREFIX, payload, _private())
    ledger = _ledger()
    ledger["licences"][payload["lid"]] = payload
    _save(ledger)
    print(key)
    print(json.dumps(payload, indent=2), file=sys.stderr)


def activation_for(request, ledger, private_pem, force=False):
    """Shared by this tool and license_server.py: check the server count and sign an activation."""
    req = decode_request(request)
    lic = ledger["licences"].get(req["lid"])
    if lic is None:
        raise ValueError(f"Licence {req['lid']} is not in your ledger (issued elsewhere?)")
    if lic.get("revoked"):
        raise ValueError("This licence is revoked")
    acts = ledger["activations"].setdefault(req["lid"], {})
    if req["machine"] not in acts and len(acts) >= int(lic.get("servers") or 1) and not force:
        raise ValueError(f"Licence already active on {len(acts)} server(s) ({', '.join(acts)}). "
                         "Deactivate/reset one first, or sell another server licence.")
    acts[req["machine"]] = {"host": req.get("host"), "os": req.get("os"), "date": date.today().isoformat()}
    payload = {"lid": req["lid"], "machine": req["machine"], "host": req.get("host"),
               "activated": date.today().isoformat()}
    return sign_payload(ACT_PREFIX, payload, private_pem)


def activate(a):
    ledger = _ledger()
    try:
        code = activation_for(a.request, ledger, _private(), a.force)
    except ValueError as exc:
        sys.exit(str(exc))
    _save(ledger)
    print(code)


def list_(a):
    ledger = _ledger()
    for lid, lic in ledger["licences"].items():
        acts = ledger["activations"].get(lid, {})
        print(f"{lid}  {lic['licensee']:<30} {lic['edition']:<10} servers {len(acts)}/{lic.get('servers', 1)}"
              f"  expires {lic.get('expires') or 'never'}{'  REVOKED' if lic.get('revoked') else ''}")
        for m, info in acts.items():
            print(f"      server {m}  {info.get('host')}  {info.get('os')}  since {info.get('date')}")


def reset(a):
    ledger = _ledger()
    ledger["activations"][a.lid] = {}
    _save(ledger)
    print(f"All servers released for {a.lid}")


def verify(a):
    from app.licensing import decode, decode_activation

    pem = PUBLIC.read_bytes()
    fn = decode_activation if a.code.startswith(ACT_PREFIX) else decode
    print(json.dumps(fn(a.code, pem), indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen")
    k.add_argument("--force", action="store_true")
    i = sub.add_parser("issue")
    i.add_argument("--licensee", required=True)
    i.add_argument("--email")
    i.add_argument("--edition", choices=list(EDITIONS), default="business")
    i.add_argument("--years", type=float, default=1)
    i.add_argument("--perpetual", action="store_true", help="no expiry date (support still ends)")
    i.add_argument("--support-years", type=float, default=1)
    i.add_argument("--servers", type=int, help="how many server installations may be activated")
    i.add_argument("--users", type=int)
    i.add_argument("--branches", type=int)
    i.add_argument("--white-label", action="store_true")
    i.add_argument("--reseller")
    ac = sub.add_parser("activate")
    ac.add_argument("request")
    ac.add_argument("--force", action="store_true", help="allow more servers than the licence has")
    sub.add_parser("list")
    r = sub.add_parser("reset")
    r.add_argument("lid")
    v = sub.add_parser("verify")
    v.add_argument("code")
    a = p.parse_args()
    {"keygen": lambda: keygen(a.force), "issue": lambda: issue(a), "activate": lambda: activate(a),
     "list": lambda: list_(a), "reset": lambda: reset(a), "verify": lambda: verify(a)}[a.cmd]()


if __name__ == "__main__":
    main()
