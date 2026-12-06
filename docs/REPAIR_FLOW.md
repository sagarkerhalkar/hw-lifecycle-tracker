# Repair and replacement: customer side and vendor side

Every faulty item is tracked on two linked records:

- the **customer ticket**: what we promised the customer
- the **vendor RMA**: what the distributor or brand service centre promised us

This works for any item or part: RAM, SSD, HDD, GPU, CPU, motherboard, PSU, battery, display, keyboard, monitor, printer, UPS, laptop or desktop. Both records carry a date for every stage, and both warranties are compared side by side. Every courier leg is tracked, including couriers with no API (AWB or receipt photo).

## Map: the three stories

Who covers the item decides where it goes. Each story below is played step by step with pictures in
[stories/STORIES.md](stories/STORIES.md).

```mermaid
flowchart TD
    S[Sale recorded: serials, warranty, who gives it<br/>OEM for brand items, shop for assembled PCs] --> C[Complaint on WhatsApp / Telegram / any channel]
    C --> W{Cover today?}
    W -- Manufacturer warranty --> O[Bot gives the NEAREST brand service centre<br/>by PIN code / city]
    W -- Shop warranty or AMC --> SH[Bot gives the shop address]
    W -- Not covered --> Q[Estimate + payment link<br/>UPI / Razorpay, confirmed by itself]
    Q --> SH
    O --> D1[Customer sends DOCKET no. OEM<br/>courier tracked live, OEM case opened]
    SH --> D2[Customer sends DOCKET no.<br/>courier tracked live]
    D1 --> AO[Delivered at OEM: customer, engineer, owner told]
    D2 --> AS[Delivered at shop: customer, engineer, owner told]
    AO --> OD{OEM on its own page}
    OD -- Part replaced --> P1[e.g. RAM: unit keeps serial and warranty]
    OD -- Unit replaced --> P2[new serial + warranty rule]
    OD -- Repaired --> P3[same serial]
    AS --> SD{Engineer decides per part}
    SD -- Shop can fix --> P4[repair / replace in-house, parts from stock]
    SD -- Needs a vendor --> V[Part to ITS vendor: HDD to HDD vendor,<br/>SMPS to SMPS vendor - tracked both ways]
    V --> P5[Job done when the LAST part is back]
    P1 & P2 & P3 --> B1[OEM couriers it back - tracked live]
    P4 & P5 --> B2[Shop couriers it back - tracked live]
    B1 & B2 --> E[Delivered: customer confirms; engineer and owner told<br/>warranty status, costing, service history updated]
```

| Story | Item | Cover | Goes to | Outcome recorded |
| --- | --- | --- | --- | --- |
| 1 Sagar | Dell laptop | Manufacturer | Nearest Dell centre (Pune), customer couriers directly | RAM replaced inside (laptop serial unchanged), or whole laptop replaced (new serial, warranty carried over) |
| 2 Sagar | Samsung SSD | Ended | Shop, after estimate and payment | Data recovered, repaired or replaced; payment, cost and margin on the ticket |
| 3 Ravi | Assembled PC | Shop warranty | Shop; HDD to the HDD vendor, SMPS to the SMPS vendor | Parts replaced or repaired, new part serials inside the PC, job done when all parts are back |
| 3 Ravi | LG monitor | Manufacturer | Nearest LG centre (Mumbai) | As story 1 |

## The shop's own flow: the customer couriers the item and sends the docket number

This is the main flow. The four routes below are what the shop can choose after the item arrives.

```mermaid
sequenceDiagram
    participant Cu as Customer
    participant App as App (WhatsApp bot + tracking)
    participant Sh as Shop (engineer + owner)
    participant OEM as OEM service centre
    Note over Cu,Sh: Sale: serial and warranty recorded (assembled CPU: every part's serial too)
    Cu->>App: Complaint on WhatsApp / Telegram (serial or choose device)
    App-->>Cu: Ticket TKT, warranty status, where to courier it, "send DOCKET <no>"
    alt Assembled CPU, or any item to the shop
        Cu->>App: DOCKET 1234567890
        App-->>Sh: Customer sent it, docket tracked (engineer + owner)
        App->>App: Track courier automatically
        App-->>Cu: Delivered at the shop
        App-->>Sh: Delivered at the shop (engineer + owner)
        Sh->>Sh: Repair (same serial) or replace (new serial + warranty rule)
    else Brand laptop sent directly to the OEM
        Cu->>App: DOCKET 1234567890 OEM
        App->>OEM: RMA opened (route direct), docket tracked
        App-->>Cu: Delivered to the OEM
        App-->>Sh: Delivered to the OEM (engineer + owner)
        OEM->>App: On their page: repaired / replaced (new serial, warranty), charge if any
    end
    App-->>Cu: Repaired or replaced, warranty status, cost if not covered (estimate, approval)
    Sh->>Cu: Courier back (or OEM ships back): docket tracked
    App-->>Cu: Delivered - confirm YES / NO, warranty status
    App-->>Sh: Delivered back to the customer (engineer + owner)
    Note over Sh: Ticket shows cover, our cost, invoiced, paid, margin
```

| Step | What the customer sends / sees | What the shop sees | In the app |
| --- | --- | --- | --- |
| Complaint | Ticket number, warranty status, where to courier it, how to send the docket | New ticket | Inbox, Tickets |
| Sent to shop | `DOCKET 1234567890` → "We are tracking it" | Alert to the assigned engineer and the owner | Shipment (customer → shop) |
| Sent to OEM (brand items only) | `DOCKET 1234567890 OEM` → "We are tracking it to Dell Service Centre" | Alert; vendor RMA opened by itself (route 4) | Vendor RMA, shipment (customer → OEM) |
| Delivered | "Received at our shop" or "Delivered to Dell" | Alert to engineer and owner | Ticket *Received* / RMA *Received by vendor* |
| Decision | Repaired (same serial) or replaced (new serial) with its warranty | Shop: ticket status; OEM: their own page | Warranty rule: carry over / N months / longer / none |
| Not covered | Estimate → APPROVE / DECLINE → invoice → pay by UPI | Costing panel: cost, invoiced, paid, margin | Ticket → Warranty & costing |
| Back to customer | Docket and live tracking; "Delivered - confirm" | Alert to engineer and owner when delivered | Shipment (shop → customer, or OEM → customer) |

**Warranty after a replacement** is chosen each time: the remaining warranty carries over; a new warranty of N
months; whichever is longer; or not covered (out-of-warranty replacement). AMC contracts move to the new unit.

## The four routes

```mermaid
flowchart TD
    A[Issue reported - any item or part<br/>WhatsApp, Telegram, email, phone, walk-in, health alert] --> B{Where is it fixed?}
    B --> R1[1 Shop repairs<br/>our engineer, parts from stock]
    B --> R2[2 Shop replaces<br/>unit or part from stock<br/>faulty one on an advance-replacement RMA]
    B --> R3[3 Via shop to vendor<br/>distributor or brand; we ship both ways]
    B --> R4[4 Direct to service centre<br/>customer goes or ships; we follow up]
    R1 --> S[Shop returns it to the customer<br/>courier or hand-over, AWB tracked]
    R2 --> S
    R3 --> S
    R4 --> C[Centre returns it<br/>to the customer directly, or via our shop]
    S --> Z[Delivered, confirmed by the customer, closed<br/>both records dated]
    C --> Z
```

| Route | When | How to do it in the app |
| --- | --- | --- |
| 1 Shop repairs | Our engineer can fix it | Ticket: Received, Diagnosed, Repaired. Parts used go through *Replace a part*. Add a service invoice if it is chargeable. |
| 2 Shop replaces | Faulty item and we have stock | Ticket: *Send to vendor (RMA)* with **How = Advance replacement** and the stock serial. The customer is served now; whatever the vendor returns refills stock. |
| 3 Via shop to vendor | Vendor or brand warranty, no stock, or specialist repair | Ticket: *Send to vendor (RMA)* with **Route = Via our shop**. Add the AWB to the vendor and the AWB back. |
| 4 Direct to service centre | Brand items with an authorised service network, or the customer prefers it | Ticket: *Send to vendor (RMA)* with **Route = Customer goes directly**. The customer gets the centre's address and case number. Record the customer's AWB, or *handed over in person*. The centre ships back to the customer (default) or to our shop. |

## The six tracked delivery legs

```mermaid
flowchart LR
    C[Customer] -- 1 pickup or drop-in --> S[Our shop]
    S -- 2 return to customer --> C
    S -- 3 to vendor RMA --> V[Service centre<br/>distributor or brand]
    V -- 4 back from vendor --> S
    C -- 5 direct to service centre --> V
    V -- 6 direct return to customer --> C
```

| Leg | Shipment direction in the app | Effect when the courier marks it delivered |
| --- | --- | --- |
| 1 | `pickup` | Ticket moves to *Received* |
| 2 | `return` | Ticket moves to *Delivered*; customer asked to confirm |
| 3 | `to_oem` | RMA moves to *Received by vendor* |
| 4 | `from_oem` | RMA moves to *Received back*; the outcome (repaired / new serial) is applied to the asset |
| 5 | `customer_to_vendor` | RMA moves to *Received by vendor* |
| 6 | `vendor_to_customer` | RMA moves to *Delivered to customer by service centre*, the outcome is applied, the ticket moves to *Delivered* and the customer is asked to confirm |

Legs 5 and 6 bypass the shop physically. The shop still owns the follow-up: the same overdue alerts, vendor reminder emails and customer updates apply.

## Both sides, stage by stage

```mermaid
sequenceDiagram
    participant Cu as Customer
    participant Sh as Our shop
    participant Ve as Vendor / service centre
    Cu->>Sh: Reports issue (any channel) - ticket TKT created
    Sh->>Cu: Ticket number, cover status, next step
    Sh->>Sh: Received and inspected (accessories, condition, job sheet)
    Sh->>Ve: RMA requested (VRMA created, both warranties compared)
    Ve-->>Sh: Approved, vendor case number
    Sh->>Ve: Dispatched (AWB) or customer goes directly
    Ve-->>Sh: Received by vendor (courier delivered)
    Ve-->>Sh: Repaired / replaced (new serial) / credit / rejected
    Sh->>Cu: Plain-language update at every vendor stage
    Ve-->>Sh: Shipped back (AWB) to shop or straight to customer
    Sh->>Cu: Delivered, confirmation asked, ticket closed
```

### Customer ticket stages

New → Pickup scheduled → Received → Diagnosed → Awaiting approval (chargeable only) → With service partner → Repaired or Replaced → Return shipped → Delivered → Closed

### Vendor RMA stages

RMA requested → Approved by vendor → Dispatched → Received by vendor → Under repair → Repaired, Replaced, Credit or Rejected → Shipped back → Received back at our shop **or** Delivered to customer by service centre → Closed

## What the vendor can do, and what happens to the asset

```mermaid
flowchart LR
    V[Vendor decision] --> RP[Repaired<br/>same serial comes back]
    V --> RE[Replaced<br/>new serial recorded]
    V --> CR[Credit note<br/>customer served from our stock]
    V --> RJ[Rejected<br/>physical damage, out of warranty]
    RE --> W[New unit or part inherits the remaining customer cover<br/>old serial closed, history kept]
    RJ --> Q[Customer gets a quote, or the item is returned as is]
```

## Two warranties, compared on every RMA

| Customer cover (our sale) | Vendor cover (our purchase) | Shown as | Meaning |
| --- | --- | --- | --- |
| Yes | Yes | Both covered | Free for everyone |
| Yes | No | Customer covered, vendor not | May be at our cost; the team is alerted when the RMA is raised |
| No | Yes | Vendor covers it | Free from the vendor; we may charge the customer |
| No | No | Neither covers it | Chargeable; quote first |

The vendor's cover is counted from the stock-inward date, or from the purchase date typed on the RMA. A brand's own service centre honours the brand warranty the customer holds.

## Automatic follow-up

| Situation | Who is told |
| --- | --- |
| RMA requested and no vendor case number after 2 days | Team |
| Past the vendor's SLA date | Team, the vendor (reminder email) and the customer (once, with a new estimate) |
| Back at our shop for 1 day and not yet sent to the customer | Team |
| Any courier leg stuck or failed | Team; customer only for their own parcels |
| Storage item (SSD, HDD, laptop, desktop) leaving via our shop | Customer asked for consent first (reply BACKUP DONE or WIPE OK); dispatch is blocked until they reply |

## Examples by item

| Case | Ticket sits on | Usual route | What comes back |
| --- | --- | --- | --- |
| Any part inside a company PC (RAM, SSD, GPU, PSU) | The PC or the part linked to it | 2 or 3 | New part serial fitted into the same PC, remaining cover inherited |
| SSD / HDD | Device or loose drive | 2 or 3, after data consent | New drive serial; customer reminded to restore from backup |
| Brand laptop / desktop | The laptop | 4 or 3 | Board or panel replaced, or a whole new unit with the cover carried over |
| Monitor sold with an assembled PC | The monitor (its own serial and warranty) | 2 or 3, or 4 for onsite brands | New monitor serial |
| Printer / UPS | The device | 1 or 4 | Parts used from stock, or the centre's job sheet number |
| Small tagged accessory | The tagged item | 2; faulty ones go back in a batch | New tag issued |

## Screens

| ![Vendor RMAs](screenshots/vendor-rmas.png) **Vendor RMAs: open, overdue, all** | ![Via shop](screenshots/rma-via-shop.png) **Route 3: customer side and vendor side** |
| --- | --- |
| ![Direct](screenshots/rma-direct-service-centre.png) **Route 4: customer directly at the HP centre** | ![Vendors](screenshots/vendors.png) **Vendor scorecard: turnaround, rejections, overdue** |
