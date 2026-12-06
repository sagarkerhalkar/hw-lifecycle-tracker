"""HW Lifecycle Tracker - end-to-end IT hardware sales, warranty, service and delivery tracking."""
import os
import sys
from pathlib import Path

import click
from flask import Flask

from . import db

__version__ = "1.4.0"


def data_dir():
    """Where the database, logo and uploads live. Next to the program when run as a packaged executable."""
    if os.environ.get("HWTRACK_DATA_DIR"):
        return Path(os.environ["HWTRACK_DATA_DIR"]).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data"
    return Path(__file__).resolve().parent.parent / "instance"


def load_env_file(path=None):
    """Read KEY=value lines from .env (no extra package needed). Real environment variables win."""
    path = Path(path) if path else data_dir().parent / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def create_app(overrides=None):
    load_env_file()
    app = Flask(__name__, instance_path=str(data_dir()))
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    env = os.environ.get
    app.config.update(
        SECRET_KEY=env("SECRET_KEY", "change-me-in-production"),
        DATABASE=env("DATABASE", os.path.join(app.instance_path, "hwtrack.db")),
        BASE_URL=env("BASE_URL", "http://localhost:5000"),
        ADMIN_USER=env("ADMIN_USER", "admin"),
        ADMIN_PASSWORD=env("ADMIN_PASSWORD", "admin"),
        API_KEY=env("API_KEY", ""),
        COMPANY_NAME=env("COMPANY_NAME", "Your IT Hardware Co"),
        COMPANY_GSTIN=env("COMPANY_GSTIN", ""),
        COMPANY_ADDRESS=env("COMPANY_ADDRESS", ""),
        # WhatsApp Business Platform (Cloud API)
        WHATSAPP_TOKEN=env("WHATSAPP_TOKEN", ""),
        WHATSAPP_PHONE_NUMBER_ID=env("WHATSAPP_PHONE_NUMBER_ID", ""),
        WHATSAPP_VERIFY_TOKEN=env("WHATSAPP_VERIFY_TOKEN", "hwtrack-verify"),
        WHATSAPP_APP_SECRET=env("WHATSAPP_APP_SECRET", ""),
        WHATSAPP_API_VERSION=env("WHATSAPP_API_VERSION", "v21.0"),
        # Telegram Bot API
        TELEGRAM_BOT_TOKEN=env("TELEGRAM_BOT_TOKEN", ""),
        TELEGRAM_WEBHOOK_SECRET=env("TELEGRAM_WEBHOOK_SECRET", "hwtrack-telegram"),
        # Google Chat: incoming webhook for team alerts, token for the chat app endpoint
        GOOGLE_CHAT_WEBHOOK_URL=env("GOOGLE_CHAT_WEBHOOK_URL", ""),
        GOOGLE_CHAT_TOKEN=env("GOOGLE_CHAT_TOKEN", ""),
        # Email out (SMTP) and in (IMAP poll or inbound-parse webhook)
        SMTP_HOST=env("SMTP_HOST", ""),
        SMTP_PORT=_env_int("SMTP_PORT", 587),
        SMTP_USER=env("SMTP_USER", ""),
        SMTP_PASSWORD=env("SMTP_PASSWORD", ""),
        SMTP_FROM=env("SMTP_FROM", ""),
        IMAP_HOST=env("IMAP_HOST", ""),
        IMAP_USER=env("IMAP_USER", ""),
        IMAP_PASSWORD=env("IMAP_PASSWORD", ""),
        EMAIL_WEBHOOK_TOKEN=env("EMAIL_WEBHOOK_TOKEN", ""),
        TEAM_EMAIL=env("TEAM_EMAIL", ""),
        # Shipment tracking providers (used when a courier has no API of its own)
        AFTERSHIP_API_KEY=env("AFTERSHIP_API_KEY", ""),
        TRACKCOURIER_API_KEY=env("TRACKCOURIER_API_KEY", ""),
        # Alert rules
        STUCK_HOURS_TEAM=_env_int("STUCK_HOURS_TEAM", 48),
        STUCK_HOURS_CUSTOMER=_env_int("STUCK_HOURS_CUSTOMER", 72),
        AWB_NOT_FOUND_HOURS=_env_int("AWB_NOT_FOUND_HOURS", 24),
        REMINDER_DAYS=[int(x) for x in env("REMINDER_DAYS", "60,30,7").split(",") if x.strip()],
        REPAIR_SLA_HOURS=_env_int("REPAIR_SLA_HOURS", 72),
        VENDOR_DELAY_EXTENSION_DAYS=_env_int("VENDOR_DELAY_EXTENSION_DAYS", 7),
        # Backups: every N hours (0 = off), how many to keep, and a second place to copy them to
        BACKUP_EVERY_HOURS=_env_int("BACKUP_EVERY_HOURS", 24),
        BACKUP_KEEP=_env_int("BACKUP_KEEP", 14),
        BACKUP_COPY_TO=env("BACKUP_COPY_TO", ""),
        # Payment reminders: days after the invoice date (0 = off); then weekly, at most 3
        PAYMENT_REMINDER_DAYS=_env_int("PAYMENT_REMINDER_DAYS", 7),
        PASSWORD_MIN_LENGTH=max(4, _env_int("PASSWORD_MIN_LENGTH", 6)),
        # Online payments (Razorpay payment links; webhook URL: <BASE_URL>/webhooks/razorpay)
        RAZORPAY_KEY_ID=env("RAZORPAY_KEY_ID", ""),
        RAZORPAY_KEY_SECRET=env("RAZORPAY_KEY_SECRET", ""),
        RAZORPAY_WEBHOOK_SECRET=env("RAZORPAY_WEBHOOK_SECRET", ""),
        AUTO_INVOICE_ON_APPROVAL=env("AUTO_INVOICE_ON_APPROVAL", "1") == "1",
        # Folder where the billing software drops sales / purchase exports (default <data folder>/sync)
        SYNC_DIR=env("SYNC_DIR", ""),

        # Commercial licensing: optional online revocation check (works offline without it)
        LICENSE_SERVER_URL=env("LICENSE_SERVER_URL", ""),
        VERSION=__version__,
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,
    )
    if overrides:
        app.config.update(overrides)

    app.teardown_appcontext(db.close_db)

    with app.app_context():
        db.init_db()

    from .web import api, portal, ui, webhooks

    app.register_blueprint(ui.bp)
    app.register_blueprint(portal.bp)
    app.register_blueprint(api.bp)
    app.register_blueprint(webhooks.bp)

    from .util import money

    app.jinja_env.filters["money"] = money

    # Behind Cloudflare Tunnel / nginx / Caddy: trust the proxy's headers for the visitor's address and https.
    https = app.config["BASE_URL"].startswith("https://")
    if os.environ.get("TRUST_PROXY", "1" if https else "0") == "1":
        from werkzeug.middleware.proxy_fix import ProxyFix

        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=https and not app.config.get("TESTING"),
                      PERMANENT_SESSION_LIFETIME=60 * 60 * 12)

    @app.after_request
    def _security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        if https:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return resp

    def days_between(a, b):
        from datetime import date

        try:
            return (date.fromisoformat(str(b)[:10]) - date.fromisoformat(str(a)[:10])).days
        except ValueError:
            return 0

    app.jinja_env.globals["days_between"] = days_between

    from .services import system as _system

    @app.errorhandler(Exception)
    def _unexpected(exc):
        from werkzeug.exceptions import HTTPException

        if isinstance(exc, HTTPException):
            return exc
        ref = _system.record_error(exc)
        from flask import render_template

        return render_template("error.html", ref=ref), 500

    import logging
    from logging.handlers import RotatingFileHandler

    if not app.config.get("TESTING"):
        log_dir = Path(app.instance_path) / "logs"
        log_dir.mkdir(exist_ok=True)
        handler = RotatingFileHandler(log_dir / "app.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        handler.setLevel(logging.INFO)
        app.logger.addHandler(handler)
        app.logger.setLevel(logging.INFO)

    @app.cli.command("run-jobs")
    def run_jobs_cmd():
        """Run scheduled checks once (put this in cron every 15-30 minutes)."""
        from .services import jobs

        print(jobs.run_all())

    @app.cli.command("backup")
    def backup_cmd():
        """Make a backup now (database + uploaded files)."""
        from .services import backup

        print("Backup saved:", backup.backup_dir() / backup.make_backup("command line"))

    @app.cli.command("restore")
    @click.argument("path")
    def restore_cmd(path):
        """Restore a backup file (.db.gz). Stop the app first; a safety backup is made automatically."""
        from .services import backup

        safety = backup.restore(path)
        print(f"Restored {path}. The previous data was saved as {safety}. Start the app again.")

    @app.cli.command("verify-backup")
    @click.argument("path")
    def verify_cmd(path):
        """Check a backup file can be restored."""
        from .services import backup

        ok, msg, plain = backup.verify_file(path)
        if plain and str(plain) != path:
            Path(plain).unlink(missing_ok=True)
        print("OK - this backup can be restored" if ok else f"PROBLEM: {msg}")

    @app.cli.command("seed")
    def seed_cmd():
        """Load demo data."""
        from .seed import seed

        seed()
        print("Demo data loaded.")

    return app
