-- HW Lifecycle Tracker schema (SQLite). Every table that matters hangs off the serial-numbered asset.

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    gstin TEXT,
    phone TEXT,
    email TEXT,
    address TEXT,
    preferred_channel TEXT NOT NULL DEFAULT 'whatsapp',  -- whatsapp | telegram | email | google_chat
    sla_tier TEXT NOT NULL DEFAULT 'standard',
    verified INTEGER NOT NULL DEFAULT 1,                 -- 0 = auto-created from an unknown sender
    created_at TEXT NOT NULL
);

-- One customer can be reached on many channels; inbound messages are matched here.
CREATE TABLE IF NOT EXISTS channel_identities (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    channel TEXT NOT NULL,          -- whatsapp | telegram | email | google_chat | web
    address TEXT NOT NULL,          -- phone, telegram chat id, email, chat user
    display_name TEXT,
    UNIQUE(channel, address)
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    brand TEXT NOT NULL,
    model TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'laptop',
    default_warranty_months INTEGER NOT NULL DEFAULT 12,
    kind TEXT NOT NULL DEFAULT 'system',      -- system | component | accessory | consumable
    part_type TEXT,                           -- ram, ssd, hdd, gpu, psu, monitor, mouse ... (see assets.PART_TYPES)
    tracking TEXT NOT NULL DEFAULT 'serial',  -- serial (OEM serial) | tag (we print an asset tag) | quantity (not tracked one by one)
    created_at TEXT NOT NULL,
    UNIQUE(brand, model)
);

CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY,
    number TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'sale',        -- sale | service | contract
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    invoice_date TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',    -- manual | tally | zoho | csv | api
    external_ref TEXT,
    ticket_id INTEGER REFERENCES tickets(id),
    subtotal REAL NOT NULL DEFAULT 0,
    tax REAL NOT NULL DEFAULT 0,
    total REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'issued',    -- draft | issued | cancelled
    exported_at TEXT,
    notes TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoice_lines (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    product_id INTEGER REFERENCES products(id),
    plan_id INTEGER REFERENCES plans(id),
    description TEXT NOT NULL,
    qty REAL NOT NULL DEFAULT 1,
    unit_price REAL NOT NULL DEFAULT 0,
    gst_rate REAL NOT NULL DEFAULT 18,
    line_total REAL NOT NULL DEFAULT 0,
    serials TEXT                              -- newline/comma separated
);

-- Every tracked thing: a PC, a RAM stick inside it, a spare SSD on the shelf, a tagged mouse, a lot of 20 cables.
CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY,
    serial TEXT NOT NULL UNIQUE,              -- maker's serial, our tag (AT-000001) or a lot id (LOT-...)
    product_id INTEGER REFERENCES products(id),
    customer_id INTEGER REFERENCES customers(id),   -- NULL while it is our stock
    invoice_id INTEGER REFERENCES invoices(id),
    purchase_date TEXT,
    status TEXT NOT NULL DEFAULT 'in_use',    -- in_stock | in_use | in_service | removed | with_supplier | replaced | retired | scrapped
    kind TEXT NOT NULL DEFAULT 'system',      -- system | component | accessory | lot
    part_type TEXT,                           -- hdd | ssd | ram | gpu | cpu | motherboard | psu | battery | display | ...
    tracking TEXT NOT NULL DEFAULT 'serial',  -- serial (maker's) | tag (ours) | quantity (lot)
    qty INTEGER NOT NULL DEFAULT 1,           -- more than 1 only for lots
    parent_asset_id INTEGER REFERENCES assets(id),  -- the device this part is fitted in
    slot TEXT,                                -- "RAM slot 2", "M.2 #1"
    supplier TEXT,
    purchase_ref TEXT,                        -- distributor invoice / GRN number
    supplier_rma TEXT,                        -- RMA number when sent back to the distributor / maker
    serial_source TEXT,                       -- invoice | scan | photo | stock | auto-tag | service | import | manual
    description TEXT,
    location TEXT,
    assigned_user TEXT,
    replaced_by_asset_id INTEGER REFERENCES assets(id),
    health_score INTEGER,
    created_at TEXT NOT NULL
);

-- Every part swap: which part came out of which device, what went in, from where, and on what warranty.
CREATE TABLE IF NOT EXISTS part_replacements (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER REFERENCES tickets(id),
    parent_asset_id INTEGER NOT NULL REFERENCES assets(id),
    old_asset_id INTEGER REFERENCES assets(id),
    new_asset_id INTEGER NOT NULL REFERENCES assets(id),
    source TEXT,                              -- stock | oem_rma | purchased | customer
    warranty_rule TEXT,                       -- inherit | months | parent
    note TEXT,
    actor TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS asset_events (
    id INTEGER PRIMARY KEY,
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    event TEXT NOT NULL,
    detail TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'extended',    -- extended | amc
    months INTEGER NOT NULL,
    price REAL NOT NULL DEFAULT 0,
    coverage TEXT,
    sla_hours INTEGER,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS contracts (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    plan_id INTEGER NOT NULL REFERENCES plans(id),
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    price REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',    -- active | expired | cancelled
    invoice_id INTEGER REFERENCES invoices(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contract_assets (
    contract_id INTEGER NOT NULL REFERENCES contracts(id),
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    PRIMARY KEY (contract_id, asset_id)
);

CREATE TABLE IF NOT EXISTS warranties (
    id INTEGER PRIMARY KEY,
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    type TEXT NOT NULL,                       -- oem | dealer | extended | amc | part (replacement part) | supplier (back-to-back, not customer cover)
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    source TEXT,
    contract_id INTEGER REFERENCES contracts(id),
    notes TEXT
);

CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY,
    number TEXT NOT NULL UNIQUE,
    customer_id INTEGER REFERENCES customers(id),
    asset_id INTEGER REFERENCES assets(id),
    type TEXT NOT NULL DEFAULT 'repair',      -- repair | replacement | install | query
    channel TEXT NOT NULL DEFAULT 'staff',    -- where the issue came from
    subject TEXT NOT NULL,
    description TEXT,
    priority TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'new',
    coverage TEXT NOT NULL DEFAULT 'unknown', -- oem | dealer | extended | amc | chargeable | unknown
    quote_amount REAL,
    oem_rma TEXT,
    replacement_asset_id INTEGER REFERENCES assets(id),
    accessories TEXT,                         -- received with the item: charger, bag, caddy...
    condition_notes TEXT,                     -- physical condition at receipt, seal / sticker state
    sla_due TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT
);

CREATE TABLE IF NOT EXISTS ticket_events (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    status TEXT,
    note TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shipments (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER REFERENCES tickets(id),
    direction TEXT NOT NULL DEFAULT 'pickup', -- pickup | return | to_oem | from_oem | sale
    courier TEXT,
    awb TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked',    -- normalised status, see shipping.STATUSES
    tracking_source TEXT NOT NULL DEFAULT 'auto', -- auto | api | aggregator | manual | webhook
    expected_date TEXT,
    last_event TEXT,
    last_event_at TEXT,
    last_checked_at TEXT,
    update_token TEXT,                        -- secret link for delivery partners without an API
    vendor_rma_id INTEGER REFERENCES vendor_rmas(id),  -- shipments to / from a vendor
    delivered_at TEXT,
    pod_note TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shipment_events (
    id INTEGER PRIMARY KEY,
    shipment_id INTEGER NOT NULL REFERENCES shipments(id),
    status TEXT NOT NULL,
    description TEXT,
    location TEXT,
    event_time TEXT NOT NULL,
    source TEXT,
    created_at TEXT NOT NULL
);

-- Every inbound and outbound message, from every channel, in one table.
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    channel TEXT NOT NULL,
    direction TEXT NOT NULL,                  -- in | out
    address TEXT NOT NULL,
    display_name TEXT,
    customer_id INTEGER REFERENCES customers(id),
    ticket_id INTEGER REFERENCES tickets(id),
    body TEXT,
    media_ref TEXT,
    external_id TEXT,
    intent TEXT,
    handled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    channel TEXT NOT NULL,
    address TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'idle',
    data TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (channel, address)
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY,
    event TEXT NOT NULL,
    dedupe_key TEXT UNIQUE,
    customer_id INTEGER REFERENCES customers(id),
    ticket_id INTEGER REFERENCES tickets(id),
    audience TEXT NOT NULL DEFAULT 'customer', -- customer | team
    channel TEXT NOT NULL,
    recipient TEXT,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',    -- queued | sent | failed | dry_run | skipped
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 1,      -- failed sends are retried when the internet is back
    created_at TEXT NOT NULL,
    sent_at TEXT
);

CREATE TABLE IF NOT EXISTS health_readings (
    id INTEGER PRIMARY KEY,
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    disk_health INTEGER,      -- 0-100
    battery_pct INTEGER,      -- battery health 0-100
    cpu_temp REAL,            -- deg C
    uptime_hours REAL,
    raw TEXT,
    created_at TEXT NOT NULL
);

-- Vendors / distributors / brand service centres we send faulty items to.
CREATE TABLE IF NOT EXISTS vendors (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'distributor',  -- distributor | brand_service | assembler | other
    email TEXT,
    phone TEXT,
    rma_portal TEXT,
    address TEXT,
    sla_days INTEGER NOT NULL DEFAULT 10,      -- days we expect an item back after dispatch
    notes TEXT,
    created_at TEXT NOT NULL
);

-- The vendor side of a repair: one RMA per faulty item sent out, every stage dated.
CREATE TABLE IF NOT EXISTS vendor_rmas (
    id INTEGER PRIMARY KEY,
    number TEXT NOT NULL UNIQUE,               -- our reference, VRMA-00001
    ticket_id INTEGER REFERENCES tickets(id),  -- the customer side
    asset_id INTEGER NOT NULL REFERENCES assets(id),   -- the faulty unit or part sent
    device_asset_id INTEGER REFERENCES assets(id),     -- the device it came out of (for parts)
    vendor_id INTEGER NOT NULL REFERENCES vendors(id),
    vendor_rma_no TEXT,                        -- the vendor's own RMA / case number
    mode TEXT NOT NULL DEFAULT 'repair_return',-- repair_return | advance_replacement
    route TEXT NOT NULL DEFAULT 'via_shop',    -- via_shop | direct (customer goes / ships straight to the centre)
    return_to TEXT NOT NULL DEFAULT 'shop',    -- shop | customer (centre ships straight back to the customer)
    status TEXT NOT NULL DEFAULT 'requested',
    fault TEXT,
    purchase_ref TEXT,
    purchase_date TEXT,
    vendor_warranty_end TEXT,
    customer_warranty_end TEXT,
    cover_case TEXT,                           -- both | customer_only | vendor_only | none | unknown
    data_consent TEXT NOT NULL DEFAULT 'na',   -- na | pending | backup_done | wipe_ok
    outcome TEXT,                              -- repaired | replaced | credited | rejected
    replacement_serial TEXT,
    replacement_asset_id INTEGER REFERENCES assets(id),
    advance_asset_id INTEGER REFERENCES assets(id),    -- stock unit given to the customer in advance
    credit_note_no TEXT,
    credit_amount REAL,
    reject_reason TEXT,
    sla_days INTEGER,
    expected_back TEXT,
    requested_at TEXT, approved_at TEXT, dispatched_at TEXT, vendor_received_at TEXT, outcome_at TEXT,
    shipped_back_at TEXT, received_back_at TEXT, delivered_to_customer_at TEXT, closed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vendor_rma_events (
    id INTEGER PRIMARY KEY,
    rma_id INTEGER NOT NULL REFERENCES vendor_rmas(id),
    status TEXT,
    note TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL
);

-- Key/value settings: licence key, branding (white-label), install date.
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS counters (
    name TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_assets_customer ON assets(customer_id);
CREATE INDEX IF NOT EXISTS idx_assets_parent ON assets(parent_asset_id);
CREATE INDEX IF NOT EXISTS idx_assets_status ON assets(status, product_id);
CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status);
CREATE INDEX IF NOT EXISTS idx_messages_ticket ON messages(ticket_id);
CREATE INDEX IF NOT EXISTS idx_shipments_status ON shipments(status);
CREATE INDEX IF NOT EXISTS idx_warranties_end ON warranties(end_date);
CREATE INDEX IF NOT EXISTS idx_vrma_status ON vendor_rmas(status);
CREATE INDEX IF NOT EXISTS idx_vrma_ticket ON vendor_rmas(ticket_id);

-- Staff logins. The first owner is created from ADMIN_USER / ADMIN_PASSWORD.
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT,
    email TEXT,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'service',      -- owner | manager | service | sales | viewer
    active INTEGER NOT NULL DEFAULT 1,
    last_login TEXT,
    created_at TEXT NOT NULL
);

-- v1.3: payments, technician time, ticket files and signatures, errors, feedback
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    amount REAL NOT NULL,
    method TEXT NOT NULL DEFAULT 'cash',      -- cash | upi | card | bank | cheque | online | other
    reference TEXT,
    paid_on TEXT NOT NULL,
    actor TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_payments_invoice ON payments(invoice_id);

CREATE TABLE IF NOT EXISTS ticket_time (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    username TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    minutes INTEGER,
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_ticket_time_ticket ON ticket_time(ticket_id);

CREATE TABLE IF NOT EXISTS ticket_files (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    kind TEXT NOT NULL DEFAULT 'photo',       -- photo | document | signature_intake | signature_handover
    filename TEXT NOT NULL,
    label TEXT,
    actor TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ticket_files_ticket ON ticket_files(ticket_id);

CREATE TABLE IF NOT EXISTS app_errors (
    id INTEGER PRIMARY KEY,
    ref TEXT NOT NULL,
    path TEXT,
    error TEXT,
    trace TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY,
    username TEXT,
    page TEXT,
    kind TEXT NOT NULL DEFAULT 'idea',        -- bug | idea | praise
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- What a repair costs us (parts, OEM / vendor charge, courier, labour) - compared with what the customer pays
CREATE TABLE IF NOT EXISTS ticket_costs (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    kind TEXT NOT NULL DEFAULT 'other',       -- parts | oem | courier | labour | other
    amount REAL NOT NULL,
    note TEXT,
    actor TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ticket_costs_ticket ON ticket_costs(ticket_id);

-- Files imported from the shop's billing / stock software (uploaded or picked up from the sync folder)
CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL,
    kind TEXT NOT NULL,                       -- sales | purchases
    via TEXT NOT NULL DEFAULT 'upload',       -- upload | folder | api
    created INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    errors TEXT,
    actor TEXT,
    created_at TEXT NOT NULL
);

-- v1.5: recycle bin - a full copy of every deleted record, restorable for 90 days
CREATE TABLE IF NOT EXISTS deleted_records (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    record_id INTEGER,
    label TEXT NOT NULL,
    data TEXT NOT NULL,
    deleted_by TEXT,
    deleted_at TEXT NOT NULL,
    restored_at TEXT,
    restored_by TEXT
);
