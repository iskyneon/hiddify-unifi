"""Check Hiddify nginx composer never edits Amnezia UniFi managed routes."""
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from hiddify_unifi import panel_routes

AWG = (
    "# UniFi nginx shared location include\n"
    "location /native { proxy_pass http://127.0.0.1:8000; }\n"
    "# AWG-NATIVE-BEGIN\n"
    "location /proxy/network/awg-native/ { proxy_pass http://unix:/run/awg-native/api.sock:/; }\n"
    "location = /awg-native-cache.js { alias /data/awg-native/cache-loader.js; }\n"
    "# AWG-NATIVE-END\n"
)
TEMPLATE = (Path(__file__).resolve().parents[1] /
            "deploy" / "hiddify-unifi-nginx.conf").read_text()
LEGACY_TEMPLATE = "# HIDDIFY-NATIVE-BEGIN\n" + "\n".join(
    "location = /proxy/network/hiddify-native/ui" + suffix + " {\n"
    "    include /usr/share/unifi-core/http/auth.conf;\n"
    "    alias /usr/share/hiddify-unifi-panel/" + name + ";\n}"
    for name, suffix in (("index.html", ""), ("app.js", "/app.js"),
                         ("styles.css", "/styles.css"))
) + "\n# HIDDIFY-NATIVE-END\n"


class RouteComposerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.nginx = root / "nginx.conf"
        self.template = root / "route.conf"
        self.nginx.write_text(AWG)
        self.template.write_text(TEMPLATE)
        self.lock = root / "ui.lock"
        self.lock_patch = patch.object(panel_routes, "LOCK", self.lock)
        self.lock_patch.start()
        self.addCleanup(self.lock_patch.stop)

    def test_exact_awg_block_is_preserved_and_update_is_idempotent(self):
        patched = panel_routes.compose(AWG, TEMPLATE)
        self.assertEqual(patched.count("# HIDDIFY-NATIVE-BEGIN"), 1)
        self.assertEqual(patched.count("# AWG-NATIVE-BEGIN"), 1)
        self.assertIn(AWG.split("# AWG-NATIVE-BEGIN")[1].split("# AWG-NATIVE-END")[0],
                      patched)
        self.assertEqual(panel_routes.compose(patched, TEMPLATE), patched)
        self.assertEqual(panel_routes.compose(patched, TEMPLATE, remove=True), AWG)
        self.assertEqual(panel_routes.compose(AWG, TEMPLATE, remove=True), AWG)

    def test_corrupted_ownership_marker_does_not_change_anything(self):
        broken = AWG + "# HIDDIFY-NATIVE-BEGIN\n"
        with self.assertRaises(panel_routes.RouteError):
            panel_routes.compose(broken, TEMPLATE)
        with self.assertRaises(panel_routes.RouteError):
            panel_routes.compose(AWG, "# HIDDIFY-NATIVE-BEGIN\n# HIDDIFY-NATIVE-END")

    def test_read_only_plan_does_not_modify_nginx(self):
        result = panel_routes.reconcile(self.nginx, self.template, dry_run=True)
        self.assertTrue(result["would_change"])
        self.assertFalse(result["changed"])
        self.assertEqual(self.nginx.read_text(), AWG)
        self.assertFalse(self.lock.exists())

    def test_safe_nginx_compose_and_rollback_on_validation_failure(self):
        checks = iter([True, False])
        with patch.object(panel_routes.os, "geteuid", lambda: 0), \
             patch.object(panel_routes, "_nginx_check",
                          lambda: next(checks)):
            with self.assertRaises(panel_routes.RouteError):
                panel_routes.reconcile(self.nginx, self.template)
        self.assertEqual(self.nginx.read_text(), AWG)

    def test_recovery_can_remove_owned_bad_nginx_block(self):
        composed = panel_routes.compose(AWG, TEMPLATE)
        self.nginx.write_text(composed)
        # nginx -t initially rejects the installed Hiddify block; removing
        # this exact owned block should still be permitted and then validated.
        checks = iter([True])
        with patch.object(panel_routes.os, "geteuid", lambda: 0), \
             patch.object(panel_routes, "_nginx_check",
                          lambda: next(checks)), \
             patch.object(panel_routes.subprocess, "run",
                          lambda *args, **kwargs: type("Result", (), {"returncode": 0})()):
            self.assertTrue(panel_routes.reconcile(
                self.nginx, self.template, remove=True)["changed"])
        self.assertEqual(self.nginx.read_text(), AWG)

    def test_reconcile_success_and_remove_only_hiddify_routes(self):
        runner = type("Result", (), {"returncode": 0})()
        with patch.object(panel_routes.os, "geteuid", lambda: 0), \
             patch.object(panel_routes, "_nginx_check", lambda: True), \
             patch.object(panel_routes.subprocess, "run",
                          lambda *args, **kwargs: runner):
            result = panel_routes.reconcile(self.nginx, self.template)
            self.assertTrue(result["changed"])
            self.assertIn("# AWG-NATIVE-BEGIN", self.nginx.read_text())
            self.assertIn("# HIDDIFY-NATIVE-BEGIN", self.nginx.read_text())
            self.assertFalse(panel_routes.reconcile(self.nginx, self.template)["changed"])
            result = panel_routes.reconcile(self.nginx, self.template, remove=True)
            self.assertTrue(result["changed"])
            self.assertEqual(self.nginx.read_text(), AWG)

    def test_never_embed_secrets_in_nginx_routes(self):
        self.assertNotIn("HIDDIFY_SUBSCRIPTION_URL", TEMPLATE)
        self.assertNotIn("PrivateKey", TEMPLATE)
        self.assertIn("include /usr/share/unifi-core/http/auth.conf;", TEMPLATE)
        self.assertNotIn("cors.conf", TEMPLATE)
        self.assertIn("unix:/run/hiddify-unifi-panel/admin.sock:", TEMPLATE)

    def test_native_api_remains_authenticated_and_removed_page_returns_404(self):
        self.assertIn("location /proxy/network/hiddify-native/api/", TEMPLATE)
        self.assertIn("include /usr/share/unifi-core/http/auth.conf;", TEMPLATE)
        self.assertIn("include /usr/share/unifi-core/http/proxy.conf;", TEMPLATE)
        self.assertRegex(TEMPLATE, r"location = /proxy/network/hiddify-native/ui\s*\{\s*return 404;")
        self.assertRegex(TEMPLATE, r"location \^~ /proxy/network/hiddify-native/ui/\s*\{\s*return 404;")
        self.assertNotIn("alias /usr/share/hiddify-unifi-panel/", TEMPLATE)
        self.assertNotIn("return 30", TEMPLATE)

    def test_upgrading_old_page_replaces_only_the_owned_nginx_block(self):
        legacy = AWG + "\n" + LEGACY_TEMPLATE
        updated = panel_routes.compose(legacy, TEMPLATE)
        self.assertIn(AWG, updated)
        self.assertNotIn("alias /usr/share/hiddify-unifi-panel/", updated)
        self.assertIn("proxy_pass http://unix:/run/hiddify-unifi-panel/admin.sock:/;", updated)
        self.assertEqual(panel_routes.compose(updated, TEMPLATE, remove=True), AWG)


class LegacyUICleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.public = self.root / "public"
        self.public.mkdir()
        self.template = self.root / "nginx.conf"
        self.template.write_text(LEGACY_TEMPLATE)
        self.backup = self.root / "backup"
        self.backup.mkdir()
        for name in panel_routes.LEGACY_ASSETS:
            (self.public / name).write_text("old " + name)
            (self.backup / name).write_text("old " + name)

    def test_removes_only_owned_assets_and_preserves_unrelated_files(self):
        foreign = self.public / "administrator.txt"
        foreign.write_text("keep exactly")
        panel_routes.remove_legacy_ui(self.public, self.template, self.backup)
        self.assertEqual(list(self.public.iterdir()), [foreign])
        self.assertEqual(foreign.read_text(), "keep exactly")
        self.assertEqual(len(list(self.backup.iterdir())), 3)
        panel_routes.remove_legacy_ui(self.public, self.template, self.backup)

    def test_empty_owned_directory_is_removed_and_missing_is_a_noop(self):
        panel_routes.remove_legacy_ui(self.public, self.template, self.backup)
        self.assertFalse(self.public.exists())
        panel_routes.remove_legacy_ui(self.public, self.template, self.backup)

    def test_changed_asset_aborts_before_any_removal(self):
        (self.public / "styles.css").write_text("changed during upgrade")
        with self.assertRaises(panel_routes.RouteError):
            panel_routes.remove_legacy_ui(self.public, self.template, self.backup)
        self.assertTrue(all((self.public / name).exists() for name in panel_routes.LEGACY_ASSETS))

    def test_unowned_routes_and_symlinked_assets_are_not_removed(self):
        self.template.write_text(TEMPLATE)
        with self.assertRaises(panel_routes.RouteError):
            panel_routes.remove_legacy_ui(self.public, self.template)
        self.template.write_text(LEGACY_TEMPLATE)
        target = self.root / "foreign.html"
        target.write_text("preserve")
        (self.public / "index.html").unlink()
        (self.public / "index.html").symlink_to(target)
        with self.assertRaises(panel_routes.RouteError):
            panel_routes.remove_legacy_ui(self.public, self.template)
        self.assertEqual(target.read_text(), "preserve")
        self.assertTrue((self.public / "app.js").is_file())

    def test_symlinked_public_directory_is_refused(self):
        alias = self.root / "public-link"
        alias.symlink_to(self.public, target_is_directory=True)
        with self.assertRaises(panel_routes.RouteError):
            panel_routes.remove_legacy_ui(alias, self.template)
        self.assertTrue((self.public / "index.html").is_file())


if __name__ == "__main__":
    unittest.main()
