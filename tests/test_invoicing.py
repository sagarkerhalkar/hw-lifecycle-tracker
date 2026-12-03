import pytest

from app.db import all_, one
from app.services import assets as A
from app.services import invoicing
from app.util import financial_year, today, warranty_end


def test_manual_invoice_creates_assets_and_oem_warranty(app):
    cid = A.create_customer("Shop", "9000000001")
    pid = A.get_or_create_product("HP", "ProBook", "laptop", 12)
    inv = invoicing.create_invoice(cid, [{"product_id": pid, "qty": 2, "unit_price": 50000, "gst_rate": 18,
                                          "serials": "s1\ns2"}])
    row = one("SELECT * FROM invoices WHERE id = ?", (inv,))
    assert row["number"] == f"INV/{financial_year()}/0001"
    assert row["subtotal"] == 100000 and row["tax"] == 18000 and row["total"] == 118000
    assets = all_("SELECT * FROM assets ORDER BY serial")
    assert [a["serial"] for a in assets] == ["S1", "S2"]
    w = A.warranties_for(assets[0]["id"])
    assert w[0]["type"] == "oem" and w[0]["end_date"] == warranty_end(today(), 12).isoformat()
    assert A.coverage_on(assets[0]["id"]) == "oem"


def test_serial_count_must_match_qty(app):
    cid = A.create_customer("Shop", "9000000001")
    with pytest.raises(ValueError):
        invoicing.create_invoice(cid, [{"brand": "Dell", "model": "X", "qty": 2, "unit_price": 1, "serials": "only1"}])


def test_extended_warranty_starts_after_oem(app):
    cid = A.create_customer("Clinic", "9000000002")
    pid = A.get_or_create_product("Lenovo", "E14", "laptop", 12)
    plan = app.extensions.get("x") or __import__("app.db", fromlist=["run"]).run(
        "INSERT INTO plans(name, kind, months, price) VALUES('EW 1y', 'extended', 12, 4500)")
    invoicing.create_invoice(cid, [{"product_id": pid, "qty": 1, "unit_price": 50000, "serials": "LN1"},
                                   {"plan_id": plan, "unit_price": 4500}])
    a = A.get_asset_by_serial("LN1")
    ws = {w["type"]: w for w in A.warranties_for(a["id"])}
    oem_end = ws["oem"]["end_date"]
    assert ws["extended"]["start_date"] > oem_end
    assert one("SELECT count(*) n FROM contracts")["n"] == 1


def test_csv_import_is_idempotent_and_finds_customer(app):
    csv_text = ("invoice_no,date,customer_name,customer_phone,customer_email,gstin,brand,model,category,qty,unit_price,"
                "gst_rate,serials,warranty_months\n"
                "T-1,2026-11-01,Acme,9876543210,,,Dell,Latitude,laptop,1,60000,18,DLX1,36\n"
                "T-1,2026-11-01,Acme,9876543210,,,HP,M404,printer,1,20000,18,HPX1,12\n")
    ids1 = invoicing.import_csv(csv_text, "tally")
    ids2 = invoicing.import_csv(csv_text, "tally")
    assert ids1 == ids2
    assert one("SELECT count(*) n FROM invoices")["n"] == 1
    assert one("SELECT count(*) n FROM assets")["n"] == 2
    assert A.find_customer_by_identity("whatsapp", "+91 98765 43210")["name"] == "Acme"


def test_missing_serials_can_be_mapped_later(app):
    cid = A.create_customer("Shop", "9000000001")
    invoicing.create_invoice(cid, [{"brand": "HP", "model": "ProBook", "qty": 2, "unit_price": 1}])
    missing = invoicing.lines_missing_serials()
    assert len(missing) == 1
    invoicing.assign_serials(missing[0]["id"], "P1 P2")
    assert invoicing.lines_missing_serials() == []
    assert A.get_asset_by_serial("P2") is not None


def test_export_csv(app, acme):
    out = invoicing.export_csv()
    assert "voucher_no" in out and "SNA1 SNA2" in out
