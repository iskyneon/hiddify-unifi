"""Exercise optional module updates, publication proof and recovery rollback."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from hiddify_unifi.native_ui import stage, unstage
from hiddify_unifi.native_ui_sync import (
    NGINX, REQUIRED, SyncError, _Snapshot, _compositor, _locks, status, sync,
)


MODULE = '"use strict";\ni.d(t,{A:()=>Panel});\nconst React=i(602086);function Panel(){return "VERSION";}'
TARGET = "/usr/lib/unifi/webapps/ROOT/app-unifi/react/js/settings.fixture.js"


class NativeUISyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.fs = Path(self.temp.name)
        self.root = self.fs / "data/hiddify-native"
        self.awg = self.fs / "data/awg-native"
        self.locks = self.fs / "run"
        self.locks.mkdir()
        self.awg.mkdir(parents=True)
        self.root.mkdir(parents=True)
        for name in REQUIRED:
            (self.awg / name).write_text("# installed compositor fixture\n")
        self.vendor = self.fs / TARGET.lstrip("/")
        self.vendor.parent.mkdir(parents=True)
        self.old = b"vendor; /settings/vpn/hiddify; old Connections only"
        self.vendor.write_bytes(self.old)
        (self.awg / "settings.js").write_bytes(self.old)
        self.manifest = [{"source": "settings.js", "target": TARGET,
                          "original": hashlib.sha256(b"vendor").hexdigest(),
                          "allowed": [hashlib.sha256(self.old).hexdigest()]}]
        self.write_manifest(self.manifest)
        self.nginx = self.fs / str(NGINX).lstrip("/")
        self.nginx.parent.mkdir(parents=True)
        self.nginx.write_bytes(b"vendor nginx and existing AWG route\n")
        for name in ("recovery", "backup", "ui-history"):
            (self.awg / name).mkdir()
            (self.awg / name / "existing").write_text("preserved " + name)
        self.source = self.fs / "native-panel.js"
        self.stage("UniFi Integration")
        self.calls = []
        self.reloads = []

    def stage(self, version):
        self.source.write_text(MODULE.replace("VERSION", version))
        stage(self.root, self.source)

    def write_manifest(self, value):
        (self.awg / "manifest.json").write_text(json.dumps(value))

    def read_status(self):
        return status(self.root, self.awg, filesystem=self.fs)

    def compose(self, operation, awg):
        self.calls.append(operation)
        self.assertEqual(awg, self.awg)
        if operation == "check":
            return copy.deepcopy(self.manifest)
        source = self.root / "ui/native-panel.js"
        content = b"vendor;" + source.read_bytes() if source.exists() else b"vendor; no optional module"
        (awg / "settings.js").write_bytes(content)
        self.vendor.write_bytes(content)
        manifest = copy.deepcopy(self.manifest)
        manifest[0]["allowed"].append(hashlib.sha256(content).hexdigest())
        self.write_manifest(manifest)
        (awg / "recovery/existing").write_text("new registered UI payload")
        return manifest

    def synchronize(self, compositor=None, **options):
        with patch("hiddify_unifi.native_ui_sync.os.geteuid", return_value=0):
            return sync(self.root, self.awg, filesystem=self.fs, lock_root=self.locks,
                        compositor=compositor or self.compose,
                        reload_nginx=lambda: self.reloads.append("reload"), **options)

    def test_registered_route_is_not_current_module_proof(self):
        result = self.read_status()
        self.assertEqual(result["state"], "unverified")
        self.assertTrue(result["staged"])
        self.assertFalse(result["embedded_current"])
        self.assertFalse(result["served_current"])
        self.assertIn(b"/settings/vpn/hiddify", self.vendor.read_bytes())

    def test_sync_updates_old_embed_and_is_idempotent(self):
        result = self.synchronize()
        self.assertEqual(self.calls, ["check", "sync"])
        self.assertEqual(result["state"], "current")
        self.assertTrue(result["changed"])
        self.assertIn(b"UniFi Integration", self.vendor.read_bytes())
        marker = self.root / "ui/native-sync.json"
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.synchronize()["changed"])
        self.assertEqual(self.calls, ["check", "sync"])
        self.assertEqual(self.reloads, [])

    def test_module_upgrade_invalidates_proof_and_recomposes(self):
        self.synchronize()
        self.stage("new native feature")
        self.assertEqual(self.read_status()["state"], "stale")
        self.assertEqual(self.synchronize()["state"], "current")
        self.assertIn(b"new native feature", self.vendor.read_bytes())

    def test_served_asset_drift_cannot_report_success(self):
        self.synchronize()
        self.vendor.write_bytes(self.old)
        result = self.read_status()
        self.assertEqual(result["state"], "stale")
        self.assertTrue(result["embedded_current"])
        self.assertFalse(result["served_current"])

    def test_generated_asset_drift_cannot_report_success(self):
        self.synchronize()
        (self.awg / "settings.js").write_bytes(self.old)
        result = self.read_status()
        self.assertEqual(result["state"], "stale")
        self.assertFalse(result["embedded_current"])

    def test_removal_recomposes_and_verifies_detached_ui(self):
        self.synchronize()
        unstage(self.root)
        self.assertEqual(self.read_status()["state"], "stale")
        result = self.synchronize()
        self.assertEqual(result["state"], "detached")
        self.assertFalse(result["staged"])
        self.assertTrue(result["served_current"])
        self.assertNotIn(b"UniFi Integration", self.vendor.read_bytes())
        self.assertFalse(self.synchronize()["changed"])

    def test_absent_awg_uses_independent_native_compositor(self):
        shutil.rmtree(self.awg)
        independent = {"state": "current", "changed": True, "compositor": "hiddify",
                       "staged": True, "embedded_current": True, "served_current": True}
        with patch("hiddify_unifi.native_ui_standalone.sync", return_value=independent) as compose:
            result = self.synchronize()
        self.assertEqual(result, independent)
        self.assertEqual(compose.call_args.args, (self.root,))
        self.assertEqual(compose.call_args.kwargs["filesystem"], self.fs)
        self.assertEqual(self.calls, [])

    def test_partial_awg_install_is_an_explicit_failure(self):
        (self.awg / "prepare_install.py").unlink()
        with self.assertRaisesRegex(SyncError, "incomplete"):
            self.synchronize()
        self.assertEqual(self.vendor.read_bytes(), self.old)

    def test_failed_registration_restores_ui_nginx_and_recovery(self):
        self.synchronize()
        before = {p: p.read_bytes() for p in (self.awg / "settings.js", self.vendor,
                  self.awg / "manifest.json", self.nginx,
                  self.awg / "recovery/existing", self.root / "ui/native-sync.json")}
        self.stage("upgrade that fails")
        def fail(operation, awg):
            result = self.compose(operation, awg)
            if operation == "sync":
                self.nginx.write_text("partially updated nginx")
                (awg / "ui-history/new").write_text("incomplete history")
                raise SyncError("recovery registration failed")
            return result
        with self.assertRaisesRegex(SyncError, "previous native UI and recovery files restored"):
            self.synchronize(fail)
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data, str(path))
        self.assertFalse((self.awg / "ui-history/new").exists())
        self.assertEqual(self.reloads, ["reload"])
        self.assertEqual(self.read_status()["state"], "stale")

    def test_unpublished_output_rolls_back_without_success_marker(self):
        def unpublished(operation, awg):
            result = self.compose(operation, awg)
            if operation == "sync":
                self.vendor.write_bytes(self.old)
            return result
        with self.assertRaisesRegex(SyncError, "did not publish"):
            self.synchronize(unpublished)
        self.assertFalse((self.root / "ui/native-sync.json").exists())
        self.assertEqual((self.awg / "settings.js").read_bytes(), self.old)

    def test_failed_restore_retains_private_backup_and_reports_it(self):
        def fail(operation, awg):
            if operation == "sync":
                raise SyncError("fixture failure")
            return self.compose(operation, awg)
        with patch.object(_Snapshot, "restore", side_effect=OSError("restore failed")):
            with self.assertRaisesRegex(SyncError, "backup retained at") as raised:
                self.synchronize(fail)
        folder = Path(str(raised.exception).split("backup retained at ", 1)[1])
        self.addCleanup(shutil.rmtree, folder)
        self.assertTrue(folder.is_dir())
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)

    def test_lock_wait_is_bounded_and_changes_nothing(self):
        with _locks(self.locks, 1):
            with self.assertRaisesRegex(SyncError, "busy"):
                self.synchronize(lock_timeout=0)
        self.assertEqual(self.calls, [])

    def test_compositor_child_calls_installed_entry_points_in_order(self):
        (self.awg / "ui_adapter.py").write_text("def hiddify_module(): pass\n")
        (self.awg / "prepare_install.py").write_text(
            'def prepare(package, root, check_only=False):\n'
            '    with (root / "calls").open("a") as f: f.write("check\\n" if check_only else "prepare\\n")\n'
            '    return []\n')
        (self.awg / "maintain.py").write_text(
            'def maintain(root):\n'
            '    with (root / "calls").open("a") as f: f.write("maintain\\n")\n')
        (self.awg / "recovery.py").write_text(
            'from pathlib import Path\n'
            'def register():\n'
            '    with (Path(__file__).parent / "calls").open("a") as f: f.write("register\\n")\n')
        _compositor("check", self.awg)
        _compositor("sync", self.awg)
        self.assertEqual((self.awg / "calls").read_text(), "check\nprepare\nmaintain\nregister\n")
        (self.awg / "ui_adapter.py").write_text("# legacy compositor\n")
        shutil.rmtree(self.awg / "__pycache__", ignore_errors=True)
        with self.assertRaisesRegex(SyncError, "does not support"):
            _compositor("check", self.awg)

    def test_compositor_timeout_kills_helpers_before_rollback(self):
        process = Mock(pid=12345)
        process.communicate.side_effect = [subprocess.TimeoutExpired("compositor", 45), ("", "")]
        with patch("hiddify_unifi.native_ui_sync.subprocess.Popen", return_value=process), \
             patch("hiddify_unifi.native_ui_sync.os.killpg") as kill:
            with self.assertRaisesRegex(SyncError, "did not complete"):
                _compositor("sync", self.awg)
        kill.assert_called_once_with(12345, signal.SIGKILL)
        self.assertEqual(process.communicate.call_count, 2)


if __name__ == "__main__":
    unittest.main()
