# Selling the software: licensing, editions and white-label

This guide is for **you as the vendor**: how licences work, how to issue and activate them, how dealers rebrand the
software, and what to decide before selling.

> This is product design, not legal advice. Have a lawyer review the licence agreement (EULA) and your terms
> before you sell.

## The right model: licence the server, not the devices

A dealer tracks thousands of things: laptops, the RAM and disks inside them, mice, cables, spare stock. If the licence
counted devices, every RAM stick or tagged mouse would use up the licence. Dealers would stop recording parts to save
money, which defeats the purpose of the product.

So **one licence = the right to run the software on one server installation** (plus staff users, branches and an
edition's features). Everything tracked inside it is unlimited.

| What you sell | Why |
|---|---|
| **Per server installation** (activated to that machine) | Matches how the dealer installs it (one office server, or one cloud VM); easy to enforce offline |
| Edition: Starter / Business / Enterprise | Features (Telegram, health monitoring, API, white-label...) |
| Staff users and branches | Grows with the dealer's business, not with their stock |
| Extra servers as add-ons | Standby / backup server, a separate branch server |
| Support and updates period | Yearly renewal income even on perpetual licences |
| **Never counted:** devices, parts, stock, customers, tickets | So dealers record everything |

## How a licence gets onto a server

```mermaid
sequenceDiagram
    autonumber
    actor V as You (vendor)
    participant T as license_tool.py / licence server
    actor D as Dealer
    participant S as Dealer's server
    V->>T: keygen once - private key stays with you
    T-->>V: public key ships inside the software
    D->>S: installs - 30-day trial
    D->>V: buys Business, 1 server
    V->>T: issue --licensee "Sharma IT" --edition business --servers 1
    T-->>V: licence key HWT1...
    V->>D: sends key (email / WhatsApp)
    D->>S: Licence page - paste key
    alt server has internet and you run the licence server
        S->>T: key + this server's ID
        T->>T: servers used < servers bought?
        T-->>S: activation code HWA1... (automatic)
    else offline server
        S-->>D: shows request code HWR1...
        D->>V: sends request code
        V->>T: activate HWR1...
        T-->>V: activation code HWA1...
        V->>D: sends activation code
        D->>S: pastes activation code
    end
    S->>S: checks both signatures with the public key - no internet needed
```

- **Licence key** (`HWT1...`) says who bought what: edition, number of servers, users, branches, expiry, support end,
  white-label, reseller. It is digitally signed, so changing anything in it breaks it.
- **Activation code** (`HWA1...`) ties that licence to **one server's ID**. Copying the database or the key to
  another machine does not work without a new activation.
- The vendor side counts activations per licence and refuses when all bought servers are in use.
- After entering a key the dealer has **14 days** to activate, so an offline site is never stuck waiting.

## Moving to a new server (hardware change, cloud move)

1. On the old server: Licence page → *Move licence to another server* (frees the slot online), or tell the vendor.
2. Vendor (offline): `python tools/license_tool.py reset <LICENCE-ID>`.
3. On the new server: paste the key and activate (online or with a request code).

## What happens in each state

| State | When | What works |
|---|---|---|
| Trial | First 30 days without a key | Everything except removing "Powered by" |
| Activation pending | Key entered, not yet activated (up to 14 days) | Everything |
| Licensed | Valid key + activation for this server | Edition's features |
| Grace | Up to 15 days after expiry | Everything, with a renewal banner |
| Expired / not activated / trial ended / invalid / revoked | | All data visible; **tickets, repairs, part replacements, deliveries and customer messages keep working**; new sales invoices and new stock are blocked |

Service to the dealer's customers is never cut off. Only new sales entry stops, which keeps the pressure to renew
without hurting end customers.

## Editions (starting point - change in `app/licensing.py`)

| Edition | Servers | Staff users | Branches | Includes |
|---|---|---|---|---|
| Starter | 1 | 3 | 1 | Invoicing, assets and parts, stock, warranty, tickets, courier tracking, WhatsApp, email, web form |
| Business | 1 | 15 | 3 | Starter + Telegram, Google Chat, health monitoring, AMC, API, tracking API |
| Enterprise | 2 | Unlimited | Unlimited | Everything, including white-label |
| Add-ons | +1 server, white-label | | | |

Prices are yours to set. Common models in India: yearly subscription per server; or a one-time (perpetual) licence
plus yearly support/updates (`--perpetual --support-years 1`). The staff-user and branch limits are carried in every
key and will be enforced when individual staff logins and branches are added (next on the roadmap).

## Vendor commands

```bash
# once, on YOUR computer
python tools/license_tool.py keygen
git add app/license_public_key.txt && git commit -m "Vendor public key"

# each sale
python tools/license_tool.py issue --licensee "Sharma IT Solutions" --email owner@sharmait.in --edition business --years 1
python tools/license_tool.py issue --licensee "Big Corp" --edition enterprise --perpetual --support-years 1 \
    --servers 3 --white-label --reseller "Pune Partner"

# offline activation (dealer sends you the HWR1... request code)
python tools/license_tool.py activate HWR1....

python tools/license_tool.py list              # licences and the servers each is activated on
python tools/license_tool.py reset <LICENCE-ID>  # dealer moved to a new server
python tools/license_tool.py verify <KEY or ACTIVATION>
```

### Optional: online licence server

`tools/license_server.py` lets dealer servers activate themselves, frees slots when they move, and lets you revoke a
licence. Run it on your own server behind HTTPS (e.g. `https://licence.yourcompany.in`), set
`LICENSE_ADMIN_PASSWORD`, and set `LICENSE_SERVER_URL` in the dealer builds. `/admin` lists licences and servers
with *Reset servers* and *Revoke* buttons. It shares the ledger with `license_tool.py`, so online and offline
activations count together.

**Protect the private key** (`~/.hwtrack-vendor/private_key.pem`): back it up offline. Anyone with it can create
licences; if you lose it you cannot issue renewals for existing installations without shipping a new public key.

## White-label (rebranding for each dealer)

Each dealer sets on the **Branding** page: business name, app name shown to staff, logo, colours, address, GSTIN,
phone, email, website and invoice terms. These appear on every screen, invoice, label, tracking page, support form,
phone home-screen icon and customer message. With a white-label licence, "Powered by HW Lifecycle Tracker" disappears.

## Before you sell - checklist

- [ ] **Make the repository private.** Anyone can read and copy public code, and could remove the licence check. A
      licence agreement makes that illegal but does not prevent it. Sell compiled downloads (executables / Docker
      image) and keep the source private.
- [ ] Generate your vendor key pair; commit only the public key.
- [ ] Write an EULA / terms of sale (licence per server, support, data ownership, liability, refunds) with a lawyer.
- [ ] Sign the Windows and macOS executables so they install without security warnings.
- [ ] Decide support terms: update period, response times, installation help, server moves allowed per year.
- [ ] Data protection: dealers store their customers' personal data on their own server; under India's DPDP Act the
      dealer is responsible for it, and you provide the tool.
