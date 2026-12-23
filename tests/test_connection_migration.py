"""Saved-config upgrade boundaries and the existing runtime recovery protocol."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from hiddify_unifi import connection_migration as migration
from hiddify_unifi import connections
from hiddify_unifi.connection_runtime import ConnectionRuntime
from hiddify_unifi.endpoint import render
from hiddify_unifi.subscriptions import atomic_write
from test_endpoint import identity, legacy_config, selected_id, source


class InterruptedMigration(BaseException):
    pass


class MigrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.now = 1000

    def save(self, slot=1, enabled=True):
        parsed, owned = source(), identity(slot)
        prepared = render(parsed, selected_id(parsed), slot, owned)
        if slot == 1:
            old = legacy_config()
        else:
            old = json.loads(prepared["config"])
            del old["dns"]
            del old["route"]["default_interface"]
            del old["route"]["default_domain_resolver"]
            del old["outbounds"][0]["inet4_bind_address"]
            del old["outbounds"][0]["inet6_bind_address"]
        path = self.root / "managed" / str(slot)
        payloads = {"core.json": json.dumps(old).encode(),
                    "native-client.conf": prepared["native_config"].encode(),
                    "identity.json": json.dumps(owned).encode()}
        for name, payload in payloads.items():
            atomic_write(path / name, payload)
        record = {"schema": 1, "owner": connections.OWNER, "slot": slot,
                  "generation": 3, "connection_id": format(slot, "032x"),
                  "name": "Saved VPN " + str(slot), "alias": "main",
                  "endpoint_id": selected_id(parsed), "endpoint_name": "Saved server",
                  "protocol": "vless", "network_id": format(slot, "024x"),
                  "enabled": enabled, "state": "online" if enabled else "disabled",
                  "health_port": 53100 + slot, "healthy": True,
                  "health_checked": self.now, "public_ip": "203.0.113.8", "latency_ms": 19,
                  "native_handshake": self.now, "native_handshake_state": "fresh",
                  "files": {name: connections.sha(data) for name, data in payloads.items()},
                  "transaction": None, "updated_at": self.now}
        connections.write_record(self.root, record)
        return record

    def snapshot(self):
        return {str(path.relative_to(self.root)): path.read_bytes()
                for path in self.root.rglob("*") if path.is_file()}

    def recover(self, slot=1):
        engine = MagicMock()
        daemon = ConnectionRuntime(self.root, runtime=engine, native_reader=lambda: [],
                                   handshake_reader=lambda: [], clock=lambda: self.now + 121)
        try:
            recovered = daemon._recover_interrupted_transaction(connections.read_record(self.root, slot))
        finally:
            daemon.close()
        engine.stop.assert_called_once_with(slot)
        return recovered

    def test_migration_preserves_native_identity_selection_and_subscriptions(self):
        before = self.save()
        disabled = self.save(2, enabled=False)
        atomic_write(self.root / "subscriptions/main/source", b"private-subscription-content")
        snapshots = self.snapshot()
        result = migration.migrate(self.root, clock=lambda: self.now)
        self.assertEqual(result, {"migrated": [1, 2], "unchanged": [], "skipped": []})
        for original in (before, disabled):
            slot = original["slot"]
            current = connections.read_record(self.root, slot)
            for field in ("connection_id", "network_id", "name", "alias", "endpoint_id", "enabled"):
                self.assertEqual(current[field], original[field])
            self.assertEqual(current["generation"], original["generation"] + 1)
            self.assertEqual(current["state"], "connecting" if original["enabled"] else "disabled")
            self.assertIsNone(current["transaction"])
            self.assertFalse(current["healthy"])
            self.assertIsNone(current["health_checked"])
            self.assertIsNone(current["native_handshake"])
            connections.bundle(self.root, current)
            path = self.root / "managed" / str(slot)
            for name in ("identity.json", "native-client.conf"):
                self.assertEqual((path / name).read_bytes(), snapshots[f"managed/{slot}/{name}"])
                self.assertEqual(current["files"][name], original["files"][name])
            self.assertEqual(json.loads((path / "core.json").read_bytes())["route"]["default_interface"], "lo")
            self.assertTrue(all(not (path / name).exists() for name in migration.JOURNAL))
            self.assertTrue(all(file.stat().st_mode & 0o777 == 0o600 for file in path.iterdir()))
        self.assertEqual((self.root / "subscriptions/main/source").read_bytes(), b"private-subscription-content")
        stable = self.snapshot()
        self.assertEqual(migration.migrate(self.root, clock=lambda: self.now + 10),
                         {"migrated": [], "unchanged": [1, 2], "skipped": []})
        self.assertEqual(self.snapshot(), stable)

    def test_upgrade_with_orphaned_atomic_write_preserves_native_identity(self):
        before = self.save()
        path = self.root / "managed/1"
        native = (path / "native-client.conf").read_bytes()
        with tempfile.NamedTemporaryFile(prefix=".pending-", dir=path, delete=False) as pending:
            pending.write(b"interrupted write")
        self.assertEqual(migration.migrate(self.root, clock=lambda: self.now)["migrated"], [1])
        current = connections.read_record(self.root, 1)
        self.assertEqual(current["network_id"], before["network_id"])
        self.assertEqual(current["connection_id"], before["connection_id"])
        self.assertEqual((path / "native-client.conf").read_bytes(), native)
        self.assertEqual(Path(pending.name).read_bytes(), b"interrupted write")
        connections.bundle(self.root, current)

    def test_invalid_later_hash_refuses_before_changing_an_earlier_slot(self):
        self.save()
        self.save(2)
        with (self.root / "managed/2/core.json").open("ab") as stream:
            stream.write(b" ")
        before = self.snapshot()
        with self.assertRaisesRegex(migration.MigrationError, "integrity.*no files were changed"):
            migration.migrate(self.root)
        self.assertEqual(self.snapshot(), before)

    def test_unknown_later_shape_with_valid_hash_refuses_before_any_write(self):
        self.save()
        second = self.save(2)
        path = self.root / "managed/2/core.json"
        config = json.loads(path.read_bytes())
        config["route"]["unexpected_private_field"] = "private-value"
        atomic_write(path, json.dumps(config).encode())
        second["files"]["core.json"] = connections.sha(path.read_bytes())
        connections.write_record(self.root, second)
        before = self.snapshot()
        with self.assertRaisesRegex(migration.MigrationError, "not recognized.*no files were changed") as error:
            migration.migrate(self.root)
        self.assertNotIn("private-value", str(error.exception))
        self.assertEqual(self.snapshot(), before)

    def test_pending_transactions_and_preexisting_recovery_files_are_skipped(self):
        pending = self.save()
        pending["transaction"] = {"kind": "update", "submitted": False}
        connections.write_record(self.root, pending)
        self.save(2)
        atomic_write(self.root / "managed/2/core.previous.json", b"owned-prior-recovery")
        before = self.snapshot()
        transform = MagicMock()
        self.assertEqual(migration.migrate(self.root, transform=transform), {
            "migrated": [], "unchanged": [], "skipped": [
                {"slot": 1, "reason": "pending-operation"},
                {"slot": 2, "reason": "recovery-files"}]})
        transform.assert_not_called()
        self.assertEqual(self.snapshot(), before)

    def test_interruption_after_core_write_is_recovered_by_existing_daemon(self):
        original = self.save()
        before = self.snapshot()
        write = migration._write

        def interrupted(path, payload):
            write(path, payload)
            if path.name == "core.json":
                raise InterruptedMigration()

        with patch.object(migration, "_write", side_effect=interrupted):
            with self.assertRaises(InterruptedMigration):
                migration.migrate(self.root, clock=lambda: self.now)
        pending = connections.read_record(self.root, 1)
        self.assertEqual(pending["transaction"], {"kind": "update", "submitted": False})
        self.assertEqual(pending["generation"], original["generation"] + 1)
        with tempfile.NamedTemporaryFile(prefix=".pending-", dir=self.root / "managed/1", delete=False) as orphan:
            orphan.write(b"partial commit")
        recovered = self.recover()
        self.assertEqual(Path(orphan.name).read_bytes(), b"partial commit")
        self.assertIsNone(recovered["transaction"])
        self.assertEqual(recovered["generation"], original["generation"] + 2)
        self.assertEqual(recovered["network_id"], original["network_id"])
        connections.bundle(self.root, recovered)
        for name in ("core.json", "native-client.conf", "identity.json"):
            self.assertEqual((self.root / "managed/1" / name).read_bytes(), before["managed/1/" + name])
        self.assertTrue(all(not (self.root / "managed/1" / name).exists() for name in migration.JOURNAL))

    def test_ordinary_failure_restores_exact_owned_record_and_core(self):
        self.save()
        before = self.snapshot()
        write = migration._write
        failed = False

        def fail_once(path, payload):
            nonlocal failed
            write(path, payload)
            if path.name == "core.json" and not failed:
                failed = True
                raise OSError("private operating-system detail")

        with patch.object(migration, "_write", side_effect=fail_once):
            with self.assertRaisesRegex(migration.MigrationError, "previous configuration was restored") as error:
                migration.migrate(self.root, clock=lambda: self.now)
        self.assertNotIn("private", str(error.exception))
        self.assertEqual(self.snapshot(), before)

    def test_failed_rollback_retains_a_recoverable_update_journal(self):
        original = self.save()
        before_core = (self.root / "managed/1/core.json").read_bytes()
        write = migration._write
        failed = False

        def cannot_restore(path, payload):
            nonlocal failed
            if path.name == "connection.json" and json.loads(payload).get("transaction") is None:
                failed = True
                raise OSError("commit failure")
            if failed and path.name == "core.json" and payload == before_core:
                raise OSError("rollback failure")
            write(path, payload)

        with patch.object(migration, "_write", side_effect=cannot_restore):
            with self.assertRaisesRegex(migration.MigrationError, "local recovery is pending"):
                migration.migrate(self.root, clock=lambda: self.now)
        path = self.root / "managed/1"
        self.assertTrue(all((path / name).exists() for name in migration.JOURNAL))
        self.assertEqual(connections.read_record(self.root, 1)["transaction"],
                         {"kind": "update", "submitted": False})
        recovered = self.recover()
        self.assertEqual((path / "core.json").read_bytes(), before_core)
        self.assertEqual(recovered["connection_id"], original["connection_id"])
        connections.bundle(self.root, recovered)

    def test_inherited_lock_must_be_this_owned_regular_file(self):
        lock_path = self.root / ".connections.lock"
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        other = os.open(self.root / "another-lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            migration.verify_inherited_lock(self.root, descriptor)
            with self.assertRaises(migration.MigrationError):
                migration.verify_inherited_lock(self.root, other)
            lock_path.unlink()
            lock_path.symlink_to(self.root / "another-lock")
            with self.assertRaises(migration.MigrationError):
                migration.verify_inherited_lock(self.root, other)
        finally:
            os.close(descriptor)
            os.close(other)

    def test_cli_requires_root_before_accessing_connections(self):
        with patch.object(migration.os, "geteuid", return_value=1234), patch.object(
                migration, "migrate") as change, patch("builtins.print") as output:
            with self.assertRaises(SystemExit) as result:
                migration.main(["--root", str(self.root), "--lock-fd", "7"])
        self.assertEqual(result.exception.code, 1)
        change.assert_not_called()
        self.assertIn("must run as root", output.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
