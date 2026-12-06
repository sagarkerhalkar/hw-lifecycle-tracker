# IT Hardware Lifecycle Platform – Build Plan and Roadmap

*As of 3 December 2026.* This is the business plan behind the app in this repo. The first version (MVP) that covers
most of it is already built; see [What is built today](#what-is-built-today).

## 1. Vision and goals

Build one platform where every piece of hardware you sell is tracked by serial number from the sales invoice to end of
life. A sale (made in the app or synced from the accounting software) creates the asset and starts its warranty
automatically. Every repair, replacement, courier movement and warranty extension is recorded against that serial. The
customer is told about each step on WhatsApp, Telegram, Google Chat or email.

**What the platform must do**

- **Auto-capture sales:** an invoice made in the app, or synced from Tally / Zoho Books / Busy, creates the customer,
  the asset and its warranty with no extra typing.
- **One record per serial:** purchase, warranty, health, location, owner, every ticket and every courier movement in a
  single timeline.
- **Repair and replacement end to end:** ticket → pickup → diagnosis → OEM/vendor RMA → repair or swap → return
  delivery → closure, with a timestamp on each step.
- **Live delivery tracking:** courier status flows into the ticket automatically, **even when the courier has no API**
  (tracking by AWB number alone).
- **Issues from any channel:** customers report problems on WhatsApp, Telegram, email, Google Chat or a web form; a
  bot opens the ticket and answers status questions.
- **Proactive health:** an agent on customer machines reports disk, battery, temperature and uptime, and raises a
  ticket before the device fails.
- **Warranty and AMC revenue:** alerts before cover runs out, and extended-warranty and AMC (annual maintenance
  contract) plans sold, billed and tracked in the same system.

**Success in year one:** zero manual warranty entry after a sale, every open ticket has a live status, and
warranty-expiry reminders turn into measurable extended-warranty sales.

## 2. Hardware lifecycle

```mermaid
flowchart TD
    A["1 · Sale<br/>invoice in the app or Tally / Zoho / Busy<br/>with serial numbers"] --> B["2 · Asset record created<br/>warranty clock starts<br/>certificate sent to customer"]
    B --> C(["3 · In use<br/>tracked by QR, site and user<br/>health agent watches the device"])
    C -->|fault or health alert| D["4 · Issue raised<br/>WhatsApp / Telegram / email / web"]
    subgraph SL["Service loop"]
        D --> E["5 · Pickup<br/>courier AWB, live tracking"]
        E --> F["6 · Repair or replace<br/>diagnosis, OEM RMA, parts<br/>swap unit keeps warranty"]
        F --> G["7 · Delivered back<br/>proof of delivery, ticket closed"]
    end
    G -->|back in service| C
    C -->|cover nearing end| H["8 · Warranty expiring<br/>reminders 60 / 30 / 7 days"]
    subgraph RL["Renewal loop"]
        H --> I["9 · Renew EW or AMC<br/>billed, coverage extended"]
    end
    I -->|renewed| C
    C -->|when retired| J["10 · End of life<br/>replaced, scrapped or bought back<br/>full history kept"]
```

Sales, repairs and renewals all write to the same serial-number record, so the timeline for any asset is complete
from invoice to disposal.

## 3. Core modules

| # | Module | What it does | Phase | Built in MVP |
|---|---|---|---|---|
| 1 | Customer management (CRM) | Companies, contacts, GSTIN, preferred notification channel, SLA tier, every channel they use | 1 | Yes |
| 2 | Product catalogue | Brand, model, category, default OEM warranty months | 1 | Yes |
| 3 | Asset registry | One record per serial: invoice, customer, location, user, status, full history; parts inside devices; stock; tags and lots | 1 | Yes |
| 4 | Warranty engine | Starts OEM warranty on invoice date, tracks extended warranty and AMC, expiry alerts | 1 | Yes |
| 5 | Invoicing + accounting sync | **Manual invoices in the app**, CSV import from Tally / Busy, Zoho Books webhook, CSV export back | 1 | Yes (live Tally connector next) |
| 6 | Service tickets (RMA) | Repair / replacement, diagnosis, quote + approval, OEM RMA number, swap, SLA timer, closure | 2 | Yes |
| 7 | Logistics and delivery | Pickup and return shipments, courier detection, live status, proof of delivery, no-API tracking | 2 | Yes |
| 8 | Notification hub | One event → WhatsApp, Telegram, Google Chat, email by customer preference, full log | 2 | Yes |
| 9 | Customer portal and bot | Customers raise tickets and check status by WhatsApp / Telegram / web form | 3 | Bot + form yes; login portal next |
| 10 | Asset health monitoring | Agent / RMM feed: disk, battery, CPU temperature, uptime; health score and auto tickets | 3 | Yes (API); agent packaging next |
| 11 | Extended warranty and AMC | Plans, sale on invoice, cover added per serial, renewal reminders | 3 | Yes (payment links next) |
| 12 | Reports and analytics | Failure rate by model, turnaround time, SLA breaches, warranty revenue | 4 | Dashboard counts; reports next |

## 4. System architecture

```mermaid
flowchart TB
    subgraph Users["Who uses it"]
        U1[Staff console<br/>service desk, sales]
        U2[Customer web form<br/>and tracking page]
        U3[Delivery partner<br/>update link]
        U4[Chat bots<br/>WhatsApp, Telegram, Google Chat]
    end
    subgraph Services["Platform services"]
        S1[Customers + identities]
        S2[(Asset registry<br/>one record per serial)]
        S3[Warranty and AMC]
        S4[Service tickets]
        S5[Logistics + tracking]
        S6[Notification hub]
        S7[Issue intake bot]
        S8[Health monitoring]
    end
    subgraph Data["Data and jobs"]
        D1[(Database<br/>SQLite now, PostgreSQL later)]
        D2[Scheduled checks<br/>tracking, alerts, reminders]
    end
    subgraph Outside["Integration layer and outside systems"]
        O1[Accounting<br/>Tally, Zoho Books, Busy]
        O2[Couriers<br/>APIs, AfterShip, TrackCourier.io]
        O3[Messaging<br/>WhatsApp, Telegram, Google Chat, email]
        O4[OEM portals<br/>warranty, RMA]
        O5[Health agent<br/>RMM or own agent]
    end
    Users -->|secure login / webhooks| Services
    Services --> Data
    Services <-->|APIs and webhooks, logged| Outside
```

Apps and bots never call outside systems directly: they go through the platform services, and every external call is
logged, so nothing is lost when a courier or accounting API is down.

## 5. Repair and replacement workflow

```mermaid
flowchart LR
    T[Ticket raised<br/>WhatsApp, portal, email,<br/>health alert] --> P[Pickup booked<br/>AWB, live tracking]
    P --> D[Diagnosis<br/>at service centre]
    D --> C{Covered by<br/>warranty or AMC?}
    C -->|yes| R[Repair or replace<br/>in-house or OEM RMA<br/>swap keeps warranty]
    C -->|no| Q[Quote sent<br/>approve button]
    Q --> A{Customer<br/>approves?}
    A -->|yes| R
    A -->|no| N[Sent back as is]
    R --> S[Return shipment<br/>customer tracks live]
    N --> S
    S --> X([Delivered, closed<br/>POD, feedback, bill to accounts])
```

Each arrow is a status change that sends the customer a notification. When a unit is swapped, the new serial inherits
the old one's remaining warranty and the old serial is closed as *Replaced*.

## 6. Integrations

| System | Direction | How it connects | What flows |
|---|---|---|---|
| Tally Prime | Pull + push | CSV export/import today; small on-premise connector (Tally XML/ODBC) in a later phase | Sales vouchers with serials; service invoices back |
| Zoho Books | Pull | Webhook on invoice create → `/webhooks/zoho` | Invoices, line-item serials (custom field), customers |
| Busy / other ERP | Pull | CSV import (template in the app) | Sales and returns |
| OEM warranty portals | Pull | Manual entry today; OEM APIs where available later | Factory warranty dates, RMA case numbers |
| Courier partners | Push + pull | Courier webhook `/webhooks/courier`, AfterShip or TrackCourier.io by AWB, partner update link | Status events, proof of delivery |
| WhatsApp | Both ways | WhatsApp Business Platform (Cloud API) | Status updates out; customer messages in → tickets |
| Telegram | Both ways | Telegram Bot API | Status updates, tickets, phone-number linking |
| Google Chat | Both ways | Incoming webhook for team alerts; Chat app endpoint for corporate customers | Team alerts; customer messages |
| Email | Both ways | SMTP out; IMAP polling or inbound-parse webhook in | Status mails, invoices, tickets from the support mailbox |
| Health agent / RMM | In | `POST /api/health` with an API key | Disk, battery, temperature, uptime |

**Rule for serial capture:** a sale only becomes an asset when the serial is on the invoice line. Invoices that arrive
without serials show up on the Invoices page under *Sold without serial numbers* until someone scans them in.

**WhatsApp note:** messages you start (not replies) need pre-approved templates once 24 hours have passed since the
customer last wrote. The app retries with a fallback template automatically if you set `WHATSAPP_FALLBACK_TEMPLATE`.

## 7. Tracking couriers that share no API

A courier does not have to give you an API. The platform tracks any shipment from its AWB / docket number alone and
sends the same live alerts as for an integrated courier.

**How the AWB gets into the system**

- **Scan or type** it on the ticket page.
- **Photo of the receipt:** OCR (Tesseract) reads the AWB number and courier name from the photo; staff confirm.
- **Courier auto-detect:** guessed from the AWB format (e.g. India Post `EE123456789IN`, DTDC numbers start with a
  letter, Professional Couriers numbers start with a 3-letter station code) and from words on the receipt.

**How the shipment is tracked (tried in this order)**

1. **Courier's own API or webhook**, pushing to `/webhooks/courier`.
2. **Multi-carrier tracking API by AWB:** AfterShip or TrackCourier.io, if a key is configured. For some couriers these
   services need your own account with that courier; check per courier.
3. **Delivery-partner update link:** every shipment has a secret no-login link (`/u/<token>`) the delivery person
   opens on their phone to set *picked up*, *out for delivery*, *delivered*, *failed attempt*.
4. **Customer confirms:** when a return is delivered, the customer is asked on WhatsApp/Telegram to reply YES or NO.
   NO escalates to the team at once.

All sources are normalised to the same statuses: Booked, Picked up, In transit, Out for delivery, Delivered, Delivery
attempt failed, Returning (RTO), Exception. Customers always see your own tracking page (`/track/<AWB>`).

**Automatic checks and alerts** (defaults, changeable in `.env`)

| Situation | Rule | Alert goes to |
|---|---|---|
| AWB registered | Immediately | Customer: tracking link |
| Status changes | Checked every 3 h in transit, hourly when out for delivery | Customer |
| AWB not found | No data 24 h after booking | Team on Google Chat: recheck the number |
| Shipment stuck | No new scan for 48 h | Team; customer told if it passes 72 h |
| Delayed | Past the expected delivery date | Team and customer |
| Delivery failed / RTO | Failed attempt or return started | Team and customer |
| Delivered | Courier or partner marks delivered | Customer asked to confirm; NO escalates |

## 8. Notification events

| Event | Customer | Internal team | Default channels |
|---|---|---|---|
| Sale recorded, asset and warranty created | Yes – warranty details | – | Preferred channel + email |
| Ticket created | Yes – ticket number | Service desk | Same channel the customer used + Google Chat |
| Pickup booked | Yes – AWB, tracking link | – | Preferred channel |
| Picked up / out for delivery / failed attempt | Yes | Team on failures | Preferred channel |
| Received at service centre | Yes | – | Preferred channel |
| Diagnosis done | Yes | – | Preferred channel |
| Quote needed (not covered) | Yes – APPROVE / DECLINE reply | On decision | Preferred channel + email |
| Sent to OEM | Yes – RMA number | – | Preferred channel |
| Repaired / replaced | Yes – new serial if swapped | – | Preferred channel |
| Delivered | Yes – confirm YES / NO | On NO | Preferred channel |
| Closed | Yes – rating 1–5 | Rating | Preferred channel |
| SLA at risk | – | Service manager | Google Chat + team email |
| Health alert | Yes | Service desk | Preferred channel + Google Chat |
| Cover expiring in 60 / 30 / 7 days | Yes – renewal offer | On RENEW reply | Preferred channel + email |

## 9. Data model

The serial-numbered **Asset** is the centre of the model; every change writes an **Asset Event** so the history is
never lost. See the entity diagram in [ARCHITECTURE.md](ARCHITECTURE.md#data-model).

**Replacement rule:** when a unit is swapped, the old serial is closed as *Replaced* and the new serial inherits the
remaining warranty and contracts, linked both ways.

## 10. Extended warranty and AMC

1. **Define plans:** name, extended or AMC, months, price, coverage, response SLA.
2. **Sell at point of sale or later:** add the plan as an invoice line; cover is attached to each serial. Extended
   warranty starts the day after the current cover ends; AMC starts on the sale date.
3. **Renewal reminders** at 60 / 30 / 7 days; customer replies RENEW and the team gets a call-back alert.
4. **Cover check on every ticket:** the ticket shows AMC, extended, manufacturer or chargeable automatically.
5. **Contract billing:** contract invoices go out through the same invoicing and CSV export.

## 11. Tech stack

| Layer | Now (MVP) | Later (scale) |
|---|---|---|
| Backend | Python 3 + Flask | Same; split services only if needed |
| Database | SQLite | PostgreSQL |
| Jobs | `flask run-jobs` from cron | Celery / RQ with Redis |
| Web UI | Server-rendered HTML (Jinja) | Add a React portal if customers need logins |
| Mobile | Mobile-friendly pages, partner link | React Native / Flutter technician app |
| OCR | Tesseract (optional) | Cloud OCR for poor photos |
| Hosting | Any Linux VM / Docker in an India region | Managed DB, backups, monitoring |

## 12. Roadmap

```mermaid
timeline
    title First go-live in month 4, full lifecycle by month 10
    Month 1 (Discover) : Requirement workshop with sales, service, accounts : Data audit : Build vs buy : WhatsApp + Telegram access
    Months 2-4 (Foundation) : Customers, products, assets : Warranty engine : Manual invoicing + accounting import : Data migration
    Months 5-7 (Service) : Tickets and RMA : Courier tracking incl. no-API : Notification hub : Technician / delivery links
    Months 8-10 (Customers) : WhatsApp / Telegram bot : Web support form : EW and AMC plans : Renewal and health alerts
    Month 11 onward (Scale) : Reports, failure trends : OEM API links : Multi-branch : PostgreSQL, payment links
```

| Gate | Criteria |
|---|---|
| After Discover | Scope signed off |
| After Foundation | Every sale auto-creates asset + warranty |
| After Service | Every ticket tracked live |
| After Customers | Customers self-serve on chat |

The MVP in this repo already covers most of phases 1–3 in a working form. What remains is mostly production hardening
and the connectors that need your accounts (WhatsApp, Telegram, couriers, Tally).

## 13. Team, effort and success metrics

| Role | Count | When |
|---|---|---|
| Product owner (you or a senior service manager) | 1, part-time | Throughout |
| Business analyst / project manager | 1 | Throughout |
| Backend developers | 2 | From phase 1 |
| Frontend developer | 1 | From phase 1 |
| Mobile developer | 1 | From phase 2 |
| QA tester | 1 | From phase 1 |
| DevOps (part-time or agency) | 0.5 | Setup, then on call |

These are planning estimates to refine after the phase 0 workshop.

**Metrics to track from go-live:** share of sales with serials captured (target 100%), turnaround time per repair,
SLA breach rate, share of tickets where the customer got every update, extended warranty / AMC attach and renewal
rates, repeat-failure rate by model.

## 14. Risks and next steps

| Risk | Mitigation |
|---|---|
| Serials missing or wrong in accounting entries | Scan-to-invoice in the app; *missing serials* screen |
| Tally has no cloud API | CSV now; on-premise connector with offline queue later |
| WhatsApp template rejection or cost | Submit templates early; Telegram / email fallback |
| Courier APIs differ by partner | Aggregator first; partner link + customer confirmation for couriers with no API |
| OEM warranty data not available by API | Manual entry; bulk import |
| Staff keep using old Excel sheets | Migrate historic assets; make the app the only place tickets are created |
| Customer data privacy (India DPDP Act) | Consent for messaging, staff login, data hosted in India, audit log |

**Next steps**

- [ ] Confirm accounting software and version, and whether serials are entered on invoices today
- [ ] List courier partners and monthly shipment volume
- [ ] Collect sample data: 50 recent invoices, 20 repair cases, current tracking sheets
- [ ] Apply for WhatsApp Business Platform access and create the Telegram bot
- [ ] Deploy the MVP on a server with HTTPS and connect the first channel
- [ ] One-day workshop with sales, service and accounts to walk through the MVP

## 15. Selling it: licensing, white-label, installation everywhere

The product is sold to other IT hardware dealers, so it is built as a commercial, rebrandable product:

- **Licences per server installation** - digitally signed keys plus an activation code tied to the dealer's server,
  activated online or offline; editions (Starter, Business, Enterprise), servers / users / branches, expiry or
  perpetual with support end date, white-label option, reseller name, 30-day trial, 15-day grace, server moves,
  revocation. Devices and parts are never counted. Vendor tools: `tools/license_tool.py`, `tools/license_server.py`.
  Details: [LICENSING.md](LICENSING.md).
- **White-label** - each dealer sets name, logo, colours, address, GSTIN, contacts and invoice terms; used on every
  screen, invoice, tracking page, support form, phone icon and customer message.
- **Runs on every OS and device** - single executables for Windows, macOS (Intel + Apple) and Linux (x86 + ARM /
  Raspberry Pi); Docker image for x86 and ARM; install scripts; phones and tablets use it in the browser and can
  install it to the home screen. Details: [INSTALLATION.md](INSTALLATION.md).
- **Online and offline installation** - offline bundle with all packages for every OS, `docker save/load` for image
  transfer, executables copied by USB. Offline sites work fully on the local network; messages are retried when
  internet returns.

```mermaid
flowchart LR
    V[You - vendor<br/>private key, license_tool] -->|licence key| D1[Dealer A<br/>own brand, Business]
    V -->|licence key| D2[Dealer B<br/>white-label, Enterprise]
    V -->|keys via| R[Reseller partner] -->|licence key| D3[Dealer C<br/>Starter]
    D1 --> C1[Their customers<br/>WhatsApp, Telegram, email]
    D2 --> C2[Their customers]
    D3 --> C3[Their customers]
```

**Before selling:** make the repository private and sell compiled downloads, generate your vendor key pair, get an
EULA reviewed by a lawyer, and sign the Windows / macOS executables.

## 16. Serials, parts and small items (added after first build)

- Serials captured once at **goods inward** from the distributor's list, then picked or scanned at sale; photos of
  stickers / boxes / challans read automatically (QR + OCR); live camera scanning; tags for items without readable
  serials; lots for cheap items.
- **Parts inside devices** (HDD, SSD, RAM, GPU, PSU, battery...) with own or inherited warranty; part replacement
  traced with source (stock, maker RMA, purchased, customer) and warranty rule (inherit, fresh, device's).
- **Licensing per server installation** with online/offline activation; devices and parts unlimited.
- Diagrams: [HOW_IT_WORKS.md](HOW_IT_WORKS.md). Pipeline: [CI_CD.md](CI_CD.md).

## 17. Repair routes and the international edition (v1.2)

- **Four repair routes** for every item and part: shop repairs, shop replaces from stock, via the shop to the
  distributor or brand, or the customer goes directly to the brand's service centre while the shop follows up. The
  service centre returns the item to the customer directly or through the shop. Six courier legs, all tracked.
  Customer ticket and vendor RMA linked, both warranties compared, every stage dated.
  See [REPAIR_FLOW.md](REPAIR_FLOW.md).
- **Staff logins with roles** (owner, manager, service, sales, viewer); licence user limit enforced.
- **Country settings**: currency, tax name and rate, tax ID label, phone country code; presets for India, UAE, Saudi
  Arabia, UK, Eurozone, US, Singapore, Australia.

| Phase | What |
| --- | --- |
| Next | Languages for screens and customer messages (English, Hindi, Arabic right-to-left, Spanish, French), per customer |
| Next | Multi-branch and multi-warehouse: stock per location, transfers, branch reports, licence branch limit |
| Next | Tax engines: India GST split (CGST/SGST/IGST) and e-invoicing, EU VAT, US sales tax |
| Later | Live accounting connectors: Tally, Zoho, QuickBooks, Xero, SAP Business One |
| Later | Customer portal with login and payment links; brand warranty look-up by serial; courier partners per country |
| Later | Two-factor login and single sign-on; privacy tools (DPDP, GDPR export / delete); encrypted backups; PostgreSQL and a hosted multi-tenant edition |

Every request from the owner, in clear English, with where it is handled: [REQUIREMENTS.md](REQUIREMENTS.md).

## 18. Market comparison, customer-facing features and reliability (v1.3)

Compared with RepairShopr, RepairDesk, Orderry, warranty / RMA platforms and Indian job-sheet apps
([COMPARISON.md](COMPARISON.md)), then built the gaps that matter most to dealers: customer portal, payments with UPI
and reminders, bench work (assignment, timers, photos, signatures, TV board), reports, data import, low-stock alerts.
Reliability built in: automatic backups with off-site copy and restore, self-check page, error references, staff
feedback. Testing and pilot plan: [TESTING.md](TESTING.md).

Next, in order: purchase orders, live Tally connector, multi-branch, languages, payment-gateway webhooks.

## 19. The owner's three stories, courier follow-up, billing sync, analytics (v1.4)

- Routing by cover: manufacturer warranty → nearest brand service centre (service-centre directory with brands,
  city, PIN); shop warranty / AMC → shop; not covered → estimate, payment link (UPI / Razorpay), then shop.
- OEM can replace a part inside a unit (unit keeps its serial) or the whole unit; parts of an assembled PC go to
  each part's own vendor; the job completes when the last part is back.
- Courier follow-up desk; live updates on every customer leg; docket reminders; engineer + owner alerts.
- Billing-software sync (Tally, Busy, Marg, Vyapar, Zoho, QuickBooks, Excel) by upload or sync folder.
- Analytics charts, renewals pipeline, one-file Excel export; service history per asset.
- Cross-browser tests (Chromium, Firefox, WebKit × phone, tablet, laptop) and story screenshots in CI.

Next: purchase orders to distributors, live Tally connector (XML over HTTP), multi-branch, languages (Hindi,
Marathi, Arabic), WhatsApp template approval kit, native courier APIs (Delhivery, Blue Dart, DTDC, India Post).

## What is built today

See the [README](../README.md) for the feature list and screenshots. Working: manual + imported invoicing with
automatic assets and warranty; extended warranty / AMC; tickets with full status workflow, quotes and replacement;
omnichannel intake bot (WhatsApp, Telegram, email, Google Chat, web form, generic API); notification hub with
per-channel log; courier tracking with auto-detect, receipt OCR, aggregator APIs, partner link, customer confirmation
and stuck / not-found / delayed alerts; health API with auto tickets; warranty reminders; SLA alerts; signed licence
keys with editions and trial; white-label branding; installers for every OS (online and offline), Docker, release
builds, and an installable phone/tablet app.

Since v1.2: four repair routes with vendor RMAs on both sides, staff logins with roles, country settings.
**Next:** see section 17.
