"""Email: SMTP out; inbound from an inbound-parse webhook (SendGrid / Mailgun / Postmark style) or an IMAP poll."""
import email as email_lib
import imaplib
import re
import smtplib
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parseaddr

from flask import current_app


def send(to, body, subject=None):
    cfg = current_app.config
    if not cfg["SMTP_HOST"]:
        return "dry_run", "SMTP not configured"
    msg = EmailMessage()
    msg["From"] = cfg["SMTP_FROM"] or cfg["SMTP_USER"]
    msg["To"] = to
    msg["Subject"] = subject or cfg["COMPANY_NAME"]
    if cfg["SMTP_FROM"] and "<" not in cfg["SMTP_FROM"]:
        from ..branding import company_name

        msg.replace_header("From", f"{company_name()} <{cfg['SMTP_FROM']}>")
    msg.set_content(body)
    with smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=20) as s:
        s.starttls()
        if cfg["SMTP_USER"]:
            s.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
        s.send_message(msg)
    return "sent", None


def _strip_quoted(text):
    """Drop the quoted previous mail so only the customer's new words are parsed."""
    lines = []
    for line in (text or "").splitlines():
        if line.startswith(">") or re.match(r"^On .+wrote:$", line.strip()):
            break
        lines.append(line)
    return "\n".join(lines).strip()


def parse_inbound(data):
    """Normalise an inbound-parse POST (form or JSON)."""
    sender = data.get("from") or data.get("sender") or data.get("From") or ""
    name, addr = parseaddr(sender)
    subject = data.get("subject") or data.get("Subject") or ""
    text = data.get("text") or data.get("body-plain") or data.get("TextBody") or data.get("body") or ""
    return [{
        "channel": "email", "address": addr.lower(), "display_name": name or None,
        "text": f"{subject}\n{_strip_quoted(text)}".strip(), "media_ref": None,
        "external_id": data.get("Message-Id") or data.get("message_id"),
    }]


def poll_imap(limit=20):
    """Fetch unseen mails from the support mailbox. Returns normalised messages."""
    cfg = current_app.config
    if not cfg["IMAP_HOST"]:
        return []
    out = []
    box = imaplib.IMAP4_SSL(cfg["IMAP_HOST"])
    try:
        box.login(cfg["IMAP_USER"], cfg["IMAP_PASSWORD"])
        box.select("INBOX")
        _, ids = box.search(None, "UNSEEN")
        for mid in ids[0].split()[:limit]:
            _, parts = box.fetch(mid, "(RFC822)")
            msg = email_lib.message_from_bytes(parts[0][1])
            body = ""
            if msg.is_multipart():
                for part in msg.walk():
                    if part.get_content_type() == "text/plain" and not part.get("Content-Disposition"):
                        body = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                        break
            else:
                body = msg.get_payload(decode=True).decode(msg.get_content_charset() or "utf-8", "replace")
            out.extend(parse_inbound({"from": msg.get("From"), "subject": str(make_header(decode_header(msg.get("Subject") or ""))),
                                      "text": body, "message_id": msg.get("Message-Id")}))
    finally:
        box.logout()
    return out
