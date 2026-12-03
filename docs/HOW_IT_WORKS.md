# How the app works

This page explains, with diagrams, how hardware enters the system, how serial numbers are captured with the least
effort, how parts inside a PC (disk, RAM, GPU...) and small accessories are traced through repairs and
replacements, and how warranty is decided.

## 1. The whole flow at a glance

```mermaid
flowchart LR
    subgraph IN["Ways in"]
        D[Distributor delivery<br/>serial list / carton label]
        S[Sale<br/>invoice in the app,<br/>Tally, Busy or Zoho]
        M[Customer message<br/>WhatsApp, Telegram, email,<br/>Google Chat, web form]
        H[Health agent<br/>disk, battery, temperature]
    end
    subgraph CORE["One record per serial"]
        ST[(Stock<br/>serials received,<br/>not yet sold)]
        AS[(Devices and their parts<br/>owner, warranty, history)]
    end
    subgraph SVC["Service"]
        TK[Ticket<br/>cover check, quote, RMA]
        SH[Courier pickup / return<br/>tracked by AWB]
        PR[Part replaced<br/>old out, new in, warranty]
    end
    subgraph OUT["Ways out"]
        N[Customer + team updates<br/>WhatsApp, Telegram, email, Google Chat]
        A[Invoices and CSV<br/>back to accounting]
        R[Renewal reminders<br/>extended warranty / AMC]
    end
    D --> ST
    S -->|serial scanned or picked| ST
    ST -->|sold: warranty starts| AS
    S -->|serial on invoice / photo / tag| AS
    M --> TK
    H --> TK
    AS --> TK
    TK --> SH
    TK --> PR
    PR --> AS
    TK --> N
    SH --> N
    TK -->|chargeable repair| A
    S --> A
    AS --> R
    R --> N
```

## 2. Adding hardware with an invoice

Every sale line becomes tracked items. What happens depends on whether the serials are known and how the product is
tracked (set once per product on the **Products** page).

```mermaid
flowchart TD
    L[Invoice line<br/>made in the app or imported] --> Q{Serials on<br/>the line?}
    Q -->|yes| C{Count matches qty?}
    C -->|no| ERR[Rejected: fix the count]
    C -->|yes| K{Serial already<br/>received in stock?}
    K -->|yes| SELL[Move from stock to customer]
    K -->|no| NEW[Create the item]
    Q -->|no| T{How is the product tracked?}
    T -->|quantity<br/>cables, adapters, toner| LOT[One lot record<br/>for the whole qty]
    T -->|tag<br/>mouse, keyboard, charger| TAG[Our own tags AT-000123<br/>print barcode + QR labels]
    T -->|serial<br/>laptop, disk, RAM, GPU| CAP{Capture now}
    CAP -->|pick from stock| SELL
    CAP -->|scanner / phone camera| NEW
    CAP -->|photo or PDF of sticker,<br/>box, challan| READ[App reads QR and text,<br/>staff tap to confirm] --> NEW
    CAP -->|not now| MISS[Sold without serial numbers list<br/>fill in later]
    SELL --> W[Warranty starts on invoice date]
    NEW --> W
    TAG --> W
    LOT --> W
    W --> P{Parts listed or<br/>'fitted inside' serial?}
    P -->|yes| PARTS[Parts linked to the device<br/>each with its own warranty or the device's]
    P -->|no| DONE
    PARTS --> DONE[Customer gets warranty details<br/>on WhatsApp / email]
```

## 3. Getting serial numbers in without the pain

Typing serials is slow and error-prone. The app gives you several ways to capture them, starting with the least
effort, so typing is the last resort:

| # | When | How | Effort |
|---|---|---|---|
| 1 | **Goods inward** (stock arrives) | Import the distributor's serial list (Excel / CSV - Redington, Ingram and most distributors send one with the invoice). One file = every unit. | Lowest - once per delivery |
| 2 | Goods inward without a list | Photo of the carton label / packing list; or a USB / Bluetooth barcode scanner straight into the box; or the phone camera (Chrome scans barcodes live) | One beep per unit |
| 3 | **At sale** | Pick from stock (oldest first) or scan the unit as it leaves | Seconds |
| 4 | Invoice has no serials (synced from Tally) | Appears in *Sold without serial numbers*; scan or photo there | Same as above, later |
| 5 | Items with no readable serial | Product tracked by **tag**: app issues AT-000123 and prints labels | Stick a label |
| 6 | Cheap items | Product tracked by **quantity**: no per-unit serials at all; claims go by invoice | Zero |
| 7 | **Parts inside a PC** never recorded | Captured the first time that part comes for repair (old serial typed or photographed on the ticket) | Only when needed |

```mermaid
flowchart LR
    DIST[Distributor<br/>serial list file] -->|import once| STOCK[(Stock)]
    BOX[Carton / sticker] -->|photo, scanner, camera| STOCK
    STOCK -->|pick or scan at sale| SOLD[(Customer's device)]
    SOLD -->|first repair of a part| PART[Part serial captured<br/>on the ticket]
```

**Reading photos:** the server reads QR codes and the printed text (OCR) on stickers, boxes, invoices and delivery
challans, ranks what looks like a serial (labels such as `S/N`, `Serial No`, `Service Tag`, `IMEI` first; known
patterns for HP, Lenovo, Dell, Seagate, WD, Samsung), and ignores part numbers, model numbers, MAC addresses and
product barcodes (EAN/UPC are the same on every unit). Serials already in the system are flagged so nobody creates a
duplicate. Staff confirm with one tap.

## 4. Parts inside a device

A PC is a device; its disk, RAM, GPU, PSU, battery are **parts linked to it**. Each part can have its own warranty
(e.g. a 5-year SSD in a 1-year PC) or simply be covered by the device.

```mermaid
flowchart TD
    PC["PC PCR7-0001<br/>Custom Ryzen 7 · warranty 1 year"]
    PC --> SSD["SSD S6B2NJ0R123456<br/>own warranty 5 years"]
    PC --> R1["RAM KF556C40-A1<br/>covered by the PC"]
    PC --> R2["RAM KF556C40-A2<br/>covered by the PC"]
    PC --> GPU["GPU 1324567890123<br/>own warranty 3 years"]
    PC --> PSU["PSU CV650-998877<br/>own warranty 3 years"]
    PC --> HDD2["HDD ZA9999NEW1<br/>fitted on ticket TKT-00004<br/>inherited remaining warranty"]
    HDD1["HDD ZA1234XY<br/>removed - replaced"] -. replaced by .-> HDD2
    CUST["Customer: Rohan Gaming Studio"] --> PC
    CUST --> KB1["Keyboard AT-000001<br/>our tag"]
    CUST --> KB2["Keyboard AT-000002<br/>our tag"]
    CUST --> LOT["5 x HDMI cable<br/>one lot, by invoice"]
```

Ways to record parts:

- **At sale** - on the invoice line for a custom-built PC, list parts as
  `ssd, Samsung 980 1TB, S6B2NJ0R123456, 60` (type, brand model, serial, own warranty months; 0 = covered by the PC);
  or sell a part on its own line with *Fitted inside device: PC serial* (also a column `parent_serial` in CSV import).
- **On the device page** - *Record a part*, with scan / photo.
- **At first repair** - on the ticket, type or photograph the old part's serial; it is recorded and then replaced.

## 5. A part comes for replacement (disk, RAM, GPU...)

```mermaid
sequenceDiagram
    autonumber
    actor C as Customer
    participant Bot as WhatsApp bot
    participant T as Ticket
    participant S as Stock
    participant D as Device PCR7-0001
    participant N as Notifications
    C->>Bot: "PCR7-0001 hard disk clicking"
    Bot->>T: open ticket on the PC (cover checked)
    T->>T: received, diagnosed: HDD ZA1234XY failing
    Note over T: Replace a part: old ZA1234XY, new ZA9999NEW1,<br/>from stock, warranty = inherit
    T->>S: take ZA9999NEW1 out of stock
    S->>D: fitted inside the PC
    T->>D: ZA1234XY marked replaced (or "with supplier" if sent on RMA)
    T->>D: new disk gets the old disk's remaining warranty
    T->>D: part replacement logged: out, in, source, warranty, ticket
    T->>N: customer told the new part serial
```

**Warranty for the new part - pick one:**

| Choice | Use when | Result |
|---|---|---|
| Same as the old part (*inherit*) | Free replacement under warranty | New part covered until the old part's warranty would have ended |
| Fresh warranty (*months*) | Customer paid for the part | New cover from today, e.g. 6 or 36 months |
| Covered by the device (*parent*) | Part has no separate warranty | Follows the PC's warranty |

**Where the new part comes from:** our stock (serial already received), the maker's / distributor's RMA (old part
status becomes *with supplier*), bought for this job, or supplied by the customer.

## 6. Small items: serial, tag or quantity?

```mermaid
flowchart TD
    I[New product] --> V{Worth tracking<br/>each unit?}
    V -->|no - cable, adapter, toner, pendrive| QTY[quantity<br/>one lot per invoice line;<br/>claim by invoice number]
    V -->|yes| R{Maker's serial easy<br/>to read and unique?}
    R -->|yes - laptop, disk, RAM, GPU, monitor| SER[serial<br/>scan / photo / stock]
    R -->|no - mouse, keyboard, headset, charger| TG[tag<br/>we print AT-xxxxxx labels<br/>barcode + QR]
```

The default follows the category (shown on the Products page) and can be changed per product at any time.

## 7. How warranty is decided on a ticket

```mermaid
flowchart TD
    A[Item on the ticket] --> O{Own cover active today?<br/>AMC > extended > maker > part > dealer}
    O -->|yes| USE[That cover]
    O -->|no| F{Is it a part fitted<br/>inside a device?}
    F -->|yes| PD[Use the device's cover]
    F -->|no| CH[Chargeable - quote and approval]
```

So RAM inside a PC under warranty is covered; a 5-year SSD stays covered after the PC's 1-year warranty ends; and a
part with no cover of its own in an out-of-warranty PC is chargeable.
