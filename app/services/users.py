"""Staff logins and roles.

Roles, from most to least access:
  owner    everything, including licence, branding, region and staff logins
  manager  everything except those owner-only pages
  service  tickets, repairs, vendor RMAs, shipments, inbox, stock inward, time, photos, signatures
  sales    customers, invoices, payments, contracts, products, stock
  viewer   reads every screen, changes nothing
Every change is stamped with the username in the ticket / asset / RMA history.
"""
import threading
import time

from flask import current_app
from werkzeug.security import check_password_hash, generate_password_hash

from ..db import all_, one, run
from ..util import now_s

ROLES = {
    "owner": "Owner - everything",
    "manager": "Manager - everything except licence, branding, region and logins",
    "service": "Service - tickets, repairs, vendor RMAs, shipments, inbox",
    "sales": "Sales - customers, invoices, contracts, products, stock",
    "viewer": "Viewer - read only",
}

OWNER_ONLY = {"ui.license_page", "ui.branding_page", "ui.users", "ui.region", "ui.system_backup_download"}
MANAGER_UP = {"ui.system", "ui.system_backup", "ui.data_import", "ui.import_template", "ui.delete_record",
              "ui.trash_page", "ui.customer_merge"}  # even viewing
SERVICE_WRITE = {"ui.ticket_new", "ui.ticket", "ui.ticket_receipt", "ui.shipment_action", "ui.inbox", "ui.rma",
                 "ui.serials_read", "ui.asset_parts", "ui.customers", "ui.run_jobs", "ui.stock", "ui.ticket_assign",
                 "ui.ticket_timer", "ui.ticket_files", "ui.ticket_sign", "ui.customer_portal_link",
                 "ui.vendor_portal_link", "ui.ticket_costs", "ui.courier_action", "ui.my_job_remove"}
SALES_WRITE = {"ui.customers", "ui.customer", "ui.invoice_new", "ui.invoice_cancel", "ui.invoices_import",
               "ui.assign_serials", "ui.contracts", "ui.products", "ui.stock", "ui.serials_read", "ui.asset_parts",
               "ui.ticket_new", "ui.invoice_payment", "ui.customer_portal_link", "ui.ticket_sign", "ui.ticket_files",
               "ui.courier_action", "ui.billing_sync_page", "ui.renewals", "ui.my_job_remove"}
ALWAYS = {"ui.login", "ui.logout", "ui.account", "ui.feedback"}


def allowed(role, endpoint, method):
    """True if a user with this role may call this endpoint with this HTTP method."""
    if endpoint in ALWAYS or role == "owner":
        return True
    if endpoint in OWNER_ONLY:
        return False
    if endpoint in MANAGER_UP:
        return role == "manager"
    if method in ("GET", "HEAD") or role == "manager":
        return True
    if role == "service":
        return endpoint in SERVICE_WRITE
    if role == "sales":
        return endpoint in SALES_WRITE
    return False  # viewer


def min_length():
    return int(current_app.config.get("PASSWORD_MIN_LENGTH", 6))


def _check_password(password):
    n = min_length()
    if not password or len(password) < n:
        raise ValueError(f"Password must be at least {n} characters")


def ensure_owner():
    """Create the first owner from ADMIN_USER / ADMIN_PASSWORD when there are no logins yet."""
    if one("SELECT id FROM users LIMIT 1"):
        return
    cfg = current_app.config
    run("INSERT INTO users(username, name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
        (cfg["ADMIN_USER"], "Owner", generate_password_hash(cfg["ADMIN_PASSWORD"]), "owner", now_s()))


# Wrong-password lock: after MAX_FAILS failures for one login, or from one address, wait LOCK_MINUTES.
MAX_FAILS = 5
LOCK_MINUTES = 15
_fails = {}
_fails_lock = threading.Lock()


def _locked(key):
    with _fails_lock:
        n, since = _fails.get(key, (0, 0.0))
        if n >= MAX_FAILS and time.time() - since < LOCK_MINUTES * 60:
            return True
        if n and time.time() - since >= LOCK_MINUTES * 60:
            _fails.pop(key, None)
        return False


def _fail(key):
    with _fails_lock:
        n, since = _fails.get(key, (0, time.time()))
        _fails[key] = (n + 1, since if n else time.time())


def is_locked(username, ip=None):
    return _locked(f"u:{(username or '').strip().lower()}") or bool(ip and _locked(f"ip:{ip}"))


def authenticate(username, password, ip=None):
    ensure_owner()
    if is_locked(username, ip):
        return None
    u = one("SELECT * FROM users WHERE username = ? AND active = 1", ((username or "").strip(),))
    if u and check_password_hash(u["password_hash"], password or ""):
        run("UPDATE users SET last_login = ? WHERE id = ?", (now_s(), u["id"]))
        with _fails_lock:
            _fails.pop(f"u:{u['username'].lower()}", None)
        return u
    _fail(f"u:{(username or '').strip().lower()}")
    if ip:
        _fail(f"ip:{ip}")
    return None


def get(uid):
    return one("SELECT * FROM users WHERE id = ?", (uid,))


def by_name(username):
    return one("SELECT * FROM users WHERE username = ?", (username,))


def list_users():
    return all_("SELECT * FROM users ORDER BY active DESC, role, username")


def active_count():
    return one("SELECT count(*) n FROM users WHERE active = 1")["n"]


def _check_seats(extra=1):
    from .. import licensing

    cap = licensing.status().get("max_users")
    if cap and active_count() + extra > cap:
        raise ValueError(f"Your licence allows {cap} active logins - deactivate one or upgrade the licence")


def create(username, password, role="service", name=None, email=None, phone=None):
    username = (username or "").strip()
    if not username or not password:
        raise ValueError("Username and password are required")
    _check_password(password)
    if role not in ROLES:
        raise ValueError("Unknown role")
    if by_name(username):
        raise ValueError("That username is taken")
    _check_seats()
    from ..util import norm_phone

    return run("INSERT INTO users(username, name, email, phone, password_hash, role, created_at) VALUES(?,?,?,?,?,?,?)",
               (username, name, email, norm_phone(phone) or None, generate_password_hash(password), role, now_s()))


def _owners_left(excluding):
    return one("SELECT count(*) n FROM users WHERE role = 'owner' AND active = 1 AND id != ?", (excluding,))["n"]


def update(uid, role=None, active=None, name=None, email=None, phone=None):
    u = get(uid)
    if not u:
        raise ValueError("User not found")
    if role and role not in ROLES:
        raise ValueError("Unknown role")
    losing_owner = u["role"] == "owner" and ((role and role != "owner") or active is False)
    if losing_owner and not _owners_left(uid):
        raise ValueError("Keep at least one active owner")
    if active and not u["active"]:
        _check_seats()
    from ..util import norm_phone

    run("UPDATE users SET role = COALESCE(?, role), active = COALESCE(?, active), name = COALESCE(?, name),"
        " email = COALESCE(?, email), phone = COALESCE(?, phone) WHERE id = ?",
        (role, None if active is None else int(active), name, email or None, norm_phone(phone) or None, uid))


def reset_login(username, password, role="owner"):
    """Command-line rescue: set a login's password (creating it as owner if missing), re-activate and unlock it."""
    _check_password(password)
    u = by_name(username)
    if u:
        set_password(u["id"], password)
        run("UPDATE users SET active = 1 WHERE id = ?", (u["id"],))
    else:
        run("INSERT INTO users(username, name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
            (username.strip(), username.strip(), generate_password_hash(password), role, now_s()))
    with _fails_lock:
        _fails.clear()


def set_password(uid, password):
    _check_password(password)
    run("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(password), uid))
