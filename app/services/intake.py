"""Omnichannel issue intake.

WhatsApp, Telegram, email, Google Chat and the web form all arrive here in one shape:
    {channel, address, display_name, text, media_ref, external_id, phone?}

The pipeline:
  1. de-duplicate (channels retry webhooks)
  2. identify the customer from the sender (phone / chat id / email), link new channels
  3. log the message in the shared inbox
  4. continue an open conversation (waiting for a serial, delivery confirmation, rating...)
  5. otherwise read the intent: greeting, status check, approve / decline a quote, renew, or a new issue
  6. for an issue: find the asset (serial in text, or the customer's only device, or ask),
     append to an open ticket if one exists, else open a new ticket
  7. reply on the SAME channel the customer used
"""
import json
import re

from ..db import all_, one, run
from ..util import norm_address, now_s
from . import assets as A
from . import notify
from . import tickets as T

TICKET_RE = re.compile(r"\bTKT-?\s?(\d{1,6})\b", re.I)
GREETINGS = {"hi", "hello", "hey", "hii", "menu", "help", "start", "/start", "namaste", "hlo"}
YES = {"yes", "y", "received", "ok", "okay", "got it", "haan", "ha", "done", "recieved"}
NO = {"no", "n", "not received", "nahi", "na", "not yet"}
ISSUE_WORDS = ["not working", "not start", "dead", "broken", "issue", "problem", "error", "repair", "fault",
               "slow", "hang", "noise", "battery", "screen", "display", "keyboard", "charging", "blue screen",
               "overheat", "replace", "replacement", "damaged", "no power", "beep", "printer", "won't", "doesn't",
               "kharab", "band", "complaint", "boot", "crash", "virus", "wifi", "freez", "restart", "shut",
               "not turning on", "no display", "smell", "spill", "leak", "jam", "paper"]
STATUS_WORDS = ["status", "track", "where is", "update", "kab", "when will"]

MENU = ("Hi{name}! This is {company} support. You can:\n"
        "- Describe a problem (e.g. 'Laptop SN ABC123 not charging') to open a ticket\n"
        "- Send STATUS to see your open tickets\n"
        "- Send WARRANTY <serial> to check cover\n"
        "- Send a ticket number (e.g. TKT-00012) for its latest update\n"
        "- After you courier an item to us, send DOCKET and the number (add OEM if you sent it to the brand)\n"
        "- Send PORTAL for your devices, warranty, invoices and payments")


# ---------- conversation state ----------

def _conv(channel, address):
    row = one("SELECT * FROM conversations WHERE channel = ? AND address = ?", (channel, address))
    return (row["state"], json.loads(row["data"])) if row else ("idle", {})


def _set_conv(channel, address, state, data=None):
    run("INSERT INTO conversations(channel, address, state, data, updated_at) VALUES(?,?,?,?,?)"
        " ON CONFLICT(channel, address) DO UPDATE SET state = excluded.state, data = excluded.data,"
        " updated_at = excluded.updated_at", (channel, address, state, json.dumps(data or {}), now_s()))


def expect_reply(customer_id, state, data):
    """Called by other modules: the next message from this customer answers a question we asked."""
    customer = A.get_customer(customer_id)
    if not customer:
        return
    for ch in [customer["preferred_channel"], "whatsapp", "telegram", "email"]:
        addr = A.customer_address(customer, ch)
        if addr:
            _set_conv(ch, addr, state, data)
            return


# ---------- helpers ----------

def _lookalike(serial):
    return serial.upper().replace("O", "0").replace("I", "1").replace("L", "1")


def device_named_in(text, options):
    """'my samsung ssd is dead' -> the one device whose brand / model / category the words point to, else None."""
    words = set(re.findall(r"[a-z0-9]+", (text or "").lower()))
    if not words:
        return None
    scored = []
    for a in options:
        kind = (a["category"] if "category" in a.keys() else "") or ""
        names = set(re.findall(r"[a-z0-9]+", f"{a['brand'] or ''} {a['model'] or ''} {kind}".lower()))
        scored.append((len(words & names), a))
    best = max((n for n, _ in scored), default=0)
    hits = [a for n, a in scored if n == best]
    return hits[0] if best and len(hits) == 1 else None


def find_serial(text, customer_id=None):
    """Find a known serial number anywhere in the text (customer's own devices first)."""
    upper = (text or "").upper()
    tokens = set(re.findall(r"[A-Z0-9][A-Z0-9-]{3,}", upper))
    if customer_id:
        mine = A.customer_assets(customer_id)
        for a in mine:
            if a["serial"] in tokens or a["serial"] in upper:
                return one("SELECT * FROM assets WHERE id = ?", (a["id"],))
        # people type O for 0 and I / L for 1 from stickers: forgive that for the customer's own devices
        loose = {_lookalike(t) for t in tokens}
        for a in mine:
            if len(a["serial"]) >= 6 and _lookalike(a["serial"]) in loose:
                return one("SELECT * FROM assets WHERE id = ?", (a["id"],))
    for tok in sorted(tokens, key=len, reverse=True):
        a = A.get_asset_by_serial(tok)
        if a:
            return a
    return None


def classify(text):
    t = (text or "").strip().lower()
    if not t:
        return "empty"
    if t in GREETINGS:
        return "greeting"
    m = TICKET_RE.search(t)
    if m and re.search(r"\bapprove|\bapproved|\bgo ahead", t):
        return "approve"
    if m and re.search(r"\bdecline|\breject|\bcancel", t):
        return "decline"
    if t.startswith("renew"):
        return "renew"
    if t.startswith("backup done") or t.startswith("wipe ok"):
        return "consent"
    if re.match(r"^\s*(docket|awb|courier|tracking|consignment|pod)\b", t):
        return "docket"
    if t in ("portal", "my devices", "my account", "account", "my invoices", "pay", "payment", "bill") or t.startswith("portal"):
        return "portal"
    if t.startswith("warranty") or "warranty status" in t:
        return "warranty"
    if m:
        return "ticket_status"
    if any(w in t for w in STATUS_WORDS) and len(t.split()) <= 6:
        return "status"
    if any(w in t for w in ISSUE_WORDS):
        return "issue"
    return "issue" if len(t.split()) >= 4 else "unclear"


def _asset_label(a):
    p = one("SELECT brand, model FROM products WHERE id = ?", (a["product_id"],)) if a["product_id"] else None
    return f"{p['brand']} {p['model']} ({a['serial']})" if p else a["serial"]


# ---------- main entry ----------

def process(msg):
    """Handle one inbound message. Returns {'reply', 'ticket_id', 'customer_id', 'intent'}."""
    channel = msg["channel"]
    address = norm_address(channel, msg.get("address"))
    text = (msg.get("text") or "").strip()
    if msg.get("external_id") and one("SELECT id FROM messages WHERE channel = ? AND external_id = ?",
                                      (channel, msg["external_id"])):
        return {"reply": None, "ticket_id": None, "customer_id": None, "intent": "duplicate"}

    customer = A.find_customer_by_identity(channel, address)
    linked_now = None
    if not customer and msg.get("phone"):  # Telegram user shared their own phone number
        customer = A.find_customer_by_identity("whatsapp", msg["phone"])
        if customer:
            A.add_identity(customer["id"], channel, address, msg.get("display_name"))
            linked_now = True
        else:
            linked_now = False
    if not customer and msg.get("email"):  # web form
        customer = A.find_customer_by_identity("email", msg["email"])
        if customer:
            A.add_identity(customer["id"], channel, address, msg.get("display_name"))

    mid = run("INSERT INTO messages(channel, direction, address, display_name, customer_id, body, media_ref,"
              " external_id, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
              (channel, "in", address, msg.get("display_name"), customer["id"] if customer else None, text,
               msg.get("media_ref"), msg.get("external_id"), now_s()))

    ctx = {"channel": channel, "address": address, "msg_id": mid, "text": text, "msg": msg,
           "customer": customer, "name": msg.get("display_name")}
    state, data = _conv(channel, address)
    result = None
    if linked_now is not None and not text:  # the message was only the shared phone number
        if linked_now:
            first = (customer["name"] or "").split()[0] if customer["name"] else ""
            result = {"reply": f"Thank you{(' ' + first) if first else ''} - this chat is now linked to your account.\n"
                               + notify.render({"m": MENU}, "m", {"name": ""}), "customer_id": customer["id"],
                      "intent": "linked"}
        else:
            notify.team_event("unknown_sender", {"channel": channel, "address": f"{address} (phone {msg['phone']})",
                                                 "text": "shared a phone number that is not on record"},
                              dedupe_key=f"unkph:{address}")
            result = {"reply": "We could not find an account with this mobile number. Please send the serial number "
                               "of a device bought from us, or call us, and we will link you.", "intent": "unlinked"}
    elif state != "idle":
        result = _continue(state, data, ctx)
    if result is None:
        intent = classify(text) if text or not msg.get("media_ref") else "issue"
        if intent == "unclear" and find_serial(text, customer["id"] if customer else None):
            intent = "issue"  # a known serial in the message means it is about a device
        result = HANDLERS.get(intent, _unclear)(ctx)
        result.setdefault("intent", intent)

    run("UPDATE messages SET ticket_id = ?, customer_id = ?, intent = ?, handled = ? WHERE id = ?",
        (result.get("ticket_id"), result.get("customer_id") or (customer["id"] if customer else None),
         result.get("intent"), 1 if result.get("ticket_id") or result.get("intent") != "unclear" else 0, mid))
    if result.get("reply"):
        notify.reply(channel, address, result["reply"], result.get("customer_id") or (customer["id"] if customer else None),
                     result.get("ticket_id"))
    return result


# ---------- intent handlers ----------

def _greeting(ctx):
    name = f" {ctx['name'].split()[0]}" if ctx.get("name") else ""
    return {"reply": notify.render({"m": MENU}, "m", {"name": name})}


def _status(ctx):
    c = ctx["customer"]
    if not c:
        return {"reply": "We could not find any tickets for this number. Send your ticket number (e.g. TKT-00012)."}
    q = ",".join("?" * len(T.OPEN_STATUSES))
    rows = all_(f"SELECT * FROM tickets WHERE customer_id = ? AND status IN ({q}) ORDER BY id DESC LIMIT 5",
                (c["id"], *T.OPEN_STATUSES))
    if not rows:
        return {"reply": "You have no open tickets. Describe a problem here to open one.", "customer_id": c["id"]}
    lines = [f"{t['number']}: {T.STATUS_LABELS[t['status']]}" + _shipment_line(t["id"]) for t in rows]
    return {"reply": "Your open tickets:\n" + "\n".join(lines), "customer_id": c["id"], "ticket_id": rows[0]["id"]}


def _shipment_line(ticket_id):
    s = one("SELECT * FROM shipments WHERE ticket_id = ? ORDER BY id DESC LIMIT 1", (ticket_id,))
    if not s:
        return ""
    from .shipping import STATUSES, track_url

    return f" | AWB {s['awb']} {STATUSES.get(s['status'], s['status'])} - {track_url(s['awb'])}"


def _ticket_for(ctx):
    m = TICKET_RE.search(ctx["text"])
    if not m:
        return None
    t = one("SELECT * FROM tickets WHERE number = ?", (f"TKT-{int(m.group(1)):05d}",))
    # Only reveal a ticket to its own customer.
    if t and ctx["customer"] and t["customer_id"] == ctx["customer"]["id"]:
        return t
    return None


def _ticket_status(ctx):
    t = _ticket_for(ctx)
    if not t:
        return {"reply": "Sorry, we could not find that ticket for your number. Send STATUS to see your tickets."}
    extra = TICKET_RE.sub("", ctx["text"]).strip(" :-,.")
    if len(extra.split()) >= 3:
        T.add_note(t["id"], f"Customer ({ctx['channel']}): {extra}", "customer")
    return {"reply": f"{t['number']}: {T.STATUS_LABELS[t['status']]}" + _shipment_line(t["id"]),
            "ticket_id": t["id"], "customer_id": t["customer_id"]}


def _approve(ctx, approve=True):
    t = _ticket_for(ctx)
    if not t:
        return {"reply": "Sorry, we could not find that ticket for your number."}
    if t["status"] != "awaiting_approval":
        return {"reply": f"{t['number']} is not waiting for approval (status: {T.STATUS_LABELS[t['status']]}).",
                "ticket_id": t["id"], "customer_id": t["customer_id"]}
    T.customer_decision(t["id"], approve)
    return {"reply": None, "ticket_id": t["id"], "customer_id": t["customer_id"]}  # status message already sent


def _decline(ctx):
    return _approve(ctx, approve=False)


def _renew(ctx):
    a = find_serial(ctx["text"], ctx["customer"]["id"] if ctx["customer"] else None)
    notify.team_event("renewal_interest", {"customer": ctx["customer"]["name"] if ctx["customer"] else ctx["address"],
                                            "serial": a["serial"] if a else ctx["text"]},
                      dedupe_key=f"renew:{ctx['msg_id']}")
    return {"reply": "Thank you! Our team will call you with the renewal options shortly.",
            "customer_id": ctx["customer"]["id"] if ctx["customer"] else None}


def _consent(ctx):
    """Customer's answer to the data question before a disk / laptop goes to the vendor."""
    from . import vendor_rma

    c = ctx["customer"]
    if not c:
        return {"reply": "Sorry, we could not match this number to a repair."}
    value = "wipe_ok" if ctx["text"].strip().lower().startswith("wipe") else "backup_done"
    t = _ticket_for(ctx)
    sql = ("SELECT r.* FROM vendor_rmas r JOIN tickets t ON t.id = r.ticket_id WHERE t.customer_id = ?"
           " AND r.data_consent = 'pending'")
    args = [c["id"]]
    if t:
        sql += " AND r.ticket_id = ?"
        args.append(t["id"])
    rows = all_(sql, tuple(args))
    for r in rows:
        vendor_rma.record_consent(r["id"], value)
    if not rows:
        return {"reply": "Thanks - there is nothing waiting for your consent right now.", "customer_id": c["id"]}
    return {"reply": "Thank you - noted. We will send your item to our service partner now.",
            "customer_id": c["id"], "ticket_id": rows[0]["ticket_id"]}


def _warranty(ctx):
    c = ctx["customer"]
    a = find_serial(ctx["text"], c["id"] if c else None)
    if not a or not c or a["customer_id"] != c["id"]:
        return {"reply": "Please send WARRANTY followed by the serial number of a device bought from us."}
    ws = A.warranties_for(a["id"])
    cover = A.coverage_on(a["id"])
    lines = [f"{w['type'].upper()}: {w['start_date']} to {w['end_date']}" for w in ws]
    return {"reply": f"{_asset_label(a)}\nCurrent cover: {T.COVERAGE_LABELS[cover]}\n" + "\n".join(lines),
            "customer_id": c["id"]}


def _portal(ctx):
    c = ctx["customer"]
    if not c or not c["verified"]:
        return {"reply": "We could not find your account for this number. Reply with the serial number of a device "
                         "you bought from us, or call us, and we will link you."}
    from . import portal

    return {"reply": notify.render(notify.CUSTOMER_TEMPLATES, "portal_link",
                                   {"portal_url": portal.url_for_customer(c["id"])}), "customer_id": c["id"]}


def _unclear(ctx):
    if ctx["msg"].get("media_ref"):
        return _issue(ctx)
    return {"reply": "Sorry, I did not get that. Describe the problem with the device's serial number, "
                     "or send STATUS. Send MENU for options.",
            "customer_id": ctx["customer"]["id"] if ctx["customer"] else None}


def _issue(ctx, asset=None, issue_text=None):
    c = ctx["customer"]
    text = issue_text or ctx["text"] or "(photo sent)"
    asset = asset or find_serial(text, c["id"] if c else None)

    if asset and (not c or asset["customer_id"] != c["id"]):
        # Sender not linked to the owner of this serial (e.g. an employee's personal number).
        owner = A.get_customer(asset["customer_id"]) if asset["customer_id"] else None
        notify.team_event("unknown_sender", {"channel": ctx["channel"], "address": ctx["address"],
                                             "text": text[:200]}, dedupe_key=f"unk:{ctx['msg_id']}")
        if owner:
            c = owner

    if not c:
        c = A.get_customer(A.create_customer(ctx.get("name") or f"{ctx['channel']} {ctx['address']}",
                                             phone=ctx["address"] if ctx["channel"] == "whatsapp" else None,
                                             email=ctx["address"] if ctx["channel"] == "email" else None,
                                             preferred_channel=ctx["channel"] if ctx["channel"] != "web" else "whatsapp",
                                             verified=0))
        A.add_identity(c["id"], ctx["channel"], ctx["address"], ctx.get("name"))
        notify.team_event("unknown_sender", {"channel": ctx["channel"], "address": ctx["address"],
                                             "text": text[:200]}, dedupe_key=f"unk2:{ctx['msg_id']}")
    elif ctx["customer"] and c["id"] == ctx["customer"]["id"]:
        A.add_identity(c["id"], ctx["channel"], ctx["address"], ctx.get("name"))

    if not asset:
        options = [a for a in A.customer_assets(c["id"]) if a["status"] != "retired"]
        named = device_named_in(text, options) if len(options) > 1 else None
        if len(options) == 1 or named:
            asset = one("SELECT * FROM assets WHERE id = ?", ((named or options[0])["id"],))
        elif len(options) > 1:
            _set_conv(ctx["channel"], ctx["address"], "awaiting_serial",
                      {"issue": text, "options": [a["id"] for a in options[:9]], "customer_id": c["id"]})
            listing = "\n".join(f"{i + 1}. {a['brand']} {a['model']} ({a['serial']})" for i, a in enumerate(options[:9]))
            return {"reply": f"Which device has the problem? Reply with the number:\n{listing}\n"
                             "Or send the serial number from the sticker.", "customer_id": c["id"], "intent": "issue"}
        else:
            _set_conv(ctx["channel"], ctx["address"], "awaiting_serial", {"issue": text, "options": [],
                                                                          "customer_id": c["id"]})
            return {"reply": "Please send the device's serial number (on the sticker under the device or on the box) "
                             "so we can check its warranty. If you don't have it, reply SKIP.",
                    "customer_id": c["id"], "intent": "issue"}

    return _open_or_append(ctx, c, asset, text)


def _open_or_append(ctx, c, asset, text):
    _set_conv(ctx["channel"], ctx["address"], "idle")
    existing = T.open_ticket_for_asset(asset["id"]) if asset else None
    if existing:
        T.add_note(existing["id"], f"Customer ({ctx['channel']}): {text}", "customer")
        return {"reply": f"You already have ticket {existing['number']} open for this device "
                         f"({T.STATUS_LABELS[existing['status']]}). We have added your message to it.",
                "ticket_id": existing["id"], "customer_id": c["id"], "intent": "issue"}
    ttype = "replacement" if "replace" in text.lower() else "repair"
    subject = re.sub(r"\s+", " ", text)[:80]
    tid = T.create(c["id"], subject, asset["id"] if asset else None, description=text, ttype=ttype,
                   channel=ctx["channel"], actor="customer", notify_customer=False)
    t = T.get(tid)
    reply = notify.render(notify.CUSTOMER_TEMPLATES, "ticket_created", T.context(t))
    if ttype in ("repair", "replacement"):
        from . import customer_courier

        reply += customer_courier.instructions(t)
    if asset:
        reply += f"\n(Device: {_asset_label(asset)}. If it is a different device, send its serial number.)"
    return {"reply": reply, "ticket_id": tid, "customer_id": c["id"], "intent": "issue"}


# ---------- continuing a conversation ----------

def _continue(state, data, ctx):
    t = ctx["text"].strip().lower()
    if state == "awaiting_serial":
        c = A.get_customer(data["customer_id"])
        if t in GREETINGS:
            _set_conv(ctx["channel"], ctx["address"], "idle")
            return None
        asset = None
        if t.isdigit() and data.get("options") and 1 <= int(t) <= len(data["options"]):
            asset = one("SELECT * FROM assets WHERE id = ?", (data["options"][int(t) - 1],))
        else:
            asset = find_serial(ctx["text"], c["id"])
        if asset or t == "skip" or len(t.split()) == 1:
            if not asset and t != "skip":
                note_extra = f" (serial given: {ctx['text']}, not found in our records)"
            else:
                note_extra = ""
            r = _open_or_append(dict(ctx, customer=c), c, asset, data["issue"] + note_extra)
            r["intent"] = "issue"
            return r
        return None  # they wrote something else - treat as a fresh message

    if state == "confirm_delivery":
        if t in YES or t.startswith("yes"):
            _set_conv(ctx["channel"], ctx["address"], "awaiting_rating", {"ticket_id": data["ticket_id"]})
            T.add_note(data["ticket_id"], "Customer confirmed receipt", "customer")
            try:
                T.set_status(data["ticket_id"], "closed", "Closed after customer confirmed delivery", "customer")
            except ValueError:
                pass
            return {"reply": None, "ticket_id": data["ticket_id"], "intent": "delivery_confirmed",
                    "customer_id": T.get(data["ticket_id"])["customer_id"]}
        if t in NO or t.startswith("no") or "not received" in t:
            _set_conv(ctx["channel"], ctx["address"], "idle")
            tk = T.get(data["ticket_id"])
            s = one("SELECT * FROM shipments WHERE id = ?", (data["shipment_id"],))
            from .shipping import courier_name

            T.add_note(tk["id"], "Customer says NOT received", "customer")
            notify.team_event("delivery_not_received", T.context(tk, awb=s["awb"], courier=courier_name(s["courier"])),
                              tk["id"], dedupe_key=f"dnr:{tk['id']}")
            return {"reply": "Sorry about that. We have escalated it with the courier and will update you today.",
                    "ticket_id": tk["id"], "customer_id": tk["customer_id"], "intent": "delivery_disputed"}
        return None

    if state == "awaiting_rating":
        if t in {"1", "2", "3", "4", "5"}:
            _set_conv(ctx["channel"], ctx["address"], "idle")
            tk = T.get(data["ticket_id"])
            T.add_note(tk["id"], f"Customer rating: {t}/5", "customer")
            notify.staff_event("feedback", T.context(tk, rating=t), tk["id"], dedupe_key=f"fb:{tk['id']}")
            return {"reply": "Thank you for your feedback!", "ticket_id": tk["id"], "customer_id": tk["customer_id"],
                    "intent": "feedback"}
        _set_conv(ctx["channel"], ctx["address"], "idle")
        return None
    return None


HANDLERS = {
    "greeting": _greeting, "status": _status, "ticket_status": _ticket_status, "approve": _approve,
    "decline": _decline, "renew": _renew, "consent": _consent, "warranty": _warranty, "issue": _issue, "unclear": _unclear,
    "empty": _unclear, "portal": _portal, "docket": lambda ctx: _docket(ctx),
}


def _docket(ctx):
    from . import customer_courier

    return customer_courier.handle(ctx)
