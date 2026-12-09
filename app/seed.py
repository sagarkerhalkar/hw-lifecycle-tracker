"""Demo data: three customers, invoices with serials, an extended warranty, tickets from
WhatsApp / email / the health agent, and a courier shipment in progress."""
import os
from datetime import timedelta

from .db import all_, commit, one, run
from .services import assets as A
from .services import health, intake, invoicing
from .services import shipping as S
from .services import tickets as T
from .util import today


def seed(my_number=None):
    """Demo data. my_number: your own mobile - it becomes customer Sagar's number (WhatsApp, and Telegram via
    Share my phone number) and the owner login's alert number, so a practical test reaches your phone.
    Nothing is sent while the demo is loaded (every message is recorded as a dry run)."""
    from flask import g

    g.quiet = True
    try:
        _seed(my_number)
    finally:
        g.quiet = False


def _seed(my_number=None):
    if one("SELECT id FROM customers LIMIT 1"):
        return
    d = today()
    acme = A.create_customer("Acme Technologies Pvt Ltd", "9876543210", "it@acme.example", "27AAACA1234A1Z5",
                             "Andheri East, Mumbai", "whatsapp", "premium")
    clinic = A.create_customer("Sharma Clinic", "9822001122", None, None, "Kothrud, Pune", "whatsapp")
    A.add_identity(clinic, "telegram", "555000111", "Dr Sharma")
    glog = A.create_customer("Global Logistics", "9811002233", "admin@globallog.example", "29AAGCG5678B1Z2",
                             "Whitefield, Bengaluru", "email")

    dell = A.get_or_create_product("Dell", "Latitude 5440", "laptop", 36)
    hp_lj = A.get_or_create_product("HP", "LaserJet Pro M404dn", "printer", 12)
    lenovo = A.get_or_create_product("Lenovo", "ThinkPad E14 Gen 5", "laptop", 12)
    probook = A.get_or_create_product("HP", "ProBook 450 G10", "laptop", 12)

    ew1 = run("INSERT INTO plans(name, kind, months, price, coverage, sla_hours) VALUES(?,?,?,?,?,?)",
              ("Extended warranty 1 year", "extended", 12, 4500, "Parts + labour, carry-in", 72))
    run("INSERT INTO plans(name, kind, months, price, coverage, sla_hours) VALUES(?,?,?,?,?,?)",
        ("Extended warranty 2 years onsite", "extended", 24, 8000, "Parts + labour, onsite next business day", 24))
    run("INSERT INTO plans(name, kind, months, price, coverage, sla_hours) VALUES(?,?,?,?,?,?)",
        ("AMC Gold - quarterly visit", "amc", 12, 12000, "All devices, quarterly health check, 8 h response", 8))

    invoicing.create_invoice(acme, [
        {"product_id": dell, "qty": 2, "unit_price": 68000, "serials": "DL5440A1 DL5440A2"},
        {"product_id": hp_lj, "qty": 1, "unit_price": 21000, "serials": "HPM404X9"},
    ], (d - timedelta(days=330)).isoformat(), source="tally", external_ref="TALLY-1001", actor="tally")
    invoicing.create_invoice(clinic, [
        {"product_id": lenovo, "qty": 1, "unit_price": 52000, "serials": "LNE14S77"},
        {"plan_id": ew1, "qty": 1, "unit_price": 4500},
    ], (d - timedelta(days=20)).isoformat())
    invoicing.create_invoice(glog, [
        {"product_id": probook, "qty": 1, "unit_price": 61000, "serials": "HP450G10Z"},
        {"product_id": probook, "qty": 1, "unit_price": 61000},  # synced without a serial - shows the mapping screen
    ], (d - timedelta(days=200)).isoformat(), source="zoho", external_ref="ZB-2044", actor="zoho")

    # A customer writes on WhatsApp -> bot opens a ticket -> pickup booked with Blue Dart
    res = intake.process({"channel": "whatsapp", "address": "919876543210", "display_name": "Ravi (Acme IT)",
                          "text": "Laptop DL5440A2 not charging since morning", "media_ref": None,
                          "external_id": "demo-wa-1"})
    sid = S.create(res["ticket_id"], "pickup", "79034111122", None, (d + timedelta(days=2)).isoformat(), "demo")
    S.record_event(sid, "picked_up", "Shipment picked up", "Mumbai Andheri", source="demo")

    # An email complaint -> diagnosed -> quote waiting for approval
    res = intake.process({"channel": "email", "address": "admin@globallog.example", "display_name": "Admin",
                          "text": "Printer / laptop issue\nHP450G10Z keyboard keys not working after liquid spill",
                          "media_ref": None, "external_id": "demo-mail-1"})
    tid = res["ticket_id"]
    T.set_status(tid, "received", "Walk-in drop at service desk", "demo")
    T.set_status(tid, "diagnosed", "Keyboard damaged by liquid - not covered", "demo", coverage="chargeable")
    T.set_status(tid, "awaiting_approval", None, "demo", quote_amount=4130)

    # Health agent reports a failing disk -> automatic ticket
    health.ingest("DL5440A1", disk_health=62, battery_pct=88, cpu_temp=71, uptime_hours=410)

    # Distributor stock received with serials (goods inward) - selling later is just a scan
    ssd = A.get_or_create_product("Samsung", "980 1TB NVMe", "ssd", 60)
    hdd = A.get_or_create_product("Seagate", "Barracuda 2TB", "hdd", 24)
    A.receive_stock(ssd, ["S6B2NJ0R900001", "S6B2NJ0R900002", "S6B2NJ0R900003"], "Redington", "RD/24-25/7781")
    A.receive_stock(hdd, ["ZA9999NEW1", "ZA9999NEW2"], "Ingram Micro", "IM/88123")

    # Custom-built PC with its parts recorded at sale, plus accessories tracked by tag and cables by quantity
    gamer = A.create_customer("Rohan Gaming Studio", "9890055667", "rohan@studio.example", None, "Baner, Pune")
    mouse = A.get_or_create_product("Logitech", "MK270 combo", "keyboard", 12)
    cable = A.get_or_create_product("Generic", "HDMI cable 1.5m", "cable", 6)
    invoicing.create_invoice(gamer, [
        {"brand": "Custom", "model": "Ryzen 7 workstation", "category": "desktop", "qty": 1, "unit_price": 98000,
         "serials": "PCR7-0001", "warranty_months": 12,
         "components": "ssd, Samsung 980 1TB NVMe, S6B2NJ0R123456, 60\nram, Kingston Fury 16GB DDR5, KF556C40-A1, 0\n"
                       "ram, Kingston Fury 16GB DDR5, KF556C40-A2, 0\ngpu, NVIDIA RTX 4060, 1324567890123, 36\n"
                       "psu, Corsair CV650, CV650-998877, 36"},
        {"product_id": hdd, "qty": 1, "unit_price": 5500, "serials": "ZA1234XY", "parent_serial": "PCR7-0001"},
        {"product_id": mouse, "qty": 2, "unit_price": 1300},
        {"product_id": cable, "qty": 5, "unit_price": 180},
    ], (d - timedelta(days=90)).isoformat())

    # Disk failed -> ticket -> replaced from stock under warranty; trace kept on the PC
    pc = A.get_asset_by_serial("PCR7-0001")
    res = intake.process({"channel": "whatsapp", "address": "919890055667", "display_name": "Rohan",
                          "text": "PCR7-0001 hard disk making clicking noise, files not opening", "media_ref": None,
                          "external_id": "demo-wa-2"})
    T.set_status(res["ticket_id"], "received", "Customer dropped the PC", "demo")
    T.set_status(res["ticket_id"], "diagnosed", "Seagate 2TB failing (SMART errors) - under warranty", "demo")
    A.replace_part(pc["id"], "ZA9999NEW1", "hdd", old_part_id=A.get_asset_by_serial("ZA1234XY")["id"],
                   source="stock", warranty_rule="inherit", ticket_id=res["ticket_id"], actor="demo",
                   note="Old disk sent to Seagate RMA")

    # Vendors, and the vendor side of a repair: Acme's laptop (failing disk) is at Dell and overdue
    from .services import vendor_rma as V

    red = V.save_vendor("Redington", "distributor", "rma@redington.example", "+91 22 0000 1111", sla_days=10)
    V.save_vendor("Ingram Micro", "distributor", "rma@ingram.example", sla_days=14)
    dell = V.save_vendor("Dell Service", "brand_service", "service@dell.example", sla_days=7)
    health_t = one("SELECT id FROM tickets WHERE channel = 'health'")["id"]
    T.set_status(health_t, "received", "Collected by our engineer", "demo")
    T.set_status(health_t, "diagnosed", "SSD failing (SMART) - laptop goes to Dell under warranty", "demo")
    run("UPDATE tickets SET accessories = 'Charger, Bag', condition_notes = 'Minor scratches on lid, seal intact'"
        " WHERE id = ?", (health_t,))
    lap = A.get_asset_by_serial("DL5440A1")
    rid = V.create(lap["id"], dell, health_t, "SSD failing, SMART errors", vendor_rma_no="DELL-SR-1188",
                   purchase_date=(d - timedelta(days=335)).isoformat(), vendor_months=36, actor="demo")
    V.record_consent(rid, "backup_done", "demo")
    V.add_shipment(rid, "to_oem", "D44556677", "dtdc", "demo")
    V.set_status(rid, "at_vendor", "Dell confirmed receipt", "demo")
    nine_days_ago = (d - timedelta(days=9)).isoformat()
    run("UPDATE vendor_rmas SET dispatched_at = ?, expected_back = ? WHERE id = ?",
        (nine_days_ago + " 11:00:00", (d - timedelta(days=2)).isoformat(), rid))

    # A loose SSD sold from Redington stock waiting for the customer's data consent
    ssd_unit = A.get_asset_by_serial("S6B2NJ0R900001")
    invoicing.create_invoice(clinic, [{"product_id": ssd_unit["product_id"], "qty": 1, "unit_price": 7200,
                                       "serials": "S6B2NJ0R900001"}], (d - timedelta(days=60)).isoformat())
    res = intake.process({"channel": "whatsapp", "address": "919822001122", "display_name": "Dr Sharma",
                          "text": "S6B2NJ0R900001 SSD not detected", "media_ref": None, "external_id": "demo-wa-3"})
    T.set_status(res["ticket_id"], "received", "Walk-in", "demo")
    T.set_status(res["ticket_id"], "diagnosed", "SSD dead - not detected in BIOS", "demo")
    V.create(ssd_unit["id"], red, res["ticket_id"], "Not detected in BIOS", actor="demo")

    # Route 4: a brand laptop goes straight to the HP service centre; the centre ships it back to the customer
    hp = V.save_vendor("HP Service Centre Pune", "brand_service", "care.pune@hp.example", "1800 258 7170",
                       address="Shop 4, MG Road, Pune 411001", sla_days=7)
    invoicing.create_invoice(clinic, [{"brand": "HP", "model": "ProBook 440 G10", "category": "laptop", "qty": 1,
                                       "unit_price": 64000, "serials": "5CG4401HPX", "warranty_months": 12}],
                             (d - timedelta(days=200)).isoformat())
    res = intake.process({"channel": "whatsapp", "address": "919822001122", "display_name": "Dr Sharma",
                          "text": "5CG4401HPX screen flickering", "media_ref": None, "external_id": "demo-wa-4"})
    hp_lap = A.get_asset_by_serial("5CG4401HPX")
    rid = V.create(hp_lap["id"], hp, res["ticket_id"], "Display flicker", vendor_rma_no="HP-5099812",
                   route="direct", actor="demo")
    sid = V.add_shipment(rid, "customer_to_vendor", "1490112233445", "delhivery", "demo")
    S.record_event(sid, "in_transit", "Pune hub")
    S.record_event(sid, "delivered", "Delivered to HP Service Centre, MG Road")
    V.set_status(rid, "in_repair", "Display panel ordered by HP", "demo")

    # An assembled CPU sold to Sharma Clinic: we know every part's serial
    invoicing.create_invoice(clinic, [{"brand": "Assembled", "model": "Core i5 Office PC", "category": "desktop", "qty": 1,
                                       "unit_price": 46000, "serials": "ASM24001", "warranty_months": 36}],
                             (d - timedelta(days=120)).isoformat())
    asm = A.get_asset_by_serial("ASM24001")
    A.add_component(asm["id"], "ram", "Kingston", "16GB DDR4 3200", "KVR16G3200A1", 36, source="demo")
    A.add_component(asm["id"], "ssd", "Samsung", "980 500GB NVMe", "S64DNX0T500001", 60, source="demo")
    A.add_component(asm["id"], "psu", "Antec", "VP550", "ANT550VP0001", 36, source="demo")

    _three_stories(d, my_number)

    # Staff logins (the owner comes from ADMIN_USER / ADMIN_PASSWORD)
    from .services import users as U

    U.ensure_owner()
    owner_alerts_to(my_number)
    for uname, name, role in (("amit", "Amit (service engineer)", "service"), ("meena", "Meena (sales)", "sales")):
        if not U.by_name(uname):
            U.create(uname, os.environ.get("DEMO_PASSWORD") or "demo1234", role, name)

    # v1.3 demo: jobs assigned with due dates and time logged, payments, reorder levels, portal link, UPI ID
    from .db import set_setting
    from .services import payments as P
    from .services import workshop as W

    set_setting("upi_id", "yourshop@okhdfcbank")
    open_t = all_("SELECT id FROM tickets WHERE status NOT IN ('closed', 'delivered', 'cancelled') ORDER BY id")
    for i, row in enumerate(open_t):
        W.assign(row["id"], "amit" if i % 2 == 0 else "admin", (d + timedelta(days=i - 1)).isoformat(), "demo")
    if open_t:
        W.add_time(open_t[0]["id"], "amit", 50, "Diagnosis and memory test")
    first_inv = all_("SELECT * FROM invoices WHERE status != 'cancelled' ORDER BY id LIMIT 3")
    if first_inv:
        P.record(first_inv[0]["id"], first_inv[0]["total"], "bank", "NEFT-88213", actor="demo", notify_customer=False)
    if len(first_inv) > 1:
        P.record(first_inv[1]["id"], round(first_inv[1]["total"] / 2, 2), "upi", "UPI-4471", actor="demo",
                 notify_customer=False)
    run("UPDATE products SET reorder_level = 5 WHERE part_type IN ('ram', 'ssd')")
    from .services import portal as PT

    PT.token_for(clinic)
    from .services import vendor_portal as VP

    for row in all_("SELECT id FROM vendors"):
        VP.token_for(row["id"])

    # A message from an unknown number
    intake.process({"channel": "telegram", "address": "777888999", "display_name": "Unknown user",
                    "text": "hello", "media_ref": None, "external_id": "demo-tg-1"})
    commit()


def _three_stories(d, my_number=None):
    """The owner's three stories, ready to try (see docs/TESTING.md, Part B2).

    1 Sagar - Dell laptop under OEM warranty -> nearest Dell service centre (Pune)
    2 Sagar - Samsung 1 TB SSD, warranty over -> paid repair / data recovery at the shop
    3 Ravi  - assembled CPU under the shop's warranty (HDD and SMPS go to the shop's part vendors) + LG monitor (OEM)
    """
    from .db import get_setting, set_setting
    from .services import vendor_rma as V

    if not get_setting("company_address"):
        set_setting("company_address", "Shop 3, Laxmi Road, Pune 411030 (Ph 020-2445 0000)")
    # service-centre directory (nearest is chosen by PIN code / city) and part vendors
    V.save_vendor("Dell Service Centre Pune", "brand_service", "pune.care@dell.example", "020-6600 1100",
                  address="Office 12, Baner Road, Pune 411045", sla_days=7, city="Pune", pincode="411045", brands="dell")
    V.save_vendor("Dell Service Centre Mumbai", "brand_service", "mumbai.care@dell.example", "022-6600 2200",
                  address="Andheri East, Mumbai 400069", sla_days=7, city="Mumbai", pincode="400069", brands="dell")
    V.save_vendor("LG Service Centre Mumbai", "brand_service", "care.mumbai@lg.example", "1800 180 9999",
                  address="Malad West, Mumbai 400064", sla_days=10, city="Mumbai", pincode="400064", brands="lg")
    V.save_vendor("Samsung Service Centre Pune", "brand_service", "pune@samsung.example", "1800 40 7267864",
                  address="FC Road, Pune 411004", sla_days=10, city="Pune", pincode="411004", brands="samsung")
    V.save_vendor("Rashi Peripherals - HDD RMA", "distributor", "rma@rashi.example", "022-4000 1111",
                  address="Lower Parel, Mumbai 400013", sla_days=12, city="Mumbai", pincode="400013", part_types="hdd")
    V.save_vendor("Supertron - SMPS service", "distributor", "service@supertron.example", "033-4000 2222",
                  address="Lamington Road, Mumbai 400004", sla_days=8, city="Mumbai", pincode="400004", part_types="psu")

    from .db import set_setting as _set

    _set("demo_data", "1")  # demo customers have made-up numbers: never message them for real
    sagar = A.create_customer("Sagar Kerhalkar", _digits10(my_number) or "9890011223", "sagar@example.com", None,
                              "Flat 4, Sus Road, Pashan, Pune 411021", city="Pune", pincode="411021")
    if my_number:
        _set("demo_real_customer", str(sagar))  # only this demo customer (your own phone) gets real messages
    invoicing.create_invoice(sagar, [
        {"brand": "Dell", "model": "Inspiron 15 3530", "category": "laptop", "qty": 1, "unit_price": 58000,
         "serials": "DLINSP3530S1", "warranty_months": 12}], (d - timedelta(days=60)).isoformat())
    invoicing.create_invoice(sagar, [
        {"brand": "Samsung", "model": "870 EVO 1TB SSD", "category": "ssd", "qty": 1, "unit_price": 7800,
         "serials": "S6PNNS0T1TB001", "warranty_months": 12}], (d - timedelta(days=380)).isoformat())

    ravi = A.create_customer("Ravi Patil", "9867055443", "ravi.patil@example.com", None,
                             "Shop 7, Link Road, Goregaon West, Mumbai 400104", city="Mumbai", pincode="400104")
    invoicing.create_invoice(ravi, [
        {"brand": "Assembled", "model": "Core i7 Workstation", "category": "desktop", "qty": 1, "unit_price": 72000,
         "serials": "ASMRAVI0001", "warranty_months": 36, "warranty_by": "shop"},
        {"brand": "LG", "model": "24MP400 24in Monitor", "category": "monitor", "qty": 1, "unit_price": 9500,
         "serials": "LG24MP400R01", "warranty_months": 36}], (d - timedelta(days=150)).isoformat())
    pc = A.get_asset_by_serial("ASMRAVI0001")
    for part, brand, model, serial in (("ram", "Corsair", "Vengeance 16GB DDR4", "CMK16GX4R01"),
                                       ("ssd", "WD", "SN570 500GB NVMe", "WDSN570R01"),
                                       ("hdd", "Seagate", "Barracuda 2TB", "ZFL2TBR01"),
                                       ("psu", "Antec", "VP550 SMPS", "ANTVP550R01"),
                                       ("motherboard", "Gigabyte", "B660M DS3H", "GBB660R01")):
        A.add_component(pc["id"], part, brand, model, serial, 0, source="demo")


def _digits10(number):
    """'+91 81059 77226' -> '8105977226' (the last 10 digits); empty -> None."""
    d = "".join(ch for ch in (number or "") if ch.isdigit())
    return d[-10:] if len(d) >= 10 else None


def owner_alerts_to(number):
    """The owner login gets job and courier alerts on this WhatsApp number."""
    from .services import users as U

    d = _digits10(number)
    if d:
        U.ensure_owner()
        run("UPDATE users SET phone = ? WHERE role = 'owner' AND (phone IS NULL OR phone = '')", ("91" + d,))
