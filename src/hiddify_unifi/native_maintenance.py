"""Maintain Hiddify routes and native UI between product lifecycle operations."""
from __future__ import annotations

import fcntl
import os
from pathlib import Path

from . import native_ui_sync, panel_routes

LOCK = Path("/run/hiddify-native-lifecycle.lock")


def main():
    # Install/upgrade/removal hold this lock while replacing Python, UI and
    # service files. A timer tick during that work can wait for the next tick.
    descriptor = os.open(LOCK, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        panel_routes.reconcile()
        print(native_ui_sync.sync())
    finally:
        os.close(descriptor)


if __name__ == "__main__":
    main()
