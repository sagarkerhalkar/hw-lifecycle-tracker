# HW Lifecycle Tracker

[![CI](https://github.com/sagarkerhalkar/hw-lifecycle-tracker/actions/workflows/ci.yml/badge.svg)](https://github.com/sagarkerhalkar/hw-lifecycle-tracker/actions/workflows/ci.yml)

**End-to-end IT hardware lifecycle software for dealers:** sales and invoicing → assets by serial number → warranty,
extended warranty and AMC → repair and replacement tickets → courier pickup and delivery tracking → live updates to
customers on WhatsApp, Telegram, Google Chat and email. Sold to other dealers under their own brand, it runs on any OS
and any device, online or offline.

![Dashboard](docs/screenshots/dashboard.png)

## What it does

| Area | Highlights |
|---|---|
| **Invoicing** | Make GST invoices in the app, **or** import from Tally / Busy (CSV) and Zoho Books (webhook). Every serial on a sale line becomes an asset with its warranty. Plan lines sell extended warranty / AMC. Print / PDF, export CSV for accounting, fix invoices that arrived without serials. |
| **Serial capture without typing** | Import the distributor's serial list (Excel/CSV) at goods inward, then sell by picking or scanning. Or photograph the sticker, box, invoice or challan: the app reads QR codes and printed text and suggests the serials. Live barcode scanning with the phone camera; USB/Bluetooth scanners type straight in. [How](docs/HOW_IT_WORKS.md#3-getting-serial-numbers-in-without-the-pain) |
| **Parts inside devices** | Disk, RAM, GPU, PSU, battery recorded under the PC, each with its own warranty or the PC's. A part swap records old part out, new part in (from stock, maker RMA, bought or customer), and whether the warranty is inherited, fresh or the device's. [Diagrams](docs/HOW_IT_WORKS.md#4-parts-inside-a-device) |
| **Small items** | Per product: track by maker's **serial**, by our own printed **tag** (barcode + QR labels), or by **quantity** (one lot per invoice line - cables, adapters, toner). |
| **Assets & warranty** | One record per serial with full history, current cover (AMC, extended, manufacturer or chargeable), replacement that carries the warranty to the new unit, and reminders at 60 / 30 / 7 days before cover ends. |
| **Issues from any channel** | WhatsApp, Telegram, email, Google Chat, web form, health agent and a generic API all feed **one inbox and one bot**. It recognises the customer, finds the device, opens or updates the ticket, and answers STATUS, APPROVE / DECLINE, WARRANTY and RENEW, all on the channel the customer used. [How it works](docs/ISSUE_INTAKE.md) |
| **Repair & replacement** | Status workflow from pickup to closure, cover check, quote approval by chat, OEM RMA, swap with new serial, service invoice, SLA alerts, delivery confirmation and rating. |
| **Courier tracking** | Auto-detects the courier from the AWB or a **photo of the receipt (OCR)**; tracks via courier webhook, AfterShip / TrackCourier.io, a **no-login update link for delivery partners**, and customer YES / NO confirmation, so couriers **without an API** are covered too. Alerts when an AWB is not found, a shipment is stuck or late, or a delivery fails. |
| **Health monitoring** | Agents post disk / battery / temperature to the API; problems open a ticket and tell the customer before the device fails. |
| **Notifications** | Every message logged; channels without credentials run as "dry run", so everything can be tried before setup; failed sends are retried when internet returns. |
| **Selling it** | **Per-server licences**: signed keys plus activation to the dealer's server, online or offline (request code / activation code); devices, parts and stock never counted; editions, trial, grace, server moves, revocation; optional vendor licence server. **White-label** branding per dealer. [Licensing guide](docs/LICENSING.md) |
| **CI/CD** | Every push: lint, tests on Windows / macOS / Linux, end-to-end run of the real server, Docker build. Main: image to GHCR + staging deploy. Tags: downloads for every OS. [CI/CD](docs/CI_CD.md) |
| **Runs everywhere** | Windows, macOS, Linux, Raspberry Pi; Docker (x86 + ARM); single executables; offline install bundle; installable on Android / iPhone / tablets from the browser. [Installation guide](docs/INSTALLATION.md) |

## Quick start (2 minutes)

```bash
git clone https://github.com/sagarkerhalkar/hw-lifecycle-tracker.git
cd hw-lifecycle-tracker
pip install -r requirements.txt
python run.py --seed --open        # demo data; log in with admin / admin
```

Then open **Inbox → Test the bot** and send `hi`, `Laptop DL5440A1 screen flickering`, `STATUS` or
`APPROVE TKT-00002` to see tickets being created and answered.

Other ways to install (Windows installer, Docker, executables, offline): [docs/INSTALLATION.md](docs/INSTALLATION.md).

## Screenshots

| | |
|---|---|
| ![Inbox](docs/screenshots/inbox.png) **Inbox: all channels + bot simulator** | ![Ticket](docs/screenshots/ticket.png) **Ticket: workflow, couriers, conversation** |
| ![New invoice](docs/screenshots/invoice-new.png) **Manual invoice with serials and plans** | ![Asset](docs/screenshots/asset-history.png) **Asset: warranty, tickets, health, history** |
| ![Tracking](docs/screenshots/customer-tracking.png) **Customer tracking page** | ![Setup](docs/screenshots/channels-setup.png) **Channels & setup** |
| ![Device with parts](docs/screenshots/device-parts.png) **Device with parts and part replacements** | ![Stock inward](docs/screenshots/stock-inward.png) **Stock inward: distributor list, photo, scanner** |
| ![Part replacement](docs/screenshots/ticket-part-replace.png) **Replace a part on a ticket** | ![Labels](docs/screenshots/labels.png) **Printed tags: barcode + QR** |
| ![Licence](docs/screenshots/licence.png) **Licence: per-server activation** | ![Branding](docs/screenshots/branding.png) **White-label branding** |
| <img src="docs/screenshots/phone-ticket.png" width="260"> **On a phone** | <img src="docs/screenshots/phone-support-form.png" width="260"> **Customer support form on a phone** |

## Documentation

| Document | What's inside |
|---|---|
| [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md) | Diagrams: whole flow, adding hardware with invoices, serial capture, parts, part replacement, small items, warranty logic |
| [docs/CI_CD.md](docs/CI_CD.md) | Test and release pipeline, staging deploy, how to ship a version |
| [docs/PLAN.md](docs/PLAN.md) | Business plan, lifecycle / architecture / workflow diagrams, modules, integrations, roadmap, team, risks |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Code structure, module map, data model (ER diagram), ticket states, sequence diagrams |
| [docs/ISSUE_INTAKE.md](docs/ISSUE_INTAKE.md) | How messages from WhatsApp, Telegram, email, Google Chat and others become tickets; channel setup |
| [docs/INSTALLATION.md](docs/INSTALLATION.md) | Every OS and device, online and offline, Docker, executables, phones, backups |
| [docs/LICENSING.md](docs/LICENSING.md) | Licence keys, editions, issuing keys, white-label, checklist before selling |
| [docs/CHAT_HISTORY.md](docs/CHAT_HISTORY.md) | The conversation that produced this project and the decisions made |

## Configuration

Copy `.env.example` to `.env`. Everything is optional except the admin password and secret key: each channel switches
on when its credentials are present. The **Channels & setup** page shows what is configured and the webhook URLs to
give WhatsApp, Telegram, Google Chat, your mail provider, couriers and Zoho.

## Development

```bash
pip install -r requirements-dev.txt
ruff check . && python -m pytest   # same checks CI runs on Windows, macOS and Linux
flask --app wsgi run-jobs    # run the scheduled checks once
```

Stack: Python 3.10+, Flask, SQLite, Jinja templates, no JavaScript build step. See
[ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Licence

Proprietary - all rights reserved. See [LICENSE](LICENSE). Commercial licences are issued per installation; see
[docs/LICENSING.md](docs/LICENSING.md).
