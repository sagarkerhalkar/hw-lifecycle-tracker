# The three stories, step by step, with pictures

Made by `tools/story_screenshots.py`, which plays each story through the real app. Run it again at any time - and the same steps are in [TESTING.md](../TESTING.md), Part B2, to try yourself.


## Story 1 - Sagar's Dell laptop: under Dell warranty, sent to the nearest Dell service centre

### 1. Sagar complains on WhatsApp - the bot finds his laptop, checks the warranty and gives the nearest Dell service centre

Customer sends: `DLINSP3530S1 laptop not booting`

![Sagar complains on WhatsApp - the bot finds his laptop, checks the warranty and gives the nearest Dell service centre](01-story1.jpg)

### 2. Sagar couriers it to Dell and sends the docket number

Customer sends: `DOCKET 7788990011 OEM TKT-00007`

![Sagar couriers it to Dell and sends the docket number](02-story1.jpg)

### 3. Courier follow-up: every parcel, every leg, what to do next

The app follows the courier by itself; Sagar gets the same live updates on WhatsApp.

![Courier follow-up: every parcel, every leg, what to do next](03-story1.jpg)

### 4. Delivered to Dell: customer side and vendor side on one page

Both warranties, every stage with its date, the courier legs. Sagar, the engineer and the owner were told.

![Delivered to Dell: customer side and vendor side on one page](04-story1.jpg)

### 5. Dell updates its own page: RAM replaced inside the laptop

No login - a private link for Dell. The laptop keeps its serial and warranty; the new RAM is recorded inside it.

![Dell updates its own page: RAM replaced inside the laptop](05-story1.jpg)

### 6. Sagar's own page on his phone: devices, warranty, tickets, invoices

Sent as a private link (or he types PORTAL on WhatsApp).

![Sagar's own page on his phone: devices, warranty, tickets, invoices](06-story1.jpg)

### 7. Laptop history: what was done, when, by whom, under which warranty

Every repair and part change is kept against the serial number.

![Laptop history: what was done, when, by whom, under which warranty](07-story1.jpg)


## Story 2 - Sagar's Samsung SSD: warranty over, paid repair and data recovery at the shop

### 8. The SSD's warranty has ended - the bot says so and explains the paid repair

Customer sends: `S6PNNS0T1TB001 SSD not detected, I need my data`

![The SSD's warranty has ended - the bot says so and explains the paid repair](08-story2.jpg)

### 9. Sagar approves the estimate - invoice and payment link are sent at once

Customer sends: `APPROVE TKT-00008`

![Sagar approves the estimate - invoice and payment link are sent at once](09-story2.jpg)

### 10. He pays from his phone: any UPI app, QR, or the online payment link

With Razorpay connected, the payment is recorded by itself; otherwise staff click Record payment.

![He pays from his phone: any UPI app, QR, or the online payment link](10-story2.jpg)

### 11. Payment received - and the next step

Customer sends: `(pays by UPI)`

![Payment received - and the next step](11-story2.jpg)

### 12. The ticket: warranty, costing (our cost, invoiced, paid, margin) and the full timeline

![The ticket: warranty, costing (our cost, invoiced, paid, margin) and the full timeline](12-story2.jpg)


## Story 3 - Ravi's assembled PC (shop warranty, parts to part vendors) and LG monitor (OEM)

### 13. Ravi's assembled PC is under the shop's own warranty - so it comes to the shop

Customer sends: `ASMRAVI0001 PC restarting, hard disk making noise`

![Ravi's assembled PC is under the shop's own warranty - so it comes to the shop](13-story3.jpg)

### 14. The engineer picks the faulty part - the app suggests that part's own vendor

HDD -> the HDD vendor, SMPS -> the SMPS vendor (set on the Vendors page); the shop repairs the rest.

![The engineer picks the faulty part - the app suggests that part's own vendor](14-story3.jpg)

### 15. Vendor RMAs: everything out with vendors, overdue in red

![Vendor RMAs: everything out with vendors, overdue in red](15-story3.jpg)

### 16. Ravi's PC: parts with their serials (new HDD fitted) and the service history

![Ravi's PC: parts with their serials (new HDD fitted) and the service history](16-story3.jpg)

### 17. Ravi's LG monitor has the maker's warranty - the bot gives the nearest LG centre

Customer sends: `LG24MP400R01 monitor no display`

![Ravi's LG monitor has the maker's warranty - the bot gives the nearest LG centre](17-story3.jpg)


## For the owner - analytics, renewals, billing sync, phone

### 18. Analytics: sales, service, collections, turnaround, AMC pipeline, vendors

![Analytics: sales, service, collections, turnaround, AMC pipeline, vendors](18-owner.jpg)

### 19. Renewals: warranty / AMC ending - sell AMC before it runs out

![Renewals: warranty / AMC ending - sell AMC before it runs out](19-owner.jpg)

### 20. Billing software sync: sales and purchase bills from Tally, Busy, Marg, Vyapar, Zoho, Excel

![Billing software sync: sales and purchase bills from Tally, Busy, Marg, Vyapar, Zoho, Excel](20-owner.jpg)

### 21. Everything works on a phone - here the analytics

![Everything works on a phone - here the analytics](21-owner.jpg)
