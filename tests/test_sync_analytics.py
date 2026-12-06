"""Billing-software sync, renewals (AMC selling), analytics charts, the all-in-one Excel export, history."""
import io

from app.db import all_, commit, one
from app.services import assets as A
from app.services import billing_sync as BS
from app.services import renewals as RN

TALLY_SALES = """Your IT Hardware Co
Sales Register 1-Apr-2026 to 31-Dec-2026

Date,Particulars,Voucher No.,Party Mobile,Stock Item,Qty,Rate,GST %,Serial No
05-12-2026,Kulkarni Associates,SI/101,9822334455,HP ProBook 440 G10,2,64000,18,"HPPB001, HPPB002"
,,,,Logitech MK270 Combo,1,1800,18,
06-12-2026,Walk-in Customer,SI/102,,Dell P2422H Monitor,1,14500,18,CN0P2422H01
"""

BUSY_PURCHASE = """Supplier,Bill No,Item Name,Brand,Qty,Serial No,Warranty
Redington,RD/5501,ThinkPad E14 Gen 5,Lenovo,3,"PF4A001;PF4A002;PF4A003",12
Ingram Micro,IM/889,870 EVO 500GB,Samsung,1,S6PNNS0T500X1,60
"""


def test_sales_export_from_tally(app):
    created, skipped, errors = BS.import_file("sales", "sales-register.csv", TALLY_SALES.encode(), actor="t")
    assert created == 2 and not errors
    c = one("SELECT * FROM customers WHERE name = 'Kulkarni Associates'")
    assert c and c["phone"] == "919822334455"
    hp = A.get_asset_by_serial("HPPB002")
    assert hp["customer_id"] == c["id"] and A.coverage_on(hp["id"]) == "oem"
    lines = all_("SELECT * FROM invoice_lines l JOIN invoices i ON i.id = l.invoice_id WHERE i.external_ref = 'SI/101'")
    assert len(lines) == 2  # the keyboard line had no voucher number - it belongs to SI/101
    again = BS.import_file("sales", "sales-register.csv", TALLY_SALES.encode(), actor="t")
    assert again[0] == 0 and again[1] == 2  # same export twice: nothing duplicated


def test_purchase_export_fills_stock(app):
    created, skipped, errors = BS.import_file("purchases", "purchase.csv", BUSY_PURCHASE.encode(), actor="t")
    assert created == 4 and not errors
    a = A.get_asset_by_serial("PF4A002")
    assert a["status"] == "in_stock" and a["supplier"] == "Redington"
    assert BS.import_file("purchases", "purchase.csv", BUSY_PURCHASE.encode())[1] == 4  # already in stock


def test_excel_export_and_folder_sync(app):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Bill No", "Party Name", "Mobile", "Item", "Qty", "Rate", "Serial Number"])
    ws.append(["B-77", "Neha Joshi", "9000012345", "Canon LBP2900", 1, 11500, "CNLBP001"])
    buf = io.BytesIO()
    wb.save(buf)
    d = BS.sync_dir()
    (d / "sales" / "vyapar-export.xlsx").write_bytes(buf.getvalue())
    (d / "purchases" / "broken.csv").write_text("nothing useful here\n1,2\n")
    assert BS.scan_folder() == 2
    assert A.get_asset_by_serial("CNLBP001")["customer_id"]
    assert list((d / "done").iterdir()) and list((d / "failed").iterdir())
    log = BS.recent()
    assert {row["via"] for row in log} == {"folder"} and any(row["errors"] for row in log)


def test_sync_page(app, staff):
    r = staff.post("/sync", data={"kind": "purchases", "file": (io.BytesIO(BUSY_PURCHASE.encode()), "p.csv")},
                   content_type="multipart/form-data")
    assert b"serial(s) into stock added" in r.data and b"Tally" in r.data


def test_renewals_and_offer(app, staff):
    from app.seed import seed

    seed()
    commit()
    rows = RN.ending(365)
    assert rows and all(x["left"] <= 365 for x in rows)
    page = staff.get("/renewals?days=365").data
    assert b"Renewals" in page and b"Offer now" in page
    aid = rows[0]["r"]["id"]
    r = staff.post("/renewals", data={"asset_id": aid}, follow_redirects=True)
    assert b"Offer sent" in r.data


def test_analytics_and_excel(app, staff):
    from openpyxl import load_workbook

    from app.seed import seed

    seed()
    commit()
    page = staff.get("/analytics")
    assert page.status_code == 200 and page.data.count(b"<svg") >= 8 and b"AMC sales pipeline" in page.data
    x = staff.get("/reports/export.xlsx")
    assert x.status_code == 200
    wb = load_workbook(io.BytesIO(x.data))
    assert "Summary" in wb.sheetnames and "Assets Warranty" in wb.sheetnames and wb["Invoices"].max_row > 1


def test_courier_desk_and_history_pages(app, staff):
    from app.seed import seed

    seed()
    commit()
    assert staff.get("/couriers").status_code == 200
    a = A.get_asset_by_serial("ASMRAVI0001")
    assert staff.get(f"/assets/{a['id']}").status_code == 200
