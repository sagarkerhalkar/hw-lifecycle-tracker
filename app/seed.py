"""Demo data: three customers, invoices with serials, an extended warranty, tickets from
WhatsApp / email / the health agent, and a courier shipment in progress."""
from datetime import timedelta

from .db import commit, one, run
from .services import assets as A
from .services import health, intake, invoicing
from .services import shipping as S
from .services import tickets as T
from .util import today


def seed():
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

    # A message from an unknown number
    intake.process({"channel": "telegram", "address": "777888999", "display_name": "Unknown user",
                    "text": "hello", "media_ref": None, "external_id": "demo-tg-1"})
    commit()
