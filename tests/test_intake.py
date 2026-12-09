"""Issues arriving from WhatsApp, Telegram, email, Google Chat and the web form."""
from app.db import one
from app.services import intake
from app.services import tickets as T


def wa_payload(text, frm="919876543210", mid="wamid.1"):
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "contacts": [{"wa_id": frm, "profile": {"name": "Ravi"}}],
        "messages": [{"from": frm, "id": mid, "type": "text", "text": {"body": text}}]}}]}]}


def test_whatsapp_webhook_verification(client, app):
    r = client.get("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=hwtrack-verify&hub.challenge=42")
    assert r.status_code == 200 and r.data == b"42"
    assert client.get("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=bad&hub.challenge=1").status_code == 403


def test_whatsapp_message_with_serial_opens_ticket(client, acme):
    r = client.post("/webhooks/whatsapp", json=wa_payload("Laptop SNA2 not charging"))
    assert r.status_code == 200
    t = one("SELECT * FROM tickets")
    assert t["channel"] == "whatsapp" and t["coverage"] == "oem"
    assert one("SELECT serial FROM assets WHERE id = ?", (t["asset_id"],))["serial"] == "SNA2"
    reply = one("SELECT * FROM messages WHERE direction = 'out' AND ticket_id = ?", (t["id"],))
    assert reply["channel"] == "whatsapp" and t["number"] in reply["body"]
    # Meta retries the same webhook: no duplicate ticket
    client.post("/webhooks/whatsapp", json=wa_payload("Laptop SNA2 not charging"))
    assert one("SELECT count(*) n FROM tickets")["n"] == 1


def test_bot_asks_which_device_then_opens_ticket(app, acme):
    r = intake.process({"channel": "whatsapp", "address": "9876543210", "text": "my laptop is not working"})
    assert "Which device" in r["reply"] and r.get("ticket_id") is None
    r = intake.process({"channel": "whatsapp", "address": "9876543210", "text": "2"})
    t = T.get(r["ticket_id"])
    assert t["subject"].startswith("my laptop") and one("SELECT serial FROM assets WHERE id = ?", (t["asset_id"],))["serial"] == "SNA2"


def test_second_message_appends_to_open_ticket(app, acme):
    r1 = intake.process({"channel": "whatsapp", "address": "9876543210", "text": "SNA1 screen flickering"})
    r2 = intake.process({"channel": "whatsapp", "address": "9876543210", "text": "SNA1 also making noise now"})
    assert r1["ticket_id"] == r2["ticket_id"]
    assert "already have ticket" in r2["reply"]


def test_status_and_approval_over_chat(app, acme):
    r = intake.process({"channel": "whatsapp", "address": "9876543210", "text": "SNA1 keyboard broken"})
    tid = r["ticket_id"]
    for s in ("received", "diagnosed"):
        T.set_status(tid, s)
    T.set_status(tid, "awaiting_approval", quote_amount=2500)
    num = T.get(tid)["number"]
    r = intake.process({"channel": "whatsapp", "address": "9876543210", "text": "status"})
    assert num in r["reply"] and "approval" in r["reply"].lower()
    intake.process({"channel": "whatsapp", "address": "9876543210", "text": f"APPROVE {num}"})
    assert T.get(tid)["status"] == "approved"


def test_other_people_cannot_read_a_ticket(app, acme):
    r = intake.process({"channel": "whatsapp", "address": "9876543210", "text": "SNA1 keyboard broken"})
    num = T.get(r["ticket_id"])["number"]
    r = intake.process({"channel": "whatsapp", "address": "9111111111", "text": num})
    assert "could not find" in r["reply"]


def test_unknown_sender_becomes_unverified_customer(app):
    r = intake.process({"channel": "telegram", "address": "12345", "display_name": "Neha",
                        "text": "printer not printing anything since yesterday"})
    c = one("SELECT * FROM customers WHERE id = ?", (r["customer_id"],))
    assert c["verified"] == 0 and c["preferred_channel"] == "telegram"
    assert "serial number" in r["reply"]
    r = intake.process({"channel": "telegram", "address": "12345", "text": "SKIP"})
    assert r["ticket_id"] and T.get(r["ticket_id"])["asset_id"] is None
    assert one("SELECT count(*) n FROM notifications WHERE event = 'unknown_sender'")["n"] >= 1


def test_telegram_requires_secret_and_links_shared_phone(client, acme):
    upd = {"update_id": 1, "message": {"message_id": 5, "chat": {"id": 999}, "from": {"id": 31, "first_name": "Ravi"},
                                       "contact": {"phone_number": "+919876543210", "user_id": 31}, "text": ""}}
    assert client.post("/webhooks/telegram", json=upd).status_code == 401
    r = client.post("/webhooks/telegram", json=upd, headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"})
    assert r.status_code == 200
    ident = one("SELECT * FROM channel_identities WHERE channel = 'telegram' AND address = '999'")
    assert ident and ident["customer_id"] == acme


def test_email_webhook_strips_quoted_text(client, acme):
    client.post("/webhooks/email", data={"from": "IT <it@acme.example>", "subject": "Repair needed",
                                         "text": "SNA1 battery swelling\n\nOn Mon, X wrote:\n> old stuff"})
    t = one("SELECT * FROM tickets")
    assert t and "old stuff" not in (t["description"] or "")
    assert t["channel"] == "email"


def test_google_chat_replies_synchronously(client, acme):
    from app.services import assets as A

    A.add_identity(acme, "google_chat", "ravi@acme.example")
    r = client.post("/webhooks/google-chat", json={"type": "MESSAGE", "message": {
        "text": "SNA1 not booting", "sender": {"email": "ravi@acme.example", "displayName": "Ravi"}}})
    assert "TKT-" in r.get_json()["text"]


def test_web_support_form(client, acme):
    r = client.post("/support", data={"name": "Ravi", "phone": "9876543210", "serial": "SNA2", "problem": "fan noise"})
    assert r.status_code == 200 and b"TKT-" in r.data


def test_generic_api_channel(client, acme):
    r = client.post("/api/messages", json={"channel": "sms", "address": "9876543210", "text": "SNA1 dead"},
                    headers={"X-API-Key": "test-key"})
    assert r.get_json()["ticket_id"]


def test_classifier():
    assert intake.classify("hi") == "greeting"
    assert intake.classify("APPROVE TKT-00012") == "approve"
    assert intake.classify("decline tkt-12") == "decline"
    assert intake.classify("TKT-00012") == "ticket_status"
    assert intake.classify("where is my laptop") == "status"
    assert intake.classify("screen broken") == "issue"
    assert intake.classify("ok") == "unclear"


def test_telegram_share_phone_links_chat_safely(app):
    from app.channels import telegram
    from app.services import assets as A
    from app.services import intake

    cid = A.create_customer("Tele Gram", "9822000111")
    # a forwarded contact card (someone else's number) must not link the chat
    upd = {"message": {"message_id": 1, "chat": {"id": 777}, "from": {"id": 42, "first_name": "Eve"},
                       "contact": {"phone_number": "+919822000111", "user_id": 99}}}
    m = telegram.parse_update(upd)[0]
    assert m["phone"] is None
    # the person's own number via the button links it
    upd["message"]["contact"]["user_id"] = 42
    upd["message"]["message_id"] = 2
    m = telegram.parse_update(upd)[0]
    r = intake.process(m)
    assert r["intent"] == "linked" and "now linked" in r["reply"]
    assert A.find_customer_by_identity("telegram", "777")["id"] == cid
    r = intake.process({"channel": "telegram", "address": "777", "text": "STATUS", "external_id": "3"})
    assert "no open tickets" in r["reply"]
    upd2 = {"message": {"message_id": 4, "chat": {"id": 888}, "from": {"id": 50},
                        "contact": {"phone_number": "+919000000000", "user_id": 50}}}
    r = intake.process(telegram.parse_update(upd2)[0])
    assert r["intent"] == "unlinked"


def test_telegram_webhook_offers_phone_button_once(app, client, monkeypatch):
    from app.channels import telegram

    calls = []
    monkeypatch.setattr(telegram, "ask_for_phone", lambda chat, company="": calls.append(chat))
    app.config["TELEGRAM_WEBHOOK_SECRET"] = "s3"
    body = {"message": {"message_id": 10, "chat": {"id": 555}, "from": {"id": 555}, "text": "hi"}}
    h = {"X-Telegram-Bot-Api-Secret-Token": "s3"}
    assert client.post("/webhooks/telegram", json=body, headers=h).status_code == 200
    body["message"]["message_id"] = 11
    client.post("/webhooks/telegram", json=body, headers=h)
    assert calls == ["555"]
    assert client.post("/webhooks/telegram", json=body, headers={"X-Telegram-Bot-Api-Secret-Token": "x"}).status_code == 401


def test_seed_with_my_number_reaches_my_phone_quietly(app):
    from app.db import all_, one
    from app.seed import seed
    from app.services import assets as A
    from app.services import intake
    from app.services import tickets as T
    from app.services import workshop as W

    seed(my_number="+91 81059 77226")
    sagar = A.find_customer_by_identity("whatsapp", "918105977226")
    assert sagar and sagar["name"] == "Sagar Kerhalkar"
    assert one("SELECT phone FROM users WHERE role = 'owner'")["phone"] == "918105977226"
    assert not one("SELECT 1 FROM notifications WHERE status = 'sent'")  # demo load sends nothing
    # Rohan no longer shares Sagar's old number
    assert A.find_customer_by_identity("whatsapp", "919890055667")["name"].startswith("Rohan")
    # owner (same number) is told about a new complaint and the engineer about a job
    r = intake.process({"channel": "whatsapp", "address": "918105977226", "text": "DLINSP3530S1 not booting",
                        "external_id": "x1"})
    W.assign(r["ticket_id"], "amit")
    events = {(n["event"], n["recipient"]) for n in all_("SELECT event, recipient FROM notifications WHERE ticket_id = ?",
                                                          (r["ticket_id"],))}
    assert ("ticket_created", "918105977226") in events
    assert ("ticket_assigned", "918105977226") in events
    assert T.get(r["ticket_id"])["customer_id"] == sagar["id"]


def test_ticket_updates_go_to_the_chat_the_ticket_came_from(app):
    from app.db import one
    from app.services import assets as A
    from app.services import intake
    from app.services import tickets as T

    cid = A.create_customer("Two Chats", "9811100022")
    A.add_identity(cid, "telegram", "4242", "Two")
    pid = A.get_or_create_product("Samsung", "870 EVO", "ssd", 12)
    A.create_asset("TWOCHAT1", pid, cid)
    r = intake.process({"channel": "telegram", "address": "4242", "text": "TWOCHAT1 not detected", "external_id": "t1"})
    T.set_status(r["ticket_id"], "received", "at the shop", "amit")
    n = one("SELECT channel, recipient FROM notifications WHERE ticket_id = ? AND audience = 'customer' "
            "ORDER BY id DESC", (r["ticket_id"],))
    assert n["channel"] == "telegram" and n["recipient"] == "4242"


def test_demo_customers_with_made_up_numbers_are_never_messaged(app):
    from app.db import one
    from app.seed import seed
    from app.services import assets as A
    from app.services import notify

    app.config["WHATSAPP_TOKEN"] = "x"
    seed(my_number="8105977226")
    rohan = A.find_customer_by_identity("whatsapp", "919890055667")
    sagar = A.find_customer_by_identity("whatsapp", "918105977226")
    sent = []
    import app.services.notify as N
    orig = N._deliver
    N._deliver = lambda *a, **k: (sent.append(a[1]) or ("sent", None))
    try:
        notify.customer_event(rohan["id"], "portal_link", {"portal_url": "u", "name": "R"})
        notify.customer_event(sagar["id"], "portal_link", {"portal_url": "u", "name": "S"})
    finally:
        N._deliver = orig
    assert sent == ["918105977226"]
    n = one("SELECT status, error FROM notifications WHERE customer_id = ? ORDER BY id DESC", (rohan["id"],))
    assert n["status"] == "dry_run" and "demo customer" in n["error"]


def test_bot_forgives_o_for_zero_and_understands_device_words(app):
    from app.services import assets as A
    from app.services import intake

    cid = A.create_customer("Typo Person", "9876500001")
    lap = A.get_or_create_product("Dell", "Inspiron 15 3530", "laptop", 12)
    ssd = A.get_or_create_product("Samsung", "870 EVO 1TB", "ssd", 36)
    A.create_asset("DLTYPO3530S1", lap, cid)
    A.create_asset("S6PNNS0T1TB009", ssd, cid)
    r = intake.process({"channel": "whatsapp", "address": "919876500001", "external_id": "o1",
                        "text": "Samsung ssd s6pnnsot1tb009 not working"})
    assert "Which device" not in r["reply"] and "S6PNNS0T1TB009" in r["reply"]
    r = intake.process({"channel": "whatsapp", "address": "919876500001", "external_id": "o2",
                        "text": "my laptop is not charging"})
    assert "Which device" not in r["reply"] and "DLTYPO3530S1" in r["reply"]
