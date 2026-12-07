"""Functional test-client contract tests. No real UniFi routes are modified."""
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from hiddify_unifi.client_runtime import (
    ClientError, TestClient, PORT, _safe_subscription_url,
)
from hiddify_unifi.subscriptions import SubscriptionStore, endpoints_from_config

PROXY = {
    "type": "vless", "tag": "Real WS Proxy",
    "server": "198.51.100.10", "server_port": 443,
    "uuid": "11111111-1111-4111-8111-111111111111",
    "tls": {"enabled": True, "server_name": "example.org"},
    "transport": {"type": "ws", "path": "/test"},
}
PARSED = {
    "inbounds": [{"type": "mixed", "listen": "0.0.0.0", "listen_port": 9090}],
    "outbounds": [{"type": "direct", "tag": "direct"}, PROXY],
    "route": {"final": "direct"},
}
ENDPOINT = endpoints_from_config(PARSED)[0]["id"]


class Runner:
    def __init__(self):
        self.active = False
        self.commands = []

    def __call__(self, *argv, timeout=18):
        self.commands.append(argv)
        if argv == ("systemctl", "is-active", "--quiet", "hiddify-unifi-client.service"):
            rc = 0 if self.active else 3
        elif argv[:2] == ("systemctl", "reset-failed"):
            rc = 0
        elif argv[:2] == ("systemctl", "show"):
            rc = 0
        elif argv[:2] == ("systemctl", "start"):
            self.active = True
            rc = 0
        elif argv[:2] == ("systemctl", "stop"):
            self.active = False
            rc = 0
        elif argv[:2] == ("systemctl", "disable"):
            rc = 0
        else:
            raise AssertionError("Unexpected system command: " + repr(argv))
        return type("Response", (), {"returncode": rc, "stdout": b"ActiveState=active\nResult=success\nExecMainStatus=0\n"})()


class ClientRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.core = self.root / "bin/hiddify-core"
        self.core.parent.mkdir()
        self.core.write_bytes(b"fake binary")
        self.core.chmod(0o700)
        self.runner = Runner()
        self.client = TestClient(self.root, self.core, runner=self.runner,
                                 probe=lambda port: self.runner.active)
        store = SubscriptionStore(
            self.root, core_binary=str(self.core),
            fetcher=lambda _: b"fake subscription content",
            parser=lambda _: endpoints_from_config(PARSED),
        )
        store.add("myvpn", "https://sub.example.org/secret-token")
        self.parse = patch(
            "hiddify_unifi.client_runtime.parse_config_with_core",
            lambda data, binary: PARSED,
        )
        self.parse.start()
        self.addCleanup(self.parse.stop)

    def test_available_endpoints_and_initial_state(self):
        self.assertEqual(self.client.status()["state"], "stopped")
        self.assertEqual(self.client.endpoints("myvpn")[0]["id"], ENDPOINT)
        self.assertFalse(self.client.status()["pbr_enabled"])
        self.assertNotIn("secret-token", json.dumps(self.client.status()))
        self.assertNotIn("secret-token", json.dumps(self.client.subscriptions()))

    def test_real_client_render_and_start_stop_without_routes(self):
        result = self.client.start("myvpn", ENDPOINT)
        self.assertEqual(result["state"], "connected")
        self.assertEqual(result["proxy_port"], PORT)
        self.assertFalse(result["pbr_enabled"])
        path = self.root / "runtime/client.json"
        config = json.loads(path.read_text())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(config["inbounds"], [{
            "type": "mixed", "tag": "live-smoke-in",
            "listen": "127.0.0.1", "listen_port": PORT,
        }])
        self.assertEqual(len(config["outbounds"]), 1)
        self.assertEqual(config["outbounds"][0]["type"], "vless")
        self.assertEqual(config["route"], {"final": "Real WS Proxy"})
        self.assertNotIn("auto_route", path.read_text())
        self.assertNotIn("secret-token", path.read_text())
        with self.assertRaises(ClientError):
            self.client.start("myvpn", ENDPOINT)
        status = self.client.stop()
        self.assertEqual(status["state"], "stopped")
        self.assertEqual([x[:2] for x in self.runner.commands if x[1] in ("start", "stop")],
                         [("systemctl", "start"), ("systemctl", "stop")])
        self.assertTrue(all(x[0] == "systemctl" for x in self.runner.commands))

    def test_invalid_endpoint_never_changes_service(self):
        with self.assertRaises(ClientError):
            self.client.start("myvpn", "bad-id")
        self.assertFalse(any(x[1] == "start" for x in self.runner.commands))

    def test_private_url_strip_browser_fragment(self):
        self.assertEqual(
            _safe_subscription_url("https://sub.example.org/secret/uuid/#334"),
            "https://sub.example.org/secret/uuid/",
        )
        for url in ("http://example.org/a", "https://localhost/a", "not-a-url"):
            with self.subTest(url=url), self.assertRaises(ClientError):
                _safe_subscription_url(url)

    def test_probe_never_has_direct_fallback(self):
        self.client.start("myvpn", ENDPOINT)
        response = type("R", (), {"returncode": 0, "stdout": b"204"})()
        with patch("hiddify_unifi.client_runtime.subprocess.run",
                   return_value=response) as run:
            result = self.client.test()
        self.assertEqual(result, {"ok": True, "status": "passed",
                                  "via_proxy": True, "http_code": 204})
        args = run.call_args.args[0]
        self.assertIn("socks5h://127.0.0.1:" + str(PORT), args)
        self.assertIn("--noproxy", args)
        self.assertNotIn("secret-token", repr(args))

    def test_failed_probe_reports_failure_not_fallback(self):
        self.client.start("myvpn", ENDPOINT)
        response = type("R", (), {"returncode": 7, "stdout": b"000"})()
        with patch("hiddify_unifi.client_runtime.subprocess.run",
                   return_value=response):
            self.assertFalse(self.client.test()["ok"])

    def test_core_service_netlink_readonly_and_no_routing_caps(self):
        unit = (Path(__file__).resolve().parents[1]
                / "deploy/hiddify-unifi-client.service").read_text()
        # Sing-box enumerates network interfaces via netlink even for local
        # SOCKS5. The process must still have no CAP_NET_ADMIN.
        self.assertIn("AF_NETLINK", unit)
        self.assertIn("CapabilityBoundingSet=\n", unit)
        self.assertIn("AmbientCapabilities=\n", unit)
        self.assertIn("Restart=no", unit)
        self.assertIn("Environment=HOME=/data/hiddify-native/runtime", unit)

    def test_requires_core_for_import_and_start(self):
        self.core.unlink()
        with self.assertRaises(ClientError):
            self.client.start("myvpn", ENDPOINT)
        with self.assertRaises(ClientError):
            self.client.add("second", "https://sub.example.org/secret")

    def test_refuse_foreign_runtime_symlink(self):
        marker = self.root / "runtime"
        marker.mkdir()
        config = marker / "client.json"
        config.symlink_to("/etc/passwd")
        with self.assertRaises(ClientError):
            self.client.start("myvpn", ENDPOINT)


if __name__ == "__main__":
    unittest.main()
