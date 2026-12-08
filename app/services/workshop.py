"""Bench work: who is on a ticket, when it is due, time spent, photos and signatures."""
import base64
import re
import secrets
from pathlib import Path

from flask import current_app

from ..db import all_, one, run
from ..util import now, now_s, parse_dt, today
from . import tickets as T

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".pdf"}
OPEN = ("new", "pickup_scheduled", "in_transit", "received", "diagnosed", "awaiting_approval", "approved",
        "sent_to_oem", "repaired", "replaced", "return_shipped", "declined")


def assign(ticket_id, username, due_date=None, actor="staff"):
    from . import users as U

    if username and not U.by_name(username):
        raise ValueError("Unknown staff login")
    t = T.get(ticket_id)
    run("UPDATE tickets SET assigned_to = ?, due_date = COALESCE(?, due_date), updated_at = ? WHERE id = ?",
        (username or None, due_date or None, now_s(), ticket_id))
    note = f"Assigned to {username}" if username else "Unassigned"
    if due_date:
        note += f", due {due_date}"
    T.event(ticket_id, None, note, actor)
    if username and username != t["assigned_to"]:
        from . import notify

        notify.staff_event("ticket_assigned", {"ticket": t["number"], "user": username, "subject": t["subject"],
                                               "due": due_date or t["due_date"] or "-"}, ticket_id,
                           dedupe_key=f"asg:{ticket_id}:{username}")


def my_jobs(username):
    marks = ",".join("?" * len(OPEN))
    return all_(f"SELECT t.*, c.name customer, a.serial FROM tickets t LEFT JOIN customers c ON c.id = t.customer_id"
                f" LEFT JOIN assets a ON a.id = t.asset_id WHERE t.assigned_to = ? AND t.status IN ({marks})"
                f" ORDER BY COALESCE(t.due_date, '9999'), t.id", (username, *OPEN))


def workload():
    marks = ",".join("?" * len(OPEN))
    return all_(f"SELECT COALESCE(assigned_to, '(unassigned)') who, count(*) n,"
                f" SUM(CASE WHEN due_date < ? THEN 1 ELSE 0 END) late"
                f" FROM tickets WHERE status IN ({marks}) GROUP BY who ORDER BY n DESC", (today().isoformat(), *OPEN))


def running_timer(ticket_id, username):
    return one("SELECT * FROM ticket_time WHERE ticket_id = ? AND username = ? AND ended_at IS NULL", (ticket_id, username))


def start_timer(ticket_id, username):
    if running_timer(ticket_id, username):
        return None
    # one running timer per person: starting a new job stops the previous one
    for r in all_("SELECT * FROM ticket_time WHERE username = ? AND ended_at IS NULL", (username,)):
        stop_timer(r["ticket_id"], username)
    return run("INSERT INTO ticket_time(ticket_id, username, started_at) VALUES(?,?,?)", (ticket_id, username, now_s()))


def stop_timer(ticket_id, username, note=None):
    r = running_timer(ticket_id, username)
    if not r:
        return 0
    mins = max(1, round((now() - parse_dt(r["started_at"])).total_seconds() / 60))
    run("UPDATE ticket_time SET ended_at = ?, minutes = ?, note = ? WHERE id = ?", (now_s(), mins, note, r["id"]))
    T.event(ticket_id, None, f"{username} worked {mins} min" + (f": {note}" if note else ""), username)
    return mins


def add_time(ticket_id, username, minutes, note=None):
    minutes = int(minutes)
    if not 0 < minutes <= 24 * 60:
        raise ValueError("Minutes must be between 1 and 1440")
    t0 = now_s()
    run("INSERT INTO ticket_time(ticket_id, username, started_at, ended_at, minutes, note) VALUES(?,?,?,?,?,?)",
        (ticket_id, username, t0, t0, minutes, note))
    T.event(ticket_id, None, f"{username} logged {minutes} min" + (f": {note}" if note else ""), username)


def time_entries(ticket_id):
    return all_("SELECT * FROM ticket_time WHERE ticket_id = ? ORDER BY id", (ticket_id,))


def total_minutes(ticket_id):
    return one("SELECT COALESCE(SUM(minutes), 0) m FROM ticket_time WHERE ticket_id = ?", (ticket_id,))["m"]


# ---------- photos, documents, signatures ----------

def files_dir(ticket_id):
    d = Path(current_app.instance_path) / "files" / "tickets" / str(int(ticket_id))
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_upload(ticket_id, storage, label=None, actor="staff"):
    name = storage.filename or ""
    ext = Path(name).suffix.lower()
    if ext not in PHOTO_EXT:
        raise ValueError("Photos (JPG, PNG, WEBP, HEIC) or PDF only")
    fname = f"{now():%Y%m%d%H%M%S}-{secrets.token_hex(3)}{ext}"
    storage.save(files_dir(ticket_id) / fname)
    kind = "document" if ext == ".pdf" else "photo"
    fid = run("INSERT INTO ticket_files(ticket_id, kind, filename, label, actor, created_at) VALUES(?,?,?,?,?,?)",
              (ticket_id, kind, fname, (label or name)[:120], actor, now_s()))
    T.event(ticket_id, None, f"{kind.title()} added: {label or name}", actor)
    return fid


SIG_RE = re.compile(r"^data:image/png;base64,([A-Za-z0-9+/=]+)$")


def save_signature(ticket_id, data_url, signer, stage="intake", actor="staff"):
    """A signature drawn on a phone / tablet / touchscreen: stored as PNG with the signer's name and time."""
    if stage not in ("intake", "handover"):
        raise ValueError("Unknown signature stage")
    m = SIG_RE.match((data_url or "").strip())
    if not m:
        raise ValueError("Please sign in the box first")
    raw = base64.b64decode(m.group(1))
    if len(raw) < 200 or len(raw) > 2_000_000:
        raise ValueError("Please sign in the box first")
    if not (signer or "").strip():
        raise ValueError("Enter the name of the person signing")
    fname = f"sig-{stage}-{now():%Y%m%d%H%M%S}-{secrets.token_hex(3)}.png"
    (files_dir(ticket_id) / fname).write_bytes(raw)
    fid = run("INSERT INTO ticket_files(ticket_id, kind, filename, label, actor, created_at) VALUES(?,?,?,?,?,?)",
              (ticket_id, f"signature_{stage}", fname, signer.strip()[:80], actor, now_s()))
    word = "Handed over the item" if stage == "handover" else "Item handed in, terms accepted"
    T.event(ticket_id, None, f"Signed by {signer.strip()}: {word}", actor)
    return fid


def files(ticket_id):
    return all_("SELECT * FROM ticket_files WHERE ticket_id = ? ORDER BY id", (ticket_id,))


def file_path(ticket_id, file_id):
    f = one("SELECT * FROM ticket_files WHERE id = ? AND ticket_id = ?", (file_id, ticket_id))
    if not f:
        return None, None
    p = files_dir(ticket_id) / f["filename"]
    return (p, f) if p.exists() else (None, None)
