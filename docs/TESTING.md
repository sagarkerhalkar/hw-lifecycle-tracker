# How to test it: on your own computer, then with pilot customers

This guide has five parts:

- **Part A**: get the app running on your computer in about 10 minutes.
- **Part B**: a 45-minute walk-through that tries every feature. Each step says what you should see.
- **Part C**: try it on your phone.
- **Part D**: give it to 2 or 3 friendly customers for a 4-week pilot before you sell it.
- **Part E**: what to do when something goes wrong.

---

## Part A - Run it on your computer

### Option 1: download and double-click (easiest, Windows / Mac / Linux)

1. Open https://github.com/sagarkerhalkar/hw-lifecycle-tracker/releases and open the newest release.
   **First time only, if the Releases page is empty:** click **Draft a new release**. Under **Choose a tag**, type
   `v1.3.0` and pick *Create new tag on publish*. Set the title to `v1.3.0` and click **Publish release**. GitHub
   then builds the downloads by itself, in about 15 minutes (watch the **Actions** tab, "release"). The zip files
   then appear on the release.
2. Download the file for your computer:
   - Windows: `hwtrack-windows-x64.zip`
   - Mac with an Apple chip (M1 to M4): `hwtrack-macos-arm64.zip`
   - Older Intel Mac: `hwtrack-macos-x64.zip`
   - Linux: `hwtrack-linux-x64.zip`
3. Unzip it into a folder of its own, for example `C:\HWTrack`.
4. Double-click `hwtrack-windows-x64.exe`. If Windows shows "Windows protected your PC", click **More info** and then **Run anyway**. This warning appears because the program is not code-signed yet; signing is on the list before selling.
5. Your browser opens on `http://127.0.0.1:5000`. Log in as **admin / admin**.

The release starts with an empty database. For demo data, use Option 2, or run `hwtrack-windows-x64.exe --seed` once from a Command Prompt in that folder.

### Option 2: with Python (best for testing, includes demo data)

1. Install Python 3.12 from https://www.python.org/downloads/. On Windows, tick **"Add python.exe to PATH"** on the first screen.
2. On the GitHub page, click **Code**, then **Download ZIP**, and unzip it, for example to `C:\HWTrack`.
3. Open a Command Prompt (Windows) or Terminal (Mac/Linux) in that folder and run:

```
pip install -r requirements.txt
python run.py --seed --open
# your own phone as demo customer Sagar (WhatsApp + Telegram) and as the owner's alert number:
python run.py --seed --my-number 8105977226 --open
```

4. The browser opens with demo data loaded. Log in with any of these:

| Login | Password | Role | What they see |
| --- | --- | --- | --- |
| admin | admin | Owner | Everything |
| amit | password in MY-LOGINS.txt (demo: demo1234) | Service | Tickets, repairs, vendor RMAs, time, photos |
| meena | demo1234 | Sales | Customers, invoices, payments, stock |

To start again from a clean demo, stop the app (Ctrl+C), delete the `instance` folder, and run the command again.

Optional extras read serial numbers from photos (OCR and QR codes): `pip install -r requirements-optional.txt`, and on Windows also install Tesseract, linked from [INSTALLATION.md](INSTALLATION.md).

### Run the automated tests (the same 140 tests GitHub runs on every change)

```
pip install -r requirements-dev.txt
python -m pytest -q
```

You should see `140 passed`.

---

## Part B - 45-minute walk-through

Do these in order and tick each one. "Expected" is what you should see; if you see something else, use **Send feedback** in the left menu. It records the page you were on.

| # | Do this | Expected |
| --- | --- | --- |
| 1 | **Dashboard** | Open tickets, money to collect, low-stock count, recent messages and alerts |
| 2 | **Inbox**, then type in the bot simulator: `DL5440A1 screen flickering` from 919876543210 | Bot replies with a ticket number; the ticket appears under Tickets with cover "Manufacturer warranty" |
| 3 | Simulator: `STATUS`, then `WARRANTY DL5440A1`, then `PORTAL` | Open tickets list; warranty dates; a private portal link |
| 4 | **Invoices → New invoice**: pick a customer, add a laptop with serial `TEST123`, 36 months | Invoice made; **Assets** shows TEST123 with warranty 36 months from today |
| 5 | On that invoice, **Record payment** of half the amount by UPI | Status "part paid"; **Payments due** lists the rest; the customer gets a receipt message (see Notification log) |
| 6 | Open ticket **TKT-00001** → *Received and inspected*: tick Charger and Bag, add condition, **Save**, then **Print job sheet** | Printable job sheet with accessories, condition and terms |
| 7 | Same ticket → **Customer signs: item received**, sign with the mouse, save | Signature shows on the ticket and on the job sheet |
| 8 | **Upload** a photo of a laptop lid | Thumbnail on the ticket and on the job sheet |
| 9 | **Assigned to** amit, due tomorrow; **Start timer**, wait a minute, **Stop timer** | Time on the job; amit sees it under **My jobs**; **Workshop board** shows it |
| 10 | **Move to next step** → Diagnosed → Waiting for approval with a quote of 2500 | Customer gets the estimate; the portal shows Approve / Decline |
| 11 | Ticket → **Send to vendor (RMA)**, route 3 (via our shop), vendor Redington | RMA page with **Customer side / Vendor side**, both warranties compared |
| 12 | RMA page: enter a vendor RMA number, add AWB `D11223344` | Stages move to Approved, then Dispatched; the customer is told it is "with our service partner" |
| 13 | Open **VRMA-00003** (HP laptop, route 4: customer went directly to the HP centre) → mark Repaired → **Customer collected it from the centre** | The RMA reaches "Delivered to customer by service centre"; the ticket becomes Delivered |
| 14 | Open **VRMA-00002** (SSD) and try to dispatch it | Blocked until the customer replies BACKUP DONE or WIPE OK; in the simulator send `WIPE OK` from 919822001122 |
| 15 | **Customers → Sharma Clinic → Show link**, open it in a private browser window | The customer's own page: devices, cover, tickets, invoices with Pay buttons |
| 16 | On the portal: report a problem with a photo; register a product | New ticket (channel "portal"); the registered product appears under the customer for you to verify |
| 17 | **Reports**, choose "This year", download *Tickets (CSV)* | Sales, collected, still to collect, turnaround, faulty models, vendors, technicians; the CSV opens in Excel |
| 18 | **Products**: set a reorder level of 5 on a RAM product with less stock than that | Red "low" badge; the dashboard counts it; the team gets a low-stock alert on the next check |
| 19 | **Import data → Download the template**, fill in 3 rows, import | Customers and devices added; importing again creates no duplicates |
| 20 | **Country settings → United Arab Emirates → Apply** | Prices in AED, "VAT 5%" on new invoices, phone numbers with +971. Switch back to India afterwards |
| 21 | **Staff logins**: add a viewer login, log in as them, try to change something | "Your role cannot do that"; reading still works |
| 22 | **System & backups → Back up now** | A new backup in the list; every health check shows its status |
| 23 | Restore drill: stop the app, then run `python run.py --restore instance/backups/<newest file>`, then start it again | Data is back to the moment of that backup; a safety copy of the data from before the restore was made first |
| 24 | **Dashboard → Run checks now** | Alerts for overdue vendor RMAs, stuck shipments, payment reminders and low stock, all in the Notification log |

Until WhatsApp, Telegram and email are connected, messages are recorded as **dry run** in the Notification log, so you can test everything without sending anything. To try real WhatsApp, follow [ISSUE_INTAKE.md](ISSUE_INTAKE.md). Meta gives a free test number.

---

## Part B2 - Test as every party: customer, shop, dealer staff, vendor / OEM

Each party has its own way in. To play each one, use a different browser window: a normal window, a **private
(incognito) window**, and your phone.

| Party | How they use it | How you test it |
| --- | --- | --- |
| **Shop owner (you, the dealer)** | Logs in as owner | Normal window, login `admin` |
| **Shop service engineer** | Logs in with the *service* role | Private window, login `amit` (password in MY-LOGINS.txt) |
| **Shop sales / counter** | Logs in with the *sales* role | Another browser (Edge / Chrome), login `meena` |
| **Customer (client)** | No login: WhatsApp, and their private portal link | **Inbox → bot simulator** for WhatsApp; **Customers → Sharma Clinic → Show link** and open it on your phone |
| **Vendor / distributor / OEM service centre** | No login: their private RMA page | **Vendors → Dell Service → Show**, open the link in a private window (or **Send** to email it to them) |

### Your three stories, played by all parties (30 minutes)

**See every step with pictures first: [stories/STORIES.md](stories/STORIES.md)** (21 real screenshots, made by
`tools/story_screenshots.py`). Then do it yourself with the demo data. Use **Inbox → bot simulator** as the
customer's WhatsApp. Give *amit* (the demo engineer) a WhatsApp number or an email in **Staff logins**, and give
yourself an email, so you can see who receives each alert.

**Story 1 - Sagar's Dell laptop, under Dell warranty → nearest Dell service centre** (from `919890011223`)

1. `DLINSP3530S1 laptop not booting` → the reply gives the ticket, *manufacturer warranty until ...* and the
   **nearest Dell centre (Pune)**, found from Sagar's PIN code.
2. Assign the ticket to amit. Then send `DOCKET 7788990011 OEM TKT-000xx` → the vendor RMA opens by itself and
   the courier is tracked.
3. **Courier follow-up**: the parcel is listed under *Customer → Dell Service Centre Pune*. Set it to *In transit*
   and then *Delivered*. Sagar gets live updates; amit and you get "delivered to the OEM".
4. **Vendors → Dell Service Centre Pune → Show** opens Dell's own page in a private window. Choose *Repaired by
   replacing a part* → RAM, then *Shipped back* with a docket.
5. Mark that docket *Delivered* → the ticket is *Delivered*. The laptop keeps its serial, the new RAM is recorded
   inside it, and Sagar, amit and you are told. The asset page shows the **service history**.

**Story 2 - Sagar's Samsung SSD, warranty over → paid repair at the shop**

1. `S6PNNS0T1TB001 SSD not detected` → *not covered*, with "we will send an estimate and a payment link".
2. On the ticket: *Waiting for approval* with an estimate (for example 2950) → Sagar sends `APPROVE TKT-000yy` →
   the invoice and the **payment link** go out by themselves.
3. Pay: record the payment on the invoice (or, with Razorpay connected, it is recorded by itself) → Sagar is told
   "payment received - now courier it to ... and send DOCKET".
4. `DOCKET 3344556677 TKT-000yy` → delivered → diagnosed → repaired → return docket → delivered. The ticket's
   **Warranty & costing** panel shows the cost, the amount paid and the margin.

**Story 3 - Ravi's assembled PC (shop warranty) and LG monitor (OEM)** (from `919867055443`)

1. `ASMRAVI0001 PC restarting, hard disk noise` → *shop warranty until ...*, so courier it to the shop.
2. `DOCKET 2233445566 TKT-000zz` → delivered → Diagnosed.
3. **Send to vendor (RMA)**: pick the **HDD** → the vendor switches to *Rashi Peripherals - HDD RMA*. Pick the
   **SMPS** → *Supertron - SMPS service*. Raise both RMAs. The SSD and motherboard are repaired at the shop.
4. Each vendor updates its own page (HDD replaced with a new serial, SMPS repaired) and ships it back. The PC
   becomes *Repaired* only when the **last** part is back.
5. Return docket → delivered. The PC's page lists the new HDD serial and the full history.
6. `LG24MP400R01 monitor no display` → the reply gives the **nearest LG centre (Mumbai)**.

**Passwords are your choice.** Staff: **Staff logins → Set** (or `run.py --set-password`). Customers and vendors
use a private link; for extra safety you can also give them an **access password** that you choose: on the customer
page (*Customer portal → Access password → Set*) or on **Vendors** (*Their RMA page → Set*). They type it once per
browser. *New link* makes the old link stop working.

For **route 4** (customer goes straight to the brand), choose *Customer goes directly to the service centre* in
step 3. The vendor then uses *We received the item* and ships straight back to the customer: their page shows the
customer's address only in that case.

---

## Part C - Test on your phone

1. Keep the app running on your computer. The window prints a line like `Phones / other PCs: http://192.168.1.20:5000`.
2. Connect your phone to the **same Wi-Fi** and open that address.
3. In the browser menu, choose **Add to Home screen**. The app now opens like an installed app.
4. Try steps 7 (sign with a finger), 8 (take a photo with the camera) and 15 (customer portal).

If the phone cannot connect, allow the app through the Windows firewall when Windows asks (choose Private networks).

---

## Part D - Pilot with 2 or 3 customers (4 weeks) before selling

### Choose the pilot shops

- One shop like yours (sales and service), one service-heavy shop, and if possible one company IT team (many PCs and parts).
- Ideally they already use WhatsApp with customers and have 20+ repair jobs a month.
- Tell them it is a free pilot, and that their honest feedback is the price.

### Set up each pilot (about 1 hour per shop)

| Step | How |
| --- | --- |
| Install | On their shop PC (Option 1 above) or a small cloud server; see [INSTALLATION.md](INSTALLATION.md) |
| Secure it | In `.env`: set a long `SECRET_KEY`, change `ADMIN_PASSWORD`, set `BASE_URL`. **System** must not show the Security warning |
| Backups | Set `BACKUP_COPY_TO` to a USB drive or a Google Drive / OneDrive folder. Check that **System** shows Off-site copy OK |
| Their brand | **Branding**: name, logo, address, tax ID, UPI ID. **Country settings** if outside India |
| Their data | **Import data** with their customer and device list (the template), **Stock inward** with distributor serial lists |
| Their team | **Staff logins**: one login per person with the right role, never shared |
| Licence | A 30-day trial starts by itself; issue a pilot key with `tools/license_tool.py` if they need longer |
| Channels | Start with dry run. Connect WhatsApp in week 2 once they trust it |

### Four-week plan

| Week | Focus | Check at the end of the week |
| --- | --- | --- |
| 1 | Tickets, job sheets, signatures, photos for every walk-in | Every job is in the app; no paper job cards |
| 2 | WhatsApp updates on; customer portal links sent | Customers reply STATUS / APPROVE; fewer "where is my laptop?" calls |
| 3 | Vendor RMAs, couriers, payments | Every item at a vendor has an RMA; overdue alerts are acted on |
| 4 | Reports and the owner's review | The owner uses Reports; a restore drill is done once |

### What to measure (ask each week)

| Measure | How |
| --- | --- |
| Jobs handled in the app | Reports → Tickets opened |
| Turnaround time | Reports → Average turnaround, week 1 against week 4 |
| Calls asking for status | Ask the counter staff; aim for half |
| Money collected faster | Reports → Collected and Still to collect |
| Problems found | **System & backups** → Feedback from staff, Recent errors |
| Would they pay? How much? | Ask in week 4. Compare with the prices in [COMPARISON.md](COMPARISON.md) |

### Ready to sell when

- 3 pilots ran 4 weeks with no lost data and no unanswered "Problem" on the System page.
- Every bug reported through *Send feedback* is fixed, and the tests for it are added.
- At least 2 pilots say they would pay. You have one written testimonial (with permission).
- The code repository is private, the vendor licence key pair is made, Windows and Mac downloads are code-signed, and the EULA has been reviewed (see [LICENSING.md](LICENSING.md)).

---

## Part E - When something goes wrong

**Forgot a password, or a login is locked?** In PowerShell, in the app folder:

```
.venv\Scripts\python.exe run.py --set-password admin NewPass1
```

This works for any login and unlocks it. Then restart the app. Passwords need at least 6 characters
(`PASSWORD_MIN_LENGTH` in `.env`). After 5 wrong tries, a login waits 15 minutes.


| What you see | What to do |
| --- | --- |
| "Something went wrong" page with a reference like `A1B2C3` | Send the reference. The owner finds it under **System & backups → Recent errors**, with full details in `logs/app.log` in the data folder |
| System page shows **Problem** | Read the line. Disk full: free space. Backups failing: check the backup folder or the USB drive. Scheduler: keep the app running |
| Data looks wrong after a mistake | Stop the app; `python run.py --restore <backup>` to go back to the last good backup |
| Messages not reaching customers | Notification log shows the error per message; Channels & setup shows which channels are configured |
| Need help from the developer | Send the reference, the page address, and what you clicked. *Send feedback* does this for you |
