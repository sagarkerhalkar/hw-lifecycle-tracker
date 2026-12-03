"""JSON API for agents, accounting connectors and other systems. Send header X-API-Key."""
import hmac

from flask import Blueprint, abort, current_app, jsonify, request, session

from ..db import commit, one
from ..services import assets as A
from ..services import health, intake, invoicing
from ..services import tickets as T

bp = Blueprint("api", __name__, url_prefix="/api")


@bp.before_request
def _auth():
    key = current_app.config["API_KEY"]
    given = request.headers.get("X-API-Key", "")
    if session.get("user"):
        return
    if not key or not hmac.compare_digest(key, given):
        abort(401)


@bp.post("/health")
def health_in():
    from ..licensing import has_feature

    if not has_feature("health"):
        return jsonify({"error": "Health monitoring is not included in this licence edition"}), 403
    d = request.get_json(force=True)
    try:
        res = health.ingest(d["serial"], d.get("disk_health"), d.get("battery_pct"), d.get("cpu_temp"),
                            d.get("uptime_hours"), raw=d)
    except (KeyError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    commit()
    return jsonify(res)


@bp.post("/invoices/import")
def invoices_import():
    """Body: {"rows": [ {invoice_no, date, customer_name, ..., serials} ]}  or CSV text (Content-Type: text/csv)."""
    try:
        if request.mimetype == "text/csv":
            ids = invoicing.import_csv(request.get_data(as_text=True), source=request.args.get("source", "csv"))
        else:
            d = request.get_json(force=True)
            ids = invoicing.import_rows(d.get("rows", []), source=d.get("source", "api"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    commit()
    return jsonify({"invoices": ids})


@bp.get("/assets/<serial>")
def asset_get(serial):
    a = A.get_asset_by_serial(serial)
    if not a:
        abort(404)
    return jsonify({**dict(a), "coverage": A.coverage_on(a["id"]),
                    "warranties": [dict(w) for w in A.warranties_for(a["id"])]})


@bp.get("/tickets/<number>")
def ticket_get(number):
    t = T.get_by_number(number)
    if not t:
        abort(404)
    return jsonify({**dict(t), "status_label": T.STATUS_LABELS[t["status"]]})


@bp.post("/messages")
def message_in():
    """Inbound message from any other channel (SMS gateway, IVR, chatbot):
    {"channel": "sms", "address": "+9198...", "text": "...", "display_name": "..."}"""
    d = request.get_json(force=True)
    if not d.get("channel") or not d.get("address"):
        return jsonify({"error": "channel and address are required"}), 400
    res = intake.process({"channel": d["channel"], "address": d["address"], "text": d.get("text", ""),
                          "display_name": d.get("display_name"), "media_ref": d.get("media_ref"),
                          "external_id": d.get("external_id")})
    commit()
    return jsonify(res)
