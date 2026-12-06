"""Customer portal (public, behind each customer's private link)."""
from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for

from ..db import all_, commit, get_db, one
from ..services import assets as A
from ..services import payments as P
from ..services import portal as PT
from ..services import tickets as T

bp = Blueprint("portal", __name__)


def _customer(token):
    c = PT.customer_by_token(token)
    if not c:
        abort(404)
    return c


@bp.after_request
def _private(resp):
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Robots-Tag"] = "noindex"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


def _gate(rec, token, who):
    """Ask for the access password if the shop set one. Returns a response to send, or None to carry on."""
    from ..services import access

    if access.unlocked(rec, token):
        return None
    msg = None
    if request.method == "POST" and request.form.get("action") == "unlock":
        res = access.try_unlock(rec, token, request.form.get("access_password"), request.remote_addr)
        if res == "ok":
            commit()
            return redirect(request.path)
        msg = "Too many wrong tries - wait 15 minutes" if res == "locked" else "Wrong password"
    return render_template("portal_password.html", who=who, msg=msg), 401


@bp.route("/p/<token>", methods=["GET", "POST"])
def home(token):
    c = _customer(token)
    gate = _gate(c, token, c["name"])
    if gate:
        return gate
    if request.method == "POST":
        f, action = request.form, request.form.get("action")
        try:
            if action == "issue":
                aid = int(f["asset_id"]) if f.get("asset_id") else None
                if aid and not one("SELECT id FROM assets WHERE id = ? AND customer_id = ?", (aid, c["id"])):
                    raise ValueError("Choose one of your devices")
                text = (f.get("problem") or "").strip()
                if len(text) < 3:
                    raise ValueError("Describe the problem")
                open_t = T.open_ticket_for_asset(aid) if aid else None
                if open_t:
                    T.add_note(open_t["id"], f"Customer (portal): {text}", "customer")
                    tid, msg = open_t["id"], f"Added to your open ticket {open_t['number']}"
                else:
                    tid = T.create(c["id"], text[:120], aid, text, channel="portal", actor="customer")
                    msg = f"Ticket {T.get(tid)['number']} created - you will get updates on WhatsApp / email"
                from ..services import workshop as W

                for up in [x for x in request.files.getlist("photos") if x and x.filename][:5]:
                    W.save_upload(tid, up, "from customer", "customer")
            elif action == "register":
                PT.register_product(c["id"], f.get("serial"), f.get("brand"), f.get("model"), f.get("category"),
                                    f.get("purchase_date"), f.get("seller"), f.get("warranty_months") or None)
                msg = "Product registered - we will verify it and keep its warranty on record"
            elif action in ("approve", "decline"):
                t = one("SELECT * FROM tickets WHERE id = ? AND customer_id = ?", (int(f["ticket_id"]), c["id"]))
                if not t or t["status"] != "awaiting_approval":
                    raise ValueError("This estimate is no longer waiting for a decision")
                T.customer_decision(t["id"], action == "approve", "customer (portal)")
                msg = "Thank you - estimate approved, we will start the work" if action == "approve" else \
                    "Estimate declined - we will return the item"
            else:
                msg = None
            commit()
            if msg:
                flash(msg)
        except ValueError as exc:
            get_db().rollback()
            flash(str(exc))
        return redirect(url_for("portal.home", token=token))
    invoices = all_("SELECT * FROM invoices WHERE customer_id = ? AND status != 'cancelled' ORDER BY id DESC LIMIT 50",
                    (c["id"],))
    inv_rows = [{"i": i, "balance": P.balance(i), "state": P.state(i)} for i in invoices]
    tickets = PT.tickets(c["id"])
    return render_template("portal.html", c=c, token=token, devices=PT.devices(c["id"]), tickets=tickets,
                           quotes=[t for t in tickets if t["status"] == "awaiting_approval"], invoices=inv_rows,
                           due=sum(r["balance"] for r in inv_rows), COVERAGE_LABELS=T.COVERAGE_LABELS,
                           STATUS_LABELS=T.STATUS_LABELS, categories=A.SYSTEM_TYPES + A.ACCESSORY_TYPES)


@bp.get("/p/<token>/invoice/<int:iid>")
def invoice(token, iid):
    c = _customer(token)
    gate = _gate(c, token, c["name"])
    if gate:
        return gate
    inv = one("SELECT i.*, c.name customer, c.gstin cgstin, c.address caddress, c.phone cphone FROM invoices i"
              " JOIN customers c ON c.id = i.customer_id WHERE i.id = ? AND i.customer_id = ?", (iid, c["id"]))
    if not inv:
        abort(404)
    upi = P.upi_link(inv)
    qr = ""
    if upi and P.balance(inv) > 0:
        from ..services.serials import qr_svg

        qr = qr_svg(upi, 4)
    return render_template("portal_invoice.html", c=c, token=token, inv=inv,
                           lines=all_("SELECT * FROM invoice_lines WHERE invoice_id = ?", (iid,)),
                           payments=P.for_invoice(iid), balance=P.balance(inv), state=P.state(inv), upi=upi, qr=qr,
                           pay_link=P.pay_link(inv), methods=P.METHODS)


@bp.get("/p/<token>/robots.txt")
def robots(token):
    return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")


# ---------- vendor / OEM / service-centre page ----------

@bp.route("/v/<token>", methods=["GET", "POST"])
def vendor_home(token):
    from ..services import vendor_portal as VP
    from ..services import vendor_rma as V

    v = VP.vendor_by_token(token)
    if not v:
        abort(404)
    gate = _gate(v, token, v["name"])
    if gate:
        return gate
    if request.method == "POST":
        try:
            flash(VP.act(v, int(request.form.get("rma_id", 0)), request.form.get("action", ""), request.form))
            commit()
        except ValueError as exc:
            get_db().rollback()
            flash(str(exc))
        return redirect(url_for("portal.vendor_home", token=token, all=request.args.get("all")))
    rows = VP.rmas(v["id"], show_closed=bool(request.args.get("all")))
    from ..util import today

    return render_template("vendor_portal.html", v=v, token=token, rows=rows, actions=VP.ACTIONS, today_iso=today().isoformat(),
                           allowed=VP.allowed_actions, labels=V.STATUS_LABELS, cover=V.COVER_TEXT,
                           show_all=bool(request.args.get("all")))
