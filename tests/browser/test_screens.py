"""Every important screen opens without errors and fits the screen, in each browser and at each size."""
import pytest
from playwright.sync_api import sync_playwright

STAFF_PAGES = ["/", "/inbox", "/tickets", "/tickets/1", "/tickets/1/jobsheet", "/my-jobs", "/couriers", "/rmas",
               "/vendors", "/assets", "/stock", "/invoices", "/invoices/new", "/payments/due", "/customers",
               "/analytics", "/reports", "/renewals", "/sync", "/import", "/system", "/recycle-bin", "/users", "/region", "/settings",
               "/invoices/1", "/customers/1", "/rmas/1", "/contracts", "/products", "/notifications", "/shipments",
               "/assets/1", "/feedback", "/account", "/board"]


@pytest.fixture
def page(server, browser_name, size):
    with sync_playwright() as p:
        b = getattr(p, browser_name).launch()
        ctx = b.new_context(viewport={"width": size[0], "height": size[1]})  # strict: no mobile zoom-out to hide overflow
        pg = ctx.new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        pg.errors = errors
        yield pg
        b.close()


def _login(page, url):
    page.goto(url + "/login")
    page.fill("input[name=user]", "admin")
    page.fill("input[name=password]", "admin")
    page.click("button")
    page.wait_for_url(url + "/")


def test_staff_screens(server, page, browser_name, size):
    _login(page, server["url"])
    for path in STAFF_PAGES:
        r = page.goto(server["url"] + path)
        assert r.status == 200, f"{path} -> {r.status} in {browser_name}"
        assert "Something went wrong" not in page.content(), path
        if size[0] < 500 and path not in ("/tickets/1/jobsheet", "/board"):  # printable sheet and TV board are wide
            over = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            assert over <= 24, f"{path} is {over}px wider than a phone screen in {browser_name}"
    assert not [e for e in page.errors if "favicon" not in e], page.errors


def test_customer_and_vendor_pages(server, page, browser_name, size):
    from app.db import one

    with server["app"].app_context():
        ctok = one("SELECT portal_token FROM customers WHERE portal_token IS NOT NULL")["portal_token"]
        vtok = one("SELECT portal_token FROM vendors WHERE portal_token IS NOT NULL")["portal_token"]
    for path in (f"/p/{ctok}", f"/v/{vtok}", "/support", "/track/79034111122"):
        r = page.goto(server["url"] + path)
        assert r.status == 200, path
        if size[0] < 500:
            over = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            assert over <= 24, f"{path} is {over}px wider than a phone screen in {browser_name}"
    assert not [e for e in page.errors if "favicon" not in e], page.errors


def test_signature_pad_draws(server, page, browser_name, size):
    _login(page, server["url"])
    page.goto(server["url"] + "/tickets/1/sign/intake")
    box = page.locator("#cv").bounding_box()
    page.mouse.move(box["x"] + 20, box["y"] + 60)
    page.mouse.down()
    for i in range(20):
        page.mouse.move(box["x"] + 20 + i * 8, box["y"] + 60 + (i % 5) * 6)
    page.mouse.up()
    page.click("text=Save signature")
    page.wait_for_load_state()
    assert "Signature saved" in page.content()
