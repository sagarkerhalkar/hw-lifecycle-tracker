# Selling the software: licensing, editions and white-label

This guide is for **you as the vendor**. It explains how licence keys work, how to issue them, how dealers rebrand
the software, and what to decide before selling.

> This is product design, not legal advice. Have a lawyer review the licence agreement (EULA) and your terms
> before you sell.

## How licence keys work

```mermaid
sequenceDiagram
    autonumber
    actor V as You (vendor)
    participant T as tools/license_tool.py
    actor B as Buyer (dealer)
    participant A as Buyer's installation
    V->>T: keygen (once) - private key stays on your PC
    T-->>V: public key -> app/license_public_key.txt (ships with the software)
    B->>A: installs, 30-day trial starts
    B->>V: pays, sends Machine ID (optional, from Licence page)
    V->>T: issue --licensee --edition --years [--machine] [--white-label]
    T-->>V: licence key (text)
    V->>B: key by email / WhatsApp
    B->>A: pastes key on Licence page
    A->>A: verifies signature with public key - no internet needed
    opt vendor licence server configured
        A->>V: occasional check: revoked? (keeps working if offline)
    end
```

- Keys are **digitally signed (Ed25519)**. Changing anything in a key (edition, limits, dates) breaks the signature,
  so buyers cannot upgrade themselves.
- Verification happens **on the buyer's computer**, so offline sites work.
- A key can contain: licensee, email, edition, asset limit, staff-user limit, expiry (or perpetual), support/updates
  end date, white-label option, reseller name, and an optional **machine ID** to tie it to one computer.

## What happens in each state

| State | When | What works |
|---|---|---|
| Trial | First 30 days without a key | Everything except removing "Powered by" |
| Licensed | Valid key | Edition's features and limits |
| Grace | Up to 15 days after expiry | Everything, with a renewal banner |
| Expired / trial ended / invalid / revoked | After grace, wrong machine, tampered or revoked key | All existing data can be viewed; open tickets, deliveries and customer messages keep working; **new sales invoices and new assets are blocked** until a key is entered |

Service to the dealer's customers is never cut off; only new sales entry stops. That keeps pressure to renew without
hurting end customers.

## Editions (starting point - change in `app/licensing.py`)

| Edition | Assets | Staff users | Includes |
|---|---|---|---|
| Starter | 500 | 3 | Invoicing, assets, warranty, tickets, courier tracking, WhatsApp, email, web form |
| Business | 5,000 | 15 | Starter + Telegram, Google Chat, health monitoring, AMC, API, tracking API |
| Enterprise | Unlimited | Unlimited | Everything, including white-label |
| White-label add-on | - | - | Remove "Powered by" on any edition |

The asset limit is enforced now. The staff-user limit is carried in every key and will be enforced when individual
staff logins with roles are added (next on the roadmap); today each installation has one admin login.

Prices are yours to set. Common models for this kind of product in India: yearly subscription per branch, a one-time
(perpetual) licence plus yearly support/updates, or per-asset pricing for large customers. The key format supports all
three (`--years`, `--perpetual --support-years`, `--assets`).

## Issuing keys

```bash
# once, on YOUR computer (not the buyer's)
python tools/license_tool.py keygen
git add app/license_public_key.txt && git commit -m "Vendor public key"

# for each sale
python tools/license_tool.py issue --licensee "Sharma IT Solutions" --email owner@sharmait.in \
    --edition business --years 1
python tools/license_tool.py issue --licensee "Big Corp" --edition enterprise --perpetual --support-years 1 \
    --machine 3F9A12C4D5E6F708 --white-label --reseller "Pune Partner"
python tools/license_tool.py verify <KEY>
```

**Protect the private key** (`~/.hwtrack-vendor/private_key.pem`): back it up offline. Anyone with it can create
keys; if you lose it you cannot issue renewals for existing installations without shipping a new public key.

## White-label (rebranding for each dealer)

Each dealer sets on the **Branding** page:

- Business name, app name shown to staff, tagline
- Logo (shown on screens, invoices, support form, tracking page, phone home-screen icon)
- Main and sidebar colours
- Address, GSTIN, phone, email, website, invoice footer / terms

The name is used in every WhatsApp / Telegram / email message to their customers. With a white-label licence the
"Powered by HW Lifecycle Tracker" line disappears. For full white-label resale (a partner selling it under their own
product name), issue Enterprise or white-label keys with `--reseller`, and provide them builds with their own icon.

## Before you sell - checklist

- [ ] **Make the repository private.** It is public now; anyone can read and copy public code, and could remove the
      licence check. A licence agreement makes that illegal but does not prevent it. Sell compiled downloads (the
      executables / Docker image), keep the source private, and consider code obfuscation for the licence module.
- [ ] Generate your vendor key pair and commit only the public key.
- [ ] Write an EULA / terms of sale (licence scope, support, data ownership, liability, refunds) with a lawyer.
- [ ] Sign the Windows and macOS executables so they install without security warnings.
- [ ] Decide support terms: updates for how long, response times, installation help.
- [ ] Data protection: dealers store their customers' personal data; document that it stays on the dealer's server
      (India DPDP Act responsibilities sit with the dealer as data fiduciary; you provide the tool).
- [ ] Optional: a small licence server (one endpoint returning `{"revoked": false}`) for revocation and usage stats.
