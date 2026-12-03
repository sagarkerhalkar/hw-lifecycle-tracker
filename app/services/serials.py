"""Find serial numbers in anything: typed text, a photo of the sticker / box / invoice / delivery challan,
a barcode or QR code, or a PDF (supplier invoice, packing list).

Every source produces ranked candidates; staff confirm with one tap (or the app fills them automatically
when the count matches the quantity). Optional tools: Tesseract (OCR) and OpenCV (barcodes / QR codes);
without them, typed text and text PDFs still work.
"""
import io
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

LABEL_RE = re.compile(
    r"(?:S\s*/\s*N|S\.?\s*N\.?(?=\s*[:#])|SERIAL\s*(?:NO\.?|NUMBER|NUM|#)?|SR\.?\s*NO\.?|SL\.?\s*NO\.?|SERVICE\s*TAG|"
    r"IMEI\s*(?:NO\.?)?|SNID|PPID)\s*[:#.\-]?\s*([A-Z0-9][A-Z0-9\-/]{4,30})", re.I)
# Things that look like serials but are not: part / model numbers, MAC addresses, product barcodes.
NOT_SERIAL_LABEL = re.compile(r"(?:P\s*/\s*N|PN|PART\s*(?:NO|NUMBER)|MODEL|MFG|MTM|M/T|REV|MAC|EAN|UPC|HSN|GSTIN|"
                              r"INVOICE\s*NO|PO\s*NO|ORDER)\s*[:#.\-]?\s*([A-Z0-9][A-Z0-9\-/.]{3,30})", re.I)
VENDOR_PATTERNS = [
    ("HP", re.compile(r"\b(?:CND|CNU|CNF|5CD|5CG|8CG|2CE|MXL|CZC|SGH|CN[0-9]|TH[0-9])[A-Z0-9]{6,8}\b")),
    ("Lenovo", re.compile(r"\b(?:PF|PC|MP|R9|MJ|S4|PG|YD|SL|LR)[A-Z0-9]{6}\b")),
    ("WD", re.compile(r"\bWD-?W[A-Z0-9]{8,12}\b")),
    ("Seagate", re.compile(r"\b(?:Z[A-Z0-9]|W[A-Z0-9]|NA|ZL|ZA)[A-Z0-9]{6}\b")),
    ("Samsung SSD", re.compile(r"\bS[0-9][A-Z0-9]{12,13}\b")),
    ("Dell service tag", re.compile(r"\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{7}\b")),
]
GENERIC = re.compile(r"\b(?=[A-Z0-9-]*\d[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z][A-Z0-9-]*[A-Z])[A-Z0-9][A-Z0-9-]{7,24}\b")
STOP = {"GSTIN", "INVOICE", "WARRANTY", "MODEL", "SERIAL", "NUMBER"}


def _add(out, serial, confidence, source, hint=None):
    s = serial.strip().strip(".-/:").upper()
    if len(s) < 5 or s in STOP or re.fullmatch(r"\d{1,6}", s):
        return
    for c in out:
        if c["serial"] == s:
            c["confidence"] = max(c["confidence"], confidence)
            return
    out.append({"serial": s, "confidence": confidence, "source": source, "hint": hint})


def from_text(text, source="text"):
    """Ranked serial candidates in free text (OCR output, PDF text, a pasted message)."""
    upper = (text or "").upper().replace("O̸", "0")
    out = []
    excluded = {m.group(1).upper().strip(".-/:") for m in NOT_SERIAL_LABEL.finditer(upper)}
    for m in LABEL_RE.finditer(upper):
        _add(out, m.group(1), 0.95, f"{source}: labelled")
    for name, rx in VENDOR_PATTERNS:
        for m in rx.finditer(upper):
            if m.group(0) not in excluded:
                _add(out, m.group(0), 0.7 if name != "Dell service tag" else 0.45, f"{source}: {name} format", name)
    for m in GENERIC.finditer(upper):
        tok = m.group(0)
        if tok not in excluded and not re.fullmatch(r"(?:[0-9A-F]{2}-){5}[0-9A-F]{2}", tok):
            _add(out, tok, 0.35, f"{source}: looks like a serial")
    out = [c for c in out if not any(c["serial"] in e for e in excluded)]
    return sorted(out, key=lambda c: -c["confidence"])


# ---------- images ----------

def _decode_codes(img):
    """1D barcodes and QR codes with OpenCV. Returns [(value, type)]."""
    found = []
    try:
        import cv2
    except ImportError:
        return found
    try:
        bd = cv2.barcode.BarcodeDetector()
        res = bd.detectAndDecodeWithType(img)
        values, types = (res[1], res[2]) if len(res) >= 3 else ([], [])
        if isinstance(values, str):
            values, types = [values], [types]
        found += [(v, t) for v, t in zip(values, types, strict=False) if v]
    except Exception:
        pass
    try:
        ok, values, _pts, _ = cv2.QRCodeDetector().detectAndDecodeMulti(img)
        if ok:
            found += [(v, "QR") for v in values if v]
    except Exception:
        pass
    return found


def _ocr(img):
    try:
        import cv2
        import pytesseract
    except ImportError:
        return "", "OCR not installed (pytesseract + Tesseract)"
    try:
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if len(img.shape) == 3 else img
        if max(gray.shape) < 1600:
            gray = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        texts = [pytesseract.image_to_string(gray, config="--psm 11")]
        th = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        texts.append(pytesseract.image_to_string(th, config="--psm 6"))
        return "\n".join(texts), None
    except Exception as exc:
        return "", f"OCR failed: {exc}"


def from_image(data):
    result = {"candidates": [], "barcodes": [], "text": "", "errors": []}
    try:
        import cv2
        import numpy as np

        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    except ImportError:
        img = None
        result["errors"].append("OpenCV not installed - barcodes and OCR unavailable")
    if img is None:
        if not result["errors"]:
            result["errors"].append("Could not read the image")
        return result
    for value, btype in _decode_codes(img):
        result["barcodes"].append({"value": value, "type": btype})
        if btype in ("EAN_13", "EAN_8", "UPC_A", "UPC_E") or re.fullmatch(r"\d{12,13}", value):
            continue  # product barcode (same for every unit), not a serial number
        labelled = from_text(value, "barcode")
        if labelled and labelled[0]["confidence"] >= 0.9:
            result["candidates"] += labelled[:1]
        elif re.fullmatch(r"[A-Z0-9\-]{5,30}", value.upper()):
            _add(result["candidates"], value, 0.9, f"{btype} barcode")
        else:
            result["candidates"] += from_text(value, f"{btype} code")
    text, err = _ocr(img)
    if err:
        result["errors"].append(err)
    result["text"] = text
    for c in from_text(text, "photo text"):
        _add(result["candidates"], c["serial"], c["confidence"], c["source"], c["hint"])
    result["candidates"].sort(key=lambda c: -c["confidence"])
    return result


def from_pdf(data):
    result = {"candidates": [], "barcodes": [], "text": "", "errors": []}
    try:
        from pypdf import PdfReader

        result["text"] = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)
    except Exception as exc:
        result["errors"].append(f"PDF text: {exc}")
    if result["text"].strip():
        result["candidates"] = from_text(result["text"], "PDF")
        return result
    # Scanned PDF: render pages to images and read them.
    if shutil.which("pdftoppm"):
        with tempfile.TemporaryDirectory() as d:
            pdf = Path(d) / "in.pdf"
            pdf.write_bytes(data)
            subprocess.run(["pdftoppm", "-r", "200", "-png", "-l", "5", str(pdf), str(Path(d) / "p")],
                           capture_output=True, timeout=120)
            for page in sorted(Path(d).glob("p*.png")):
                r = from_image(page.read_bytes())
                result["barcodes"] += r["barcodes"]
                for c in r["candidates"]:
                    _add(result["candidates"], c["serial"], c["confidence"], c["source"], c["hint"])
    else:
        result["errors"].append("Scanned PDF needs pdftoppm (poppler) to read")
    result["candidates"].sort(key=lambda c: -c["confidence"])
    return result


def read_file(filename, data):
    name = (filename or "").lower()
    if name.endswith(".pdf") or data[:4] == b"%PDF":
        return from_pdf(data)
    if name.endswith((".txt", ".csv")):
        text = data.decode("utf-8", "replace")
        return {"candidates": from_text(text), "barcodes": [], "text": text, "errors": []}
    return from_image(data)


def annotate(candidates):
    """Mark candidates already in the system so staff do not create duplicates."""
    from .assets import get_asset_by_serial

    for c in candidates:
        a = get_asset_by_serial(c["serial"])
        c["exists"] = bool(a)
        c["asset_id"] = a["id"] if a else None
    return candidates


# ---------- distributor serial lists (goods inward) ----------

def _rows_from_file(filename, data):
    import csv

    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook

        ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
        rows = [[("" if c is None else str(c)).strip() for c in r] for r in ws.iter_rows(values_only=True)]
    else:
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig", "replace"))))
    rows = [r for r in rows if any(r)]
    if not rows:
        return []
    head = [h.lower().replace(" ", "_").replace(".", "") for h in rows[0]]
    alias = {"serial": ["serial", "serial_no", "sr_no", "srno", "sl_no", "serial_number", "s/n", "sn", "imei",
                        "service_tag"],
             "brand": ["brand", "make", "manufacturer", "oem"],
             "model": ["model", "item", "item_name", "description", "product", "part_description"],
             "category": ["category", "type", "item_type", "part_type"],
             "months": ["warranty_months", "warranty", "months"]}
    idx = {k: next((head.index(a) for a in v if a in head), None) for k, v in alias.items()}
    if idx["serial"] is None:
        raise ValueError("Could not find a serial-number column (Serial / Sr No / S/N / IMEI / Service Tag)")
    def cell(row, k):
        i = idx[k]
        return row[i].strip() if i is not None and i < len(row) else ""

    return [{k: cell(r, k) for k in alias} for r in rows[1:] if cell(r, "serial")]


def import_stock_file(filename, data, supplier=None, purchase_ref=None, actor="staff"):
    """Distributor's packing list / serial list (CSV or Excel) -> stock, grouped by brand + model."""
    from . import assets as A

    created, skipped = [], []
    for r in _rows_from_file(filename, data):
        brand = r["brand"] or (r["model"].split(" ")[0] if r["model"] else "Unknown")
        model = r["model"] or "Item"
        if model.lower().startswith(brand.lower() + " "):
            model = model[len(brand) + 1:]
        pid = A.get_or_create_product(brand, model, (r["category"] or "laptop").lower(),
                                      int(r["months"]) if r["months"].isdigit() else 12)
        c, s = A.receive_stock(pid, [r["serial"]], supplier, purchase_ref, actor=actor, source="import")
        created += c
        skipped += s
    return created, skipped


# ---------- printable barcode labels for our own tags (Code 128, no extra package) ----------

_C128 = ["212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312", "132212", "221213",
         "221312", "231212", "112232", "122132", "122231", "113222", "123122", "123221", "223211", "221132",
         "221231", "213212", "223112", "312131", "311222", "321122", "321221", "312212", "322112", "322211",
         "212123", "212321", "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
         "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121", "313121", "211331",
         "231131", "213113", "213311", "213131", "311123", "311321", "331121", "312113", "312311", "332111",
         "314111", "221411", "431111", "111224", "111422", "121124", "121421", "141122", "141221", "112214",
         "112412", "122114", "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
         "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112", "421211", "212141",
         "214121", "412121", "111143", "111341", "131141", "114113", "114311", "411113", "411311", "113141",
         "114131", "311141", "411131", "211412", "211214", "211232", "2331112"]


def code128_svg(text, height=46, module=1.6):
    """Code 128-B barcode as inline SVG - readable by any USB / Bluetooth / phone scanner."""
    text = "".join(ch for ch in str(text) if 32 <= ord(ch) <= 126)
    codes = [104] + [ord(ch) - 32 for ch in text]
    check = (codes[0] + sum(i * c for i, c in enumerate(codes[1:], 1))) % 103
    pattern = "".join(_C128[c] for c in codes + [check]) + _C128[106]
    x, bars = 10 * module, []
    for i, w in enumerate(pattern):
        width = int(w) * module
        if i % 2 == 0:
            bars.append(f'<rect x="{x:.1f}" y="0" width="{width:.1f}" height="{height}"/>')
        x += width
    total = x + 10 * module
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{total:.0f}" height="{height}" '
            f'viewBox="0 0 {total:.1f} {height}" role="img" aria-label="{text}">{"".join(bars)}</svg>')


def qr_svg(text, module=4):
    """QR code as inline SVG (phones and photo upload read it). Needs OpenCV; returns '' without it."""
    try:
        import cv2
    except ImportError:
        return ""
    m = cv2.QRCodeEncoder.create().encode(str(text))
    n = m.shape[0]
    cells = "".join(f'<rect x="{x * module}" y="{y * module}" width="{module}" height="{module}"/>'
                    for y in range(n) for x in range(n) if m[y, x] == 0)
    size = n * module
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}" '
            f'role="img" aria-label="{text}"><rect width="{size}" height="{size}" fill="#fff"/>{cells}</svg>')


def code128_checksum(text):
    codes = [104] + [ord(ch) - 32 for ch in text]
    return (codes[0] + sum(i * c for i, c in enumerate(codes[1:], 1))) % 103
