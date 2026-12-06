"""Play the owner's three stories through the real app and photograph every step.

    python tools/story_screenshots.py --out docs/stories        (needs: pip install playwright; playwright install chromium)

Writes numbered JPG screenshots and STORIES.md (the illustrated guide) into --out. A fresh demo database is used in a
temporary folder, so your own data is never touched.
"""
import argparse
import os
import socket
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SAGAR, RAVI = "919890011223", "919867055443"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/stories")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    data = Path(tempfile.mkdtemp())
    os.environ["HWTRACK_DATA_DIR"] = str(data)

    from playwright.sync_api import sync_playwright
    from werkzeug.serving import make_server

    from app import create_app
    from app.db import commit, one
    from app.seed import seed
    from app.services import intake
    from app.services import shipping as S
    from app.services import tickets as T
    from app.services import vendor_portal as VP
    from app.services import vendor_rma as V

    app = create_app({"DATABASE": str(data / "hw.db"), "SECRET_KEY": "shots", "ADMIN_USER": "admin",
                      "ADMIN_PASSWORD": "admin", "BASE_URL": "https://hwtrack.example.com"})
    with app.app_context():
        seed()
        commit()
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = make_server("127.0.0.1", port, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    steps = []  # (story, file, title, text)

    def do(fn):
        with app.app_context():
            r = fn()
            commit()
            return r

    def say(phone, text):
        return do(lambda: intake.process({"channel": "whatsapp", "address": phone, "text": text}))

    def scan(awb, status, text="scan"):
        do(lambda: S.record_event(one("SELECT id FROM shipments WHERE awb = ?", (awb,))["id"], status, text))

    with sync_playwright() as p:
        b = p.chromium.launch()
        desk = b.new_page(viewport={"width": 1280, "height": 860})
        phone = b.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True)
        public = b.new_page(viewport={"width": 1100, "height": 860})
        desk.goto(base + "/login")
        desk.fill("input[name=user]", "admin")
        desk.fill("input[name=password]", "admin")
        desk.click("button")

        def shot(pg, story, title, text, path=None, full=False, sel=None):
            if path:
                pg.goto(base + path)
            n = len(steps) + 1
            f = f"{n:02d}-{story}.jpg"
            if sel and pg.locator(sel).count():
                pg.locator(sel).first.scroll_into_view_if_needed()
                pg.locator(sel).first.screenshot(path=str(out / f), type="jpeg", quality=72)
            else:
                pg.screenshot(path=str(out / f), type="jpeg", quality=72, full_page=full)
            steps.append((story, f, title, text))

        def bubble(story, title, who, text, reply):
            """The WhatsApp exchange, drawn as chat bubbles (the bot's real reply)."""
            html = (f"<html><body style='margin:0;background:#fff'><div id='chat' style='background:#e5ddd5;"
                    f"font:15px system-ui;padding:14px'>"
                    f"<div style='color:#555;font-size:12px;margin-bottom:8px'>WhatsApp - {who}</div>"
                    f"<div style='background:#dcf8c6;padding:10px 12px;border-radius:10px;margin:0 0 10px 60px'>{text}</div>"
                    f"<div style='background:#fff;padding:10px 12px;border-radius:10px;margin-right:30px;"
                    f"white-space:pre-wrap'>{reply}</div>"
                    f"</div></body></html>")
            phone.set_content(html)
            shot(phone, story, title, f"Customer sends: `{text}`", sel="#chat")

        # ---------------- Story 1: Sagar's Dell laptop, OEM warranty, nearest Dell centre ----------------
        r = say(SAGAR, "DLINSP3530S1 laptop not booting")
        tid = r["ticket_id"]
        num = do(lambda: T.get(tid)["number"])
        bubble("story1", "Sagar complains on WhatsApp - the bot finds his laptop, checks the warranty and gives the "
               "nearest Dell service centre", "Sagar", "DLINSP3530S1 laptop not booting", r["reply"])
        do(lambda: __import__("app.services.workshop", fromlist=["w"]).assign(tid, "amit"))
        r = say(SAGAR, f"DOCKET 7788990011 OEM {num}")
        bubble("story1", "Sagar couriers it to Dell and sends the docket number", "Sagar", f"DOCKET 7788990011 OEM {num}",
               r["reply"])
        scan("7788990011", "picked_up", "Picked up, Pashan Pune")
        scan("7788990011", "in_transit", "Pune hub")
        shot(desk, "story1", "Courier follow-up: every parcel, every leg, what to do next",
             "The app follows the courier by itself; Sagar gets the same live updates on WhatsApp.", "/couriers")
        scan("7788990011", "delivered", "Delivered to Dell Service Centre Pune")
        rid = do(lambda: one("SELECT id FROM vendor_rmas WHERE ticket_id = ?", (tid,))["id"])
        shot(desk, "story1", "Delivered to Dell: customer side and vendor side on one page",
             "Both warranties, every stage with its date, the courier legs. Sagar, the engineer and the owner were told.",
             f"/rmas/{rid}", full=True)
        vtok = do(lambda: VP.token_for(one("SELECT vendor_id FROM vendor_rmas WHERE id = ?", (rid,))["vendor_id"]))
        public.goto(f"{base}/v/{vtok}")
        public.select_option("select[name=action]", "part_replaced")
        public.select_option("select[name=part_type]", "ram")
        public.fill("input[name=part_serial]", "DELLRAM8G01")
        shot(public, "story1", "Dell updates its own page: RAM replaced inside the laptop",
             "No login - a private link for Dell. The laptop keeps its serial and warranty; the new RAM is recorded inside it.")
        public.click("button:has-text('Save')")
        public.select_option("select[name=action]", "ship_back")
        public.fill("input[name=awb]", "6655443322")
        public.fill("input[name=courier]", "Blue Dart")
        public.click("button:has-text('Save')")
        scan("6655443322", "out_for_delivery", "Out for delivery, Pashan")
        ctok = do(lambda: __import__("app.services.portal", fromlist=["p"]).token_for(
            one("SELECT id FROM customers WHERE phone = ?", (SAGAR,))["id"]))
        shot(phone, "story1", "Sagar's own page on his phone: devices, warranty, tickets, invoices",
             "Sent as a private link (or he types PORTAL on WhatsApp).", f"/p/{ctok}", full=True)
        scan("6655443322", "delivered", "Delivered to Sagar")
        lap = do(lambda: one("SELECT id FROM assets WHERE serial = 'DLINSP3530S1'")["id"])
        shot(desk, "story1", "Laptop history: what was done, when, by whom, under which warranty",
             "Every repair and part change is kept against the serial number.", f"/assets/{lap}", full=True)

        # ---------------- Story 2: Sagar's SSD, out of warranty, pay first ----------------
        r = say(SAGAR, "S6PNNS0T1TB001 SSD not detected, I need my data")
        tid2 = r["ticket_id"]
        num2 = do(lambda: T.get(tid2)["number"])
        bubble("story2", "The SSD's warranty has ended - the bot says so and explains the paid repair", "Sagar",
               "S6PNNS0T1TB001 SSD not detected, I need my data", r["reply"])
        do(lambda: T.set_status(tid2, "awaiting_approval", "Data recovery and controller repair", "amit", quote_amount=2950))
        r = say(SAGAR, f"APPROVE {num2}")
        pay = do(lambda: one("SELECT body FROM notifications WHERE event = 'pay_request' ORDER BY id DESC")["body"])
        bubble("story2", "Sagar approves the estimate - invoice and payment link are sent at once", "Sagar",
               f"APPROVE {num2}", pay)
        inv = do(lambda: one("SELECT id FROM invoices WHERE ticket_id = ?", (tid2,))["id"])
        shot(phone, "story2", "He pays from his phone: any UPI app, QR, or the online payment link",
             "With Razorpay connected, the payment is recorded by itself; otherwise staff click Record payment.",
             f"/p/{ctok}/invoice/{inv}", full=True)
        do(lambda: __import__("app.services.payments", fromlist=["p"]).record(inv, 2950, "upi", "UPI-55120", actor="razorpay"))
        got = do(lambda: one("SELECT body FROM notifications WHERE event = 'payment_received' ORDER BY id DESC")["body"])
        bubble("story2", "Payment received - and the next step", "Sagar", "(pays by UPI)", got)
        say(SAGAR, f"DOCKET 3344556677 {num2}")
        scan("3344556677", "delivered", "Delivered at the shop")
        do(lambda: T.set_status(tid2, "diagnosed", "Controller fault; data copied to a new drive", "amit"))
        do(lambda: T.set_status(tid2, "repaired", None, "amit"))
        do(lambda: __import__("app.services.costing", fromlist=["c"]).add_cost(tid2, "parts", 1200, "Recovery drive"))
        shot(desk, "story2", "The ticket: warranty, costing (our cost, invoiced, paid, margin) and the full timeline",
             "", f"/tickets/{tid2}", full=True)

        # ---------------- Story 3: Ravi's assembled CPU (shop warranty) + LG monitor (OEM) ----------------
        r = say(RAVI, "ASMRAVI0001 PC restarting, hard disk making noise")
        tid3 = r["ticket_id"]
        num3 = do(lambda: T.get(tid3)["number"])
        bubble("story3", "Ravi's assembled PC is under the shop's own warranty - so it comes to the shop", "Ravi",
               "ASMRAVI0001 PC restarting, hard disk making noise", r["reply"])
        say(RAVI, f"DOCKET 2233445566 {num3}")
        scan("2233445566", "delivered", "Delivered at the shop")
        do(lambda: T.set_status(tid3, "diagnosed", "HDD failing and SMPS unstable; SSD and board OK", "amit"))
        desk.goto(f"{base}/tickets/{tid3}")
        desk.select_option("select[name=asset_id]", label="HDD ZFL2TBR01")
        shot(desk, "story3", "The engineer picks the faulty part - the app suggests that part's own vendor",
             "HDD -> the HDD vendor, SMPS -> the SMPS vendor (set on the Vendors page); the shop repairs the rest.",
             sel="div.panel:has-text('Send to vendor (RMA)')")
        def out_parts():
            hdd = one("SELECT id FROM assets WHERE serial = 'ZFL2TBR01'")["id"]
            psu = one("SELECT id FROM assets WHERE serial = 'ANTVP550R01'")["id"]
            a = V.create(hdd, V.vendor_for_part("hdd")["id"], tid3, "Clicking", vendor_rma_no="RASHI-77")
            b2 = V.create(psu, V.vendor_for_part("psu")["id"], tid3, "Unstable 12V", vendor_rma_no="SUP-12")
            V.record_consent(a, "wipe_ok")
            V.add_shipment(a, "to_oem", "R10000001", "dtdc")
            V.add_shipment(b2, "to_oem", "S30000003", "dtdc")
            return a, b2
        ra, rb = do(out_parts)
        shot(desk, "story3", "Vendor RMAs: everything out with vendors, overdue in red", "", "/rmas")
        for awb in ("R10000001", "S30000003"):
            scan(awb, "delivered")
        do(lambda: VP.act(V.get_vendor(V.get(ra)["vendor_id"]), ra, "replaced", {"replacement_serial": "ZFL2TBNEW02"}))
        do(lambda: VP.act(V.get_vendor(V.get(ra)["vendor_id"]), ra, "ship_back", {"awb": "R20000002"}))
        do(lambda: VP.act(V.get_vendor(V.get(rb)["vendor_id"]), rb, "repaired", {"note": "Capacitors replaced"}))
        do(lambda: VP.act(V.get_vendor(V.get(rb)["vendor_id"]), rb, "ship_back", {"awb": "S40000004"}))
        for awb in ("R20000002", "S40000004"):
            scan(awb, "delivered")
        do(lambda: S.create(tid3, "return", "D55500011", "dtdc", actor="amit"))
        scan("D55500011", "delivered", "Delivered to Ravi")
        pc = do(lambda: one("SELECT id FROM assets WHERE serial = 'ASMRAVI0001'")["id"])
        shot(desk, "story3", "Ravi's PC: parts with their serials (new HDD fitted) and the service history", "",
             f"/assets/{pc}", full=True)
        r = say(RAVI, "LG24MP400R01 monitor no display")
        bubble("story3", "Ravi's LG monitor has the maker's warranty - the bot gives the nearest LG centre", "Ravi",
               "LG24MP400R01 monitor no display", r["reply"])

        # ---------------- For the owner ----------------
        shot(desk, "owner", "Analytics: sales, service, collections, turnaround, AMC pipeline, vendors", "",
             "/analytics", full=True)
        shot(desk, "owner", "Renewals: warranty / AMC ending - sell AMC before it runs out", "", "/renewals?days=365")
        shot(desk, "owner", "Billing software sync: sales and purchase bills from Tally, Busy, Marg, Vyapar, Zoho, Excel",
             "", "/sync")
        phone.goto(base + "/login")
        phone.fill("input[name=user]", "admin")
        phone.fill("input[name=password]", "admin")
        phone.click("button")
        shot(phone, "owner", "Everything works on a phone - here the analytics", "", "/analytics")
        b.close()
    srv.shutdown()

    titles = {"story1": "Story 1 - Sagar's Dell laptop: under Dell warranty, sent to the nearest Dell service centre",
              "story2": "Story 2 - Sagar's Samsung SSD: warranty over, paid repair and data recovery at the shop",
              "story3": "Story 3 - Ravi's assembled PC (shop warranty, parts to part vendors) and LG monitor (OEM)",
              "owner": "For the owner - analytics, renewals, billing sync, phone"}
    lines = ["# The three stories, step by step, with pictures", "",
             "Made by `tools/story_screenshots.py`, which plays each story through the real app. Run it again at any "
             "time - and the same steps are in [TESTING.md](../TESTING.md), Part B2, to try yourself.", ""]
    current = None
    for i, (story, f, title, text) in enumerate(steps, 1):
        if story != current:
            lines += ["", f"## {titles[story]}", ""]
            current = story
        lines += [f"### {i}. {title}", ""]
        if text:
            lines += [text, ""]
        lines += [f"![{title}]({f})", ""]
    (out / "STORIES.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(steps)} screenshots and STORIES.md written to {out}")


if __name__ == "__main__":
    main()
