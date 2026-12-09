"""Staff web console."""
import functools

from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, session, url_for

from .. import region as region_mod
from ..db import all_, commit, one, run
from ..services import assets as A
from ..services import health, intake, invoicing, jobs
from ..services import shipping as S
from ..services import tickets as T
from ..util import now_s, today

bp = Blueprint("ui", __name__)


def login_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user"):
            return redirect(url_for("ui.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


@bp.before_request
def _permissions():
    """Every request re-checks the login (so a deactivated user is out at once) and the role's rights."""
    from ..services import users as U

    if request.endpoint in ("ui.login", None) or not session.get("user"):
        return None
    u = U.by_name(session["user"])
    if not u or not u["active"]:
        session.clear()
        return redirect(url_for("ui.login"))
    session["role"] = u["role"]
    if not U.allowed(u["role"], request.endpoint, request.method):
        flash(f"Your role ({u['role']}) cannot do that - ask the owner")
        if request.method == "GET":
            return redirect(url_for("ui.dashboard"))
        return redirect(request.referrer or url_for("ui.dashboard"))
    return None


@bp.app_context_processor
def _globals():
    from .. import branding, licensing

    brand = branding.get()
    lic = licensing.status()
    show_powered = not (brand["hide_powered_by"] and "white_label" in lic.get("features", []))
    from .. import region
    from ..services import users as U
    from ..services import vendor_rma as V

    role = session.get("role", "viewer")
    from . import nav as NAV

    inbox_new = 0
    if session.get("user"):
        try:
            inbox_new = one("SELECT count(*) n FROM messages WHERE direction = 'in' AND handled = 0")["n"]
        except Exception:  # noqa: BLE001 - the menu must never break a page
            inbox_new = 0
    return {"nav": NAV.build(request.endpoint, role), "inbox_new": inbox_new,
            "region": region.get(), "role": role, "can": lambda ep, m="POST": U.allowed(role, ep, m),
            "STATUS_LABELS": T.STATUS_LABELS, "COVERAGE_LABELS": T.COVERAGE_LABELS, "SHIP_STATUSES": S.STATUSES,
            "VRMA_LABELS": V.STATUS_LABELS, "COVER_TEXT": V.COVER_TEXT,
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
        from ..services import users as U

        name = request.form.get("user", "")
        u = U.authenticate(name, request.form.get("password", ""), request.remote_addr)
        commit()
        if u:
            session.clear()
            session["user"], session["role"] = u["username"], u["role"]
            nxt = request.args.get("next") or ""
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("ui.dashboard"))
        flash(f"Too many wrong passwords - try again in {U.LOCK_MINUTES} minutes"
              if U.is_locked(name, request.remote_addr) else "Wrong user or password")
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
        "late": one(f"SELECT count(*) n FROM tickets WHERE status IN ({q}) AND sla_due < ?",
                    (*T.OPEN_STATUSES, now_s()))["n"],
    }
    tickets = all_(f"SELECT t.*, c.name customer FROM tickets t LEFT JOIN customers c ON c.id = t.customer_id"
                   f" WHERE t.status IN ({q}) ORDER BY t.sla_due LIMIT 10", T.OPEN_STATUSES)
    messages = all_("SELECT m.*, c.name customer FROM messages m LEFT JOIN customers c ON c.id = m.customer_id"
                    " WHERE m.direction = 'in' ORDER BY m.id DESC LIMIT 8")
    alerts = all_("SELECT * FROM notifications WHERE audience = 'team' ORDER BY id DESC LIMIT 8")
    from ..services import payments as P
    from ..services import stock_alerts

    due = P.outstanding()
    return render_template("dashboard.html", stats=stats, tickets=tickets, messages=messages, alerts=alerts,
                           low_stock=stock_alerts.low_stock(), due_n=len(due), due_total=sum(r["due"] for r in due),
                           now=now_s())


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
                                f.get("preferred_channel", "whatsapp"), f.get("sla_tier", "standard"),
                                city=f.get("city"), pincode=f.get("pincode"))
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
    from ..services import users as U
    from .ui_delete import merge_choices

    can_merge = U.allowed(session.get("role"), "ui.customer_merge", "POST")
    return render_template("customer.html", c=c, merge_choices=merge_choices(cid) if can_merge else [],
                           identities=all_("SELECT * FROM channel_identities WHERE customer_id = ?", (cid,)),
                           assets=all_("SELECT a.*, p.brand, p.model, (SELECT max(end_date) FROM warranties w WHERE"
                                       " w.asset_id = a.id) wend FROM assets a LEFT JOIN products p ON p.id = a.product_id"
                                       " WHERE a.customer_id = ? ORDER BY a.id", (cid,)),
                           tickets=all_("SELECT * FROM tickets WHERE customer_id = ? ORDER BY id DESC", (cid,)),
                           invoices=all_("SELECT * FROM invoices WHERE customer_id = ? ORDER BY id DESC", (cid,)),
                           contracts=all_("SELECT k.*, p.name plan FROM contracts k JOIN plans p ON p.id = k.plan_id"
                                          " WHERE k.customer_id = ?", (cid,)),
                           due=_due_for(cid))


def _due_for(cid):
    from ..services import payments as P

    return {r["id"]: r["due"] for r in P.outstanding(cid)}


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
    from ..services import service_history as SH

    return render_template("asset.html", a=a, coverage=A.coverage_on(aid), warranties=A.warranties_for(aid),
                           service=SH.history(aid), service_sum=SH.summary(aid), warranty_now=A.warranty_text(aid),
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
                  "gst_rate": f.get(f"gst_{i}") or region_mod.tax_rate(), "serials": f.get(f"serials_{i}"),
                  "description": f.get(f"desc_{i}") or None, "components": f.get(f"components_{i}"),
                  "parent_serial": (f.get(f"parent_{i}") or "").strip() or None}
            if kind == "product":
                typed = [s.strip().upper() for s in (ln["serials"] or "").split() if s.strip()]
                stock = [A.get_asset_by_serial(s) for s in typed]
                stock = [a for a in stock if a and a["status"] == "in_stock"]
                if f.get(f"product_{i}"):
                    ln["product_id"] = int(f[f"product_{i}"])
                    wrong = [a["serial"] for a in stock if a["product_id"] != ln["product_id"]]
                    if wrong:
                        get_db_rollback()
                        flash(f"Serial {', '.join(wrong)} is in stock as a different product. Choose that product, or "
                              "leave Product empty and the app picks it from stock.")
                        return redirect(url_for("ui.invoice_new"))
                elif stock and len({a["product_id"] for a in stock}) == 1:  # scanned from stock: product is known
                    ln["product_id"] = stock[0]["product_id"]
                elif f.get(f"brand_{i}") and f.get(f"model_{i}"):
                    ln.update(brand=f[f"brand_{i}"], model=f[f"model_{i}"], category=f.get(f"category_{i}") or "laptop",
                              warranty_months=f.get(f"warranty_{i}") or 12)
                else:
                    continue
                if f.get(f"warrantyby_{i}"):
                    ln["warranty_by"] = f[f"warrantyby_{i}"]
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
    synced = one("SELECT created_at, filename FROM sync_log WHERE kind = 'sales' AND created > 0 "
                 "ORDER BY id DESC LIMIT 1")
    return render_template("invoice_new.html", synced=synced,
                           customers=all_("SELECT id, name FROM customers ORDER BY name"),
                           products=all_("SELECT p.*, (SELECT count(*) FROM assets a WHERE a.product_id = p.id"
                                         " AND a.status = 'in_stock') AS stock FROM products p ORDER BY p.brand, p.model"),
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
    from ..services import payments as P

    return render_template("invoice.html", inv=inv,
                           lines=all_("SELECT * FROM invoice_lines WHERE invoice_id = ?", (iid,)),
                           cfg=current_app.config, payments=P.for_invoice(iid), balance=P.balance(inv),
                           pay_state=P.state(inv), methods=P.METHODS, upi=P.upi_link(inv), pay_link=P.pay_link(inv),
                           today=today().isoformat())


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
                    extra["warranty_rule"] = f.get("warranty_rule") or "carry"
                    extra["warranty_months"] = int(f.get("warranty_months") or 0) or None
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
                rate = float(f.get("gst") or region_mod.tax_rate())
                inv = T.create_service_invoice(tid, float(f["amount"]), f.get("description"), rate, user)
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
            elif action == "rma":
                from ..services import vendor_rma as V

                rid = V.create(int(f["asset_id"]), int(f["vendor_id"]), tid, f.get("fault") or t["subject"],
                               f.get("mode", "repair_return"), f.get("vendor_rma_no") or None,
                               f.get("sla_days") or None, f.get("purchase_date") or None, f.get("purchase_ref") or None,
                               f.get("vendor_months") or None, f.get("advance_serial") or None, user,
                               route=f.get("route", "via_shop"), return_to=f.get("return_to") or None)
                return _done("Vendor RMA raised - track it on the vendor side", "ui.rma", rid=rid)
            elif action == "inspect":
                acc = ", ".join(request.form.getlist("accessories") + ([f["acc_other"]] if f.get("acc_other") else []))
                run("UPDATE tickets SET accessories = ?, condition_notes = ? WHERE id = ?",
                    (acc or None, f.get("condition_notes") or None, tid))
                T.add_note(tid, f"Received with: {acc or 'nothing extra'}. Condition: {f.get('condition_notes') or '-'}",
                           user)
                msg = "Inspection saved - print the job sheet for the customer"
            elif action == "link_asset":
                serial = (f.get("serial") or "").strip().upper()
                if not serial:
                    raise ValueError("Type the serial number")
                a = A.get_asset_by_serial(serial)
                made = False
                if not a:  # not sold by us (or before the app): register it for this customer, no cover
                    if not t["customer_id"]:
                        raise ValueError("Serial not found - choose the customer first")
                    pid = A.get_or_create_product((f.get("brand") or "Unknown").strip(),
                                                  (f.get("model") or t["subject"] or "Device").strip()[:60],
                                                  "other", 0)
                    A.create_asset(serial, pid, t["customer_id"], actor=user, serial_source="service_desk",
                                   warranty_months=0, description="Registered at the service desk (not sold by us)")
                    a = A.get_asset_by_serial(serial)
                    made = True
                run("UPDATE tickets SET asset_id = ?, coverage = ? WHERE id = ?", (a["id"], A.coverage_on(a["id"]), tid))
                if t["status"] not in ("closed", "cancelled", "delivered"):
                    run("UPDATE assets SET status = 'in_service' WHERE id = ? AND status = 'in_use'", (a["id"],))
                T.add_note(tid, f"Linked to {'new ' if made else ''}asset {a['serial']}"
                                f"{' (registered here, not sold by us - no warranty on record)' if made else ''}", user)
                msg = ("Serial not on record, so it was registered for this customer with no warranty. "
                       "Add a warranty on the asset page if they have one." if made else "Asset linked")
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
    from ..services import vendor_rma as V

    rma_items = ([device] + list(parts)) if device else ([a] if a else [])
    default_vendor = V.vendor_for_part(a["part_type"], a["supplier"]) if a else None
    if a and not a["parent_asset_id"] and A.coverage_on(a["id"]) in ("oem", "extended") and not a["part_type"]:
        p_ = A.get_product(a["product_id"]) if a["product_id"] else None
        default_vendor = V.nearest_centre(p_["brand"], customer) if p_ else default_vendor  # brand item: its centre
    suggest = {}
    for item in rma_items:  # each item's own vendor: HDD -> HDD vendor, SMPS -> SMPS vendor, brand device -> centre
        sv = V.vendor_for_part(item["part_type"], item["supplier"]) if item["part_type"] else default_vendor
        suggest[item["id"]] = sv["id"] if sv else ""
    return render_template("ticket.html", device=device, parts=parts, part_types=A.PART_TYPES, t=t, a=a, c=customer,
                           rmas=V.for_ticket(tid), rma_items=rma_items, vendor_suggest=suggest,
                           vendors=all_("SELECT * FROM vendors ORDER BY name"), default_vendor=default_vendor,
                           next_statuses=T.TRANSITIONS.get(t["status"], []), timeline=T.timeline(tid),
                           shipments=shipments, couriers=S.COURIERS,
                           invoices=all_("SELECT * FROM invoices WHERE ticket_id = ?", (tid,)),
                           base_url=current_app.config["BASE_URL"].rstrip("/"), **_bench(tid))


def _bench(tid):
    from ..services import assets as A
    from ..services import costing
    from ..services import workshop as W

    return {"costing": costing.summary(tid), "costs": costing.costs(tid), "cost_kinds": costing.KINDS,
            "warranty_rules": A.REPLACEMENT_WARRANTY,"staff": all_("SELECT username, name FROM users WHERE active = 1 ORDER BY username"),
            "time_entries": W.time_entries(tid), "minutes": W.total_minutes(tid), "files": W.files(tid),
            "my_timer": W.running_timer(tid, session.get("user"))}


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
            run("UPDATE products SET brand=?, model=?, category=?, default_warranty_months=?, tracking=?, kind=?, part_type=?,"
                " reorder_level=? WHERE id=?", (f["brand"], f["model"], f["category"], int(f.get("months") or 0), f["tracking"],
                                               kind, part_type, max(0, int(f.get("reorder") or 0)), int(f["id"])))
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


@bp.get("/stock/search")
@login_required
def stock_search():
    """For the invoice form: units in stock whose serial, brand or model contains the typed text."""
    from flask import jsonify

    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify([])
    like = f"%{q}%"
    rows = all_("SELECT a.serial, a.product_id, a.supplier, p.brand, p.model FROM assets a "
                "LEFT JOIN products p ON p.id = a.product_id WHERE a.status = 'in_stock' AND a.customer_id IS NULL "
                "AND (a.serial LIKE ? OR p.brand LIKE ? OR p.model LIKE ? OR (p.brand || ' ' || p.model) LIKE ?) "
                "ORDER BY a.serial LIMIT 40", (like, like, like, like))
    return jsonify([{"serial": r["serial"], "product_id": r["product_id"],
                     "product": f"{r['brand'] or ''} {r['model'] or ''}".strip(), "supplier": r["supplier"]}
                    for r in rows])


@bp.get("/stock/lookup")
@login_required
def stock_lookup():
    """For the invoice form: a scanned serial -> its product and whether it can be sold from stock."""
    from flask import jsonify

    out = []
    for s in [x.strip().upper() for x in (request.args.get("serials") or "").split(",") if x.strip()][:200]:
        a = A.get_asset_by_serial(s)
        p = A.get_product(a["product_id"]) if a and a["product_id"] else None
        out.append({"serial": s, "found": bool(a), "status": a["status"] if a else None,
                    "product_id": a["product_id"] if a else None,
                    "product": f"{p['brand']} {p['model']}" if p else None})
    return jsonify(out)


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


# ---------- vendors & vendor RMAs (the vendor side of a repair) ----------

@bp.get("/tickets/<int:tid>/jobsheet")
@login_required
def jobsheet(tid):
    t = T.get(tid)
    a = A.get_asset(t["asset_id"]) if t["asset_id"] else None
    p = A.get_product(a["product_id"]) if a else None
    from ..services import workshop as W

    sigs = {f["kind"]: f for f in W.files(tid) if f["kind"].startswith("signature_")}
    return render_template("jobsheet.html", t=t, a=a, p=p, c=A.get_customer(t["customer_id"]) if t["customer_id"] else None,
                           sigs=sigs, photos=[f for f in W.files(tid) if f["kind"] == "photo"])


@bp.route("/vendors", methods=["GET", "POST"])
@login_required
def vendors():
    from ..services import vendor_rma as V

    if request.method == "POST":
        f = request.form
        V.save_vendor(f["name"], f.get("kind", "distributor"), f.get("email") or None, f.get("phone") or None,
                      f.get("rma_portal") or None, f.get("sla_days") or 10, f.get("address") or None,
                      f.get("notes") or None, int(f["id"]) if f.get("id") else None, f.get("city"), f.get("pincode"),
                      f.get("brands"), f.get("part_types"))
        return _done("Vendor saved", "ui.vendors")
    suppliers = all_("SELECT DISTINCT supplier FROM assets WHERE supplier IS NOT NULL AND supplier NOT IN"
                     " (SELECT name FROM vendors)")
    return render_template("vendors.html", rows=V.scorecard(), kinds=V.VENDOR_KINDS, suppliers=suppliers)


@bp.post("/vendors/<int:vid>/portal")
@login_required
def vendor_portal_link(vid):
    from ..services import notify
    from ..services import vendor_portal as VP
    from ..services import vendor_rma as V

    action = request.form.get("action", "show")
    if action in ("password", "no_password"):
        from ..services import access

        pw = request.form.get("access_password", "") if action == "password" else ""
        try:
            access.set_password("vendor", vid, pw)
        except ValueError as exc:
            get_db_rollback()
            flash(str(exc))
            return redirect(url_for("ui.vendors"))
        return _done("Vendor access password set - tell the vendor" if pw else "Vendor access password removed",
                     "ui.vendors")
    url = VP.url_for_vendor(vid, rotate=action == "rotate")
    v = V.get_vendor(vid)
    if action in ("send", "rotate"):
        if not v["email"]:
            commit()
            flash(f"Add {v['name']}'s email first. Link: {url}")
            return redirect(url_for("ui.vendors"))
        notify.vendor_event(v, "vendor_portal_link", {"portal_url": url})
        return _done(f"RMA page link emailed to {v['email']}", "ui.vendors")
    return _done(f"{v['name']} RMA page: {url}", "ui.vendors")


@bp.get("/rmas")
@login_required
def rmas():
    from ..services import vendor_rma as V

    view = request.args.get("view", "open")
    sql = ("SELECT r.*, v.name vendor, a.serial, a.part_type, p.brand, p.model, t.number ticket, c.name customer"
           " FROM vendor_rmas r JOIN vendors v ON v.id = r.vendor_id JOIN assets a ON a.id = r.asset_id"
           " LEFT JOIN products p ON p.id = a.product_id LEFT JOIN tickets t ON t.id = r.ticket_id"
           " LEFT JOIN customers c ON c.id = t.customer_id")
    args = ()
    if view == "open":
        sql += " WHERE r.status != 'closed'"
    elif view == "overdue":
        sql += " WHERE r.status IN ('dispatched','at_vendor','in_repair') AND r.expected_back < ?"
        args = (today().isoformat(),)
    rows = all_(sql + " ORDER BY r.status = 'closed', r.expected_back IS NULL, r.expected_back, r.id DESC", args)
    return render_template("rmas.html", rows=rows, view=view, today=today().isoformat(), days=V.days_at_vendor)


@bp.route("/rmas/<int:rid>", methods=["GET", "POST"])
@login_required
def rma(rid):
    from ..services import vendor_rma as V

    r = V.get(rid)
    if request.method == "POST":
        f, user, action = request.form, session["user"], request.form.get("action")
        try:
            if action == "status":
                fields = {}
                for k in ("replacement_serial", "reject_reason", "vendor_rma_no"):
                    if f.get(k):
                        fields[k] = f[k].strip().upper() if k == "replacement_serial" else f[k].strip()
                if f.get("consent_override"):
                    fields["consent_override"] = True
                if f["status"] == "replaced":
                    fields["replacement_warranty"] = f.get("replacement_warranty") or "carry"
                    fields["replacement_warranty_months"] = int(f.get("replacement_warranty_months") or 0) or None
                V.set_status(rid, f["status"], f.get("note") or None, user, **fields)
                if f.get("charge") and r["ticket_id"]:
                    from ..services import costing

                    costing.add_cost(r["ticket_id"], "oem", f["charge"], f"{r['number']} vendor charge", user)
                msg = f"Vendor side: {V.STATUS_LABELS[f['status']]}"
            elif action == "part_replaced":
                msg = V.part_replaced(rid, f.get("part_type"), f.get("part_serial"), f.get("note") or None, user)
                if f.get("charge") and r["ticket_id"]:
                    from ..services import costing

                    costing.add_cost(r["ticket_id"], "oem", f["charge"], f"{r['number']} vendor charge", user)
            elif action == "rma_no":
                run("UPDATE vendor_rmas SET vendor_rma_no = ?, updated_at = ? WHERE id = ?", (f["vendor_rma_no"], now_s(), rid))
                V.event(rid, None, f"Vendor RMA number: {f['vendor_rma_no']}", user)
                if r["status"] == "requested":
                    V.set_status(rid, "approved", f"Vendor RMA number {f['vendor_rma_no']}", user)
                msg = "Vendor RMA number saved"
            elif action == "shipment":
                V.add_shipment(rid, f["direction"], f["awb"], f.get("courier") or None, user)
                msg = "Shipment added and tracked"
            elif action == "handed_over":  # direct route, customer walked in to the service centre - no courier
                V.set_status(rid, "dispatched", f.get("note") or "Customer handed it to the service centre", user)
                msg = "Recorded: with the service centre"
            elif action == "collected":  # direct route, customer collected it from the service centre
                V.set_status(rid, "delivered_to_customer", f.get("note") or "Customer collected it from the centre", user)
                msg = "Recorded: back with the customer"
            elif action == "credit":
                V.credit_and_replace(rid, f.get("stock_serial") or None, f.get("credit_note_no") or None,
                                     float(f["credit_amount"]) if f.get("credit_amount") else None, user)
                msg = "Credit recorded"
            elif action == "consent":
                V.record_consent(rid, f["value"], user)
                msg = "Consent recorded"
            elif action == "note":
                V.event(rid, None, f["note"], user)
                msg = "Note added"
            else:
                msg = "Nothing to do"
        except ValueError as exc:
            get_db_rollback()
            flash(str(exc))
            return redirect(url_for("ui.rma", rid=rid))
        return _done(msg, "ui.rma", rid=rid)
    a = A.get_asset(r["asset_id"])
    t = T.get(r["ticket_id"]) if r["ticket_id"] else None
    return render_template(
        "rma.html", r=r, a=a, p=A.get_product(a["product_id"]), v=V.get_vendor(r["vendor_id"]), t=t,
        c=A.get_customer(t["customer_id"]) if t else None,
        device=A.get_asset(r["device_asset_id"]) if r["device_asset_id"] else None,
        events=all_("SELECT * FROM vendor_rma_events WHERE rma_id = ? ORDER BY id", (rid,)),
        told=V.customer_view(r), next_statuses=V.TRANSITIONS.get(r["status"], []),
        shipments=all_("SELECT * FROM shipments WHERE vendor_rma_id = ? ORDER BY id", (rid,)),
        days=V.days_at_vendor(r), couriers=S.COURIERS, today=today().isoformat(), warranty_rules=A.REPLACEMENT_WARRANTY,
        part_names=V.PART_NAMES,
        stock=A.in_stock(a["product_id"], 50))


# ---------- staff logins and country settings ----------

@bp.route("/users", methods=["GET", "POST"])
@login_required
def users():
    from .. import licensing
    from ..services import users as U

    if request.method == "POST":
        f = request.form
        try:
            if f.get("action") == "create":
                U.create(f["username"], f["password"], f.get("role", "service"), f.get("name") or None,
                         f.get("email") or None, f.get("phone") or None)
                msg = f"Login created for {f['username']}"
            elif f.get("action") == "update":
                U.update(int(f["uid"]), role=f.get("role") or None, active=f.get("active") == "1",
                         email=f.get("email") or None, phone=f.get("phone") or None)
                msg = "Login updated"
            elif f.get("action") == "password":
                U.set_password(int(f["uid"]), f["password"])
                msg = "Password changed"
            else:
                msg = "Nothing to do"
        except ValueError as exc:
            get_db_rollback()
            flash(str(exc))
            return redirect(url_for("ui.users"))
        return _done(msg, "ui.users")
    return render_template("users.html", users=U.list_users(), roles=U.ROLES, active=U.active_count(),
                           cap=licensing.status().get("max_users"))


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    from ..services import users as U

    u = U.by_name(session["user"])
    if request.method == "POST":
        f = request.form
        if not U.authenticate(u["username"], f.get("current", "")):
            flash("Current password is wrong")
            return redirect(url_for("ui.account"))
        try:
            U.set_password(u["id"], f.get("password", ""))
        except ValueError as exc:
            flash(str(exc))
            return redirect(url_for("ui.account"))
        return _done("Password changed", "ui.account")
    return render_template("account.html", u=u, roles=U.ROLES)


@bp.route("/region", methods=["GET", "POST"])
@login_required
def region():
    from .. import region as R

    if request.method == "POST":
        try:
            R.save(request.form)
        except ValueError as exc:
            flash(str(exc))
            return redirect(url_for("ui.region"))
        return _done("Country settings saved", "ui.region")
    return render_template("region.html", r=R.get(), fields=R.FIELDS, presets=R.PRESETS)


from . import ui_delete, ui_more  # noqa: E402,F401,I001  (v1.3 screens; delete buttons, recycle bin, merge)
