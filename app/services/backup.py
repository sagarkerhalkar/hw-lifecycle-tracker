"""Backups that run by themselves, and a safe restore.

- A backup is a consistent copy of the live database made with SQLite's online backup API (safe while the app runs),
  compressed to .db.gz in <data dir>/backups, plus the uploaded files (logo, ticket photos and signatures) as .zip.
- The scheduler makes one automatically every BACKUP_EVERY_HOURS (default 24) and keeps the newest BACKUP_KEEP (14).
- Copy the backups folder to another disk or cloud drive (BACKUP_COPY_TO) so a dead disk does not take them along.
- Restore is a command, never a web button: `flask --app app restore <file>` (or `python run.py --restore <file>`).
  It first makes a safety backup of the current database, checks the file is a valid database, then swaps it in.
"""
import gzip
import os
import shutil
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path

from flask import current_app

from ..db import get_db, get_setting, set_setting
from ..util import now

FILES_DIRS = ("brand", "files")


def backup_dir():
    d = Path(current_app.instance_path) / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_backups():
    out = []
    for p in sorted(backup_dir().glob("hwtrack-*.db.gz"), reverse=True):
        st = p.stat()
        files = p.with_name(p.name.replace(".db.gz", "-files.zip"))
        out.append({"name": p.name, "size": st.st_size, "at": datetime.fromtimestamp(st.st_mtime),
                    "files": files.name if files.exists() else None})
    return out


def make_backup(reason="manual"):
    """Write a consistent, compressed copy of the database (and uploaded files). Returns the file name."""
    stamp = now().strftime("%Y%m%d-%H%M%S")
    d = backup_dir()
    raw = d / f"hwtrack-{stamp}.db"
    n = 1
    while raw.exists() or raw.with_suffix(".db.gz").exists():
        raw = d / f"hwtrack-{stamp}-{n}.db"
        n += 1
    get_db().commit()  # finish our own pending writes, otherwise the copy would wait for them forever
    source = sqlite3.connect(f"file:{current_app.config['DATABASE']}?mode=ro", uri=True, timeout=30)
    target = sqlite3.connect(raw)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    with open(raw, "rb") as src, gzip.open(str(raw) + ".gz", "wb", compresslevel=6) as dst:
        shutil.copyfileobj(src, dst)
    raw.unlink()
    gz = Path(str(raw) + ".gz")
    inst = Path(current_app.instance_path)
    dirs = [inst / x for x in FILES_DIRS if (inst / x).exists()]
    if dirs:
        with zipfile.ZipFile(gz.with_name(gz.name.replace(".db.gz", "-files.zip")), "w", zipfile.ZIP_DEFLATED) as z:
            for base in dirs:
                for f in base.rglob("*"):
                    if f.is_file():
                        z.write(f, f.relative_to(inst))
    set_setting("backup_last_at", now().strftime("%Y-%m-%d %H:%M:%S"))
    set_setting("backup_last_reason", reason)
    _copy_offsite(gz)
    prune()
    return gz.name


def _copy_offsite(gz):
    dest = os.environ.get("BACKUP_COPY_TO") or current_app.config.get("BACKUP_COPY_TO")
    if not dest:
        return
    try:
        Path(dest).mkdir(parents=True, exist_ok=True)
        for f in gz.parent.glob(gz.name.replace(".db.gz", "*")):
            shutil.copy2(f, Path(dest) / f.name)
        set_setting("backup_offsite_ok", now().strftime("%Y-%m-%d %H:%M:%S"))
    except OSError as exc:  # the off-site disk may be unplugged; the local backup still exists
        set_setting("backup_offsite_error", f"{now():%Y-%m-%d %H:%M} {exc}")


def prune(keep=None):
    keep = keep or int(current_app.config.get("BACKUP_KEEP", 14))
    olds = list_backups()[keep:]
    for b in olds:
        p = backup_dir() / b["name"]
        p.unlink(missing_ok=True)
        if b["files"]:
            (backup_dir() / b["files"]).unlink(missing_ok=True)
    return len(olds)


def auto_backup():
    """Called by the scheduler: back up if the last one is older than BACKUP_EVERY_HOURS."""
    hours = int(current_app.config.get("BACKUP_EVERY_HOURS", 24))
    if hours <= 0:
        return None
    last = get_setting("backup_last_at")
    if last and (now() - datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).total_seconds() < hours * 3600:
        return None
    return make_backup("automatic")


def last_backup_age_hours():
    last = get_setting("backup_last_at")
    if not last:
        return None
    return round((now() - datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600, 1)


def verify_file(path):
    """Open a backup (.db or .db.gz) and run SQLite's integrity check. Returns (ok, message, plain_db_path)."""
    path = Path(path)
    if not path.exists():
        return False, f"{path} not found", None
    plain = path
    if path.suffix == ".gz":
        plain = path.with_suffix("")
        plain = plain.with_name("verify-" + plain.name)
        try:
            with gzip.open(path, "rb") as src, open(plain, "wb") as dst:
                shutil.copyfileobj(src, dst)
        except (OSError, EOFError) as exc:  # damaged or not a backup at all
            plain.unlink(missing_ok=True)
            return False, f"Not a valid backup file: {exc}", None
    try:
        conn = sqlite3.connect(plain)
        res = conn.execute("PRAGMA integrity_check").fetchone()[0]
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        conn.close()
    except sqlite3.DatabaseError as exc:
        return False, f"Not a valid database: {exc}", plain
    if res != "ok":
        return False, f"Integrity check failed: {res}", plain
    if not {"customers", "assets", "tickets", "invoices"} <= tables:
        return False, "This is not an HW Lifecycle Tracker database", plain
    return True, "ok", plain


def restore(path):
    """Replace the live database with a backup. Makes a safety backup first. Run with the app stopped."""
    ok, msg, plain = verify_file(path)
    if not ok:
        raise ValueError(msg)
    safety = make_backup("before restore")
    from .. import db

    db.close_db()
    live = Path(current_app.config["DATABASE"])
    for side in ("-wal", "-shm"):
        Path(str(live) + side).unlink(missing_ok=True)
    shutil.copy2(plain, live)
    if plain != Path(path):
        plain.unlink(missing_ok=True)
    zip_path = Path(str(path).replace(".db.gz", "-files.zip"))
    if zip_path.exists():
        with zipfile.ZipFile(zip_path) as z:
            for name in z.namelist():
                if name.startswith(FILES_DIRS) and ".." not in name:
                    z.extract(name, current_app.instance_path)
    return safety
