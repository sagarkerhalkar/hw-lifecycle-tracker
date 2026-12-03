"""WhatsApp Business Platform (Cloud API): send messages and parse inbound webhooks.

Setup (Meta developer console): create an app with WhatsApp, note the phone number ID and a
permanent token, set the webhook URL to  <BASE_URL>/webhooks/whatsapp  with WHATSAPP_VERIFY_TOKEN,
and subscribe to the 'messages' field.

Free-text messages only reach a customer within 24 h of their last message. Outside that
window WhatsApp needs a pre-approved template: set WHATSAPP_FALLBACK_TEMPLATE to a template
with one body variable ({{1}}) and we retry with it automatically.
"""
import hashlib
import hmac
import os

import requests
from flask import current_app

OUTSIDE_WINDOW_CODES = {131047, 470}


def _url(cfg):
    return f"https://graph.facebook.com/{cfg['WHATSAPP_API_VERSION']}/{cfg['WHATSAPP_PHONE_NUMBER_ID']}/messages"


def send(to, body, subject=None):
    cfg = current_app.config
    if not (cfg["WHATSAPP_TOKEN"] and cfg["WHATSAPP_PHONE_NUMBER_ID"]):
        return "dry_run", "WhatsApp not configured"
    headers = {"Authorization": f"Bearer {cfg['WHATSAPP_TOKEN']}"}
    payload = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": body[:4096]}}
    r = requests.post(_url(cfg), json=payload, headers=headers, timeout=15)
    if r.ok:
        return "sent", None
    err = (r.json() or {}).get("error", {}) if r.headers.get("content-type", "").startswith("application/json") else {}
    template = os.environ.get("WHATSAPP_FALLBACK_TEMPLATE")
    if err.get("code") in OUTSIDE_WINDOW_CODES and template:
        tpl = {"messaging_product": "whatsapp", "to": to, "type": "template",
               "template": {"name": template, "language": {"code": os.environ.get("WHATSAPP_TEMPLATE_LANG", "en")},
                            "components": [{"type": "body", "parameters": [
                                {"type": "text", "text": body.replace("\n", " ")[:1000]}]}]}}
        r2 = requests.post(_url(cfg), json=tpl, headers=headers, timeout=15)
        if r2.ok:
            return "sent", "sent as template (outside 24 h window)"
        return "failed", r2.text[:500]
    return "failed", r.text[:500]


def verify_signature(raw_body, header):
    secret = current_app.config["WHATSAPP_APP_SECRET"]
    if not secret:
        return True  # signature check off until the app secret is configured
    expected = "sha256=" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header or "")


def parse_webhook(payload):
    """Yield normalised inbound messages from a Cloud API webhook body."""
    out = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            names = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in value.get("contacts", [])}
            for m in value.get("messages", []):
                mtype = m.get("type")
                text, media = None, None
                if mtype == "text":
                    text = m["text"].get("body")
                elif mtype in ("image", "document", "video", "audio"):
                    media = f"whatsapp-media:{m[mtype].get('id')}"
                    text = m[mtype].get("caption") or ""
                elif mtype == "interactive":
                    inter = m.get("interactive", {})
                    text = (inter.get("button_reply") or inter.get("list_reply") or {}).get("title")
                elif mtype == "button":
                    text = m.get("button", {}).get("text")
                elif mtype == "location":
                    loc = m.get("location", {})
                    text = f"Location: {loc.get('latitude')},{loc.get('longitude')} {loc.get('address') or ''}"
                out.append({
                    "channel": "whatsapp", "address": m.get("from"), "display_name": names.get(m.get("from")),
                    "text": text or "", "media_ref": media, "external_id": m.get("id"),
                })
    return out
