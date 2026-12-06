"""Staff screens added in v1.3: payments, my jobs and board, photos and signatures, reports, data import,
customer portal links, system health and backups, feedback. Same blueprint and permission rules as ui.py."""
import csv
import io
from datetime import timedelta

from flask import Response, current_app, flash, redirect, render_template, request, send_file, session, url_for

from ..db import all_, commit
from ..services import payments as P
from ..services import tickets as T
from ..services import workshop as W
from ..util import today
from .ui import _done, bp, get_db_rollback, login_required


def _back(default, **kw):
    return redirect(request.referrer or url_for(default, **kw))


def _fail(exc, default, **kw):
    get_db_rollback()
    flash(str(exc))
    return _back(default, **kw)


# ---------- payments ----------

@bp.post("/invoices/<int:iid>/payments")
@login_required
def invoice_payment(iid):
    f = request.form
    try:
        P.record(iid, f.get("amount"), f.get("method", "cash"), f.get("reference") or None, f.get("paid_on") or None,
                 session["user"], notify_customer=bool(f.get("notify", "1") == "1"))
    except ValueError as exc:
        return _fail(exc, "ui.invoice", iid=iid)
    return _done("Payment recorded", "ui.invoice", iid=iid)


@bp.get("/payments/due")
@login_required
def outstanding():
    rows = P.outstanding()
    return render_template("outstanding.html", rows=rows, total=sum(r["due"] for r in rows), today=today().isoformat())


@bp.post("/customers/<int:cid>/portal")
@login_required
def customer_portal_link(cid):
    from ..services import notify
    from ..services import portal as PT

    if request.form.get("action") in ("password", "no_password"):
        from ..services import access

        pw = request.form.get("access_password", "") if request.form.get("action") == "password" else ""
        try:
            access.set_password("customer", cid, pw)
        except ValueError as exc:
            return _fail(exc, "ui.customer", cid=cid)
        return _done("Access password set - tell the customer" if pw else "Access password removed (link only)",
                     "ui.customer", cid=cid)
    rotate = request.form.get("action") == "rotate"
    url = PT.url_for_customer(cid, rotate=rotate)
    if request.form.get("action") in ("send", "rotate"):
        notify.customer_event(cid, "portal_link", {"portal_url": url})
    return _done(("New link made and sent - the old link no longer works" if rotate else "Portal link sent")
                 if request.form.get("action") != "show" else f"Portal link: {url}", "ui.customer", cid=cid)


# ---------- bench: assignment, time, photos, signatures ----------

@bp.post("/tickets/<int:tid>/assign")
@login_required
def ticket_assign(tid):
    try:
        W.assign(tid, request.form.get("assigned_to") or None, request.form.get("due_date") or None, session["user"])
    except ValueError as exc:
        return _fail(exc, "ui.ticket", tid=tid)
    return _done("Assignment saved", "ui.ticket", tid=tid)


@bp.post("/tickets/<int:tid>/timer")
@login_required
def ticket_timer(tid):
    f, user = request.form, session["user"]
    try:
        if f.get("action") == "start":
            W.start_timer(tid, user)
            msg = "Timer started"
        elif f.get("action") == "stop":
            msg = f"Timer stopped: {W.stop_timer(tid, user, f.get('note') or None)} min"
        else:
            W.add_time(tid, user, f.get("minutes") or 0, f.get("note") or None)
            msg = "Time added"
    except ValueError as exc:
        return _fail(exc, "ui.ticket", tid=tid)
    return _done(msg, "ui.ticket", tid=tid)


@bp.post("/tickets/<int:tid>/files")
@login_required
def ticket_files(tid):
    files = [f for f in request.files.getlist("files") if f and f.filename]
    if not files:
        flash("Choose one or more photos")
        return redirect(url_for("ui.ticket", tid=tid))
    try:
        for f in files:
            W.save_upload(tid, f, request.form.get("label") or None, session["user"])
    except ValueError as exc:
        return _fail(exc, "ui.ticket", tid=tid)
    return _done(f"{len(files)} file(s) added", "ui.ticket", tid=tid)


@bp.get("/tickets/<int:tid>/files/<int:fid>")
@login_required
def ticket_file(tid, fid):
    path, f = W.file_path(tid, fid)
    if not path:
        return Response("Not found", 404)
    return send_file(path, download_name=f["filename"])


@bp.route("/tickets/<int:tid>/sign/<stage>", methods=["GET", "POST"])
@login_required
def ticket_sign(tid, stage):
    t = T.get(tid)
    if not t or stage not in ("intake", "handover"):
        return Response("Not found", 404)
    if request.method == "POST":
        try:
            W.save_signature(tid, request.form.get("signature"), request.form.get("signer"), stage, session["user"])
        except ValueError as exc:
            get_db_rollback()
            flash(str(exc))
            return redirect(url_for("ui.ticket_sign", tid=tid, stage=stage))
        return _done("Signature saved", "ui.ticket", tid=tid)
    from ..services import assets as A

    c = A.get_customer(t["customer_id"]) if t["customer_id"] else None
    a = A.get_asset(t["asset_id"])
    return render_template("sign.html", t=t, c=c, a=a, stage=stage)


@bp.get("/my-jobs")
@login_required
def my_jobs():
    who = request.args.get("user") or session["user"]
    return render_template("my_jobs.html", rows=W.my_jobs(who), who=who, workload=W.workload(),
                           running=all_("SELECT w.*, t.number FROM ticket_time w JOIN tickets t ON t.id = w.ticket_id"
                                        " WHERE w.ended_at IS NULL ORDER BY w.started_at"),
                           users=all_("SELECT username FROM users WHERE active = 1 ORDER BY username"),
                           today=today().isoformat())


@bp.get("/board")
@login_required
def board():
    cols = [("received", "Received"), ("diagnosed", "Diagnosis done"), ("awaiting_approval", "Waiting for customer"),
            ("sent_to_oem", "With service partner"), ("repaired", "Ready"), ("return_shipped", "On the way back")]
    data = {k: all_("SELECT t.number, t.subject, t.assigned_to, t.due_date, c.name customer FROM tickets t"
                    " LEFT JOIN customers c ON c.id = t.customer_id WHERE t.status = ? OR (? = 'repaired' AND t.status = 'replaced')"
                    " ORDER BY COALESCE(t.due_date, '9999'), t.id LIMIT 30", (k, k)) for k, _ in cols}
    return render_template("board.html", cols=cols, data=data, today=today().isoformat())


# ---------- reports ----------

def _range():
    end = request.args.get("end") or today().isoformat()
    start = request.args.get("start") or (today().replace(day=1)).isoformat()
    return start, end


@bp.get("/reports")
@login_required
def reports():
    from ..services import reports as R

    start, end = _range()
    return render_template("reports.html", s=R.summary(start, end), start=start, end=end, exports=R.EXPORTS,
                           presets={"This month": (today().replace(day=1).isoformat(), today().isoformat()),
                                    "Last 30 days": ((today() - timedelta(days=30)).isoformat(), today().isoformat()),
                                    "This year": (today().replace(month=1, day=1).isoformat(), today().isoformat())})


@bp.get("/reports/<name>.csv")
@login_required
def report_csv(name):
    from ..services import reports as R

    if name not in R.EXPORTS:
        return Response("Unknown report", 404)
    start, end = _range()
    rows = R.export_rows(name, start, end)
    buf = io.StringIO()
    w = csv.writer(buf)
    if rows:
        w.writerow(rows[0].keys())
        for r in rows:
            w.writerow([r[k] for k in r.keys()])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}-{start}-to-{end}.csv"})


# ---------- import existing customers and devices ----------

@bp.route("/import", methods=["GET", "POST"])
@login_required
def data_import():
    from ..services import importer

    result = None
    if request.method == "POST":
        f = request.files.get("file")
        if not f or not f.filename:
            flash("Choose a CSV or Excel file")
            return redirect(url_for("ui.data_import"))
        result = importer.import_file(f.read(), f.filename, session["user"])
        commit()
    return render_template("import.html", result=result)


@bp.get("/import/template.csv")
@login_required
def import_template():
    from ..services import importer

    return Response(importer.TEMPLATE, mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=customers-and-devices-template.csv"})


# ---------- system health, backups, feedback ----------

@bp.get("/system")
@login_required
def system():
    from ..services import backup
    from ..services import system as SY

    results = SY.checks()
    return render_template("system.html", results=results, overall=SY.overall(results), backups=backup.list_backups(),
                           errors=SY.recent_errors(), feedback=all_("SELECT * FROM feedback ORDER BY id DESC LIMIT 30"),
                           data_dir=current_app.instance_path, db_path=current_app.config["DATABASE"])


@bp.post("/system/backup")
@login_required
def system_backup():
    from ..services import backup

    try:
        name = backup.make_backup(f"manual by {session['user']}")
    except OSError as exc:
        return _fail(exc, "ui.system")
    return _done(f"Backup saved: {name}", "ui.system")


@bp.get("/system/backups/<name>")
@login_required
def system_backup_download(name):
    from ..services import backup

    names = {b["name"] for b in backup.list_backups()} | {b["files"] for b in backup.list_backups() if b["files"]}
    if name not in names:
        return Response("Not found", 404)
    return send_file(backup.backup_dir() / name, as_attachment=True, download_name=name)


@bp.route("/feedback", methods=["GET", "POST"])
@login_required
def feedback():
    from ..services import notify
    from ..util import now_s

    if request.method == "POST":
        msg = (request.form.get("message") or "").strip()
        if not msg:
            flash("Write a few words first")
            return redirect(url_for("ui.feedback"))
        kind = request.form.get("kind") if request.form.get("kind") in ("bug", "idea", "praise") else "idea"
        page = (request.form.get("page") or "")[:200]
        from ..db import run

        run("INSERT INTO feedback(username, page, kind, message, created_at) VALUES(?,?,?,?,?)",
            (session["user"], page, kind, msg[:4000], now_s()))
        notify.team_event("staff_feedback", {"user": session["user"], "kind": kind, "page": page or "-", "message": msg[:500]})
        return _done("Thank you - your feedback was sent", "ui.feedback")
    return render_template("feedback.html", page=request.args.get("page", ""),
                           mine=all_("SELECT * FROM feedback WHERE username = ? ORDER BY id DESC LIMIT 20", (session["user"],)))


@bp.post("/tickets/<int:tid>/costs")
@login_required
def ticket_costs(tid):
    from ..services import costing

    f = request.form
    try:
        if f.get("action") == "remove":
            costing.remove_cost(tid, int(f["cost_id"]), session["user"])
            msg = "Cost removed"
        else:
            costing.add_cost(tid, f.get("kind", "other"), f.get("amount"), f.get("note") or None, session["user"])
            msg = "Cost added"
    except ValueError as exc:
        return _fail(exc, "ui.ticket", tid=tid)
    return _done(msg, "ui.ticket", tid=tid)
