"""The app's menu: 8 sections in the side bar, the pages of the open section as tabs on top."""

# (key, label, icon, [(endpoint, label, roles or None, other endpoints that belong to this tab)])
SECTIONS = [
    ("home", "Home", "home", [("ui.dashboard", "Today", None, ())]),
    ("inbox", "Inbox", "chat", [("ui.inbox", "All chats", None, ()),
                                ("ui.notifications", "Sent alerts", None, ())]),
    ("service", "Service", "wrench", [
        ("ui.tickets_list", "Repairs", None, ("ui.ticket", "ui.ticket_new", "ui.jobsheet")),
        ("ui.my_jobs", "My jobs", None, ()),
        ("ui.rmas", "Vendor RMAs", None, ("ui.rma",)),
        ("ui.courier_desk", "Courier", None, ()),
        ("ui.shipments", "Shipments", None, ()),
        ("ui.vendors", "Vendors", None, ()),
        ("ui.board", "TV board", None, ()),
    ]),
    ("sell", "Sales", "cart", [
        ("ui.invoices", "Invoices", None, ("ui.invoice", "ui.invoice_new")),
        ("ui.outstanding", "Payments due", None, ()),
        ("ui.billing_sync_page", "Billing software sync", None, ()),
    ]),
    ("stock", "Stock", "box", [
        ("ui.stock", "Stock in", None, ("ui.labels",)),
        ("ui.assets_list", "All serials", None, ("ui.asset",)),
        ("ui.products", "Products", None, ()),
    ]),
    ("customers", "Customers", "users", [
        ("ui.customers", "Customers", None, ("ui.customer",)),
        ("ui.contracts", "Warranty & AMC", None, ()),
        ("ui.renewals", "Renewals", None, ()),
    ]),
    ("reports", "Reports", "chart", [
        ("ui.analytics", "Overview", None, ()),
        ("ui.reports", "Reports", None, ()),
    ]),
    ("settings", "Settings", "gear", [
        ("ui.settings", "WhatsApp & channels", None, ()),
        ("ui.users", "Staff", ("owner",), ()),
        ("ui.system", "Backups", ("owner", "manager"), ()),
        ("ui.data_import", "Import", ("owner", "manager"), ()),
        ("ui.trash_page", "Recycle bin", ("owner", "manager"), ()),
        ("ui.branding_page", "Branding", ("owner",), ()),
        ("ui.region", "Country", ("owner",), ()),
        ("ui.license_page", "Licence", ("owner",), ()),
        ("ui.account", "My account", None, ()),
        ("ui.feedback", "Feedback", None, ()),
    ]),
]

# simple line icons (24x24, drawn with stroke="currentColor")
ICONS = {
    "home": "M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z",
    "chat": "M4 5h16v11H9l-5 4z",
    "wrench": "M14.7 6.3a4 4 0 0 0-5.4 5.2L3 17.8V21h3.2l6.3-6.3a4 4 0 0 0 5.2-5.4l-2.5 2.5-2.4-.6-.6-2.4z",
    "cart": "M3 4h2l2.4 11h10.2L20 8H6.2M9 20a1 1 0 1 0 0-.01M17 20a1 1 0 1 0 0-.01",
    "box": "M3 7l9-4 9 4v10l-9 4-9-4zM3 7l9 4 9-4M12 11v10",
    "users": "M16 20v-1a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v1M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8"
             "M22 20v-1a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8",
    "chart": "M4 20V10M10 20V4M16 20v-7M22 20H2",
    "gear": "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3"
             "M4.9 19.1L7 17M17 7l2.1-2.1",
    "search": "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM21 21l-4.3-4.3",
    "plus": "M12 5v14M5 12h14",
    "menu": "M4 6h16M4 12h16M4 18h16",
    "out": "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9",
}


def build(endpoint, role):
    """Sections the role may see, which one is open, and the tabs of the open one."""
    endpoint = endpoint or ""
    sections, current = [], None
    for key, label, icon, pages in SECTIONS:
        tabs = [{"ep": ep, "label": lab, "on": endpoint == ep or endpoint in extra}
                for ep, lab, roles, extra in pages if roles is None or role in roles]
        if not tabs:
            continue
        sec = {"key": key, "label": label, "icon": icon, "href_ep": tabs[0]["ep"], "tabs": tabs,
               "on": any(t["on"] for t in tabs)}
        sections.append(sec)
        if sec["on"]:
            current = sec
    return {"sections": sections, "current": current, "icons": ICONS}
