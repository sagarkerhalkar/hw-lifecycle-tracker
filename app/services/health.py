"""Asset health: readings from an agent / RMM tool, a 0-100 score, and automatic tickets on problems.

POST /api/health  {"serial": "...", "disk_health": 64, "battery_pct": 71, "cpu_temp": 92, "uptime_hours": 310}
Works with any agent that can send JSON (your own monitor, Tactical RMM scripts, a PowerShell task).
"""
import json

from ..db import all_, one, run
from ..util import now_s
from . import assets as A
from . import notify
from . import tickets as T

THRESHOLDS = {"disk_health": 70, "battery_pct": 50, "cpu_temp": 90}


def score(disk_health=None, battery_pct=None, cpu_temp=None):
    parts = [v for v in (disk_health, battery_pct) if v is not None]
    s = min(parts) if parts else 100
    if cpu_temp is not None and cpu_temp >= THRESHOLDS["cpu_temp"]:
        s -= 20
    return max(0, min(100, int(s)))


def problems(disk_health=None, battery_pct=None, cpu_temp=None):
    out = []
    if disk_health is not None and disk_health < THRESHOLDS["disk_health"]:
        out.append(f"disk health {disk_health}% (failure risk - back up data)")
    if battery_pct is not None and battery_pct < THRESHOLDS["battery_pct"]:
        out.append(f"battery health {battery_pct}%")
    if cpu_temp is not None and cpu_temp >= THRESHOLDS["cpu_temp"]:
        out.append(f"CPU temperature {cpu_temp} C (overheating)")
    return out


def ingest(serial, disk_health=None, battery_pct=None, cpu_temp=None, uptime_hours=None, raw=None):
    asset = A.get_asset_by_serial(serial)
    if not asset:
        raise ValueError(f"Unknown serial {serial}")
    run("INSERT INTO health_readings(asset_id, disk_health, battery_pct, cpu_temp, uptime_hours, raw, created_at)"
        " VALUES(?,?,?,?,?,?,?)", (asset["id"], disk_health, battery_pct, cpu_temp, uptime_hours,
                                   json.dumps(raw) if raw else None, now_s()))
    s = score(disk_health, battery_pct, cpu_temp)
    run("UPDATE assets SET health_score = ? WHERE id = ?", (s, asset["id"]))
    found = problems(disk_health, battery_pct, cpu_temp)
    ticket_id = None
    if found and not T.open_ticket_for_asset(asset["id"]):
        text = "; ".join(found)
        ticket_id = T.create(asset["customer_id"], f"Health alert: {text}"[:80], asset["id"], description=text,
                             channel="health", priority="high", actor="health-agent", notify_customer=False)
        t = T.get(ticket_id)
        ctx = T.context(t, problem=text)
        notify.customer_event(asset["customer_id"], "health_alert", ctx, ticket_id, dedupe_key=f"ha:{ticket_id}")
        notify.team_event("health_alert", ctx, ticket_id, dedupe_key=f"ha-team:{ticket_id}")
    return {"asset_id": asset["id"], "score": s, "problems": found, "ticket_id": ticket_id}


def history(asset_id, limit=30):
    return all_("SELECT * FROM health_readings WHERE asset_id = ? ORDER BY id DESC LIMIT ?", (asset_id, limit))


def latest(asset_id):
    return one("SELECT * FROM health_readings WHERE asset_id = ? ORDER BY id DESC LIMIT 1", (asset_id,))
