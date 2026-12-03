"""Staff web console."""
import functools
import hmac

from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, session, url_for

from ..db import all_, commit, one, run
from ..services import assets as A
from ..services import health, intake, invoicing, jobs
from ..services import shipping as S
from ..services import tickets as T
from ..util import today

bp = Blueprint("ui", __name__)


def login_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user"):
            return redirect(url_for("ui.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


@bp.app_context_processor
def _globals():
    from .. import branding, licensing

    brand = branding.get()
    lic = licensing.status()
    show_powered = not (brand["hide_powered_by"] and "white_label" in lic.get("features", []))
    return {"STATUS_LABELS": T.STATUS_LABELS, "COVERAGE_LABELS": T.COVERAGE_LABELS, "SHIP_STATUSES": S.STATUSES,
            "courier_name": S.courier_name, "company": brand["brand_name"], "brand": brand, "lic": lic,
            "show_powered_by": show_powered, "version": current_app.config["VERSION"]}


def _done(msg, endpoint, **kw):
    commit()
    flash(msg)
    return redirect(url_for(endpoint, **kw))


# ---------- auth ----------

@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        cfg = current_app.config
        if (hmac.compare_digest(request.form.get("user", ""), cfg["ADMIN_USER"])
                and hmac.compare_digest(request.form.get("password", ""), cfg["ADMIN_PASSWORD"])):
            session["user"] = cfg["ADMIN_USER"]
            return redirect(request.args.get("next") or url_for("ui.dashboard"))
        flash("Wrong user or password")
    return render_template("login.html")


@bp.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("ui.login"))


# ---------- dashboard ----------

@bp.get("/")
@login_required
def dashboard():
    q = ",".join("?" * len(T.OPEN_STATUSES))
    in30 = (today().toordinal() + 30)
    from datetime import date

    stats = {
        "open_tickets": one(f"SELECT count(*) n FROM tickets WHERE status IN ({q})", T.OPEN_STATUSES)["n"],
        "in_transit": one("SELECT count(*) n FROM shipments WHERE status NOT IN ('delivered','rto')")["n"],
        "awaiting_approval": one("SELECT count(*) n FROM tickets WHERE status = 'awaiting_approval'")["n"],
        "unhandled": one("SELECT count(*) n FROM messages WHERE direction = 'in' AND handled = 0")["n"],
        "assets": one("SELECT count(*) n FROM assets WHERE status != 'replaced'")["n"],
        "expiring": one("SELECT count(*) n FROM (SELECT a.id, max(w.end_date) e FROM assets a JOIN warranties w"
                        " ON w.asset_id = a.id WHERE a.status IN ('in_use','in_service') GROUP BY a.id)"
                        " WHERE e BETWEEN ? AND ?", (today().isoformat(), date.fromordinal(in30).isoformat()))["n"],
        "missing_serials": len(invoicing.lines_missing_serials()),
    }
    tickets = all_(f"SELECT t.*, c.name customer FROM tickets t LEFT JOIN customers c ON c.id = t.customer_id"
                   f" WHERE t.status IN ({q}) ORDER BY t.sla_due LIMIT 10", T.OPEN_STATUSES)
    messages = all_("SELECT m.*, c.name customer FROM messages m LEFT JOIN customers c ON c.id = m.customer_id"
                    " WHERE m.direction = 'in' ORDER BY m.id DESC LIMIT 8")
    alerts = all_("SELECT * FROM notifications WHERE audience = 'team' ORDER BY id DESC LIMIT 8")
    return render_template("dashboard.html", stats=stats, tickets=tickets, messages=messages, alerts=alerts)


@bp.post("/jobs/run")
@login_required
def run_jobs():
    summary = jobs.run_all()
    return _done("Checks run: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in summary.items()), "ui.dashboard")


# ---------- customers ----------

@bp.route("/customers", methods=["GET", "POST"])
@login_required
def customers():
    if request.method == "POST":
        f = request.form
        cid = A.create_customer(f["name"], f.get("phone"), f.get("email"), f.get("gstin"), f.get("address"),
                                f.get("preferred_channel", "whatsapp"), f.get("sla_tier", "standard"))
        return _done("Customer added", "ui.customer", cid=cid)
    rows = all_("SELECT c.*, (SELECT count(*) FROM assets a WHERE a.customer_id = c.id AND a.status != 'replaced') assets,"
                " (SELECT count(*) FROM tickets t WHERE t.customer_id = c.id) tickets FROM customers c ORDER BY c.name")
    return render_template("customers.html", rows=rows)


@bp.route("/customers/<int:cid>", methods=["GET", "POST"])
@login_required
def customer(cid):
    c = A.get_customer(cid)
    if request.method == "POST":
        f = request.form
        if f.get("action") == "identity":
            A.add_identity(cid, f["channel"], f["address"], f.get("display_name"))
            return _done("Channel linked", "ui.customer", cid=cid)
        run("UPDATE customers SET name=?, phone=?, email=?, gstin=?, address=?, preferred_channel=?, sla_tier=?, verified=1"
            " WHERE id=?", (f["name"], f.get("phone"), f.get("email"), f.get("gstin"), f.get("address"),
                            f.get("preferred_channel"), f.get("sla_tier"), cid))
        return _done("Saved", "ui.customer", cid=cid)
    return render_template("customer.html", c=c,
                           identities=all_("SELECT * FROM channel_identities WHERE customer_id = ?", (cid,)),
                           assets=all_("SELECT a.*, p.brand, p.model, (SELECT max(end_date) FROM warranties w WHERE"
                                       " w.asset_id = a.id) wend FROM assets a LEFT JOIN products p ON p.id = a.product_id"
                                       " WHERE a.customer_id = ? ORDER BY a.id", (cid,)),
                           tickets=all_("SELECT * FROM tickets WHERE customer_id = ? ORDER BY id DESC", (cid,)),
                           invoices=all_("SELECT * FROM invoices WHERE customer_id = ? ORDER BY id DESC", (cid,)),
                           contracts=all_("SELECT k.*, p.name plan FROM contracts k JOIN plans p ON p.id = k.plan_id"
                                          " WHERE k.customer_id = ?", (cid,)))


# ---------- assets ----------

@bp.get("/assets")
@login_required
def assets_list():
    qtxt = request.args.get("q", "").strip()
    sql = ("SELECT a.*, p.brand, p.model, c.name customer, (SELECT max(end_date) FROM warranties w WHERE w.asset_id = a.id) wend"
           " FROM assets a LEFT JOIN products p ON p.id = a.product_id LEFT JOIN customers c ON c.id = a.customer_id")
    args = ()
    if qtxt:
        sql += " WHERE a.serial LIKE ? OR c.name LIKE ? OR p.model LIKE ?"
        args = (f"%{qtxt}%",) * 3
    return render_template("assets.html", rows=all_(sql + " ORDER BY a.id DESC LIMIT 300", args), q=qtxt,
                           today=today().isoformat())


@bp.get("/assets/<int:aid>")
@login_required
def asset(aid):
    a = one("SELECT a.*, p.brand, p.model, p.category, c.name customer FROM assets a LEFT JOIN products p ON"
            " p.id = a.product_id LEFT JOIN customers c ON c.id = a.customer_id WHERE a.id = ?", (aid,))
    return render_template("asset.html", a=a, coverage=A.coverage_on(aid), warranties=A.warranties_for(aid),
                           parts=A.components(aid, include_history=True), part_history=A.part_history(aid),
                           part_types=A.PART_TYPES,
                           parent=A.get_asset(a["parent_asset_id"]) if a["parent_asset_id"] else None,
                           events=all_("SELECT * FROM asset_events WHERE asset_id = ? ORDER BY id DESC", (aid,)),
                           tickets=all_("SELECT * FROM tickets WHERE asset_id = ? OR replacement_asset_id = ?"
                                        " ORDER BY id DESC", (aid, aid)),
                           readings=health.history(aid),
                           replaced_by=one("SELECT * FROM assets WHERE id = ?", (a["replaced_by_asset_id"],))
                           if a["replaced_by_asset_id"] else None)


# ---------- invoices ----------

@bp.get("/invoices")
@login_required
def invoices():
    rows = all_("SELECT i.*, c.name customer FROM invoices i JOIN customers c ON c.id = i.customer_id ORDER BY i.id DESC")
    return render_template("invoices.html", rows=rows, missing=invoicing.lines_missing_serials())


@bp.route("/invoices/new", methods=["GET", "POST"])
@login_required
def invoice_new():
    if request.method == "POST":
        f = request.form
        lines = []
        for i in range(int(f.get("line_count", 0))):
            kind = f.get(f"kind_{i}")
            if not kind:
                continue
            ln = {"qty": f.get(f"qty_{i}") or 1, "unit_price": f.get(f"price_{i}") or 0,
                  "gst_rate": f.get(f"gst_{i}") or 18, "serials": f.get(f"serials_{i}"),
                  "description": f.get(f"desc_{i}") or None, "components": f.get(f"components_{i}"),
                  "parent_serial": (f.get(f"parent_{i}") or "").strip() or None}
            if kind == "product":
                if f.get(f"product_{i}"):
                    ln["product_id"] = int(f[f"product_{i}"])
                elif f.get(f"brand_{i}") and f.get(f"model_{i}"):
                    ln.update(brand=f[f"brand_{i}"], model=f[f"model_{i}"], category=f.get(f"category_{i}") or "laptop",
                              warranty_months=f.get(f"warranty_{i}") or 12)
                else:
                    continue
            elif kind == "plan":
                ln["plan_id"] = int(f[f"plan_{i}"])
            lines.append(ln)
        try:
            inv = invoicing.create_invoice(int(f["customer_id"]), lines, f.get("invoice_date"),
                                           kind=f.get("kind", "sale"), notes=f.get("notes"), actor=session["user"])
        except (ValueError, KeyError) as exc:
            current_app.logger.info("invoice error %s", exc)
            get_db_rollback()
            flash(f"Could not save invoice: {exc}")
            return redirect(url_for("ui.invoice_new"))
        return _done("Invoice saved - assets and warranties created", "ui.invoice", iid=inv)
    return render_template("invoice_new.html",
                           customers=all_("SELECT id, name FROM customers ORDER BY name"),
                           products=all_("SELECT * FROM products ORDER BY brand, model"),
                           plans=all_("SELECT * FROM plans WHERE active = 1"), today=today().isoformat(),
                           preset_customer=request.args.get("customer_id", type=int))


def get_db_rollback():
    from ..db import get_db

    get_db().rollback()


@bp.get("/invoices/<int:iid>")
@login_required
def invoice(iid):
    inv = one("SELECT i.*, c.name customer, c.gstin cgstin, c.address caddress, c.phone cphone FROM invoices i"
              " JOIN customers c ON c.id = i.customer_id WHERE i.id = ?", (iid,))
    return render_template("invoice.html", inv=inv,
                           lines=all_("SELECT * FROM invoice_lines WHERE invoice_id = ?", (iid,)),
                           cfg=current_app.config)


@bp.post("/invoices/<int:iid>/cancel")
@login_required
def invoice_cancel(iid):
    run("UPDATE invoices SET status = 'cancelled' WHERE id = ?", (iid,))
    return _done("Invoice cancelled (assets are kept - retire them from the asset page if needed)", "ui.invoice", iid=iid)


@bp.get("/invoices/export.csv")
@login_required
def invoices_export():
    return Response(invoicing.export_csv(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=invoices-for-accounting.csv"})


@bp.post("/invoices/import")
@login_required
def invoices_import():
    file = request.files.get("file")
    if not file:
        flash("Choose a CSV file")
        return redirect(url_for("ui.invoices"))
    try:
        ids = invoicing.import_csv(file.read().decode("utf-8-sig"), source=request.form.get("source", "csv"))
    except ValueError as exc:
        get_db_rollback()
        flash(f"Import failed: {exc}")
        return redirect(url_for("ui.invoices"))
    return _done(f"Imported {len(ids)} invoice(s)", "ui.invoices")


@bp.post("/invoices/lines/<int:lid>/serials")
@login_required
def assign_serials(lid):
    try:
        invoicing.assign_serials(lid, request.form.get("serials"), session["user"])
    except ValueError as exc:
        get_db_rollback()
        flash(str(exc))
        return redirect(url_for("ui.invoices"))
    return _done("Serials mapped - assets and warranties created", "ui.invoices")


@bp.get("/invoices/template.csv")
@login_required
def invoice_template():
    sample = ",".join(invoicing.CSV_COLUMNS) + "\nINV-1001,2026-12-01,Acme Pvt Ltd,9876543210,it@acme.in,27ABCDE1234F1Z5," \
             "Dell,Latitude 5440,laptop,2,65000,18,\"SN1001 SN1002\",36\n"
    return Response(sample, mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=import-template.csv"})


# ---------- tickets ----------

@bp.get("/tickets")
@login_required
def tickets_list():
    status = request.args.get("status", "open")
    sql = "SELECT t.*, c.name customer, a.serial FROM tickets t LEFT JOIN customers c ON c.id = t.customer_id" \
          " LEFT JOIN assets a ON a.id = t.asset_id"
    args = ()
    if status == "open":
        sql += f" WHERE t.status IN ({','.join('?' * len(T.OPEN_STATUSES))})"
        args = tuple(T.OPEN_STATUSES)
    elif status != "all":
        sql += " WHERE t.status = ?"
        args = (status,)
    return render_template("tickets.html", rows=all_(sql + " ORDER BY t.id DESC LIMIT 300", args), status=status)


@bp.route("/tickets/new", methods=["GET", "POST"])
@login_required
def ticket_new():
    if request.method == "POST":
        f = request.form
        a = A.get_asset_by_serial(f.get("serial")) if f.get("serial") else None
        cid = int(f["customer_id"]) if f.get("customer_id") else (a["customer_id"] if a else None)
        if not cid:
            flash("Pick a customer or enter a known serial")
            return redirect(url_for("ui.ticket_new"))
        tid = T.create(cid, f["subject"], a["id"] if a else None, f.get("description"), f.get("type", "repair"),
                       f.get("channel", "staff"), f.get("priority", "normal"), session["user"])
        return _done("Ticket created", "ui.ticket", tid=tid)
    return render_template("ticket_new.html", customers=all_("SELECT id, name FROM customers ORDER BY name"),
                           serial=request.args.get("serial", ""))


@bp.route("/tickets/<int:tid>", methods=["GET", "POST"])
@login_required
def ticket(tid):
    t = T.get(tid)
    if request.method == "POST":
        f, user, action = request.form, session["user"], request.form.get("action")
        try:
            if action == "status":
                extra = {}
                if f.get("quote_amount"):
                    extra["quote_amount"] = float(f["quote_amount"])
                if f.get("oem_rma"):
                    extra["oem_rma"] = f["oem_rma"]
                if f.get("new_serial"):
                    extra["new_serial"] = f["new_serial"]
                T.set_status(tid, f["status"], f.get("note") or None, user, **extra)
                msg = f"Status: {T.STATUS_LABELS[f['status']]} (customer notified)"
            elif action == "note":
                T.add_note(tid, f["note"], user)
                msg = "Note added"
            elif action == "reply":
                last = one("SELECT channel, address FROM messages WHERE ticket_id = ? AND direction = 'in'"
                           " ORDER BY id DESC LIMIT 1", (tid,))
                from ..services import notify

                if last:
                    notify.reply(last["channel"], last["address"], f["message"], t["customer_id"], tid)
                else:
                    notify.customer_event(t["customer_id"], "staff_message",
                                          {"ticket": t["number"], "message": f["message"]}, tid)
                msg = "Reply sent"
            elif action == "shipment":
                S.create(tid, f["direction"], f["awb"], f.get("courier") or None, f.get("expected_date") or None, user,
                         tracking_source=f.get("tracking_source", "auto"))
                msg = "Shipment added - tracking starts automatically"
            elif action == "invoice":
                inv = T.create_service_invoice(tid, float(f["amount"]), f.get("description"), float(f.get("gst") or 18), user)
                return _done("Service invoice created", "ui.invoice", iid=inv)
            elif action == "part":
                device_id = int(f["device_id"])
                A.replace_part(device_id, f.get("new_serial"), f.get("part_type") or None,
                               int(f["old_part_id"]) if f.get("old_part_id") else None, f.get("old_serial") or None,
                               f.get("brand") or None, f.get("model") or None, f.get("source", "stock"),
                               f.get("warranty_rule", "inherit"), int(f.get("months") or 0) or None, tid,
                               f.get("note") or None, user)
                T.add_note(tid, f"Part replaced: {f.get('part_type') or 'part'} -> {f.get('new_serial') or 'new tag'}"
                           f" ({f.get('source')}, warranty {f.get('warranty_rule')})", user)
                from ..services import notify

                notify.customer_event(t["customer_id"], "part_replaced", T.context(
                    t, part=(f.get("part_type") or "part").upper(), new_serial=(f.get("new_serial") or "").upper()),
                    tid)
                msg = "Part replaced and traced (old part, new part, warranty)"
            elif action == "link_asset":
                a = A.get_asset_by_serial(f["serial"])
                if not a:
                    raise ValueError("Serial not found")
                run("UPDATE tickets SET asset_id = ?, coverage = ? WHERE id = ?", (a["id"], A.coverage_on(a["id"]), tid))
                T.add_note(tid, f"Linked to asset {a['serial']}", user)
                msg = "Asset linked"
            else:
                msg = "Nothing to do"
        except ValueError as exc:
            get_db_rollback()
            flash(str(exc))
            return redirect(url_for("ui.ticket", tid=tid))
        return _done(msg, "ui.ticket", tid=tid)

    a = one("SELECT a.*, p.brand, p.model FROM assets a LEFT JOIN products p ON p.id = a.product_id WHERE a.id = ?",
            (t["asset_id"],)) if t["asset_id"] else None
    shipments = all_("SELECT * FROM shipments WHERE ticket_id = ? ORDER BY id", (tid,))
    device = None
    if a:
        device = A.get_asset(a["parent_asset_id"]) if a["parent_asset_id"] else a
    parts = A.components(device["id"]) if device else []
    customer = A.get_customer(t["customer_id"]) if t["customer_id"] else None
    return render_template("ticket.html", device=device, parts=parts, part_types=A.PART_TYPES, t=t, a=a, c=customer,
                           next_statuses=T.TRANSITIONS.get(t["status"], []), timeline=T.timeline(tid),
                           shipments=shipments, couriers=S.COURIERS,
                           invoices=all_("SELECT * FROM invoices WHERE ticket_id = ?", (tid,)),
                           base_url=current_app.config["BASE_URL"].rstrip("/"))


@bp.post("/tickets/<int:tid>/receipt")
@login_required
def ticket_receipt(tid):
    """Upload a photo of the courier receipt: OCR suggests the AWB and courier."""
    file = request.files.get("photo")
    if not file:
        flash("Choose a photo")
        return redirect(url_for("ui.ticket", tid=tid))
    res = S.read_receipt(file.read())
    if res.get("error"):
        flash(res["error"])
    elif res["awb_candidates"]:
        flash(f"Receipt read: AWB {res['awb_candidates'][0]}, courier {S.courier_name(res['courier'])}. "
              "Check and save below.")
        session["ocr"] = {"awb": res["awb_candidates"][0], "courier": res["courier"], "tid": tid}
    else:
        flash("Could not find an AWB number in the photo - please type it.")
    return redirect(url_for("ui.ticket", tid=tid))


# ---------- shipments ----------

@bp.get("/shipments")
@login_required
def shipments():
    rows = all_("SELECT s.*, t.number ticket FROM shipments s LEFT JOIN tickets t ON t.id = s.ticket_id"
                " ORDER BY (s.status IN ('delivered','rto')), s.id DESC LIMIT 300")
    return render_template("shipments.html", rows=rows, base_url=current_app.config["BASE_URL"].rstrip("/"))


@bp.post("/shipments/<int:sid>")
@login_required
def shipment_action(sid):
    f = request.form
    if f.get("action") == "refresh":
        n = S.refresh(sid)
        return _done(f"{n} new tracking event(s)", "ui.shipments")
    if f.get("status") in S.STATUSES:
        S.record_event(sid, f["status"], f.get("note") or S.STATUSES[f["status"]], f.get("location"),
                       source=session["user"])
    return _done("Shipment updated", "ui.shipments")


# ---------- inbox ----------

@bp.route("/inbox", methods=["GET", "POST"])
@login_required
def inbox():
    if request.method == "POST":
        f = request.form
        if f.get("action") == "simulate":
            res = intake.process({"channel": f["channel"], "address": f["address"], "display_name": f.get("name") or None,
                                  "text": f.get("text", ""), "media_ref": None, "external_id": None})
            commit()
            flash(f"Bot reply: {res.get('reply') or '(no reply - see ticket)'}")
            return redirect(url_for("ui.inbox"))
        if f.get("action") == "link":
            A.add_identity(int(f["customer_id"]), f["channel"], f["address"])
            run("UPDATE messages SET customer_id = ? WHERE channel = ? AND address = ? AND customer_id IS NULL",
                (int(f["customer_id"]), f["channel"], f["address"]))
            return _done("Sender linked to customer", "ui.inbox")
    rows = all_("SELECT m.*, c.name customer, c.verified, t.number ticket FROM messages m LEFT JOIN customers c ON"
                " c.id = m.customer_id LEFT JOIN tickets t ON t.id = m.ticket_id ORDER BY m.id DESC LIMIT 200")
    return render_template("inbox.html", rows=rows, customers=all_("SELECT id, name FROM customers ORDER BY name"))


# ---------- contracts & plans ----------

@bp.route("/contracts", methods=["GET", "POST"])
@login_required
def contracts():
    if request.method == "POST":
        f = request.form
        if f.get("action") == "plan":
            run("INSERT INTO plans(name, kind, months, price, coverage, sla_hours) VALUES(?,?,?,?,?,?)",
                (f["name"], f["kind"], int(f["months"]), float(f["price"] or 0), f.get("coverage"),
                 int(f["sla_hours"]) if f.get("sla_hours") else None))
            return _done("Plan added", "ui.contracts")
    rows = all_("SELECT k.*, p.name plan, p.kind, c.name customer, (SELECT count(*) FROM contract_assets ca WHERE"
                " ca.contract_id = k.id) n FROM contracts k JOIN plans p ON p.id = k.plan_id JOIN customers c ON"
                " c.id = k.customer_id ORDER BY k.end_date")
    return render_template("contracts.html", rows=rows, plans=all_("SELECT * FROM plans ORDER BY kind, months"),
                           today=today().isoformat())


# ---------- outbox & settings ----------

@bp.get("/notifications")
@login_required
def notifications():
    return render_template("notifications.html",
                           rows=all_("SELECT * FROM notifications ORDER BY id DESC LIMIT 300"))


@bp.get("/settings")
@login_required
def settings():
    cfg = current_app.config
    base = cfg["BASE_URL"].rstrip("/")
    channels = [
        ("WhatsApp", bool(cfg["WHATSAPP_TOKEN"] and cfg["WHATSAPP_PHONE_NUMBER_ID"]), f"{base}/webhooks/whatsapp",
         "Meta app > WhatsApp > Configuration: callback URL + verify token WHATSAPP_VERIFY_TOKEN"),
        ("Telegram", bool(cfg["TELEGRAM_BOT_TOKEN"]), f"{base}/webhooks/telegram",
         "setWebhook with secret_token = TELEGRAM_WEBHOOK_SECRET"),
        ("Google Chat (team alerts)", bool(cfg["GOOGLE_CHAT_WEBHOOK_URL"]), "-", "Space > Apps & integrations > Webhooks"),
        ("Google Chat (customer app)", True, f"{base}/webhooks/google-chat?token=GOOGLE_CHAT_TOKEN",
         "Chat API > Configuration > HTTP endpoint"),
        ("Email out (SMTP)", bool(cfg["SMTP_HOST"]), "-", "SMTP_HOST / SMTP_USER / SMTP_PASSWORD"),
        ("Email in", bool(cfg["IMAP_HOST"]), f"{base}/webhooks/email?token=EMAIL_WEBHOOK_TOKEN",
         "IMAP polling (IMAP_HOST) or an inbound-parse webhook"),
        ("Web support form", True, f"{base}/support", "Share this link / put it on your website"),
        ("Courier push / aggregator", bool(cfg["API_KEY"]), f"{base}/webhooks/courier", "Header X-API-Key"),
        ("AfterShip tracking", bool(cfg["AFTERSHIP_API_KEY"]), "-", "AFTERSHIP_API_KEY"),
        ("TrackCourier.io tracking", bool(cfg["TRACKCOURIER_API_KEY"]), "-", "TRACKCOURIER_API_KEY"),
        ("Zoho Books push", bool(cfg["API_KEY"]), f"{base}/webhooks/zoho", "Zoho workflow webhook + X-API-Key"),
        ("Health agent", bool(cfg["API_KEY"]), f"{base}/api/health", "POST JSON with X-API-Key"),
    ]
    return render_template("settings.html", channels=channels)


# ---------- licence & white-label ----------

@bp.route("/license", methods=["GET", "POST"])
@login_required
def license_page():
    from .. import licensing

    if request.method == "POST":
        action = request.form.get("action", "key")
        try:
            if action == "key":
                p, ok, msg = licensing.enter_key(request.form.get("key", ""))
                msg = f"{p.get('licensee')} ({p.get('edition')}): {msg}"
            elif action == "activation":
                licensing.apply_activation(request.form.get("code", ""))
                msg = "This server is activated"
            elif action == "online":
                ok, msg = licensing.activate_online()
            elif action == "deactivate":
                msg = licensing.deactivate()
            else:
                msg = "Nothing to do"
        except licensing.LicenseError as exc:
            get_db_rollback()
            flash(f"Not done: {exc}")
            return redirect(url_for("ui.license_page"))
        return _done(msg, "ui.license_page")
    s = licensing.status()
    req = None
    if s.get("license_id") and not s.get("activated"):
        req = licensing.request_code()
    counts = one("SELECT sum(parent_asset_id IS NULL AND kind != 'lot') devices, sum(parent_asset_id IS NOT NULL) parts,"
                 " sum(status = 'in_stock') stock FROM assets")
    return render_template("license.html", counts=counts, editions=licensing.EDITIONS, request_code=req,
                           server_url=current_app.config.get("LICENSE_SERVER_URL"))


@bp.route("/branding", methods=["GET", "POST"])
@login_required
def branding_page():
    from .. import branding, licensing

    if request.method == "POST":
        try:
            branding.save(request.form, request.files.get("logo"), licensing.has_feature("white_label"))
        except ValueError as exc:
            flash(str(exc))
            return redirect(url_for("ui.branding_page"))
        return _done("Branding saved", "ui.branding_page")
    return render_template("branding.html", fields=branding.FIELDS,
                           can_white_label=licensing.has_feature("white_label"))


# ---------- serial capture: photo / PDF / barcode -> candidates ----------

@bp.post("/serials/read")
@login_required
def serials_read():
    from flask import jsonify

    from ..services import serials

    f = request.files.get("file")
    if not f:
        return jsonify({"candidates": [], "errors": ["no file"]}), 400
    res = serials.read_file(f.filename, f.read())
    res["candidates"] = serials.annotate(res["candidates"])[:20]
    res.pop("text", None)
    return jsonify(res)


# ---------- products (how each item is tracked) ----------

@bp.route("/products", methods=["GET", "POST"])
@login_required
def products():
    if request.method == "POST":
        f = request.form
        if f.get("id"):
            kind, part_type, _ = A.category_defaults(f["category"])
            run("UPDATE products SET brand=?, model=?, category=?, default_warranty_months=?, tracking=?, kind=?, part_type=?"
                " WHERE id=?", (f["brand"], f["model"], f["category"], int(f.get("months") or 0), f["tracking"],
                                kind, part_type, int(f["id"])))
            return _done("Product saved", "ui.products")
        A.get_or_create_product(f["brand"], f["model"], f["category"], int(f.get("months") or 0), f.get("tracking") or None)
        return _done("Product added", "ui.products")
    rows = all_("SELECT p.*, (SELECT count(*) FROM assets a WHERE a.product_id = p.id AND a.status = 'in_stock') stock,"
                " (SELECT count(*) FROM assets a WHERE a.product_id = p.id AND a.status != 'in_stock') sold"
                " FROM products p ORDER BY p.kind, p.category, p.brand")
    return render_template("products.html", rows=rows, systems=A.SYSTEM_TYPES, parts=A.PART_TYPES,
                           accessories=A.ACCESSORY_TYPES)


@bp.get("/stock/available")
@login_required
def stock_available():
    from flask import jsonify

    return jsonify([{"serial": r["serial"], "id": r["id"], "supplier": r["supplier"], "ref": r["purchase_ref"]}
                    for r in A.in_stock(request.args.get("product_id", type=int), 200)])


# ---------- stock inward (serials captured once, from the distributor) ----------

@bp.route("/stock", methods=["GET", "POST"])
@login_required
def stock():
    from ..services import serials

    if request.method == "POST":
        f = request.form
        try:
            if f.get("action") == "import":
                file = request.files.get("file")
                if not file:
                    raise ValueError("Choose the distributor's serial list (CSV or Excel)")
                created, skipped = serials.import_stock_file(file.filename, file.read(), f.get("supplier"),
                                                             f.get("purchase_ref"), session["user"])
            else:
                if f.get("product_id"):
                    pid = int(f["product_id"])
                else:
                    pid = A.get_or_create_product(f["brand"], f["model"], f.get("category") or "laptop",
                                                  int(f.get("months") or 12))
                created, skipped = A.receive_stock(pid, invoicing.split_serials(f.get("serials")), f.get("supplier"),
                                                   f.get("purchase_ref"), f.get("received_date") or None,
                                                   session["user"], source="scan")
        except ValueError as exc:
            get_db_rollback()
            flash(str(exc))
            return redirect(url_for("ui.stock"))
        msg = f"{len(created)} serial(s) received into stock"
        if skipped:
            msg += f"; {len(skipped)} already known and skipped: {', '.join(skipped[:10])}"
        return _done(msg, "ui.stock")
    rows = all_("SELECT p.id, p.brand, p.model, p.category, count(*) n, min(a.created_at) oldest FROM assets a"
                " JOIN products p ON p.id = a.product_id WHERE a.status = 'in_stock' GROUP BY p.id ORDER BY p.brand")
    recent = all_("SELECT a.*, p.brand, p.model FROM assets a LEFT JOIN products p ON p.id = a.product_id"
                  " WHERE a.status = 'in_stock' ORDER BY a.id DESC LIMIT 50")
    return render_template("stock.html", rows=rows, recent=recent, today=today().isoformat(),
                           products=all_("SELECT * FROM products ORDER BY brand, model"))


# ---------- parts inside a device ----------

@bp.post("/assets/<int:aid>/parts")
@login_required
def asset_parts(aid):
    f = request.form
    try:
        A.add_component(aid, f["part_type"], f.get("brand"), f.get("model"), f.get("serial") or None,
                        int(f.get("months") or 0), f.get("start") or None, f.get("slot") or None,
                        source=f.get("source") or "manual", actor=session["user"], sale=False)
    except ValueError as exc:
        get_db_rollback()
        flash(str(exc))
        return redirect(url_for("ui.asset", aid=aid))
    return _done("Part recorded", "ui.asset", aid=aid)


@bp.get("/labels")
@login_required
def labels():
    """Printable barcode labels for our own tags (or any serials): /labels?ids=1,2,3 or ?invoice=ID."""
    from ..services import serials

    if request.args.get("invoice"):
        rows = all_("SELECT a.*, p.brand, p.model FROM assets a LEFT JOIN products p ON p.id = a.product_id"
                    " WHERE a.invoice_id = ? AND a.kind != 'lot' AND a.status NOT IN ('replaced', 'removed', 'with_supplier',"
                    " 'scrapped')", (request.args.get("invoice", type=int),))
    else:
        ids = [int(x) for x in request.args.get("ids", "").split(",") if x.strip().isdigit()]
        rows = all_(f"SELECT a.*, p.brand, p.model FROM assets a LEFT JOIN products p ON p.id = a.product_id"
                    f" WHERE a.id IN ({','.join('?' * len(ids)) or 'NULL'})", ids)
    return render_template("labels.html", rows=rows, code128=serials.code128_svg, qr=serials.qr_svg)
