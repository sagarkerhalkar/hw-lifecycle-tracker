"""Public endpoints: channel webhooks, the customer support form, tracking pages,
and the update link for delivery partners who have no API."""
import hmac

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for

from ..channels import email as email_ch
from ..channels import gchat, telegram, whatsapp
from ..db import all_, commit, one
from ..services import intake, invoicing
from ..services import shipping as S
from ..services import tickets as T

bp = Blueprint("hooks", __name__)


def _process_all(messages):
    results = [intake.process(m) for m in messages]
    commit()
    return results


def _api_key_ok():
    key = current_app.config["API_KEY"]
    given = request.headers.get("X-API-Key") or request.args.get("key") or ""
    return bool(key) and hmac.compare_digest(key, given)


# ---------- WhatsApp ----------

@bp.get("/webhooks/whatsapp")
def whatsapp_verify():
    if (request.args.get("hub.mode") == "subscribe"
            and request.args.get("hub.verify_token") == current_app.config["WHATSAPP_VERIFY_TOKEN"]):
        return request.args.get("hub.challenge", ""), 200
    abort(403)


@bp.post("/webhooks/whatsapp")
def whatsapp_in():
    if not whatsapp.verify_signature(request.get_data(), request.headers.get("X-Hub-Signature-256")):
        # say why on the app's console window: a wrong App secret otherwise looks like "messages never arrive"
        current_app.logger.warning("WhatsApp message REJECTED: its signature does not match WHATSAPP_APP_SECRET in "
                                   ".env. Copy the App secret again from Meta (App settings > Basic) and restart.")
        abort(401)
    _process_all(whatsapp.parse_webhook(request.get_json(silent=True) or {}))
    return "ok", 200  # always 200 quickly, or Meta retries


# ---------- Telegram ----------

@bp.post("/webhooks/telegram")
def telegram_in():
    secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not hmac.compare_digest(secret, current_app.config["TELEGRAM_WEBHOOK_SECRET"]):
        current_app.logger.warning("Telegram update REJECTED: the secret_token in setWebhook does not match "
                                   "TELEGRAM_WEBHOOK_SECRET in .env.")
        abort(401)
    msgs = telegram.parse_update(request.get_json(silent=True) or {})
    results = _process_all(msgs)
    for m, res in zip(msgs, results, strict=True):
        if res.get("intent") == "duplicate":
            continue
        from ..db import get_setting, set_setting
        from ..services import assets as A

        known = A.find_customer_by_identity("telegram", m["address"])
        key = f"tg_asked_phone:{m['address']}"
        if not known and not get_setting(key):  # offer the button once per chat
            from ..branding import company_name

            telegram.ask_for_phone(m["address"], company_name())
            set_setting(key, "1")
            commit()
    return "ok", 200


# ---------- Google Chat (synchronous reply) ----------

@bp.post("/webhooks/google-chat")
def google_chat_in():
    token = current_app.config["GOOGLE_CHAT_TOKEN"]
    if token and not hmac.compare_digest(request.args.get("token", ""), token):
        abort(401)
    event = request.get_json(silent=True) or {}
    if event.get("type") == "ADDED_TO_SPACE":
        return jsonify({"text": "Hi! Describe a hardware problem with its serial number, or send STATUS."})
    msgs = gchat.parse_event(event)
    results = _process_all(msgs)
    reply = next((r["reply"] for r in results if r.get("reply")), None)
    return jsonify({"text": reply or "Noted - our team will get back to you."})


# ---------- Email (inbound parse webhook) ----------

@bp.post("/webhooks/email")
def email_in():
    token = current_app.config["EMAIL_WEBHOOK_TOKEN"]
    if token and not hmac.compare_digest(request.args.get("token", ""), token):
        abort(401)
    data = request.get_json(silent=True) or request.form.to_dict()
    _process_all(email_ch.parse_inbound(data))
    return "ok", 200


# ---------- Courier / aggregator push ----------

@bp.post("/webhooks/courier")
def courier_in():
    """Generic push: {"awb": "...", "status": "out for delivery", "description": "...", "location": "...", "time": "..."}"""
    if not _api_key_ok():
        abort(401)
    data = request.get_json(silent=True) or {}
    events = data if isinstance(data, list) else [data]
    updated = 0
    for ev in events:
        s = one("SELECT * FROM shipments WHERE awb = ? ORDER BY id DESC LIMIT 1", ((ev.get("awb") or "").upper(),))
        status = S.normalise_text(ev.get("status")) or S.normalise_text(ev.get("description"))
        if s and status:
            updated += S.record_event(s["id"], status, ev.get("description") or ev.get("status"), ev.get("location"),
                                      (ev.get("time") or "")[:19].replace("T", " ") or None, source="webhook")
    commit()
    return jsonify({"updated": updated})


# ---------- Accounting push (Zoho Books webhook) ----------

@bp.post("/webhooks/zoho")
def zoho_in():
    if not _api_key_ok():
        abort(401)
    ids = invoicing.import_zoho(request.get_json(silent=True) or {})
    commit()
    return jsonify({"invoices": ids})


# ---------- Customer-facing pages ----------

@bp.route("/support", methods=["GET", "POST"])
def support_form():
    reply = None
    if request.method == "POST":
        f = request.form
        phone, mail = f.get("phone", "").strip(), f.get("email", "").strip().lower()
        if not (phone or mail) or not f.get("problem", "").strip():
            flash("Please give a phone number or email, and describe the problem.")
        else:
            text = f"{f.get('serial', '').strip()} {f.get('problem', '').strip()}".strip()
            channel, address = ("whatsapp", phone) if phone else ("email", mail)
            result = intake.process({"channel": channel, "address": address, "display_name": f.get("name"),
                                     "text": text, "email": mail or None, "media_ref": None,
                                     "external_id": None})
            commit()
            reply = result.get("reply") or "Thank you - we have received your request."
    return render_template("public_support.html", reply=reply)


@bp.get("/track/<awb>")
def track(awb):
    s = one("SELECT * FROM shipments WHERE awb = ? ORDER BY id DESC LIMIT 1", (awb.upper(),))
    if not s:
        abort(404)
    events = all_("SELECT * FROM shipment_events WHERE shipment_id = ? ORDER BY event_time DESC, id DESC", (s["id"],))
    t = T.get(s["ticket_id"]) if s["ticket_id"] else None
    return render_template("public_track.html", s=s, events=events, t=t, statuses=S.STATUSES,
                           courier=S.courier_name(s["courier"]))


@bp.route("/u/<token>", methods=["GET", "POST"])
def partner_update(token):
    """For delivery partners without an API: a no-login page they open from WhatsApp / SMS."""
    s = one("SELECT * FROM shipments WHERE update_token = ?", (token,))
    if not s:
        abort(404)
    if request.method == "POST":
        status = request.form.get("status")
        if status in S.STATUSES:
            S.record_event(s["id"], status, request.form.get("note") or S.STATUSES[status],
                           request.form.get("location"), source="partner-link")
            commit()
            flash("Status updated. Thank you!")
        return redirect(url_for("hooks.partner_update", token=token))
    events = all_("SELECT * FROM shipment_events WHERE shipment_id = ? ORDER BY id DESC", (s["id"],))
    return render_template("public_partner.html", s=s, events=events, statuses=S.STATUSES,
                           courier=S.courier_name(s["courier"]))


# ---------- white-label assets & installable app (PWA) ----------

@bp.get("/brand/logo")
def brand_logo():
    from ..branding import logo_path

    p = logo_path()
    if not p:
        return redirect(url_for("static", filename="icon-192.png"))
    return send_file(p, max_age=300)


@bp.get("/manifest.webmanifest")
def manifest():
    from ..branding import get

    b = get()
    icon = url_for("hooks.brand_logo") if b["has_logo"] else url_for("static", filename="icon-512.png")
    data = {
        "name": f"{b['brand_name']} - {b['brand_product_name']}", "short_name": b["brand_name"][:12],
        "start_url": "/", "scope": "/", "display": "standalone", "background_color": "#ffffff",
        "theme_color": b["brand_color"],
        "icons": [{"src": url_for("static", filename="icon-192.png"), "sizes": "192x192", "type": "image/png"},
                  {"src": icon, "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}],
    }
    return jsonify(data), 200, {"Content-Type": "application/manifest+json"}


@bp.get("/sw.js")
def service_worker():
    # Served from the site root so it can cover every page.
    return send_file(current_app.static_folder + "/sw.js", mimetype="application/javascript", max_age=0)


@bp.get("/offline")
def offline_page():
    return render_template("offline.html")


@bp.post("/webhooks/razorpay")
def razorpay_in():
    from ..services import payments

    status = payments.razorpay_webhook(request.get_data(), request.headers.get("X-Razorpay-Signature"))
    if status == "bad signature":
        abort(401)
    commit()
    return jsonify(status=status)
