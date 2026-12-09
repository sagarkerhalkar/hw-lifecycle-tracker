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
| **Repair & replacement** | Status workflow from pickup to closure, cover check, quote approval by chat, swap with new serial, service invoice, SLA alerts, delivery confirmation and rating. Received-and-inspected checklist and printable job sheet. |
| **Vendor side (RMA)** | **Four routes for any part or device**: shop repairs, shop replaces from stock, via the shop to the distributor / brand, or the customer goes **directly to the service centre** while the shop follows up; the centre returns to the customer or the shop. Customer ticket and vendor RMA linked, **both warranties compared**, every stage dated, six courier legs tracked, data consent for storage, credit notes, vendor scorecard, overdue reminders to the vendor and the customer. [Repair flow](docs/REPAIR_FLOW.md) |
| **Customer portal** | One private link per customer (sent from the customer page, or the customer sends PORTAL on WhatsApp): devices with warranty / AMC status, tickets, invoices, **pay by UPI** (QR) or any gateway link, approve estimates, report a problem with photos, register a product bought elsewhere. Works on any phone. |
| **Your three stories** | OEM-warranty item → the **nearest brand service centre** (by PIN code / city), customer couriers it directly, OEM updates its own page (part replaced inside / unit replaced / repaired); out-of-warranty item → **estimate + payment link** first, then to the shop; assembled PC under **shop warranty** → shop, with each faulty part going to **its own vendor** (HDD vendor, SMPS vendor). [Pictures of every step](docs/stories/STORIES.md) |
| **Courier follow-up** | Customer sends `DOCKET <no>` on WhatsApp; every parcel on every leg (customer ↔ shop ↔ vendor / OEM ↔ customer) tracked, live updates to the customer, alerts to the assigned engineer and owner, a follow-up desk saying what to chase, reminders when a customer has not sent the docket. |
| **Billing software sync** | Sales and purchase bills from **Tally, Busy, Marg, Vyapar, Zoho, QuickBooks or Excel** - upload the export or let it drop into a sync folder; customers, serials, stock and warranty update by themselves; duplicates skipped. |
| **Analytics & renewals** | Charts for sales, service, collections, turnaround, cover mix, faulty models, vendor turnaround, parcels, engineer hours (work offline, on phones, print to PDF); **Renewals** list of warranty / AMC ending to sell AMC; everything in one Excel download. |
| **Online payments** | Razorpay payment links (UPI, cards, net banking) confirmed automatically by webhook; approving an estimate sends the invoice and pay link by itself. |
| **Vendor / OEM page** | Each distributor or brand service centre gets a private link: they accept with their case number, mark received, under repair, repaired or replaced (new serial), rejected, and shipped back (AWB). Every update reaches our RMA, the customer's ticket and WhatsApp. Reminders carry the link. |
| **Payments** | Record full or part payments (cash, UPI, card, bank, cheque) with receipts to the customer; balance on every invoice; payments-due list; automatic, polite reminders. |
| **Bench work** | Assign jobs with due dates, start/stop timers, *My jobs*, a workshop TV board; photos of the item at receipt; customer **signature on a phone or tablet** when handing in and taking back, printed on the job sheet. |
| **Reports** | Sales, collected, still to collect, turnaround, where issues come from, cover mix, most faulty models, top customers, vendor turnaround and rejections, technician hours, warranty at our cost; CSV for Excel / accounting. |
| **Moving in** | Import a shop's existing customers and devices from Excel / CSV (no duplicates when re-run); low-stock alerts by reorder level. |
| **Delete and recycle bin** | Owner and managers can delete staff logins, customers, invoices, payments, products, AMC plans and contracts, vendors, vendor RMAs, shipments, tickets and stock serials. Each delete is checked first: an invoice with payments, a customer with history or a ticket whose unit was replaced is refused with the reason. Units from stock go back on the shelf. Duplicate customers are **merged**. Every delete can be **restored for 90 days**; engineers can take a job off *My jobs*. |
| **Reliability** | Daily automatic backups (database + photos) with an off-site copy, one-command restore with a safety copy first, a **System** page that checks itself every 15 minutes, error references for support, staff feedback button, logs. |
| **Staff and countries** | Staff logins with roles (owner, manager, service, sales, viewer). Country settings for currency, tax (GST, VAT, sales tax), tax ID label and phone code, with presets for India, UAE, Saudi Arabia, UK, Eurozone, US, Singapore and Australia. |
| **Courier tracking** | Auto-detects the courier from the AWB or a **photo of the receipt (OCR)**; tracks via courier webhook, AfterShip / TrackCourier.io, a **no-login update link for delivery partners**, and customer YES / NO confirmation, so couriers **without an API** are covered too. Alerts when an AWB is not found, a shipment is stuck or late, or a delivery fails. |
| **Health monitoring** | Agents post disk / battery / temperature to the API; problems open a ticket and tell the customer before the device fails. |
| **Notifications** | Every message logged; channels without credentials run as "dry run", so everything can be tried before setup; failed sends are retried when internet returns. |
| **Selling it** | **Per-server licences**: signed keys plus activation to the dealer's server, online or offline (request code / activation code); devices, parts and stock never counted; editions, trial, grace, server moves, revocation; optional vendor licence server. **White-label** branding per dealer. [Licensing guide](docs/LICENSING.md) |
| **CI/CD** | Every push: lint, tests on Windows / macOS / Linux, end-to-end run of the real server, Docker build. Main: image to GHCR + staging deploy. Tags: downloads for every OS. [CI/CD](docs/CI_CD.md) |
| **Runs everywhere** | Windows, macOS, Linux, Raspberry Pi; Docker (x86 + ARM); single executables; offline install bundle; installable on Android / iPhone / tablets from the browser. [Installation guide](docs/INSTALLATION.md) |


## Update (Windows) in one word

First time only, in PowerShell opened with **Run as Administrator**:

```powershell
irm https://raw.githubusercontent.com/sagarkerhalkar/hw-lifecycle-tracker/main/install/update.ps1 | iex
```

After that, whenever there is a new version, type `hwupdate` (Win+R or any command prompt). It stops the app,
downloads the latest code, keeps your data, `.env` and logins, and starts the app again.

## Quick start (2 minutes)

```bash
git clone https://github.com/sagarkerhalkar/hw-lifecycle-tracker.git
cd hw-lifecycle-tracker
pip install -r requirements.txt
python run.py --seed --open        # demo data; log in with admin / admin (also amit / demo1234 service, meena / demo1234 sales)
python run.py --seed --my-number 98xxxxxxxx --open   # same, with YOUR mobile as customer Sagar and as the owner's alert number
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
| ![RMA](docs/screenshots/rma-via-shop.png) **Vendor RMA: customer side and vendor side** | ![Direct](docs/screenshots/rma-direct-service-centre.png) **Customer sent directly to the brand's service centre** |
| ![Portal](docs/screenshots/portal-phone-top.png) **Customer portal on a phone** | ![Bench](docs/screenshots/ticket-bench.png) **Ticket: assignment, timer, photos, signatures** |
| ![Reports](docs/screenshots/reports.png) **Reports** | ![System](docs/screenshots/system.png) **System health and backups** |
| ![Staff](docs/screenshots/staff-logins.png) **Staff logins with roles** | ![Country](docs/screenshots/country-settings.png) **Country settings: currency, tax, phone** |
| ![Device with parts](docs/screenshots/device-parts.png) **Device with parts and part replacements** | ![Stock inward](docs/screenshots/stock-inward.png) **Stock inward: distributor list, photo, scanner** |
| ![Part replacement](docs/screenshots/ticket-part-replace.png) **Replace a part on a ticket** | ![Labels](docs/screenshots/labels.png) **Printed tags: barcode + QR** |
| ![Licence](docs/screenshots/licence.png) **Licence: per-server activation** | ![Branding](docs/screenshots/branding.png) **White-label branding** |
| <img src="docs/screenshots/phone-ticket.png" width="260"> **On a phone** | <img src="docs/screenshots/phone-support-form.png" width="260"> **Customer support form on a phone** |

## Documentation

| Document | What's inside |
|---|---|
| [docs/stories/STORIES.md](docs/stories/STORIES.md) | **The three stories with 21 screenshots** - every step as the customer, the shop and the OEM see it |
| [docs/TESTING.md](docs/TESTING.md) | **Start here**: run it on your computer, a 45-minute test walk-through, phone testing, a 4-week pilot plan with customers |
| [docs/COMPARISON.md](docs/COMPARISON.md) | Feature comparison with RepairShopr, RepairDesk, Orderry, warranty / RMA platforms and Indian job-sheet apps; gaps; price points |
| [docs/REPAIR_FLOW.md](docs/REPAIR_FLOW.md) | Four repair routes, six courier legs, customer and vendor stages, two warranties, follow-up, examples by item |
| [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) | Every request from the owner in clear English, matched to where it is handled |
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
