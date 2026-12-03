"""Google Chat.

Outbound team alerts: an incoming webhook for a space (GOOGLE_CHAT_WEBHOOK_URL).
Inbound: a Chat app whose HTTP endpoint is <BASE_URL>/webhooks/google-chat - useful for
corporate customers who live in Google Workspace; replies are returned synchronously.
"""
import requests
from flask import current_app


def send(recipient, body, subject=None):
    url = current_app.config["GOOGLE_CHAT_WEBHOOK_URL"]
    if not url:
        return "dry_run", "Google Chat webhook not configured"
    r = requests.post(url, json={"text": body[:4000]}, timeout=15)
    return ("sent", None) if r.ok else ("failed", r.text[:500])


def parse_event(event):
    """Supports the classic Chat app event and the newer Workspace add-on shape."""
    message = event.get("message") or (event.get("chat", {}).get("messagePayload") or {}).get("message") or {}
    if not message:
        return []
    sender = message.get("sender") or event.get("user") or {}
    return [{
        "channel": "google_chat", "address": (sender.get("email") or sender.get("name") or "").lower(),
        "display_name": sender.get("displayName"), "text": message.get("argumentText") or message.get("text") or "",
        "media_ref": None, "external_id": message.get("name"),
    }]
