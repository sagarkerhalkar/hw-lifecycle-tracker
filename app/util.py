"""Small helpers: time, numbering, phone normalisation."""
import re
from datetime import date, datetime, timedelta

from .db import get_db

# Tests can freeze time by setting util.NOW_OVERRIDE to a datetime.
NOW_OVERRIDE = None


def now():
    return NOW_OVERRIDE or datetime.now().replace(microsecond=0)


def now_s():
    return now().strftime("%Y-%m-%d %H:%M:%S")


def today():
    return now().date()


def parse_date(s):
    if not s:
        return None
    if isinstance(s, date):
        return s
    return datetime.strptime(s[:10], "%Y-%m-%d").date()


def parse_dt(s):
    if not s:
        return None
    return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")


def add_months(d, months):
    """Calendar-aware month addition; warranty end = start + months - 1 day."""
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    raise ValueError("bad date")


def warranty_end(start, months):
    return add_months(start, months) - timedelta(days=1)


def financial_year(d=None):
    """Indian financial year label, e.g. 2026-27 for dates Apr 2026 - Mar 2027."""
    d = d or today()
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def next_number(name, prefix, width=4):
    db = get_db()
    row = db.execute("SELECT value FROM counters WHERE name = ?", (name,)).fetchone()
    value = (row["value"] if row else 0) + 1
    db.execute(
        "INSERT INTO counters(name, value) VALUES(?, ?) "
        "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
        (name, value),
    )
    return f"{prefix}{value:0{width}d}"


def norm_phone(p):
    """Keep digits and add the country code, so +91 98..., 098... and 98... all match one customer.

    The country code and national length come from the Region settings (India by default: 91, 10 digits).
    """
    if not p:
        return ""
    from . import region

    r = region.get()
    code, n = r["phone_code"], int(r["phone_len"] or 10)
    raw = str(p).strip()
    digits = re.sub(r"\D", "", raw)
    if raw.startswith("00"):  # international dialling prefix
        return digits[2:]
    if raw.startswith("+"):
        return digits
    if len(digits) == n + 1 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == n:
        digits = code + digits
    return digits


def norm_address(channel, address):
    if channel in ("whatsapp", "sms", "phone"):
        return norm_phone(address)
    if channel in ("email", "google_chat"):
        return (address or "").strip().lower()
    return str(address or "").strip()


def money(v):
    from . import region

    return f"{region.get()['currency_symbol']}{(v or 0):,.2f}"
