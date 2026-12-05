# Architecture and code structure

The app is a single Python/Flask service with a SQLite database. It is deliberately small and plain so that one
developer can run, read and change it. Everything that talks to the outside world sits behind one module per channel.

## Code structure

```text
hw-lifecycle-tracker/
├── wsgi.py                     entry point (flask --app wsgi run / gunicorn wsgi:app)
├── app/
│   ├── __init__.py             create_app(): config from environment, blueprints, CLI (seed, run-jobs)
│   ├── schema.sql              all tables (customers ... notifications)
│   ├── db.py                   SQLite connection per request + tiny query helpers
│   ├── util.py                 dates, Indian financial year, numbering, money and phone formats (from region.py)
│   ├── region.py               country settings: currency, tax name and rate, tax ID label, phone code; presets
│   ├── seed.py                 demo data
│   ├── licensing.py            per-server licences: signed keys + activation codes, online/offline activation, trial
│   ├── branding.py             white-label: name, logo, colours, contacts per dealer
│   ├── services/               business logic - no HTTP in here
│   │   ├── assets.py           customers, identities, products, assets, stock, tags, lots, parts inside devices,
│   │   │                       part replacement, warranty cover (incl. part -> device fallback)
│   │   ├── serials.py          serials from photos (QR + OCR), PDFs, Excel/CSV distributor lists; Code 128 + QR labels
│   │   ├── invoicing.py        manual invoices, plan lines -> contracts, CSV / Zoho import, CSV export
│   │   ├── tickets.py          ticket status workflow, quotes, service invoices, timeline
│   │   ├── vendor_rma.py       vendor side of a repair: four routes, RMA stages, both warranties, advance
│   │   │                       replacement, credit, data consent, direct service-centre legs, overdue follow-up
│   │   ├── users.py            staff logins, password hashes, roles and permissions, licence user limit
│   │   ├── payments.py         payments, balances, UPI / gateway pay links, reminders
│   │   ├── portal.py           customer portal links, devices view, product registration
│   │   ├── workshop.py         assignment, due dates, timers, photos, signatures
│   │   ├── reports.py          owner's figures and CSV exports
│   │   ├── importer.py         existing customers and devices from Excel / CSV
│   │   ├── stock_alerts.py     reorder levels and low-stock alerts
│   │   ├── backup.py           automatic backups, off-site copy, verify, restore
│   │   └── system.py           self-check, error capture with references
│   │   ├── shipping.py         shipments, courier detection, tracking providers, alerts, receipt OCR
│   │   ├── intake.py           omnichannel bot: message -> customer -> intent -> ticket / reply
│   │   ├── notify.py           notification hub: templates, channel routing, de-duplication, log
│   │   ├── health.py           health readings, score, automatic tickets
│   │   └── jobs.py             scheduled checks (tracking, alerts, reminders, SLA, mailbox)
│   ├── channels/               one file per outside messaging system (send + parse inbound)
│   │   ├── whatsapp.py         WhatsApp Cloud API, signature check, 24 h window fallback
│   │   ├── telegram.py         Telegram Bot API
│   │   ├── gchat.py            Google Chat webhook + chat app events
│   │   └── email.py            SMTP, inbound-parse webhook, IMAP polling
│   ├── web/
│   │   ├── ui.py               staff console (login required)
│   │   ├── webhooks.py         public: channel webhooks, support form, tracking page, partner link
│   │   └── api.py              JSON API with X-API-Key (health, invoice import, messages)
│   ├── templates/              Jinja pages
│   └── static/                 style.css, scan.js (photo upload + live camera barcode scan), sw.js, icons
├── run.py                      cross-platform launcher: Waitress server + built-in scheduler
├── tools/license_tool.py       vendor CLI: keygen, issue, activate (offline), list, reset, verify
├── tools/license_server.py     optional vendor licence server: online activation, server moves, revocation
├── install/                    install.sh (Linux/macOS/Pi), install.ps1 (Windows), offline bundle builder, systemd unit
├── Dockerfile, docker-compose.yml
├── .github/workflows/          ci.yml (lint, tests x6, e2e, Docker), cd.yml (image + staging), release.yml
├── pyproject.toml              lint + test settings
├── tests/                      pytest suite (invoicing, intake, shipping, lifecycle, licensing, UI)
└── docs/                       plan, architecture, intake, installation, licensing, chat history, screenshots
```

## How the pieces connect

```mermaid
flowchart LR
    subgraph Web["web/ (HTTP)"]
        UI[ui.py<br/>staff console]
        WH[webhooks.py<br/>channels, form,<br/>tracking, partner link]
        API[api.py<br/>health, import]
    end
    subgraph Svc["services/ (business logic)"]
        IN[intake.py]
        TK[tickets.py]
        SH[shipping.py]
        IV[invoicing.py]
        SR[serials.py]
        AS[assets.py]
        NT[notify.py]
        HE[health.py]
        JB[jobs.py]
    end
    subgraph Ch["channels/"]
        WA[whatsapp.py]
        TG[telegram.py]
        GC[gchat.py]
        EM[email.py]
    end
    DB[(SQLite<br/>schema.sql)]
    WH --> IN
    UI --> TK & SH & IV & IN
    API --> HE & IV & IN
    IN --> TK & AS & NT
    TK --> AS & NT
    SH --> TK & NT
    IV --> AS & NT
    UI --> SR
    SR --> AS
    HE --> TK & NT
    JB --> SH & NT & EM
    NT --> WA & TG & GC & EM
    WH -. parse .-> WA & TG & GC & EM
    Svc --> DB
```

Rules the code follows:

- **Services never import from `web/`.** Webhooks and pages only translate HTTP into service calls.
- **Every outbound message goes through `notify.py`**, which writes the `notifications` log first, then sends. A
  channel without credentials is logged as `dry_run`, so the whole app works before any setup.
- **De-duplication keys** on notifications make alerts safe to re-run (cron jobs, webhook retries).
- **Every asset change writes an `asset_events` row**, every ticket change a `ticket_events` row.

## Data model

```mermaid
erDiagram
    CUSTOMERS ||--o{ CHANNEL_IDENTITIES : "reached on"
    CUSTOMERS ||--o{ INVOICES : buys
    CUSTOMERS ||--o{ ASSETS : owns
    CUSTOMERS ||--o{ TICKETS : raises
    CUSTOMERS ||--o{ CONTRACTS : holds
    INVOICES ||--o{ INVOICE_LINES : has
    PRODUCTS ||--o{ ASSETS : "model of"
    PLANS ||--o{ CONTRACTS : "sold as"
    INVOICE_LINES }o--o| PLANS : "may sell"
    ASSETS ||--o{ WARRANTIES : "covered by"
    CONTRACTS ||--o{ WARRANTIES : creates
    CONTRACTS ||--o{ CONTRACT_ASSETS : covers
    ASSETS ||--o{ CONTRACT_ASSETS : "in"
    ASSETS ||--o{ ASSET_EVENTS : history
    ASSETS ||--o{ HEALTH_READINGS : reports
    ASSETS ||--o{ TICKETS : "serviced in"
    TICKETS ||--o{ VENDOR_RMAS : "sent to vendor as"
    VENDORS ||--o{ VENDOR_RMAS : handles
    ASSETS ||--o{ VENDOR_RMAS : "faulty item"
    VENDOR_RMAS ||--o{ VENDOR_RMA_EVENTS : "every stage"
    VENDOR_RMAS ||--o{ SHIPMENTS : "courier legs"
    ASSETS |o--o| ASSETS : "replaced by"
    ASSETS ||--o{ PART_REPLACEMENTS : "device"
    TICKETS ||--o{ PART_REPLACEMENTS : "done on"
    TICKETS ||--o{ TICKET_EVENTS : history
    TICKETS ||--o{ SHIPMENTS : moves
    SHIPMENTS ||--o{ SHIPMENT_EVENTS : tracking
    TICKETS ||--o{ MESSAGES : conversation
    TICKETS ||--o{ NOTIFICATIONS : sends
    ASSETS {
        text serial UK "maker serial, AT- tag or LOT-"
        text status "in_stock in_use replaced etc"
        text kind "system component accessory lot"
        text part_type "hdd ssd ram gpu etc"
        int parent_asset_id "device it is fitted in"
        int qty "lots only"
        text serial_source "invoice scan photo stock tag service"
    }
    PART_REPLACEMENTS {
        int old_asset_id
        int new_asset_id
        text source "stock oem_rma purchased customer"
        text warranty_rule "inherit months parent"
    }
    WARRANTIES {
        text type "oem dealer extended amc"
        date start_date
        date end_date
    }
    TICKETS {
        text number UK
        text status
        text coverage
        text channel
        datetime sla_due
    }
    SHIPMENTS {
        text awb
        text courier
        text status
        text tracking_source
        text update_token
    }
    MESSAGES {
        text channel
        text direction
        text address
        text intent
    }
```

Parts are assets too: `parent_asset_id` links a disk / RAM / GPU to the device it is fitted in. See
[HOW_IT_WORKS.md](HOW_IT_WORKS.md) for the hardware intake, serial capture, parts and warranty diagrams.

## Ticket status workflow

```mermaid
stateDiagram-v2
    [*] --> new
    new --> pickup_scheduled: pickup AWB added
    new --> received: walk-in
    pickup_scheduled --> in_transit: courier picked up
    pickup_scheduled --> received
    in_transit --> received: delivered at service centre
    received --> diagnosed: cover checked
    diagnosed --> awaiting_approval: not covered - quote
    diagnosed --> sent_to_oem
    diagnosed --> repaired
    diagnosed --> replaced: new serial
    awaiting_approval --> approved: customer APPROVE
    awaiting_approval --> declined: customer DECLINE
    approved --> sent_to_oem
    approved --> repaired
    approved --> replaced
    sent_to_oem --> repaired
    sent_to_oem --> replaced
    declined --> return_shipped
    repaired --> return_shipped: return AWB added
    replaced --> return_shipped
    declined --> delivered
    repaired --> delivered: handed over
    replaced --> delivered
    return_shipped --> delivered: courier scan / partner link
    delivered --> closed: customer replies YES
    new --> cancelled
    pickup_scheduled --> cancelled
    closed --> [*]
```

Courier events move tickets automatically: a pickup marked *picked up* moves the ticket to *in transit*, a pickup
*delivered* moves it to *received*, and a return *delivered* moves it to *delivered* and asks the customer to confirm.

## A WhatsApp message becoming a ticket

```mermaid
sequenceDiagram
    autonumber
    actor C as Customer
    participant WA as WhatsApp Cloud API
    participant WH as /webhooks/whatsapp
    participant IN as intake.process
    participant DB as Database
    participant TK as tickets.create
    participant NT as notify
    C->>WA: "Laptop DL5440A2 not charging"
    WA->>WH: POST webhook (signed)
    WH->>WH: verify X-Hub-Signature-256
    WH->>IN: normalised message
    IN->>DB: already seen this message id? (retries)
    IN->>DB: find customer by phone
    IN->>DB: log message in inbox
    IN->>IN: intent = issue, serial DL5440A2 found
    IN->>DB: open ticket for this asset already?
    IN->>TK: create(customer, asset, subject, channel=whatsapp)
    TK->>DB: ticket + event, asset status in_service, cover = OEM
    TK->>NT: team_event(ticket_created)
    NT-->>NT: Google Chat alert to service team
    IN->>NT: reply on the same channel
    NT->>WA: "Ticket TKT-00001 created ... Cover: Manufacturer warranty"
    WA->>C: message
    WH-->>WA: 200 OK (fast, so Meta does not retry)
```

## Shipment tracking, with or without a courier API

```mermaid
sequenceDiagram
    autonumber
    participant Staff
    participant SH as shipping.py
    participant AG as AfterShip / TrackCourier.io
    participant P as Delivery partner (link)
    participant J as jobs.run_all (cron)
    participant T as tickets
    participant N as notify
    Staff->>SH: AWB typed / receipt photo (OCR)
    SH->>SH: detect courier from AWB format or receipt words
    SH->>T: pickup -> ticket "pickup scheduled"
    SH->>N: customer gets tracking link
    loop every run of the scheduled checks
        J->>SH: refresh due shipments
        SH->>AG: GET status by AWB (if key set)
        AG-->>SH: checkpoints
        SH->>SH: normalise -> picked_up / in_transit / delivered ...
        SH->>T: move ticket (in transit, received, delivered)
        SH->>N: customer update, team alert on failure
        J->>SH: check_alerts (not found 24 h, stuck 48 h, late)
    end
    P->>SH: no API? partner taps status on /u/token
    SH->>T: same flow as above
```

## Scheduled checks

`flask --app wsgi run-jobs` (cron every 15–30 minutes) runs `jobs.run_all()`:

| Check | What it does |
|---|---|
| `refresh_shipments` | Polls tracking providers for shipments that are due (hourly when out for delivery, else every 3 h) |
| `check_alerts` | AWB not found, shipment stuck, past expected date - each alert once |
| `warranty_reminders` | One reminder per threshold (60 / 30 / 7 days) as cover runs out |
| `sla_check` | Team alert for tickets due within 6 hours |
| `expire_contracts` | Marks ended contracts expired |
| `poll_email` | Reads the support mailbox over IMAP and feeds the intake bot |

## Reliability

- **Backups**: the scheduler copies the live database with SQLite's online backup API (safe while running),
  compresses it, zips photos and logo alongside, keeps the newest `BACKUP_KEEP`, and copies to `BACKUP_COPY_TO`.
  `python run.py --restore <file>` checks the file first and saves the current data before swapping it in.
- **Upgrades**: `db.init_db()` runs on every start. New columns are added before and after the tables are created,
  so a fresh install and an upgrade from any older version end with the same structure (tested).
- **Errors**: any unexpected error is stored with a 6-character reference (shown to the user) and written to
  `logs/app.log`. The System page lists errors, failed messages, backup age, scheduler, disk and security warnings.

## Staff roles

| Role | Can change | Cannot |
| --- | --- | --- |
| Owner | Everything | - |
| Manager | Everything below | Licence, branding, country settings, staff logins |
| Service | Tickets, vendor RMAs, shipments, inbox, stock inward, parts | Invoices, contracts, products |
| Sales | Customers, invoices, contracts, products, stock | Tickets beyond opening one, RMAs |
| Viewer | Nothing (reads every screen) | Any change |

Rights are checked on every request (`users.allowed`), so a deactivated login is signed out at once. The first owner
comes from `ADMIN_USER` / `ADMIN_PASSWORD`; passwords are stored as salted hashes. The repair flow with both sides
and the four routes is in [REPAIR_FLOW.md](REPAIR_FLOW.md).

## Security notes

- Staff pages need a login (`ADMIN_USER` / `ADMIN_PASSWORD`); set a strong password and `SECRET_KEY` in production.
- WhatsApp webhooks are signature-checked when `WHATSAPP_APP_SECRET` is set; Telegram uses its secret-token header;
  email and Google Chat endpoints accept a `?token=`; API calls need `X-API-Key`.
- The bot only reveals a ticket's status to the customer who owns it.
- Messages from unknown senders create an *unverified* customer and a team alert, instead of exposing anyone's data.
- Serve behind HTTPS (the WhatsApp and Telegram webhooks require it).
