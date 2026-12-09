"""SQLite access. One connection per request (Flask `g`) or per job run."""
import sqlite3
from pathlib import Path

from flask import current_app, g

SCHEMA = Path(__file__).with_name("schema.sql")


def connect(path):
    conn = sqlite3.connect(path, detect_types=0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


MIGRATIONS = [
    # (table, column, definition) - added to databases created by older versions
    ("notifications", "attempts", "INTEGER NOT NULL DEFAULT 1"),
    ("messages", "delivery", "TEXT"),          # v1.5: sent | failed | dry_run for messages we send
    ("messages", "delivery_error", "TEXT"),
    ("products", "kind", "TEXT NOT NULL DEFAULT 'system'"),
    ("products", "part_type", "TEXT"),
    ("products", "tracking", "TEXT NOT NULL DEFAULT 'serial'"),
    ("assets", "kind", "TEXT NOT NULL DEFAULT 'system'"),
    ("assets", "part_type", "TEXT"),
    ("assets", "tracking", "TEXT NOT NULL DEFAULT 'serial'"),
    ("assets", "qty", "INTEGER NOT NULL DEFAULT 1"),
    ("assets", "parent_asset_id", "INTEGER REFERENCES assets(id)"),
    ("assets", "slot", "TEXT"),
    ("assets", "supplier", "TEXT"),
    ("assets", "purchase_ref", "TEXT"),
    ("assets", "supplier_rma", "TEXT"),
    ("assets", "serial_source", "TEXT"),
    ("assets", "description", "TEXT"),
    ("shipments", "vendor_rma_id", "INTEGER REFERENCES vendor_rmas(id)"),
    ("tickets", "accessories", "TEXT"),
    ("tickets", "condition_notes", "TEXT"),
    ("vendor_rmas", "route", "TEXT NOT NULL DEFAULT 'via_shop'"),
    ("vendor_rmas", "return_to", "TEXT NOT NULL DEFAULT 'shop'"),
    ("vendor_rmas", "delivered_to_customer_at", "TEXT"),
    ("tickets", "assigned_to", "TEXT"),
    ("tickets", "due_date", "TEXT"),
    ("customers", "portal_token", "TEXT"),
    ("products", "reorder_level", "INTEGER NOT NULL DEFAULT 0"),
    ("vendors", "portal_token", "TEXT"),
    ("customers", "portal_password_hash", "TEXT"),
    ("vendors", "portal_password_hash", "TEXT"),
    ("vendor_rmas", "replacement_warranty", "TEXT"),
    ("vendor_rmas", "replacement_warranty_months", "INTEGER"),
    ("users", "phone", "TEXT"),
    ("shipments", "sent_by", "TEXT"),
    ("customers", "city", "TEXT"),
    ("customers", "pincode", "TEXT"),
    ("vendors", "city", "TEXT"),
    ("vendors", "pincode", "TEXT"),
    ("vendors", "brands", "TEXT"),
    ("vendors", "part_types", "TEXT"),
    ("products", "warranty_by", "TEXT NOT NULL DEFAULT 'oem'"),
    ("invoices", "gateway_link_id", "TEXT"),
    ("invoices", "gateway_url", "TEXT"),
]


def _migrate(conn):
    for table, column, definition in MIGRATIONS:
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if cols and column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db(conn=None):
    """Create or upgrade the database. Safe to run on every start, on any older version.

    Older databases get new columns first (so indexes in schema.sql can be created); new databases get them after
    the tables exist - so a fresh install and an upgraded one always end up with the same structure.
    """
    conn = conn or get_db()
    _migrate(conn)
    conn.executescript(SCHEMA.read_text())
    _migrate(conn)
    conn.commit()


def get_setting(key, default=None):
    row = get_db().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row and row["value"] is not None else default


def set_setting(key, value):
    get_db().execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (key, value))


def one(sql, args=()):
    return get_db().execute(sql, args).fetchone()


def all_(sql, args=()):
    return get_db().execute(sql, args).fetchall()


def run(sql, args=()):
    cur = get_db().execute(sql, args)
    return cur.lastrowid


def commit():
    get_db().commit()
