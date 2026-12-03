"""Getting serial numbers in with the least effort, and tracing parts inside devices."""
import io

import pytest

from app.db import all_, one
from app.services import assets as A
from app.services import invoicing, serials
from app.services import tickets as T

# ---------- reading serials ----------

def test_serials_from_text_prefers_labelled_and_skips_part_numbers():
    text = "HP ProBook 450 G10\nP/N: 7L6Y2PA\nS/N: 5CD3281XYZ\nMAC 3C-52-82-11-22-33\nGSTIN 27AAACA1234A1Z5"
    found = [c["serial"] for c in serials.from_text(text)]
    assert found[0] == "5CD3281XYZ"
    assert "7L6Y2PA" not in found and "3C-52-82-11-22-33" not in found


def _qr_photo(value, caption):
    """A label as a phone photo would show it: our QR code plus the printed serial."""
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    qr = cv2.QRCodeEncoder.create().encode(value)
    qr = cv2.resize(qr, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
    img = Image.new("L", (qr.shape[1] + 400, qr.shape[0] + 160), 255)
    img.paste(Image.fromarray(qr.astype(np.uint8)), (40, 40))
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 30)
    except OSError:
        font = ImageFont.load_default()
    ImageDraw.Draw(img).text((40, qr.shape[0] + 70), caption, fill=0, font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_code128_encoder_matches_reference():
    # Wikipedia's worked example: "Wikipedia" in Code 128-B has check value 88
    assert serials.code128_checksum("Wikipedia") == 88
    svg = serials.code128_svg("AT-000123")
    assert svg.startswith("<svg") and svg.count("<rect") > 20


def test_label_qr_is_readable_from_a_photo():
    pytest.importorskip("cv2")
    res = serials.from_image(_qr_photo("AT-000123", "S/N: AT-000123"))
    assert any(b["value"] == "AT-000123" for b in res["barcodes"]), res
    assert res["candidates"][0]["serial"] == "AT-000123"


def test_photo_upload_endpoint_warns_on_known_serial(app, staff):
    pytest.importorskip("cv2")
    cid = A.create_customer("Photo Co", "9000000009")
    invoicing.create_invoice(cid, [{"brand": "HP", "model": "ProBook 450", "unit_price": 1, "serials": "5CD3281XYZ"}])
    from app.db import commit

    commit()
    r = staff.post("/serials/read", data={"file": (io.BytesIO(_qr_photo("5CD3281XYZ", "S/N: 5CD3281XYZ")),
                                                   "sticker.png")}, content_type="multipart/form-data")
    hit = next(c for c in r.get_json()["candidates"] if c["serial"] == "5CD3281XYZ")
    assert hit["exists"]  # already sold - staff are warned before creating a duplicate


# ---------- stock inward: capture serials once ----------

def test_distributor_excel_import_then_sale_by_scan(app):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Sr No", "Make", "Item Description", "Category", "Warranty"])
    ws.append(["SSDX0001", "Samsung", "Samsung 980 1TB", "ssd", "60"])
    ws.append(["SSDX0002", "Samsung", "Samsung 980 1TB", "ssd", "60"])
    ws.append(["LTP0001", "Dell", "Latitude 3440", "laptop", "12"])
    buf = io.BytesIO()
    wb.save(buf)
    created, skipped = serials.import_stock_file("redington.xlsx", buf.getvalue(), "Redington", "RD/7781")
    assert len(created) == 3 and not skipped
    ssd = A.get_asset_by_serial("SSDX0001")
    assert ssd["status"] == "in_stock" and ssd["customer_id"] is None and ssd["supplier"] == "Redington"
    assert A.warranties_for(ssd["id"]) == []  # warranty starts at sale, not at purchase

    cid = A.create_customer("Shop", "9000000003")
    pid = ssd["product_id"]
    invoicing.create_invoice(cid, [{"product_id": pid, "qty": 1, "unit_price": 7000, "serials": "SSDX0001"}])
    ssd = A.get_asset_by_serial("SSDX0001")
    assert ssd["status"] == "in_use" and ssd["customer_id"] == cid
    assert A.warranties_for(ssd["id"])[0]["type"] == "oem"
    assert len(A.in_stock(pid)) == 1


def test_stock_page_scan_receive(app, staff):
    r = staff.post("/stock", data={"brand": "Kingston", "model": "16GB DDR4", "serials": "KRAM1\nKRAM2\nKRAM1",
                                   "supplier": "Ingram", "purchase_ref": "IN-55"})
    assert r.status_code == 302
    assert one("SELECT count(*) n FROM assets WHERE status = 'in_stock'")["n"] == 2
    assert staff.get("/stock").status_code == 200


# ---------- items without serials ----------

def test_tag_tracked_items_get_our_own_tags_and_labels(app, staff):
    cid = A.create_customer("Office", "9000000004")
    pid = A.get_or_create_product("Logitech", "MK270", "keyboard", 12)
    assert A.get_product(pid)["tracking"] == "tag"
    inv = invoicing.create_invoice(cid, [{"product_id": pid, "qty": 3, "unit_price": 1200}])
    tags = [a["serial"] for a in all_("SELECT serial FROM assets WHERE invoice_id = ?", (inv,))]
    assert len(tags) == 3 and all(t.startswith("AT-") for t in tags)
    page = staff.get(f"/labels?invoice={inv}").data.decode()
    assert tags[0] in page and "<svg" in page


def test_quantity_tracked_items_become_one_lot(app):
    cid = A.create_customer("Office", "9000000004")
    pid = A.get_or_create_product("Generic", "HDMI cable 1.5m", "cable", 6)
    inv = invoicing.create_invoice(cid, [{"product_id": pid, "qty": 20, "unit_price": 150}])
    lots = all_("SELECT * FROM assets WHERE invoice_id = ?", (inv,))
    assert len(lots) == 1 and lots[0]["kind"] == "lot" and lots[0]["qty"] == 20
    assert invoicing.lines_missing_serials() == []
    assert A.coverage_on(lots[0]["id"]) == "oem"  # warranty claim by invoice line


# ---------- parts inside devices ----------

def _custom_pc():
    cid = A.create_customer("Gamer", "9000000005")
    inv = invoicing.create_invoice(cid, [
        {"brand": "Custom", "model": "Ryzen build", "category": "desktop", "qty": 1, "unit_price": 90000,
         "serials": "PC0001", "warranty_months": 12,
         "components": "ssd, Samsung 980 1TB, S6B2NJ0R123456, 60\nram, Kingston 16GB DDR4, KRAM9, 0\n"
                       "gpu, NVIDIA RTX 4060, GPU4060X, 36"},
        {"brand": "Seagate", "model": "Barracuda 2TB", "category": "hdd", "qty": 1, "unit_price": 5500,
         "serials": "ZA1234XY", "warranty_months": 24, "parent_serial": "PC0001"},
    ])
    return cid, inv, A.get_asset_by_serial("PC0001")


def test_parts_recorded_at_sale_with_own_warranty(app):
    _, _, pc = _custom_pc()
    parts = {p["part_type"]: p for p in A.components(pc["id"])}
    assert set(parts) == {"ssd", "ram", "gpu", "hdd"}
    assert A.warranty_end_date(parts["ssd"]["id"]) > A.warranty_end_date(pc["id"])  # 5 years vs 1 year
    assert A.warranties_for(parts["ram"]["id"]) == []  # 0 months: covered by the PC
    assert A.coverage_on(parts["ram"]["id"]) == "oem"
    # only the PC is shown as the customer's device; parts are listed under it
    assert [a["serial"] for a in A.customer_assets(pc["customer_id"])] == ["PC0001"]


def test_part_cover_outlives_the_pc(app):
    from datetime import timedelta

    from app import util

    _, _, pc = _custom_pc()
    util.NOW_OVERRIDE = util.now() + timedelta(days=500)
    parts = {p["part_type"]: p for p in A.components(pc["id"])}
    assert A.coverage_on(pc["id"]) == "chargeable"
    assert A.coverage_on(parts["ssd"]["id"]) == "oem"      # SSD still under its own 5-year warranty
    assert A.coverage_on(parts["ram"]["id"]) == "chargeable"  # RAM followed the PC's cover


def test_disk_replaced_under_warranty_from_stock(app, staff):
    cid, _, pc = _custom_pc()
    A.receive_stock(A.get_or_create_product("Seagate", "Barracuda 2TB", "hdd", 24), ["ZA9999NEW"], "Ingram", "IN-9")
    tid = T.create(cid, "PC not booting - disk clicking", pc["id"])
    old = A.get_asset_by_serial("ZA1234XY")
    r = staff.post(f"/tickets/{tid}", data={"action": "part", "device_id": pc["id"], "old_part_id": old["id"],
                                            "new_serial": "ZA9999NEW", "source": "stock", "warranty_rule": "inherit"})
    assert r.status_code == 302
    new = A.get_asset_by_serial("ZA9999NEW")
    old = A.get_asset_by_serial("ZA1234XY")
    assert new["parent_asset_id"] == pc["id"] and new["status"] == "in_use" and new["customer_id"] == cid
    assert old["status"] == "replaced" and old["replaced_by_asset_id"] == new["id"]
    assert A.warranty_end_date(new["id"]) == A.warranty_end_date(old["id"])  # remaining cover carried over
    hist = A.part_history(pc["id"])
    assert hist[0]["old_serial"] == "ZA1234XY" and hist[0]["new_serial"] == "ZA9999NEW" and hist[0]["ticket"]
    assert "ZA9999NEW" in staff.get(f"/assets/{pc['id']}").data.decode()


def test_unrecorded_ram_replaced_paid_with_fresh_warranty(app, acme):
    pc = A.get_asset_by_serial("SNA1")  # bought as a whole laptop, parts never recorded
    new_id = A.replace_part(pc["id"], "KVR16NEW", "ram", old_serial="OLDRAM77", brand="Kingston", model="8GB DDR4",
                            source="purchased", warranty_rule="months", months=36)
    old = A.get_asset_by_serial("OLDRAM77")
    assert old["serial_source"] == "service" and old["status"] == "replaced"  # captured on first service
    w = A.warranties_for(new_id)
    assert w[0]["type"] == "part"
    assert A.coverage_on(new_id) == "part"


def test_oem_rma_part_goes_back_to_supplier(app, acme):
    pc = A.get_asset_by_serial("SNA2")
    A.add_component(pc["id"], "gpu", "NVIDIA", "RTX A2000", "GPUOLD1", 36)
    old = A.get_asset_by_serial("GPUOLD1")
    A.replace_part(pc["id"], "GPUNEW1", old_part_id=old["id"], source="oem_rma", warranty_rule="inherit")
    assert A.get_asset_by_serial("GPUOLD1")["status"] == "with_supplier"


def test_bot_finds_a_part_by_its_serial(app):
    _, _, pc = _custom_pc()
    from app.services import intake

    r = intake.process({"channel": "whatsapp", "address": "9000000005", "text": "GPU4060X fan very noisy"})
    t = T.get(r["ticket_id"])
    assert A.get_asset(t["asset_id"])["serial"] == "GPU4060X"
    assert "GPU" in r["reply"] or "NVIDIA" in r["reply"]


def test_csv_import_with_parent_serial(app):
    csv_text = ("invoice_no,date,customer_name,customer_phone,customer_email,gstin,brand,model,category,qty,unit_price,"
                "gst_rate,serials,warranty_months,parent_serial\n"
                "T-9,2026-11-01,Acme,9876543210,,,Dell,OptiPlex 7010,desktop,1,60000,18,OPX1,36,\n"
                "T-9,2026-11-01,Acme,9876543210,,,Crucial,32GB DDR5,ram,1,9000,18,CRU32X,0,OPX1\n")
    invoicing.import_csv(csv_text)
    assert A.get_asset_by_serial("CRU32X")["parent_asset_id"] == A.get_asset_by_serial("OPX1")["id"]


def test_products_page(app, staff):
    staff.post("/products", data={"brand": "HP", "model": "USB mouse", "category": "mouse", "months": "12"})
    p = one("SELECT * FROM products WHERE model = 'USB mouse'")
    assert p["tracking"] == "tag"
    staff.post("/products", data={"id": p["id"], "brand": "HP", "model": "USB mouse", "category": "mouse",
                                  "months": "12", "tracking": "quantity"})
    assert one("SELECT tracking FROM products WHERE id = ?", (p["id"],))["tracking"] == "quantity"
    assert staff.get("/products").status_code == 200
