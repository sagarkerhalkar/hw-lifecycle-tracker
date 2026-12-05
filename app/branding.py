"""White-label branding: every dealer who buys the software shows their own name, logo, colours and contacts.

Values come from the settings table (edited on the Branding page), falling back to environment variables.
"""
import re
from pathlib import Path

from flask import current_app

from .db import get_setting, set_setting

FIELDS = {
    # key: (label, env/config fallback, default)
    "brand_name": ("Business name", "COMPANY_NAME", "Your IT Hardware Co"),
    "brand_product_name": ("App name shown to staff", None, "HW Lifecycle Tracker"),
    "brand_tagline": ("Tagline", None, "Sales, warranty, service and delivery in one place"),
    "brand_color": ("Main colour (hex)", None, "#1f6feb"),
    "brand_sidebar_color": ("Sidebar colour (hex)", None, "#111827"),
    "company_address": ("Address on invoices", "COMPANY_ADDRESS", ""),
    "company_gstin": ("Tax ID on invoices (GSTIN / VAT / TRN)", "COMPANY_GSTIN", ""),
    "support_phone": ("Support phone", None, ""),
    "support_email": ("Support email", None, ""),
    "support_website": ("Website", None, ""),
    "invoice_footer": ("Invoice footer / terms", None, "Goods once sold will be serviced as per warranty terms."),
    "upi_id": ("UPI ID for customer payments (India, e.g. shop@okhdfcbank)", None, ""),
    "payment_link_template": ("Payment link for other countries - use {amount} and {invoice}", None, ""),
}
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
LOGO_NAME = "logo"


def brand_dir():
    d = Path(current_app.instance_path) / "brand"
    d.mkdir(parents=True, exist_ok=True)
    return d


def logo_path():
    for p in brand_dir().glob(f"{LOGO_NAME}.*"):
        return p
    return None


def get():
    cfg = current_app.config
    out = {}
    for key, (_, env_key, default) in FIELDS.items():
        fallback = cfg.get(env_key) if env_key else None
        out[key] = get_setting(key) or fallback or default
    out["has_logo"] = logo_path() is not None
    out["hide_powered_by"] = get_setting("hide_powered_by") == "1"
    return out


def save(form, logo_file=None, allow_white_label=True):
    for key in FIELDS:
        if key in form:
            value = form.get(key, "").strip()
            if key.endswith("_color") and value and not HEX.match(value):
                raise ValueError(f"{FIELDS[key][0]} must look like #1f6feb")
            set_setting(key, value)
    set_setting("hide_powered_by", "1" if (form.get("hide_powered_by") and allow_white_label) else "0")
    if logo_file and logo_file.filename:
        ext = Path(logo_file.filename).suffix.lower()
        if ext not in (".png", ".jpg", ".jpeg", ".svg", ".webp"):
            raise ValueError("Logo must be PNG, JPG, SVG or WEBP")
        for old in brand_dir().glob(f"{LOGO_NAME}.*"):
            old.unlink()
        logo_file.save(brand_dir() / f"{LOGO_NAME}{ext}")


def company_name():
    return get()["brand_name"]
