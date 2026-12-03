# Installation - every OS, every device, online or offline

HW Lifecycle Tracker is a web application with a small server. Install the **server once** (on a PC, a server, a
Raspberry Pi or in the cloud); then **every device** - Windows / Mac / Linux PCs, Android and iPhone phones, tablets -
uses it through a browser, and can install it like an app from the browser menu.

```mermaid
flowchart LR
    subgraph Server["Install once - pick one"]
        A[Windows / macOS / Linux<br/>single executable]
        B[Docker<br/>any OS, x86 or ARM]
        C[Python install script<br/>online or offline]
        D[Cloud VM<br/>with HTTPS]
    end
    subgraph Devices["Use on any device"]
        P1[PCs and laptops<br/>any browser]
        P2[Android / iPhone<br/>Add to Home screen]
        P3[Tablets at<br/>service desk]
        P4[Delivery partner phone<br/>update link, no login]
    end
    Server -- office network or internet --> Devices
    Server -. only when online .-> X[WhatsApp, Telegram,<br/>email, couriers]
```

| Option | Best for | Needs internet to install? | Needs Python? |
|---|---|---|---|
| 1. Single executable | Small shop, one Windows/Mac PC | No (download the zip once, copy by USB) | No |
| 2. Docker | IT-savvy buyers, servers, Raspberry Pi | No, if you ship the image file | No |
| 3. Install script | Linux servers, developers | Online, or offline with the bundle | Yes (3.10+) |
| 4. Cloud VM | Customers who want WhatsApp / Telegram bots and remote access | Yes | Via 2 or 3 |

**Offline sites:** the app itself never needs internet - invoicing, assets, warranty, tickets, the partner update link
and everything on the office network keep working. WhatsApp, Telegram, email and courier APIs need internet; messages
that fail while offline are **retried automatically** when the connection is back (every scheduled check).

---

## 1. Single executable (Windows, macOS, Linux - no Python)

Built automatically by GitHub Actions when a version tag is pushed (`git tag v1.0.0 && git push --tags`); download
from the repository's **Releases** page:

| File | Runs on |
|---|---|
| `hwtrack-windows-x64.zip` | Windows 10 / 11 / Server 2016+ |
| `hwtrack-macos-arm64.zip` | Mac with Apple chip (M1-M4) |
| `hwtrack-macos-x64.zip` | Intel Mac |
| `hwtrack-linux-x64.zip` | Ubuntu, Debian, RHEL, etc. on PCs/servers |
| `hwtrack-linux-arm64.zip` | Raspberry Pi 4/5 (64-bit OS), ARM servers |

1. Unzip to a folder (e.g. `C:\HWTrack` or `~/HWTrack`).
2. Copy `.env.example` to `.env` and set at least `ADMIN_PASSWORD` and `SECRET_KEY`.
3. Double-click the program (or run it from a terminal). The browser opens; the window shows the address for phones.
4. Data is stored in the `data` folder next to the program - back that folder up.

*Windows SmartScreen / macOS Gatekeeper* warn about unsigned programs. For sale, sign the builds (Windows code-signing
certificate; Apple Developer ID + notarisation) - until then: Windows *More info → Run anyway*; macOS right-click →
*Open*.

## 2. Docker (any OS with Docker; x86_64 and ARM)

```bash
cp .env.example .env          # edit passwords
docker compose up -d          # http://<server-ip>:5000
```

Release builds also publish a multi-architecture image: `docker pull ghcr.io/sagarkerhalkar/hw-lifecycle-tracker:latest`.

**Offline Docker install:** on a machine with internet run
`docker save ghcr.io/sagarkerhalkar/hw-lifecycle-tracker:latest -o hwtrack-image.tar`, copy the file by USB, then on
the customer's machine `docker load -i hwtrack-image.tar` and `docker compose up -d`.

## 3. Install script (Python 3.10+)

**Linux / macOS / Raspberry Pi**

```bash
git clone https://github.com/sagarkerhalkar/hw-lifecycle-tracker.git && cd hw-lifecycle-tracker
./install/install.sh            # add --service on Linux to start on boot (systemd)
./start.sh --seed               # first run with demo data
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/sagarkerhalkar/hw-lifecycle-tracker.git; cd hw-lifecycle-tracker
powershell -ExecutionPolicy Bypass -File install\install.ps1 -Startup   # -Startup = start with Windows
start.bat --seed
```

The scripts create a private Python environment (`.venv`), a `.env` with a random admin password, a start script,
and (Windows) a firewall rule so phones on the network can connect.

**Offline install:** on any machine with internet run `install/build_offline_bundle.sh`. It produces
`dist/hwtrack-offline-<version>.zip` with the app and all Python packages for Windows, macOS (Intel + Apple) and Linux
(x86 + ARM). Copy it to the site, unzip, and run the same install script - it detects the `wheels/` folder and installs
without internet. (Python itself must be installed; the Windows Python installer can be copied too.)

## 4. Cloud server with HTTPS (needed for WhatsApp / Telegram webhooks)

Any small VM (1 vCPU, 1 GB RAM is enough to start) in an India region. Install with Docker or the script, then put a
reverse proxy with a free certificate in front, for example Caddy:

```text
service.yourcompany.in {
    reverse_proxy 127.0.0.1:5000
}
```

Set `BASE_URL=https://service.yourcompany.in` in `.env`, then register the webhook URLs shown on the
**Channels & setup** page.

## Using it on phones and tablets

- Open the server address in Chrome / Safari / Edge / Firefox. Every screen adapts to small screens.
- **Install as an app:** Android Chrome → menu → *Install app* / *Add to Home screen*; iPhone/iPad Safari → Share →
  *Add to Home Screen*; desktop Chrome/Edge → install icon in the address bar. It opens full-screen with the dealer's
  own name and colours.
- If the phone loses the connection, a friendly offline page appears and the app reloads when it is back.
- Delivery partners need nothing installed: they open the update link sent to them.

## Running the scheduled checks

`run.py` and the executables run courier tracking, alerts, reminders, notification retries and the email inbox every
15 minutes by themselves (`JOBS_EVERY_MINUTES`). If you serve the app another way (e.g. gunicorn), schedule
`flask --app wsgi run-jobs` with cron / Task Scheduler instead.

## Backups and upgrades

- Everything lives in the data folder (`instance/`, `data/` next to the executable, or the Docker volume): the
  `hwtrack.db` database and `brand/` logo. Copy it daily (it is one file - easy to put on a USB disk or cloud drive).
- Upgrade: replace the program / pull the new code or image and restart. The database is upgraded automatically on
  start.
