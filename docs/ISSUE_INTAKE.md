# How issues come in from WhatsApp, Telegram, email and everything else

Customers should be able to report a problem wherever they already are. Every channel feeds **one inbox and one bot**,
so the service desk sees a single list and the customer gets the same answers everywhere.

## The channels

| Channel | How the message reaches the app | Setup | Reply goes back on |
|---|---|---|---|
| **WhatsApp** | Meta calls `POST /webhooks/whatsapp` for every message, photo, button tap or location | WhatsApp Business Platform (Cloud API) app: phone number ID + token, webhook URL + verify token, subscribe to `messages` | WhatsApp |
| **Telegram** | Telegram calls `POST /webhooks/telegram` | Create a bot with @BotFather, set `TELEGRAM_BOT_TOKEN`, call `setWebhook` with `secret_token` | Telegram |
| **Email** | Either the app reads the support mailbox over IMAP every few minutes, or your mail provider's inbound-parse posts to `/webhooks/email` | `IMAP_HOST/USER/PASSWORD`, or SendGrid / Mailgun / Postmark inbound parse | Email |
| **Google Chat** | A Chat app sends events to `/webhooks/google-chat`; the bot answers in the same request | Google Cloud project → Chat API → HTTP endpoint | Google Chat |
| **Web form** | Customer fills `/support` (link from your website, invoice footer or QR sticker) | Nothing - it is built in | Shown on the page + WhatsApp/email |
| **Health agent** | Device reports a failing disk / battery / overheating to `POST /api/health` | Script or RMM job with the API key | Customer's preferred channel |
| **Anything else** | SMS gateway, IVR, Instagram / Facebook Messenger connector, a chatbot platform: post to `POST /api/messages` `{channel, address, text}` | API key | Logged; add a `channels/<name>.py` sender to reply natively |
| **Walk-in / phone call** | Staff use *New ticket* (serial number fills the customer and checks cover) | - | Customer's preferred channel |

## What the bot does with each message

```mermaid
flowchart TD
    M[Message arrives<br/>any channel] --> DUP{Seen this<br/>message id?}
    DUP -->|yes - webhook retry| STOP[Ignore]
    DUP -->|no| WHO[Find the customer<br/>by phone, chat id or email]
    WHO --> LOG[Save in the shared inbox]
    LOG --> CONV{Waiting for an<br/>answer from them?}
    CONV -->|which device / serial| PICK[Use their answer:<br/>number from list or serial]
    CONV -->|delivery YES / NO| DEL[Close ticket or<br/>escalate to courier]
    CONV -->|rating 1-5| RATE[Save feedback]
    CONV -->|no| INT{What do they want?}
    INT -->|hi / menu| MENU[Show options]
    INT -->|STATUS or ticket no.| ST[Reply with live status<br/>+ courier tracking link]
    INT -->|APPROVE / DECLINE TKT-..| APP[Record decision,<br/>move ticket, alert team]
    INT -->|WARRANTY serial| WAR[Reply with cover dates]
    INT -->|RENEW| REN[Call-back alert to sales]
    INT -->|describes a problem| ISS{Which device?}
    ISS -->|serial in message| OPEN
    ISS -->|customer has one device| OPEN
    ISS -->|several devices| ASK[Ask: reply 1, 2, 3...] --> PICK
    ISS -->|no devices / unknown sender| ASK2[Ask for the serial,<br/>or SKIP] --> PICK
    PICK --> OPEN{Open ticket for<br/>this device already?}
    OPEN -->|yes| ADD[Add message to it,<br/>tell customer]
    OPEN -->|no| NEW[Create ticket, check cover,<br/>reply with number,<br/>alert service team]
```

## Example conversations

**Known customer, serial in the message (WhatsApp)**

> **Customer:** Laptop DL5440A2 not charging since morning
> **Bot:** Ticket TKT-00001 created for Dell Latitude 5440 (DL5440A2). Issue: Laptop DL5440A2 not charging since
> morning. Cover: Manufacturer warranty. We will share pickup details shortly. Send STATUS TKT-00001 for an update any
> time.

**Customer with several devices, no serial**

> **Customer:** my laptop is not working
> **Bot:** Which device has the problem? Reply with the number:
> 1. Dell Latitude 5440 (DL5440A1)
> 2. Dell Latitude 5440 (DL5440A2)
>
> **Customer:** 2
> **Bot:** Ticket TKT-00004 created for Dell Latitude 5440 (DL5440A2) ...

**Quote approval**

> **Bot:** Ticket TKT-00002: this repair is not under cover. Estimate ₹4,130.00 incl. GST. Reply APPROVE TKT-00002 to
> go ahead or DECLINE TKT-00002 to get it back unrepaired.
> **Customer:** APPROVE TKT-00002
> *(ticket moves to Approved, service team is alerted, customer gets the status message)*

**Delivery confirmation**

> **Bot:** Ticket TKT-00001: delivered. Reply YES if you have received it, or NO if not.
> **Customer:** no
> **Bot:** Sorry about that. We have escalated it with the courier and will update you today.
> *(Google Chat alert to the team: "Customer says NOT received ...")*

## Matching people across channels

- Every customer has a list of **channel identities** (WhatsApp number, Telegram chat id, email, Google Chat email).
  Phone numbers are normalised, so `+91 98765 43210`, `098765 43210` and `9876543210` match.
- On Telegram, a customer can tap *Share phone number*; the bot links that chat to the customer with that number.
- A sender the system does not know becomes an **unverified customer**, the team gets an alert, and staff can link the
  sender to the right company from the Inbox with one click. The bot never reveals another customer's tickets.
- If an unknown sender quotes a serial you sold to a company (an employee's personal phone, for example), the ticket
  is opened on that company's device and the team is asked to verify.

## Staff side

- **Inbox** shows every message in and out, the intent the bot detected, and a *needs a human* badge where it could not
  help. It also has a simulator, so you can test the bot before any channel is connected.
- **Ticket page** shows the whole conversation next to the status history. *Reply to customer* sends on the channel
  the customer last used.
- **Notification log** shows every message sent, the channel, and whether it was delivered, failed or a dry run.

## Adding a new channel later

1. Create `app/channels/<name>.py` with `send(recipient, body, subject=None)` returning `("sent" | "failed" |
   "dry_run", error)`, and a parser that returns the normalised message dict.
2. Add a webhook route in `app/web/webhooks.py` that calls `intake.process()` for each parsed message.
3. Register the sender in `notify._sender()`.

Until then, any system can post to `/api/messages` and its messages go through the same bot and inbox.
