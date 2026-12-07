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


if __name__ == "__main__":
    unittest.main()
