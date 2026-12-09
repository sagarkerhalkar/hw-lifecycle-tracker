from app.db import one


def test_login_required(client):
    assert client.get("/").status_code == 302


def test_all_pages_render_with_demo_data(app, staff):
    from app.seed import seed

    seed()
    tid = one("SELECT id FROM tickets LIMIT 1")["id"]
    aid = one("SELECT id FROM assets LIMIT 1")["id"]
    iid = one("SELECT id FROM invoices LIMIT 1")["id"]
    cid = one("SELECT id FROM customers LIMIT 1")["id"]
    for url in ["/", "/inbox", "/tickets", "/tickets?status=all", "/tickets/new", f"/tickets/{tid}", "/shipments",
                "/invoices", "/invoices/new", f"/invoices/{iid}", "/invoices/export.csv", "/assets", f"/assets/{aid}",
                "/customers", f"/customers/{cid}", "/contracts", "/notifications", "/settings"]:
        r = staff.get(url)
        assert r.status_code == 200, url


def test_manual_invoice_form(app, staff):
    from app.services import assets as A

    cid = A.create_customer("Walk-in buyer", "9000000123")
    from app.db import commit

    commit()
    r = staff.post("/invoices/new", data={
        "customer_id": cid, "invoice_date": "2026-12-01", "kind": "sale", "line_count": 2,
        "kind_0": "product", "brand_0": "Dell", "model_0": "Vostro 3520", "warranty_0": "12", "qty_0": "1",
        "price_0": "45000", "gst_0": "18", "serials_0": "VOS123",
        "kind_1": "other", "desc_1": "Laptop bag", "qty_1": "1", "price_1": "1200", "gst_1": "18"})
    assert r.status_code == 302
    inv = one("SELECT * FROM invoices")
    assert inv["total"] == round((45000 + 1200) * 1.18, 2)
    assert one("SELECT * FROM assets WHERE serial = 'VOS123'")


def test_ticket_actions_from_ui(app, staff):
    from app.seed import seed

    seed()
    t = one("SELECT * FROM tickets WHERE status = 'awaiting_approval'")
    r = staff.post(f"/tickets/{t['id']}", data={"action": "status", "status": "approved"})
    assert r.status_code == 302
    assert one("SELECT status FROM tickets WHERE id = ?", (t["id"],))["status"] == "approved"
    staff.post(f"/tickets/{t['id']}", data={"action": "reply", "message": "We will start today"})
    assert one("SELECT * FROM messages WHERE body = 'We will start today'")


def test_inbox_simulator(app, staff):
    r = staff.post("/inbox", data={"action": "simulate", "channel": "whatsapp", "address": "9000000000", "text": "hi"})
    assert r.status_code == 302
    assert one("SELECT * FROM messages WHERE direction = 'out'")


def test_new_menu_search_and_home(app, staff):
    page = staff.get("/").get_data(as_text=True)
    for word in ("Home", "Inbox", "Service", "Sales", "Stock", "Customers", "Reports", "Settings", "Needs attention"):
        assert word in page
    page = staff.get("/tickets").get_data(as_text=True)
    assert 'class="on"' in page and "Vendor RMAs" in page  # section tabs on top
    r = staff.get("/find?q=zzzz-nothing")
    assert r.status_code == 200 and "Nothing found" in r.get_data(as_text=True)
