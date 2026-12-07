"""Bounded local Events and real connection observations for Health Check.

Observations cover only the daemon's sampling interval. A missed interval stays
unknown; historical availability never fills a service restart with success.
No Core output, proxy credentials or subscription URLs are recorded here.
"""
from __future__ import annotations

from contextlib import contextmanager
import math
import os
from pathlib import Path
import re
import sqlite3
import time

RETENTION = 48 * 3600
MAX_EVENTS = 1000
MAX_SEGMENTS = 600
LATENCY_WINDOW = 300
MAX_LATENCY_POINTS = 100
STATES = {"online", "failover", "offline", "disabled", "unknown"}
MESSAGES = {
    "online": "Connection is online", "failover": "Connection is online on a recovery candidate",
    "offline": "Connection is offline", "disabled": "Connection is stopped",
    "unknown": "Connection state is not currently verified",
}


def _identity(record):
    if not isinstance(record, dict) or not re.fullmatch(r"[a-f0-9]{32}", str(record.get("connection_id", ""))):
        return None
    slot = record.get("slot")
    if type(slot) is not int or not 1 <= slot <= 4:
        return None
    name = record.get("name", "Connection")
    if not isinstance(name, str) or not 1 <= len(name) <= 64 or any(ord(c) < 32 for c in name):
        name = "Connection"
    return record["connection_id"], slot, name


@contextmanager
def _database(root):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "telemetry.sqlite3"
    if path.is_symlink():
        raise ValueError("Telemetry database could not be verified")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    os.fchmod(fd, 0o600)
    os.close(fd)
    db = sqlite3.connect(path, timeout=3)
    try:
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("CREATE TABLE IF NOT EXISTS connections (connection_id TEXT PRIMARY KEY, slot INTEGER, name TEXT, seen REAL)")
        db.execute("CREATE TABLE IF NOT EXISTS observations (id INTEGER PRIMARY KEY, connection_id TEXT, start REAL, end REAL, state TEXT)")
        db.execute("CREATE INDEX IF NOT EXISTS history_lookup ON observations(connection_id, start)")
        db.execute("CREATE TABLE IF NOT EXISTS latency_samples (connection_id TEXT, timestamp REAL, latency_ms REAL, PRIMARY KEY(connection_id, timestamp))")
        db.execute("CREATE INDEX IF NOT EXISTS latency_retention ON latency_samples(timestamp)")
        db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp REAL, connection_id TEXT, name TEXT, kind TEXT, message TEXT)")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _prune(db, now):
    db.execute("DELETE FROM observations WHERE end < ?", (now - RETENTION,))
    db.execute("DELETE FROM latency_samples WHERE timestamp < ?", (now - RETENTION,))
    db.execute("DELETE FROM connections WHERE seen < ?", (now - RETENTION,))
    db.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT ?)", (MAX_EVENTS,))


def _event(db, identity, kind, message, now):
    cid, name = (identity[0], identity[2]) if identity else (None, "Hiddify Client")
    db.execute("INSERT INTO events(timestamp,connection_id,name,kind,message) VALUES (?,?,?,?,?)", (now, cid, name, kind, message))


def event(root, record, kind, message, now=None):
    """Callers pass fixed, sanitized messages, never a caught exception."""
    if not isinstance(kind, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", kind):
        raise ValueError("Invalid event kind")
    if not isinstance(message, str) or not 1 <= len(message) <= 240 or any(ord(c) < 32 for c in message):
        raise ValueError("Invalid event message")
    now = time.time() if now is None else now
    with _database(root) as db:
        _event(db, _identity(record), kind, message, now)
        _prune(db, now)


def observed_state(record):
    state = record.get("state")
    if state == "online":
        return "failover" if record.get("failover_active") is True else "online"
    if state == "disabled" and record.get("enabled") is False:
        return "disabled"
    if state in {"offline", "error"}:
        return "offline"
    # Provisioning, stale probes, unavailable native state and conflicts do
    # not establish either working or failed packet delivery.
    return "unknown"


def _record_latency(db, item, cid, state, now):
    checked = item.get("health_checked")
    valid_for = item.get("health_valid_for", 45)
    valid_for = valid_for if type(valid_for) is int and 45 <= valid_for <= 180 else 45
    if (type(checked) not in (int, float) or not math.isfinite(checked)
            or not 0 <= now - checked <= valid_for):
        return
    value = item.get("latency_ms")
    verified = all(item.get(key) is True for key in (
        "healthy", "enabled", "native_available", "native_verified", "native_enabled"))
    if (state not in ("online", "failover") or not verified
            or type(value) not in (int, float) or not math.isfinite(value)
            or not 0 <= value <= 300000):
        value = None
    # A two-second observation tick must not invent another measurement from
    # the previous health check. Failed checks are real samples with a gap.
    db.execute("INSERT OR IGNORE INTO latency_samples VALUES (?,?,?)", (cid, checked, value))


def record(root, records, now=None, interval=2):
    now = time.time() if now is None else float(now)
    interval = max(1, min(10, float(interval)))
    with _database(root) as db:
        for item in records:
            identity = _identity(item)
            if identity is None:
                continue
            cid, slot, name = identity
            state = observed_state(item)
            _record_latency(db, item, cid, state, now)
            db.execute("INSERT INTO connections VALUES (?,?,?,?) ON CONFLICT(connection_id) DO UPDATE SET slot=excluded.slot,name=excluded.name,seen=excluded.seen", (cid, slot, name, now))
            previous = db.execute("SELECT id,start,end,state FROM observations WHERE connection_id=? ORDER BY start DESC LIMIT 1", (cid,)).fetchone()
            if previous and previous[1] > now:
                continue  # A wall-clock correction cannot extend a future row.
            if previous and previous[3] == state and previous[2] >= now - min(0.5, interval / 4):
                db.execute("UPDATE observations SET end=? WHERE id=?", (max(now + interval, previous[2]), previous[0]))
            else:
                if previous and previous[2] > now:
                    db.execute("UPDATE observations SET end=? WHERE id=?", (now, previous[0]))
                db.execute("INSERT INTO observations(connection_id,start,end,state) VALUES (?,?,?,?)", (cid, now, now + interval, state))
                if not previous or previous[3] != state:
                    _event(db, identity, "state", MESSAGES[state], now)
        _prune(db, now)


def events(root, limit=100, now=None):
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Choose between 1 and 200 events")
    with _database(root) as db:
        rows = db.execute("SELECT id,timestamp,connection_id,name,kind,message FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    keys = ("id", "timestamp", "connection_id", "name", "kind", "message")
    return {"events": [dict(zip(keys, row)) for row in rows], "updated": time.time() if now is None else now}


def _chart_segments(segments, start, end):
    """Keep the response bounded without inventing success inside mixed spans.

    Availability is calculated from exact observations before this display-only
    reduction. A bucket has a known state only when that state covers it fully.
    """
    if len(segments) <= MAX_SEGMENTS:
        return segments, False, 0
    resolution = (end - start) / MAX_SEGMENTS
    reduced, position = [], 0
    for index in range(MAX_SEGMENTS):
        a = start + index * resolution
        b = end if index == MAX_SEGMENTS - 1 else start + (index + 1) * resolution
        while position < len(segments) and segments[position]["end"] <= a:
            position += 1
        item = segments[position] if position < len(segments) else None
        state = item["state"] if item and item["start"] <= a and item["end"] >= b else "unknown"
        if reduced and reduced[-1]["state"] == state:
            reduced[-1]["end"] = b
        else:
            reduced.append({"start": a, "end": b, "state": state})
    return reduced, True, resolution


def history(root, hours=24, now=None, current=None, health_interval=10, health_timeout=8):
    if type(hours) is not int or hours not in (1, 24):
        raise ValueError("Choose 1 hour or 24 hours of history")
    end = time.time() if now is None else float(now)
    start = end - hours * 3600
    latency_start = end - LATENCY_WINDOW
    gap_seconds = 2 * health_interval + health_timeout
    result = []
    identities = {_identity(item)[0]: _identity(item) for item in (current or []) if _identity(item)}
    with _database(root) as db:
        saved = db.execute("SELECT connection_id,slot,name FROM connections WHERE seen>=? ORDER BY slot,seen", (start,)).fetchall()
        if current is None:
            identities = {row[0]: row for row in saved}
        for cid, slot, name in identities.values():
            rows = db.execute("SELECT start,end,state FROM observations WHERE connection_id=? AND end>? AND start<? ORDER BY start", (cid, start, end)).fetchall()
            segments = []
            cursor = start
            totals = {state: 0.0 for state in STATES}
            def append(a, b, state):
                if b <= a:
                    return
                totals[state] += b - a
                if segments and segments[-1]["state"] == state and abs(segments[-1]["end"] - a) < 0.001:
                    segments[-1]["end"] = b
                else:
                    segments.append({"start": a, "end": b, "state": state})
            for a, b, state in rows:
                a, b = max(a, start, cursor), min(b, end)
                append(cursor, a, "unknown")
                append(a, b, state if state in STATES else "unknown")
                cursor = max(cursor, b)
            append(cursor, end, "unknown")
            active = totals["online"] + totals["failover"] + totals["offline"]
            segments, summarized, resolution = _chart_segments(segments, start, end)
            latency_rows = db.execute(
                "SELECT timestamp,latency_ms FROM latency_samples WHERE connection_id=? "
                "AND timestamp>=? AND timestamp<=? ORDER BY timestamp DESC LIMIT ?",
                (cid, latency_start, end, MAX_LATENCY_POINTS)).fetchall()
            result.append({"connection_id": cid, "slot": slot, "name": name, "segments": segments,
                           "summarized": summarized, "resolution_seconds": resolution,
                           "latency": {"start": latency_start, "end": end, "gap_seconds": gap_seconds,
                                       "points": [{"timestamp": stamp, "latency_ms": value}
                                                  for stamp, value in reversed(latency_rows)]},
                           "availability": round(100 * (totals["online"] + totals["failover"]) / active, 2) if active else None,
                           "observed_seconds": round(sum(totals.values()) - totals["unknown"], 2)})
    return {"start": start, "end": end, "updated": end, "connections": result}
