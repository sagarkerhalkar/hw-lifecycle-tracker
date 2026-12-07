"""Delete buttons, the recycle bin and merging duplicate customers (v1.5). Same blueprint as ui.py.

Only the owner and managers delete (staff logins: owner only). Every delete is checked first and kept in the
recycle bin, see services/trash.py."""
from flask import abort, flash, redirect, render_template, request, session, url_for

from ..db import all_, commit, one
from ..services import trash
from .ui import bp, get_db_rollback, login_required

LIST_PAGE = {"user": "ui.users", "customer": "ui.customers", "invoice": "ui.invoices", "product": "ui.products",
             "plan": "ui.contracts", "contract": "ui.contracts", "vendor": "ui.vendors", "rma": "ui.rmas",
             "shipment": "ui.shipments", "ticket": "ui.tickets_list", "asset": "ui.assets_list", "payment": "ui.outstanding"}


def _safe_next(default):
    nxt = request.form.get("next") or ""
    return nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for(default)


@bp.post("/delete/<kind>/<int:rid>")
@login_required
def delete_record(kind, rid):
    if kind not in trash.KINDS:
        abort(404)
    if kind == "user" and session.get("role") != "owner":
        abort(403)
    stay = _safe_next(LIST_PAGE[kind])
    # after deleting the record a page is about, its own page is gone: go to the list instead
    gone_page = request.form.get("gone_page") == "1"
    try:
        _bin, msg = trash.delete(kind, rid, session["user"])
    except trash.Blocked as exc:
        get_db_rollback()
        flash(str(exc))
        return redirect(stay)
    commit()
    flash(msg)
    return redirect(url_for(LIST_PAGE[kind]) if gone_page else stay)


@bp.route("/recycle-bin", methods=["GET", "POST"])
@login_required
def trash_page():
    if request.method == "POST":
        try:
            msg = trash.restore(int(request.form.get("id", 0)), session["user"])
        except trash.Blocked as exc:
            get_db_rollback()
            flash(str(exc))
            return redirect(url_for("ui.trash_page"))
        commit()
        flash(msg)
        return redirect(url_for("ui.trash_page"))
    return render_template("trash.html", rows=trash.recent(), kinds=trash.KINDS, days=trash.RECYCLE_DAYS)


@bp.post("/customers/<int:cid>/merge")
@login_required
def customer_merge(cid):
    try:
        dst = int(request.form.get("into") or 0)
        msg = trash.merge_customers(cid, dst, session["user"])
    except (trash.Blocked, ValueError) as exc:
        get_db_rollback()
        flash(str(exc))
        return redirect(url_for("ui.customer", cid=cid))
    commit()
    flash(msg)
    return redirect(url_for("ui.customer", cid=dst))


@bp.post("/my-jobs/<int:tid>/remove")
@login_required
def my_job_remove(tid):
    """Take a job off a person's list (the ticket stays, unassigned). Staff can only drop their own jobs."""
    from ..services import tickets as T

    t = one("SELECT number, assigned_to FROM tickets WHERE id = ?", (tid,))
    if not t:
        abort(404)
    me = session["user"]
    if (t["assigned_to"] or "").lower() != me.lower() and session.get("role") not in ("owner", "manager"):
        abort(403)
    from ..db import run

    run("UPDATE tickets SET assigned_to = NULL WHERE id = ?", (tid,))
    T.event(tid, None, f"Removed from {t['assigned_to']}'s jobs by {me}", me)
    commit()
    flash(f"{t['number']} removed from {t['assigned_to']}'s jobs. It is now unassigned on the Tickets list.")
    return redirect(request.referrer or url_for("ui.my_jobs"))


def merge_choices(cid):
    return all_("SELECT id, name, phone FROM customers WHERE id != ? ORDER BY name LIMIT 2000", (cid,))
