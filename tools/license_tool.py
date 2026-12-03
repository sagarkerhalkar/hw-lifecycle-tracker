#!/usr/bin/env python3
"""Vendor-side licence tool. Keep your private key OFF this repository.

  python tools/license_tool.py keygen
      -> private key to ~/.hwtrack-vendor/private_key.pem (back it up, never share it)
      -> public key to app/license_public_key.txt (ship this with the software)

  python tools/license_tool.py issue --licensee "Sharma IT Solutions" --edition business --years 1 \
        [--assets 5000] [--users 15] [--machine 3F9A...] [--white-label] [--email buyer@example.com]
      -> prints the licence key to send to the buyer

  python tools/license_tool.py verify <KEY>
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

from app.licensing import EDITIONS, PREFIX, b64e  # noqa: E402

VENDOR_DIR = Path.home() / ".hwtrack-vendor"
PRIVATE = VENDOR_DIR / "private_key.pem"
PUBLIC = ROOT / "app" / "license_public_key.txt"


def keygen(force=False):
    if PRIVATE.exists() and not force:
        sys.exit(f"{PRIVATE} already exists - refusing to overwrite (use --force if you really mean it; "
                 "keys issued with the old private key will stop working)")
    VENDOR_DIR.mkdir(mode=0o700, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    PRIVATE.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    PRIVATE.chmod(0o600)
    PUBLIC.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                     serialization.PublicFormat.SubjectPublicKeyInfo))
    print(f"Private key: {PRIVATE}  (back it up somewhere safe)")
    print(f"Public key:  {PUBLIC}  (commit / ship this)")


def sign(payload, private_pem):
    key = serialization.load_pem_private_key(private_pem, password=None)
    body = b64e(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    sig = key.sign(f"{PREFIX}.{body}".encode())
    return f"{PREFIX}.{body}.{b64e(sig)}"


def issue(a):
    if not PRIVATE.exists():
        sys.exit("No private key - run: python tools/license_tool.py keygen")
    ed = EDITIONS[a.edition]
    expires = None if a.perpetual else (date.today() + timedelta(days=int(365 * a.years))).isoformat()
    payload = {
        "lid": uuid.uuid4().hex[:12].upper(), "licensee": a.licensee, "email": a.email, "edition": a.edition,
        "max_assets": a.assets if a.assets is not None else ed["max_assets"],
        "max_users": a.users if a.users is not None else ed["max_users"],
        "issued": date.today().isoformat(), "expires": expires,
        "support_until": (date.today() + timedelta(days=int(365 * a.support_years))).isoformat(),
        "white_label": bool(a.white_label), "machine": a.machine.upper() if a.machine else None,
        "reseller": a.reseller,
    }
    print(sign(payload, PRIVATE.read_bytes()))
    print(json.dumps(payload, indent=2), file=sys.stderr)


def verify(key):
    from app.licensing import decode

    print(json.dumps(decode(key, PUBLIC.read_bytes()), indent=2))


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
    i.add_argument("--assets", type=int)
    i.add_argument("--users", type=int)
    i.add_argument("--machine", help="bind to one machine ID (shown on the buyer's Licence page)")
    i.add_argument("--white-label", action="store_true")
    i.add_argument("--reseller", help="name of the partner who sold it")
    v = sub.add_parser("verify")
    v.add_argument("key")
    a = p.parse_args()
    if a.cmd == "keygen":
        keygen(a.force)
    elif a.cmd == "issue":
        issue(a)
    else:
        verify(a.key)


if __name__ == "__main__":
    main()
