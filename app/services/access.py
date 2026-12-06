"""Optional access password on a customer's portal link or a vendor's RMA page.

The shop decides: no password (the private link is enough), or a password the shop chooses and tells the customer
or vendor. Once entered, it is remembered in that browser for 30 days. Wrong passwords lock that link for 15 minutes
after 5 tries, like staff logins.
"""
from flask import session
from werkzeug.security import check_password_hash, generate_password_hash

from ..db import one, run
from . import users as U

TABLES = {"customer": "customers", "vendor": "vendors"}


def set_password(kind, rec_id, password):
    """password None or '' removes it."""
    table = TABLES[kind]
    if password:
        U._check_password(password)
        run(f"UPDATE {table} SET portal_password_hash = ? WHERE id = ?", (generate_password_hash(password), rec_id))
    else:
        run(f"UPDATE {table} SET portal_password_hash = NULL WHERE id = ?", (rec_id,))


def has_password(kind, rec_id):
    return bool(one(f"SELECT portal_password_hash h FROM {TABLES[kind]} WHERE id = ?", (rec_id,))["h"])


def _key(token):
    return f"portal_ok:{token[:24]}"


def unlocked(rec, token):
    return not rec["portal_password_hash"] or session.get(_key(token)) == rec["portal_password_hash"][-16:]


def try_unlock(rec, token, password, ip=None):
    lock_key = f"portal:{token[:24]}"
    if U._locked(lock_key):
        return "locked"
    if rec["portal_password_hash"] and check_password_hash(rec["portal_password_hash"], password or ""):
        session[_key(token)] = rec["portal_password_hash"][-16:]  # changing the password logs everyone out
        session.permanent = True
        return "ok"
    U._fail(lock_key)
    return "wrong"
