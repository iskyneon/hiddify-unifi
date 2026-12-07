"""Upgrade owned saved Core configurations while the installer holds its lock.

The caller stops the panel, manager, and connection units before invoking this
module. The CLI verifies inherited lock fd 7; it must not acquire another flock
on the same file. No native UniFi request or subscription parsing occurs here.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import stat
import time

from .connections import ConnectionError, bundle, folder, read_file, records, sha
from .endpoint import EndpointError, migrate_managed_config
from .subscriptions import atomic_write

JOURNAL = ("core.previous.json", "rollback.json")


class MigrationError(ValueError):
    """A safe migration failure; never expose saved configuration contents."""


def _encoded(value):
    return (json.dumps(value, sort_keys=True) + "\n").encode()


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(path, payload):
    atomic_write(path, payload)
    # Make the journal's rename durable before replacing the active config.
    _sync_directory(path.parent)


def _remove_journal(path):
    for name in JOURNAL:
        (path / name).unlink(missing_ok=True)
    _sync_directory(path)


def _restore(plan):
    path = plan["path"]
    # A failure during post-commit cleanup may already have removed one backup.
    # Re-establish the complete existing recovery protocol before restoration.
    _write(path / "core.previous.json", plan["before_core"])
    _write(path / "rollback.json", plan["before_record"])
    _write(path / "connection.json", plan["marker"])
    _write(path / "core.json", plan["before_core"])
    _write(path / "connection.json", plan["before_record"])
    _remove_journal(path)


def migrate(root, *, transform=None, clock=None):
    """Plan every eligible connection before writes, then commit per slot.

    The caller must already hold the installation lock with all writers and
    managed engines stopped. Existing transactions or recovery files are
    skipped without modification. Earlier successful slots remain committed
    if a later slot fails; both config shapes work with the previous runtime.
    """
    root = Path(root)
    transform = transform or migrate_managed_config
    now = (clock or time.time)()
    result = {"migrated": [], "unchanged": [], "skipped": []}
    plans = []
    try:
        if root.is_symlink():
            raise ConnectionError("Managed connection storage is symlinked")
        saved = records(root, strict=True)
        for record in saved:
            slot = record["slot"]
            path = folder(root, slot)
            if record.get("transaction") is not None:
                result["skipped"].append({"slot": slot, "reason": "pending-operation"})
                continue
            if any((path / name).exists() for name in JOURNAL):
                result["skipped"].append({"slot": slot, "reason": "recovery-files"})
                continue
            identity, _, core = bundle(root, record)
            updated = transform(core, slot, identity)
            if not isinstance(updated, bytes) or not updated or len(updated) > 2 * 1024 * 1024:
                raise MigrationError("Managed configuration migration produced an invalid result")
            if updated == core:
                result["unchanged"].append(slot)
                continue
            marker = copy.deepcopy(record)
            marker.update(generation=record["generation"] + 1, updated_at=now,
                          transaction={"kind": "update", "submitted": False},
                          state="connecting" if record["enabled"] else "disabled",
                          message="Updating the local WireGuard configuration")
            committed = copy.deepcopy(marker)
            committed["files"]["core.json"] = sha(updated)
            committed.update(transaction=None, healthy=False, health_checked=None,
                             public_ip=None, latency_ms=None, engine_error=None,
                             native_handshake=None, native_handshake_state="pending",
                             message="Checking the local WireGuard configuration" if record["enabled"] else "")
            plans.append({"slot": slot, "path": path, "before_core": core,
                          "before_record": read_file(path / "connection.json", 65536),
                          "marker": _encoded(marker), "after_core": updated,
                          "after_record": _encoded(committed)})
    except (ConnectionError, EndpointError, MigrationError) as error:
        raise MigrationError(str(error) + "; no files were changed") from error
    except (OSError, ValueError, TypeError) as error:
        raise MigrationError("Managed connection migration validation failed; no files were changed") from error

    for plan in plans:
        path = plan["path"]
        try:
            _write(path / "core.previous.json", plan["before_core"])
            _write(path / "rollback.json", plan["before_record"])
            _write(path / "connection.json", plan["marker"])
            _write(path / "core.json", plan["after_core"])
            _write(path / "connection.json", plan["after_record"])
            _remove_journal(path)
        except Exception as error:
            try:
                _restore(plan)
            except Exception:
                raise MigrationError("Managed connection " + str(plan["slot"])
                                     + " migration failed; local recovery is pending") from error
            raise MigrationError("Managed connection " + str(plan["slot"])
                                 + " migration failed; the previous configuration was restored") from error
        result["migrated"].append(plan["slot"])
    return result


def verify_inherited_lock(root, descriptor):
    """Validate the installer's open lock descriptor without reacquiring it."""
    try:
        opened = os.fstat(descriptor)
        expected = (Path(root) / ".connections.lock").lstat()
        if (not stat.S_ISREG(opened.st_mode) or not stat.S_ISREG(expected.st_mode)
                or opened.st_uid != os.geteuid() or expected.st_uid != os.geteuid()
                or (opened.st_dev, opened.st_ino) != (expected.st_dev, expected.st_ino)):
            raise ValueError()
    except (OSError, ValueError, TypeError) as error:
        raise MigrationError("An inherited lock for this managed connection directory is required") from error


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/data/hiddify-native"))
    parser.add_argument("--lock-fd", type=int, choices=[7], required=True)
    args = parser.parse_args(argv)
    try:
        if os.geteuid() != 0:
            raise MigrationError("Saved connection migration must run as root")
        verify_inherited_lock(args.root, args.lock_fd)
        print(json.dumps(migrate(args.root), sort_keys=True))
    except MigrationError as error:
        print(json.dumps({"error": str(error)}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
