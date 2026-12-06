"""Take sales and stock straight from whatever billing / stock software the shop already uses.

Every billing program can export a register to Excel or CSV: Tally (Sales / Purchase Register, Stock Item
serials), Busy, Marg, Vyapar, Zoho Books / Inventory, QuickBooks, Khatabook / myBillBook, or a plain Excel sheet.
Column names differ, so this module recognises the usual names of each column (ALIASES) - no fixed template needed.

Two ways in:
  1. Upload the export on the "Billing software sync" page (sales or purchases).
  2. Let the billing software (or a person, or a scheduled export) drop files into the sync folder:
       <data folder>/sync/sales/       -> sales: customer, invoice, items, serials -> assets + warranty + customer
       <data folder>/sync/purchases/   -> purchase bills: items + serials -> stock (serial list kept)
     The scheduler imports new files every 15 minutes and moves them to done/ (or failed/ with the reason).

The same sale imported twice is skipped (by source + invoice number); a serial already in stock is skipped.
"""
import csv
import io
import re
import shutil
from datetime import datetime
from pathlib import Path

from flask import current_app

from ..db import all_, run
from ..util import now_s

ALIASES = {
    "invoice_no": ["invoice_no", "invoice_number", "inv_no", "voucher_no", "vch_no", "voucher_number", "bill_no",
                   "bill_number", "doc_no", "document_no", "reference_no", "ref_no", "purchase_bill_no"],
    "date": ["date", "invoice_date", "voucher_date", "bill_date", "doc_date", "txn_date"],
    "customer_name": ["customer_name", "party_name", "party", "customer", "buyer", "ledger", "ledger_name",
                      "billing_name", "client", "name", "particulars"],
    "customer_phone": ["customer_phone", "phone", "mobile", "mobile_no", "contact", "contact_no", "party_mobile",
                       "whatsapp"],
    "customer_email": ["customer_email", "email", "email_id", "party_email"],
    "gstin": ["gstin", "gst_no", "gstin/uin", "party_gstin", "gst_number", "tax_id", "vat_no", "trn"],
    "address": ["address", "billing_address", "party_address"],
    "city": ["city", "town"],
    "pincode": ["pincode", "pin", "pin_code", "zip", "postal_code"],
    "supplier": ["supplier", "vendor", "seller", "supplier_name", "vendor_name"],
    "brand": ["brand", "make", "manufacturer", "oem", "company"],
    "model": ["model", "item", "item_name", "stock_item", "stock_item_name", "product", "product_name",
              "description", "particulars", "item_description", "item_details"],
    "category": ["category", "item_type", "type", "group", "stock_group", "part_type"],
    "qty": ["qty", "quantity", "billed_qty", "actual_qty", "nos"],
    "unit_price": ["unit_price", "rate", "price", "sale_price", "selling_price", "purchase_price", "unit_rate"],
    "gst_rate": ["gst_rate", "gst%", "gst_%", "tax_rate", "tax%", "gst", "igst_rate", "vat_rate"],
    "serials": ["serials", "serial", "serial_no", "serial_nos", "serial_number", "serial_numbers", "sr_no", "srno",
                "s/n", "sn", "imei", "imei_no", "batch", "batch_no", "service_tag", "tracking_no"],
    "warranty_months": ["warranty_months", "warranty", "warranty_(months)", "months"],
    "warranty_by": ["warranty_by", "warranty_type"],
}
SOFTWARE_TIPS = [
    ("Tally Prime / ERP 9", "Display More Reports > Account Books > Sales Register (or Purchase Register) > "
                            "Alt+E Export > Excel. Turn on 'Show batch / serial' for serials."),
    ("Busy", "Display > Account Books > Sales / Purchase Register > Export to Excel (include Serial No.)."),
    ("Marg", "Reports > Sale / Purchase Book > Excel; Serial No. column from 'Item-wise' report."),
    ("Vyapar / myBillBook / Khatabook", "Reports > Sale / Purchase Report > Export Excel (item details on)."),
    ("Zoho Books / Inventory", "Sales > Invoices (or Purchases > Bills) > Export > CSV, include line items and "
                               "serial numbers. Zoho can also post each invoice live to the webhook."),
    ("QuickBooks / Xero / any other", "Export the sales or purchase report with item lines to Excel / CSV."),
]


def _norm(h):
    return re.sub(r"[\s.]+", "_", (h or "").strip().lower()).strip("_")


def read_rows(filename, data):
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook

        ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
        raw = [[("" if c is None else (c.date().isoformat() if hasattr(c, "date") and not isinstance(c, str) else str(c)))
                for c in r] for r in ws.iter_rows(values_only=True)]
    elif name.endswith((".csv", ".txt")) or not name:
        text = data.decode("utf-8-sig", "replace")
        dialect = csv.Sniffer().sniff(text[:2000], delimiters=",;\t|") if text.strip() else csv.excel
        raw = list(csv.reader(io.StringIO(text), dialect))
    else:
        raise ValueError("Use the Excel (.xlsx) or CSV export of your billing software")
    raw = [r for r in raw if any((c or "").strip() for c in r)]
    # Some exports start with a title block (company name, period): the header is the first row with 3+ known names
    for i, r in enumerate(raw[:15]):
        heads = [_norm(c) for c in r]
        known = sum(1 for h in heads if any(h in v for v in ALIASES.values()))
        if known >= 2:
            idx, used = {}, set()
            # the item column is settled first: Tally calls the customer "Particulars" when a "Stock Item" column
            # exists, while other programs use "Particulars" for the item itself
            for key in ["model"] + [k for k in ALIASES if k != "model"]:
                for n in ALIASES[key]:
                    if n in heads and heads.index(n) not in used:
                        idx[key] = heads.index(n)
                        used.add(idx[key])
                        break
            out = []
            for row in raw[i + 1:]:
                rec = {k: (row[j].strip() if j < len(row) and row[j] else "") for k, j in idx.items()}
                if any(rec.values()):
                    out.append(rec)
            return out, sorted(idx)
    raise ValueError("Could not find the column headings (item, qty, serial ...) in this file")


def _date(v):
    v = (v or "").strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d-%b-%y", "%d/%m/%y", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(v[:11].strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _split_serials(v):
    return [s.strip().upper() for s in re.split(r"[,;/\n|]+", v or "") if len(s.strip()) >= 3]


def _brand_model(r):
    brand, model = (r.get("brand") or "").strip(), (r.get("model") or "").strip()
    if not brand and model:
        brand = model.split(" ")[0]
    if model.lower().startswith(brand.lower() + " "):
        model = model[len(brand) + 1:]
    return brand or "Unknown", model or "Item"


def _num(v, default=0.0):
    try:
        return float(str(v).replace(",", "").replace("%", "").strip())
    except (TypeError, ValueError):
        return default


def import_sales(filename, data, source="billing", actor="sync"):
    """Sales register -> invoices (customers created / matched, serials -> assets with warranty)."""
    from . import invoicing

    rows, cols = read_rows(filename, data)
    if "model" not in cols or "invoice_no" not in cols:
        raise ValueError("A sales export needs at least the invoice / voucher number and the item name")
    grouped, last = {}, None
    for r in rows:  # registers often print the invoice number only on its first line
        key = r.get("invoice_no") or last
        if not key:
            continue
        last = key
        grouped.setdefault(key, []).append(r)
    created, skipped, errors = 0, 0, []
    for inv_no, items in grouped.items():
        head = next((x for x in items if x.get("customer_name")), items[0])
        try:
            from ..db import one

            if one("SELECT id FROM invoices WHERE source = ? AND external_ref = ?", (source, inv_no)):
                skipped += 1
                continue
            cust = invoicing._customer_for(head.get("customer_name") or "Walk-in customer", head.get("customer_phone"),
                                           head.get("customer_email"), head.get("gstin") or None)
            if head.get("city") or head.get("pincode") or head.get("address"):
                run("UPDATE customers SET city = COALESCE(city, ?), pincode = COALESCE(pincode, ?),"
                    " address = COALESCE(address, ?) WHERE id = ?",
                    (head.get("city") or None, head.get("pincode") or None, head.get("address") or None, cust))
            lines = []
            for r in items:
                if not r.get("model"):
                    continue
                brand, model = _brand_model(r)
                serials = _split_serials(r.get("serials"))
                qty = int(_num(r.get("qty"), 0)) or len(serials) or 1
                lines.append({"brand": brand, "model": model, "category": (r.get("category") or "other").lower(),
                              "qty": qty, "unit_price": _num(r.get("unit_price")), "gst_rate": _num(r.get("gst_rate"), 18),
                              "serials": "\n".join(serials) if serials and len(serials) == qty else None,
                              "warranty_months": int(_num(r.get("warranty_months"))) or None,
                              "warranty_by": (r.get("warranty_by") or "").lower() or None})
            if not lines:
                continue
            invoicing.create_invoice(cust, lines, _date(head.get("date")), source=source, external_ref=inv_no,
                                     actor=actor, notify_customer=True)
            created += 1
        except Exception as exc:  # noqa: BLE001 - one bad invoice must not stop the rest
            errors.append(f"{inv_no}: {exc}")
    return created, skipped, errors


def import_purchases(filename, data, actor="sync"):
    """Purchase bills / stock list -> stock, one record per serial (the serial list the shop keeps)."""
    from . import assets as A

    rows, cols = read_rows(filename, data)
    if "serials" not in cols:
        raise ValueError("A purchase / stock export needs a serial-number column (Serial / Sr No / IMEI / Batch)")
    created, skipped, errors = 0, 0, []
    for r in rows:
        serials = _split_serials(r.get("serials"))
        if not serials:
            continue
        try:
            brand, model = _brand_model(r)
            pid = A.get_or_create_product(brand, model, (r.get("category") or "other").lower(),
                                          int(_num(r.get("warranty_months"))) or 12)
            c, s = A.receive_stock(pid, serials, r.get("supplier") or r.get("customer_name") or None,
                                   r.get("invoice_no") or None, actor=actor, source="billing")
            created += len(c)
            skipped += len(s)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{r.get('model')}: {exc}")
    return created, skipped, errors


def log(filename, kind, via, created, skipped, errors, actor):
    run("INSERT INTO sync_log(filename, kind, via, created, skipped, errors, actor, created_at) VALUES(?,?,?,?,?,?,?,?)",
        (filename, kind, via, created, skipped, "\n".join(errors[:50]) or None, actor, now_s()))


def import_file(kind, filename, data, via="upload", actor="staff"):
    fn = import_sales if kind == "sales" else import_purchases
    created, skipped, errors = fn(filename, data, actor=actor) if kind == "purchases" else fn(
        filename, data, source="billing", actor=actor)
    log(filename, kind, via, created, skipped, errors, actor)
    return created, skipped, errors


def sync_dir():
    d = Path(current_app.config.get("SYNC_DIR") or Path(current_app.instance_path) / "sync")
    for sub in ("sales", "purchases", "done", "failed"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


def scan_folder():
    """Scheduler: import new files dropped in the sync folder by the billing software."""
    d = sync_dir()
    done = 0
    for kind in ("sales", "purchases"):
        for f in sorted((d / kind).iterdir()):
            if not f.is_file() or f.name.startswith((".", "~$")) or f.suffix.lower() not in (".csv", ".xlsx", ".xlsm", ".txt"):
                continue
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            try:
                import_file(kind, f.name, f.read_bytes(), via="folder", actor="sync folder")
                shutil.move(str(f), d / "done" / f"{stamp}-{kind}-{f.name}")
            except Exception as exc:  # noqa: BLE001
                log(f.name, kind, "folder", 0, 0, [str(exc)], "sync folder")
                shutil.move(str(f), d / "failed" / f"{stamp}-{kind}-{f.name}")
            done += 1
    return done


def recent(limit=30):
    return all_("SELECT * FROM sync_log ORDER BY id DESC LIMIT ?", (limit,))
