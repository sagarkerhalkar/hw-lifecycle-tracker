"""Bring a new dealer's existing data in from Excel / CSV: customers, and the devices they already own.

One row per device (or per customer with no device). Columns (header names, any order, case ignored):
  name*, phone, email, tax_id (or gstin), address,
  brand, model, category, serial, purchase_date (YYYY-MM-DD or DD-MM-YYYY), warranty_months, amc_until (YYYY-MM-DD),
  warranty_by (oem or shop), city, pincode
Customers are matched by phone, then email, then exact name, so running the same file twice does not duplicate them.
Rows that fail are reported with the reason; good rows are kept.
"""
import csv
import io
from datetime import datetime

from ..db import one
from ..util import norm_phone
from . import assets as A

TEMPLATE = ("name,phone,email,tax_id,address,brand,model,category,serial,purchase_date,warranty_months,amc_until\n"
            "Acme Pvt Ltd,9876543210,it@acme.example,27AAACA1234A1Z5,Pune,Dell,Latitude 5440,laptop,ABC1234,"
            "2025-06-15,36,\n"
            "Acme Pvt Ltd,9876543210,,,,HP,LaserJet M126nw,printer,VNC5X12345,15-01-2024,12,2026-12-31\n")


def _date(v):
    v = (v or "").strip()
    if not v:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(v, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"date '{v}' not understood - use YYYY-MM-DD")


def _rows(data, filename):
    if filename.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        it = wb.active.iter_rows(values_only=True)
        head = [str(h or "").strip().lower() for h in next(it)]
        for r in it:
            yield {head[i]: ("" if v is None else (v.date().isoformat() if hasattr(v, "date") else str(v)))
                   for i, v in enumerate(r) if i < len(head)}
    else:
        text = data.decode("utf-8-sig", errors="replace")
        for r in csv.DictReader(io.StringIO(text)):
            yield {(k or "").strip().lower(): (v or "") for k, v in r.items()}


def _customer(r, cache):
    name = (r.get("name") or "").strip()
    phone = norm_phone(r.get("phone"))
    email = (r.get("email") or "").strip().lower()
    key = phone or email or name.lower()
    if key in cache:
        return cache[key], False
    c = None
    if phone:
        c = one("SELECT * FROM customers WHERE phone = ?", (phone,))
    if not c and email:
        c = one("SELECT * FROM customers WHERE lower(email) = ?", (email,))
    if not c and name:
        c = one("SELECT * FROM customers WHERE name = ?", (name,))
    if c:
        cache[key] = c["id"]
        return c["id"], False
    if not name:
        raise ValueError("name is required")
    cid = A.create_customer(name, r.get("phone") or None, email or None, (r.get("tax_id") or r.get("gstin") or "").strip() or None,
                            (r.get("address") or "").strip() or None, city=r.get("city"), pincode=r.get("pincode"))
    cache[key] = cid
    return cid, True


def import_file(data, filename, actor="import"):
    result = {"customers": 0, "devices": 0, "errors": []}
    cache = {}
    for n, r in enumerate(_rows(data, filename), start=2):
        if not any((v or "").strip() for v in r.values()):
            continue
        try:
            cid, new = _customer(r, cache)
            result["customers"] += new
            serial = (r.get("serial") or "").strip()
            if serial:
                brand, model = (r.get("brand") or "").strip(), (r.get("model") or "").strip()
                if not brand or not model:
                    raise ValueError("brand and model are needed with a serial")
                months = int(float(r.get("warranty_months") or 0)) if (r.get("warranty_months") or "").strip() else None
                pid = A.get_or_create_product(brand, model, (r.get("category") or "other").strip().lower(), months or 12)
                aid = A.create_asset(serial, pid, cid, purchase_date=_date(r.get("purchase_date")), actor=actor,
                                     serial_source="import", sale=False, warranty_months=months)
                if (r.get("warranty_by") or "").strip().lower() in ("shop", "dealer"):
                    from ..db import run as _run

                    _run("UPDATE warranties SET type = 'dealer' WHERE asset_id = ? AND type = 'oem'", (aid,))
                amc = _date(r.get("amc_until"))
                if amc:
                    from ..util import today

                    A.add_warranty(aid, "amc", today().isoformat(), end=amc, source="import")
                result["devices"] += 1
        except Exception as exc:  # noqa: BLE001 - report the row, keep going
            result["errors"].append(f"Row {n}: {exc}")
    return result
