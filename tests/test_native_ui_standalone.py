"""Independent native UI lifecycle with the real structural adapter."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import test_native_ui_adapter as fixtures
from hiddify_unifi import native_ui_adapter as adapter
from hiddify_unifi import native_ui_standalone as standalone
from hiddify_unifi.native_ui import stage, unstage
from hiddify_unifi.native_ui_sync import _locks


class StandaloneLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.StandaloneAdapterTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.fixture(adapter.BINDINGS11_1_61)
        self.fs = self.fixture.fs
        self.root = self.fs / "data/hiddify-native"
        self.owned = self.root / "native-ui"
        self.owned.rmdir()
        self.base = self.fixture.base
        self.settings = self.base / "react/js/settings.fixture.js"
        self.layout = self.base / "react/js/settings-vpn-layout.fixture.js"
        self.portal = self.fs / adapter.PORTAL.lstrip("/")
        self.stock = {path: path.read_bytes() for path in (self.settings, self.layout, self.portal)}
        self.locks = self.fs / "run"
        self.locks.mkdir()
        self.nginx = self.fs / str(standalone.NGINX).lstrip("/")
        self.nginx.parent.mkdir(parents=True)
        self.nginx.write_bytes(b"# untouched vendor route\n# HIDDIFY-NATIVE-BEGIN\n# API remains separate\n# HIDDIFY-NATIVE-END\n")
        self.loader = self.fs / str(standalone.PUBLIC_LOADER).lstrip("/")
        self.source = self.fs / "native-panel.js"
        self.source.write_bytes((Path(__file__).parents[1] / "web/native-panel.js").read_bytes())
        stage(self.root, self.source)
        self.reloads = []

    def state(self):
        return standalone.status(self.root, filesystem=self.fs)

    def sync(self, reload_nginx=None, **options):
        with patch.object(standalone.os, "geteuid", return_value=0):
            return standalone.sync(self.root, filesystem=self.fs, lock_root=self.locks,
                                   reload_nginx=reload_nginx or (lambda: self.reloads.append("reload")), **options)

    def upgrade(self):
        self.source.write_bytes(self.source.read_bytes() + b"\n// independent-upgrade-fixture\n")
        stage(self.root, self.source)

    def test_native_install_upgrade_remove_never_requires_awg(self):
        before_nginx = self.nginx.read_bytes()
        first = self.sync()
        self.assertEqual(first["state"], "current")
        self.assertEqual(first["compositor"], "hiddify")
        self.assertTrue(first["embedded_current"] and first["served_current"])
        self.assertIn(b"/settings/vpn/hiddify", self.settings.read_bytes())
        self.assertIn(b"UniFi Integration", self.settings.read_bytes())
        self.assertIn(b"React=i(902503)", self.settings.read_bytes())
        self.assertIn(b"Button=i(896348)", self.settings.read_bytes())
        self.assertIn(b"Input=i(215216)", self.settings.read_bytes())
        self.assertIn(b"Hiddify Client", self.layout.read_bytes())
        self.assertIn(adapter.CACHE_SCRIPT.encode(), self.portal.read_bytes())
        self.assertIn(b"/proxy/network/hiddify-native/cache-loader.js", self.nginx.read_bytes())
        self.assertIn(b'Cache-Control "no-store"', self.nginx.read_bytes())
        self.assertNotIn(b"Amnezia", self.settings.read_bytes() + self.layout.read_bytes())
        first_loader = self.loader.read_bytes()
        self.assertEqual(self.loader.stat().st_mode & 0o777, 0o644)
        self.assertEqual((self.owned / "manifest.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.owned.stat().st_mode & 0o777, 0o700)
        self.assertFalse(self.sync()["changed"])
        self.upgrade()
        self.assertEqual(self.state()["state"], "stale")
        self.assertEqual(self.sync()["state"], "current")
        self.assertIn(b"independent-upgrade-fixture", self.settings.read_bytes())
        self.assertNotEqual(first_loader, self.loader.read_bytes())
        self.assertEqual(self.settings.read_bytes().count(b"790004(e,t,i){"), 1)
        self.assertEqual(self.portal.read_bytes().count(adapter.CACHE_SCRIPT.encode()), 1)
        unstage(self.root)
        self.assertEqual(self.sync()["state"], "detached")
        for path, data in self.stock.items():
            self.assertEqual(path.read_bytes(), data, str(path))
        self.assertEqual(self.nginx.read_bytes(), before_nginx)
        self.assertFalse(self.owned.exists())
        self.assertFalse(self.loader.exists())
        self.assertEqual(self.sync()["state"], "absent")
        self.assertFalse((self.fs / "data/awg-native").exists())
        self.assertFalse((self.fs / "opt/amnezia-unifi").exists())

    def test_nginx_bytes_are_restored_with_or_without_final_newline(self):
        for final in (b"", b"\n"):
            with self.subTest(final=final):
                original = b"# foreign nginx block\nlocation /foreign { return 200; }" + final
                self.nginx.write_bytes(original)
                self.sync()
                unstage(self.root)
                self.sync()
                self.assertEqual(self.nginx.read_bytes(), original)
                stage(self.root, self.source)

    def test_network10_lifecycle_owns_only_its_active_settings_and_portal(self):
        self.fixture.fixture(adapter.BINDINGS10, modern=False)
        stock = {path: path.read_bytes() for path in (self.settings, self.layout, self.portal)}
        self.assertEqual(self.sync()["state"], "current")
        manifest = json.loads((self.owned / "manifest.json").read_text())
        self.assertEqual({item["source"] for item in manifest}, {"settings.js", "portal-index.html"})
        self.assertIn(b'id:"hiddify"', self.settings.read_bytes())
        self.assertEqual(self.layout.read_bytes(), stock[self.layout])
        unstage(self.root)
        self.sync()
        for path, data in stock.items():
            self.assertEqual(path.read_bytes(), data)

    def test_lost_owned_route_is_repaired_even_when_vendor_assets_match(self):
        before_nginx = self.nginx.read_bytes()
        self.sync()
        before_settings = self.settings.read_bytes()
        self.nginx.write_bytes(before_nginx)
        self.assertFalse(self.state()["served_current"])
        self.assertEqual(self.sync()["state"], "current")
        self.assertEqual(self.settings.read_bytes(), before_settings)
        self.assertIn(standalone.BEGIN.encode(), self.nginx.read_bytes())

    def test_missing_loader_is_recreated_and_unknown_loader_is_not_overwritten(self):
        self.sync()
        before = self.loader.read_bytes()
        self.loader.unlink()
        self.assertNotEqual(self.state()["state"], "current")
        self.assertEqual(self.sync()["state"], "current")
        self.assertEqual(self.loader.read_bytes(), before)
        self.loader.write_bytes(b"foreign file")
        with self.assertRaisesRegex(ValueError, "ownership"):
            self.sync()
        self.assertEqual(self.loader.read_bytes(), b"foreign file")

    def test_reset_to_verified_original_is_repaired_by_maintenance(self):
        self.sync()
        patched = self.settings.read_bytes()
        self.settings.write_bytes(self.stock[self.settings])
        self.assertEqual(self.state()["state"], "stale")
        self.assertEqual(self.sync()["state"], "current")
        self.assertEqual(self.settings.read_bytes(), patched)

    def test_changed_active_runtime_does_not_reuse_old_js_backup(self):
        self.sync()
        entry = self.base / "react/js/swai.fixture.js"
        entry.write_bytes(entry.read_bytes() + b"/* changed dependencies */")
        before = {path: path.read_bytes() for path in (self.settings, self.layout, self.portal, self.nginx)}
        self.assertEqual(self.state()["state"], "stale")
        with self.assertRaisesRegex(ValueError, "dependencies changed"):
            self.sync()
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_new_active_stock_build_gets_new_originals_and_old_patches_detach(self):
        self.sync()
        metadata = json.loads((self.base / "manifest.json").read_text())
        for old_path in (self.settings, self.layout):
            new_name = old_path.name.replace("fixture", "updated")
            new_path = old_path.with_name(new_name)
            new_path.write_bytes(self.stock[old_path] + b"/* new vendor build */")
            metadata["prefetch"] = [value.replace(old_path.name, new_name) for value in metadata["prefetch"]]
        old_entry = self.base / metadata["uiIndex"]
        new_entry = old_entry.with_name("swai.updated.js")
        new_entry.write_bytes(old_entry.read_bytes() + b"/* new vendor runtime */")
        metadata["uiIndex"] = "react/js/" + new_entry.name
        (self.base / "manifest.json").write_text(json.dumps(metadata))
        self.assertEqual(self.sync()["state"], "current")
        self.assertEqual(self.settings.read_bytes(), self.stock[self.settings])
        self.assertEqual(self.layout.read_bytes(), self.stock[self.layout])
        self.assertIn(b"new vendor build", (self.owned / "backup/settings.js").read_bytes())
        new_settings = self.settings.with_name("settings.updated.js")
        self.assertIn(b"Hiddify", new_settings.read_bytes())
        unstage(self.root)
        self.sync()
        self.assertEqual(new_settings.read_bytes(), self.stock[self.settings] + b"/* new vendor build */")

    def test_unknown_vendor_changes_are_preserved_and_modified_own_patch_blocks_removal(self):
        self.sync()
        changed = self.settings.read_bytes() + b"/* unknown modification */"
        self.settings.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, "modified"):
            self.sync()
        unstage(self.root)
        with self.assertRaisesRegex(ValueError, "ownership proof"):
            self.sync()
        self.assertEqual(self.settings.read_bytes(), changed)
        self.assertTrue(self.owned.exists())

    def test_uninstall_preserves_vendor_file_replaced_by_firmware(self):
        self.sync()
        changed = b"new firmware asset which is not an owned Hiddify patch"
        self.settings.write_bytes(changed)
        unstage(self.root)
        result = self.sync()
        self.assertEqual(result["state"], "detached")
        self.assertEqual(result["preserved_vendor_assets"], 1)
        self.assertEqual(self.settings.read_bytes(), changed)
        self.assertEqual(self.layout.read_bytes(), self.stock[self.layout])

    def test_failed_install_restores_stock_and_does_not_claim_success(self):
        before_nginx = self.nginx.read_bytes()
        calls = []
        def reload():
            calls.append(1)
            if len(calls) == 1:
                raise OSError("nginx rejected fixture")
        with self.assertRaisesRegex(ValueError, "previous native UI and nginx files restored"):
            self.sync(reload)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.nginx.read_bytes(), before_nginx)
        for path, data in self.stock.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertFalse(self.owned.exists())
        self.assertFalse(self.loader.exists())
        self.assertFalse(self.state()["served_current"])

    def test_failed_upgrade_restores_previous_output_and_owned_metadata(self):
        self.sync()
        self.upgrade()
        paths = (self.settings, self.layout, self.portal, self.loader,
                 self.owned / "manifest.json", self.owned / "ui-build.json", self.nginx)
        before = {path: path.read_bytes() for path in paths}
        real_status = standalone.status
        calls = []
        def fail_final_verification(*args, **kwargs):
            calls.append(1)
            return real_status(*args, **kwargs) if len(calls) == 1 else {"state": "incomplete"}
        with patch.object(standalone, "status", side_effect=fail_final_verification):
            with self.assertRaisesRegex(ValueError, "verification failed"):
                self.sync()
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data, str(path))
        self.assertEqual(self.state()["state"], "stale")

    def test_failed_removal_restores_owned_assets_metadata_and_routes(self):
        self.sync()
        paths = (self.settings, self.layout, self.portal, self.loader,
                 self.owned / "manifest.json", self.owned / "ui-build.json", self.nginx)
        before = {path: path.read_bytes() for path in paths}
        unstage(self.root)
        calls = []
        def reload():
            calls.append(1)
            if len(calls) == 1:
                raise OSError("fixture reload failure")
        with self.assertRaisesRegex(ValueError, "previous native UI and nginx files restored"):
            self.sync(reload)
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data, str(path))
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.state()["state"], "stale")

    def test_foreign_nginx_and_unknown_ownership_files_are_not_overwritten(self):
        self.sync()
        foreign = self.owned / "unrelated.txt"
        foreign.write_text("operator data")
        self.upgrade()
        with self.assertRaisesRegex(ValueError, "Unrecognized files"):
            self.sync()
        self.assertEqual(foreign.read_text(), "operator data")
        foreign.unlink()
        changed = self.nginx.read_bytes().replace(b'Cache-Control "no-store"', b'Cache-Control "modified"')
        self.nginx.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, "nginx block was modified"):
            self.sync()
        self.assertEqual(self.nginx.read_bytes(), changed)

    def test_missing_unifi_assets_fail_without_any_native_write(self):
        (self.base / "manifest.json").unlink()
        before = self.nginx.read_bytes()
        with self.assertRaisesRegex(ValueError, "missing"):
            self.sync()
        self.assertFalse((self.owned / "manifest.json").exists())
        self.assertEqual(self.nginx.read_bytes(), before)
        self.assertFalse(self.state()["served_current"])

    def test_uninstalled_host_is_a_noop_without_unifi_or_awg(self):
        unstage(self.root)
        shutil.rmtree(self.base)
        self.assertEqual(self.state()["state"], "absent")
        self.assertFalse(self.sync()["changed"])

    def test_shared_ui_lock_is_bounded_before_mutation(self):
        with _locks(self.locks, 1):
            with self.assertRaisesRegex(ValueError, "busy"):
                self.sync(lock_timeout=0)
        for path, data in self.stock.items():
            self.assertEqual(path.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
