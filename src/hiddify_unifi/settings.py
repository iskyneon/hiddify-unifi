"""Private, revision-checked health and candidate selection settings."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from .subscriptions import atomic_write, check_url, SubscriptionError

DEFAULTS = {
    "health_url": "https://1.1.1.1/cdn-cgi/trace",
    "health_interval": 10,
    "health_timeout": 8,
    "failure_threshold": 3,
    "failover_cooldown": 60,
    "candidate_concurrency": 2,
}
BOUNDS = {
    "health_interval": (5, 120), "health_timeout": (2, 30),
    "failure_threshold": (1, 10), "failover_cooldown": (15, 600),
    "candidate_concurrency": (1, 2),
}


class SettingsError(ValueError):
    """An operator-safe error without the rejected URL or file contents."""


def validate(value):
    if not isinstance(value, dict) or set(value) != set(DEFAULTS):
        raise SettingsError("Invalid health settings")
    result = dict(value)
    try:
        url = check_url(result["health_url"])
        if len(url) > 2048 or urlsplit(url).port not in (None, 443):
            raise ValueError()
    except (ValueError, SubscriptionError) as exc:
        raise SettingsError("Use a public HTTPS health URL on port 443, without credentials or a fragment") from exc
    for key, (low, high) in BOUNDS.items():
        if type(result[key]) is not int or not low <= result[key] <= high:
            raise SettingsError("Health setting is outside its permitted range")
    if result["health_timeout"] > result["health_interval"]:
        raise SettingsError("Health timeout must not exceed the check interval")
    return result


def load(root):
    path = Path(root) / "settings.json"
    if not path.exists() and not path.is_symlink():
        return dict(DEFAULTS)
    try:
        if path.is_symlink() or path.stat().st_size > 16384:
            raise ValueError()
        body = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(body, dict) or body.get("schema") != 1:
            raise ValueError()
        return validate(body["settings"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SettingsError("Saved health settings could not be verified") from exc


def revision(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def snapshot(root):
    values = load(root)
    return {"settings": values, "revision": revision(values)}


@contextmanager
def _lock(root):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(root / ".settings.lock", os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def update(root, value, expected_revision):
    validated = validate(value)
    with _lock(root):
        current = load(root)
        if not isinstance(expected_revision, str) or expected_revision != revision(current):
            raise SettingsError("Settings changed in another session; reopen Settings and review your changes")
        atomic_write(Path(root) / "settings.json", (json.dumps({"schema": 1, "settings": validated}, sort_keys=True) + "\n").encode())
    return {"settings": validated, "revision": revision(validated)}
