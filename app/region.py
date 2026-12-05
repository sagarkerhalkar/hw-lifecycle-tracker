"""Country settings: currency, tax and phone numbers, so one build sells in any country.

Stored in the settings table (owner edits them on the Region page). Without an app context, or before anything
is saved, the India defaults apply - which is also what every existing install keeps after upgrading.
"""
from flask import g, has_app_context

from .db import get_setting, set_setting

FIELDS = {
    "currency_code": "Currency code",
    "currency_symbol": "Currency symbol",
    "tax_name": "Tax name",
    "tax_rate": "Default tax rate %",
    "tax_id_label": "Tax ID label (company and customer)",
    "phone_code": "Phone country code",
    "phone_len": "National phone number length",
    "tax_note": "Tax note on invoices",
}

PRESETS = {
    "IN": ("India", {"currency_code": "INR", "currency_symbol": "₹", "tax_name": "GST", "tax_rate": "18",
                     "tax_id_label": "GSTIN", "phone_code": "91", "phone_len": "10",
                     "tax_note": "GST is shown as one amount; split CGST/SGST or IGST in your accounting software "
                                 "by place of supply."}),
    "AE": ("United Arab Emirates", {"currency_code": "AED", "currency_symbol": "AED ", "tax_name": "VAT",
                                    "tax_rate": "5", "tax_id_label": "TRN", "phone_code": "971", "phone_len": "9",
                                    "tax_note": "Tax invoice. VAT at the standard rate unless stated."}),
    "SA": ("Saudi Arabia", {"currency_code": "SAR", "currency_symbol": "SAR ", "tax_name": "VAT", "tax_rate": "15",
                            "tax_id_label": "VAT number", "phone_code": "966", "phone_len": "9",
                            "tax_note": "Simplified tax invoice."}),
    "GB": ("United Kingdom", {"currency_code": "GBP", "currency_symbol": "£", "tax_name": "VAT", "tax_rate": "20",
                              "tax_id_label": "VAT reg. no.", "phone_code": "44", "phone_len": "10",
                              "tax_note": "VAT invoice."}),
    "EU": ("Eurozone", {"currency_code": "EUR", "currency_symbol": "€", "tax_name": "VAT", "tax_rate": "21",
                        "tax_id_label": "VAT ID", "phone_code": "49", "phone_len": "11",
                        "tax_note": "Set the rate and phone code for your country."}),
    "US": ("United States", {"currency_code": "USD", "currency_symbol": "$", "tax_name": "Sales tax", "tax_rate": "0",
                             "tax_id_label": "Tax ID / EIN", "phone_code": "1", "phone_len": "10",
                             "tax_note": "Sales tax depends on the ship-to state."}),
    "SG": ("Singapore", {"currency_code": "SGD", "currency_symbol": "S$", "tax_name": "GST", "tax_rate": "9",
                         "tax_id_label": "GST reg. no.", "phone_code": "65", "phone_len": "8", "tax_note": ""}),
    "AU": ("Australia", {"currency_code": "AUD", "currency_symbol": "A$", "tax_name": "GST", "tax_rate": "10",
                         "tax_id_label": "ABN", "phone_code": "61", "phone_len": "9", "tax_note": "Tax invoice."}),
}
DEFAULTS = PRESETS["IN"][1]


def get():
    if not has_app_context():
        return dict(DEFAULTS, country="IN")
    if "region" not in g:
        try:
            out = {k: (get_setting(f"region_{k}") or DEFAULTS[k]) for k in FIELDS}
            out["country"] = get_setting("region_country") or "IN"
        except Exception:  # database not ready yet (first start, migrations)
            out = dict(DEFAULTS, country="IN")
        g.region = out
    return g.region


def save(form):
    country = form.get("country") or ""
    values = dict(PRESETS[country][1]) if form.get("apply_preset") and country in PRESETS else {}
    for k in FIELDS:
        if not values and k in form:
            values[k] = form.get(k, "").strip()
    rate = values.get("tax_rate")
    if rate is not None:
        try:
            if not 0 <= float(rate) <= 100:
                raise ValueError
        except ValueError:
            raise ValueError("Tax rate must be a number between 0 and 100") from None
    for k in ("phone_code", "phone_len"):
        if k in values and not values[k].isdigit():
            raise ValueError(f"{FIELDS[k]} must be digits only")
    for k, v in values.items():
        set_setting(f"region_{k}", v)
    if country:
        set_setting("region_country", country)
    g.pop("region", None)


def tax_rate():
    return float(get()["tax_rate"] or 0)
