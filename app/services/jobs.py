"""Scheduled checks. Run `flask --app app run-jobs` from cron every 15-30 minutes,
or press 'Run checks now' on the dashboard."""
from datetime import timedelta

from ..db import all_, commit, one, run
from ..util import money, now, now_s, parse_date, today
from . import notify
from . import shipping as S
from . import tickets as T


def refresh_shipments():
    n = 0
    for s in S.due_for_refresh():
        n += S.refresh(s["id"])
    return n


def warranty_reminders():
    """One reminder per threshold (e.g. 60 / 30 / 7 days) as each asset's cover runs out."""
    from flask import current_app

    days_list = sorted(current_app.config["REMINDER_DAYS"])
    plan = one("SELECT * FROM plans WHERE active = 1 AND kind = 'extended' ORDER BY months LIMIT 1")
    sent = 0
    rows = all_("SELECT a.id, a.serial, a.customer_id, p.brand, p.model, max(w.end_date) AS end_date"
                " FROM assets a JOIN warranties w ON w.asset_id = a.id LEFT JOIN products p ON p.id = a.product_id"
                " WHERE a.status IN ('in_use', 'in_service') GROUP BY a.id")
    for r in rows:
        end = parse_date(r["end_date"])
        left = (end - today()).days
        if left < 0:
            continue
        threshold = next((d for d in days_list if left <= d), None)
        if threshold is None:
            continue
        ctx = {"asset": f"{r['brand']} {r['model']}", "serial": r["serial"], "end_date": end.isoformat(),
               "days": left, "plan": plan["name"] if plan else "an extended warranty",
               "price": money(plan["price"]) if plan else "a special price"}
        if notify.customer_event(r["customer_id"], "warranty_expiring", ctx,
                                 dedupe_key=f"wexp:{r['id']}:{end}:{threshold}"):
            sent += 1
    return sent


def sla_check():
    soon = (now() + timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S")
    fired = 0
    skip = ("awaiting_approval", "declined", "delivered", "closed", "cancelled", "return_shipped")
    for t in all_("SELECT * FROM tickets WHERE sla_due <= ? AND status NOT IN (%s)" % ",".join("?" * len(skip)),
                  (soon, *skip)):
        if notify.team_event("sla_risk", T.context(t), t["id"], dedupe_key=f"sla:{t['id']}:{today()}"):
            fired += 1
    return fired


def expire_contracts():
    run("UPDATE contracts SET status = 'expired' WHERE status = 'active' AND end_date < ?", (today().isoformat(),))


def poll_email():
    from ..channels import email
    from . import intake

    n = 0
    for m in email.poll_imap():
        intake.process(m)
        n += 1
    return n


def run_all():
    summary = {
        "shipment_events": refresh_shipments(),
        "shipment_alerts": len(S.check_alerts()),
        "warranty_reminders": warranty_reminders(),
        "sla_alerts": sla_check(),
    }
    from . import vendor_rma

    summary["vendor_rma_alerts"] = len(vendor_rma.checks())
    expire_contracts()
    summary["notifications_resent"] = notify.retry_failed()
    from ..licensing import check_online

    summary["licence_check"] = check_online()
    try:
        summary["emails_read"] = poll_email()
    except Exception as exc:  # mailbox down should not stop other checks
        summary["emails_read"] = f"error: {exc}"
    from . import backup, billing_sync, payments, stock_alerts

    try:
        summary["billing_files_imported"] = billing_sync.scan_folder()
    except Exception as exc:  # a locked file must not stop the other checks
        summary["billing_files_imported"] = f"error: {exc}"

    summary["low_stock_alerts"] = stock_alerts.check()
    from . import courier_desk

    summary["docket_reminders"] = courier_desk.docket_reminders()
    summary["payment_reminders"] = payments.reminders()
    from . import trash

    summary["recycle_bin_purged"] = trash.purge()
    try:
        summary["backup"] = backup.auto_backup()
    except Exception as exc:  # a full disk must not stop the other checks; the System page shows it
        summary["backup"] = f"error: {exc}"
        notify.team_event("backup_failed", {"error": str(exc)}, dedupe_key=f"bkfail:{today()}")
    from ..db import set_setting

    set_setting("jobs_last_run", now_s())
    commit()
    return summary
