"""Self-check: is everything healthy? Shown on the System page and sent to the team when something is wrong.

Each check returns (name, level, detail) with level ok | warn | fail. The idea is that problems are found by the
app before a customer or the dealer finds them.
"""
import secrets
import shutil
import traceback
from datetime import timedelta
from pathlib import Path

from flask import current_app, request

from ..db import all_, get_db, get_setting, one, run
from ..util import now, now_s
from . import backup


def checks():
    out = []
    cfg = current_app.config
    # database
    try:
        res = get_db().execute("PRAGMA quick_check").fetchone()[0]
        out.append(("Database", "ok" if res == "ok" else "fail", "healthy" if res == "ok" else res))
    except Exception as exc:  # noqa: BLE001 - shown to the owner, never raised
        out.append(("Database", "fail", str(exc)))
    db_path = Path(cfg["DATABASE"])
    size_mb = db_path.stat().st_size / 1e6 if db_path.exists() else 0
    out.append(("Database size", "ok" if size_mb < 2000 else "warn", f"{size_mb:.1f} MB"))
    # disk
    free_gb = shutil.disk_usage(current_app.instance_path).free / 1e9
    out.append(("Free disk space", "ok" if free_gb > 2 else "warn" if free_gb > 0.5 else "fail", f"{free_gb:.1f} GB"))
    # backups
    age = backup.last_backup_age_hours()
    every = int(cfg.get("BACKUP_EVERY_HOURS", 24))
    if age is None:
        out.append(("Backups", "warn", "No backup yet - one is made automatically within the next scheduler run"))
    else:
        level = "ok" if age <= every * 1.5 + 1 else "warn" if age <= every * 3 else "fail"
        out.append(("Backups", level, f"last {age} h ago ({get_setting('backup_last_reason', '')}); "
                                      f"{len(backup.list_backups())} kept"))
    if cfg.get("BACKUP_COPY_TO"):
        err = get_setting("backup_offsite_error")
        okat = get_setting("backup_offsite_ok")
        out.append(("Off-site copy", "fail" if err and (not okat or err[:16] > okat[:16]) else "ok",
                    err or f"last copied {okat or 'never'} to {cfg['BACKUP_COPY_TO']}"))
    else:
        out.append(("Off-site copy", "warn", "Set BACKUP_COPY_TO to a second disk or a synced cloud folder"))
    # scheduler
    last_run = get_setting("jobs_last_run")
    if not last_run:
        out.append(("Scheduler", "warn", "Has not run yet (run.py runs it every 15 minutes)"))
    else:
        mins = (now() - _dt(last_run)).total_seconds() / 60
        out.append(("Scheduler", "ok" if mins < 90 else "fail", f"last run {int(mins)} min ago"))
    # messages
    since = (now() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    failed = one("SELECT count(*) n FROM notifications WHERE status = 'failed' AND created_at >= ?", (since,))["n"]
    out.append(("Messages (24 h)", "ok" if not failed else "warn", f"{failed} failed to send" if failed else "all sent"))
    # errors
    errs = one("SELECT count(*) n FROM app_errors WHERE created_at >= ?", (since,))["n"]
    out.append(("Errors (24 h)", "ok" if not errs else "warn", f"{errs} - see below" if errs else "none"))
    # security
    weak = cfg["SECRET_KEY"] in ("change-me-in-production", "") or cfg["ADMIN_PASSWORD"] == "admin"
    out.append(("Security", "warn" if weak and not cfg.get("TESTING") else "ok",
                "Change SECRET_KEY and ADMIN_PASSWORD in .env before real use" if weak else "keys set"))
    from .. import licensing

    lic = licensing.status()
    out.append(("Licence", "ok" if lic.get("state") in ("licensed", "trial") else "warn", lic.get("message") or lic.get("label", "")))
    return out


def _dt(s):
    from datetime import datetime

    return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")


def overall(results):
    levels = [r[1] for r in results]
    return "fail" if "fail" in levels else "warn" if "warn" in levels else "ok"


def record_error(exc):
    """Store an unexpected error with a short reference the user can quote to support."""
    ref = secrets.token_hex(3).upper()
    try:
        path = request.path if request else None
    except RuntimeError:
        path = None
    trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-6000:]
    try:
        get_db().rollback()
        run("INSERT INTO app_errors(ref, path, error, trace, created_at) VALUES(?,?,?,?,?)",
            (ref, path, f"{type(exc).__name__}: {exc}"[:500], trace, now_s()))
        get_db().commit()
    except Exception:  # noqa: BLE001 - never fail while reporting a failure
        pass
    current_app.logger.error("Error %s on %s\n%s", ref, path, trace)
    return ref


def recent_errors(limit=20):
    return all_("SELECT * FROM app_errors ORDER BY id DESC LIMIT ?", (limit,))
