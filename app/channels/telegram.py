"""Telegram Bot API: send messages and parse webhook updates.

Setup: create a bot with @BotFather, set TELEGRAM_BOT_TOKEN, then register the webhook once:
  curl "https://api.telegram.org/bot<TOKEN>/setWebhook?url=<BASE_URL>/webhooks/telegram&secret_token=<TELEGRAM_WEBHOOK_SECRET>"
Customers can tap 'Share phone number' so we link their Telegram chat to their customer record.
"""
import requests
from flask import current_app


def send(chat_id, body, subject=None):
    token = current_app.config["TELEGRAM_BOT_TOKEN"]
    if not token:
        return "dry_run", "Telegram not configured"
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat_id, "text": body[:4096]}, timeout=15)
    return ("sent", None) if r.ok else ("failed", r.text[:500])


def parse_update(update):
    msg = update.get("message") or update.get("edited_message") or {}
    if not msg:
        cq = update.get("callback_query")
        if cq:
            msg = {"chat": cq["message"]["chat"], "from": cq["from"], "text": cq.get("data"), "message_id": cq["id"]}
        else:
            return []
    sender = msg.get("from", {})
    name = " ".join(x for x in (sender.get("first_name"), sender.get("last_name")) if x) or sender.get("username")
    media = None
    if msg.get("photo"):
        media = f"telegram-file:{msg['photo'][-1]['file_id']}"
    elif msg.get("document"):
        media = f"telegram-file:{msg['document']['file_id']}"
    contact = msg.get("contact") or {}
    # only the person's OWN number (Telegram's "Share my phone number" button) - never a forwarded contact card
    contact_phone = contact.get("phone_number") if contact.get("user_id") and contact.get("user_id") == sender.get("id") \
        else None
    return [{
        "channel": "telegram", "address": str(msg["chat"]["id"]), "display_name": name,
        "text": msg.get("text") or msg.get("caption") or "", "media_ref": media,
        "external_id": str(msg.get("message_id")), "phone": contact_phone,
    }]


def ask_for_phone(chat_id, company="us"):
    """Show Telegram's 'Share my phone number' button, so the chat is linked to the customer safely: Telegram itself
    vouches that the number belongs to this user."""
    token = current_app.config["TELEGRAM_BOT_TOKEN"]
    if not token:
        return "dry_run", "Telegram not configured"
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", json={
        "chat_id": chat_id,
        "text": f"To see your devices, warranty and tickets with {company}, tap the button below to share your "
                "registered mobile number (only once).",
        "reply_markup": {"keyboard": [[{"text": "Share my phone number", "request_contact": True}]],
                         "one_time_keyboard": True, "resize_keyboard": True}}, timeout=15)
    return ("sent", None) if r.ok else ("failed", r.text[:500])
