"""Host-native gateway pilot regression tests; never touch a real UniFi."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from hiddify_unifi.native_dataplane import (
    DataplaneError, NativeDataplane, firewall, guard_commands,
)


def key(byte):
    return base64.b64encode(bytes([byte]) * 32).decode()


def stage(root):
    folder = root / "connections/1"
    folder.mkdir(parents=True)
    (folder / "engine.json").write_text(json.dumps({
        "inbounds": [{"type": "tun", "interface_name": "hidt1",
                      "auto_route": False, "auto_redirect": False}],
        "outbounds": [{"type": "vless", "tag": "Selected"}],
        "route": {"final": "Selected"}
    }))
    engine = (folder / "engine.json").read_bytes()
    (folder / "staging.json").write_text(json.dumps({
        "schema": 1, "slot": 1, "status": "staged-only",
        "sha256": hashlib.sha256(engine).hexdigest(),
    }))
    bridge = "[Interface]\nPrivateKey = " + key(1) + "\nListenPort = 53001\n" \
        + "[Peer]\nPublicKey = " + key(2) + "\nAllowedIPs = 10.254.244.6/32\n"
    (folder / "wg-bridge.conf").write_text(bridge)
    native = ("[Interface]\nPrivateKey = " + key(3)
              + "\nAddress = 10.254.244.6/32\nMTU = 1280\n"
              + "[Peer]\nPublicKey = " + key(4)
              + "\nEndpoint = 127.0.0.1:53001\n"
              + "AllowedIPs = 0.0.0.0/0\n")
    (folder / "native-client.conf").write_text(native)
    (folder / "bridge-staging.json").write_text(json.dumps({
        "schema": 1, "slot": 1, "status": "staged-only",
        "native_config_sha256": hashlib.sha256(native.encode()).hexdigest(),
        "loopback_endpoint": "127.0.0.1:53001",
    }))
    return folder


class FakeRunner:
    def __init__(self, fails=False):
        self.commands = []
        self.service = False
        self.bridge = False
        self.failed_start = fails
        self.routes4 = []
        self.routes6 = []

    def __call__(self, *args, input=None):
        self.commands.append((args, input))
        rc, output = 0, ""
        if args[:4] == ("ip", "link", "show", "dev"):
            present = (self.bridge if args[4] == "hidb1" else
                       self.service and not self.failed_start if args[4] == "hidt1"
                       else False)
            rc = 0 if present else 1
        elif args[:3] == ("ip", "link", "add") and args[3] == "hidb1":
            self.bridge = True
        elif args[:4] == ("ip", "link", "delete", "hidb1"):
            self.bridge = False
        elif args[:3] == ("systemctl", "is-active", "--quiet"):
            rc = 0 if self.service and not self.failed_start else 3
        elif args[:2] == ("systemctl", "start"):
            self.service = not self.failed_start
        elif args[:2] == ("systemctl", "stop"):
            self.service = False
        elif args[:4] == ("nft", "list", "table", "inet"):
            rc = 1
        elif args[:4] == ("ip", "-4", "route", "show"):
            output = "" if args[-1] == "all" else "\n".join(self.routes4)
        elif args[:4] == ("ip", "-6", "route", "show"):
            output = "" if args[-1] == "all" else "\n".join(self.routes6)
        elif args[:4] == ("ip", "-4", "route", "replace"):
            if "blackhole" in args:
                self.routes4.append("blackhole default metric " + args[7])
            elif "hidt1" in args:
                self.routes4.append("default dev hidt1 metric 10")
        elif args[:4] == ("ip", "-6", "route", "replace"):
            if "unreachable" in args:
                self.routes6.append("unreachable default metric 8192")
        return type("Response", (), {"returncode": rc, "stdout": output, "stderr": ""})()


class FakeAPI:
    def __init__(self, networks=None, routes=None):
        self._networks = networks if networks is not None else []
        self._routes = routes if routes is not None else []

    def networks(self):
        return self._networks

    def routes(self):
        return self._routes


class NativeDataplaneTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.folder = stage(self.root)
        self.runner = FakeRunner()
        self.pilot = NativeDataplane(self.root, runner=self.runner,
                                     euid=lambda: 0, sleep=lambda _: None)

    def test_preview_never_calls_host_commands(self):
        plan = self.pilot.plan()
        self.assertEqual(self.runner.commands, [])
        self.assertFalse(plan["changes_made"])
        self.assertTrue(plan["fail_closed"])
        self.assertEqual(plan["route_table"], 2401)

    def test_nft_guards_no_direct_wan_or_public_wg_listener(self):
        script = firewall()
        self.assertIn('iifname != "lo" udp dport 53001 drop', script)
        self.assertIn('iifname "hidb1" oifname != "hidt1" drop', script)
        self.assertIn('iifname "hidt1" oifname != "hidb1" drop', script)
        self.assertNotIn("flush ruleset", script)
        guard = guard_commands()
        self.assertEqual(guard[0][:5], ("ip", "-4", "route", "replace", "blackhole"))
        self.assertEqual(guard[2][-4:], ("iif", "hidb1", "lookup", "2401"))

    def test_requires_confirmation_and_root(self):
        with self.assertRaises(DataplaneError):
            self.pilot.start()
        self.assertFalse(self.pilot.marker.exists())
        wrong = NativeDataplane(self.root, runner=self.runner, euid=lambda: 1000)
        with self.assertRaises(DataplaneError):
            wrong.start(confirm=True)

    def test_tampering_with_stage_fails_before_network_mutation(self):
        (self.folder / "engine.json").write_text("{}")
        with self.assertRaisesRegex(DataplaneError, "identity"):
            self.pilot.start(confirm=True)
        self.assertEqual(self.runner.commands, [])
        self.assertFalse(self.pilot.marker.exists())

    def test_start_guard_before_wireguard_and_only_routed_after_tun_ready(self):
        result = self.pilot.start(confirm=True)
        self.assertEqual(result["state"], "ready")
        self.assertTrue(result["guarded"])
        commands = [args for args, _ in self.runner.commands]
        route = next(i for i, x in enumerate(commands)
                     if x[:5] == ("ip", "-4", "route", "replace", "blackhole"))
        bridge = next(i for i, x in enumerate(commands)
                      if x[:4] == ("ip", "link", "add", "hidb1"))
        tunnel = next(i for i, x in enumerate(commands)
                      if x[:3] == ("systemctl", "start", "hiddify-unifi-tun@1.service"))
        ready = next(i for i, x in enumerate(commands)
                     if x[:5] == ("ip", "-4", "route", "replace", "default"))
        self.assertLess(route, bridge)
        self.assertLess(bridge, tunnel)
        self.assertLess(tunnel, ready)
        self.assertTrue(self.pilot.marker.exists())

    def test_core_exit_does_not_remove_blackhole(self):
        runner = FakeRunner(fails=True)
        service = NativeDataplane(self.root, runner=runner,
                                  euid=lambda: 0, sleep=lambda _: None)
        with self.assertRaisesRegex(DataplaneError, "exited"):
            service.start(confirm=True)
        self.assertEqual(json.loads(service.marker.read_text())["state"],
                         "manual-review")
        commands = [args for args, _ in runner.commands]
        self.assertNotIn(
            ("ip", "-4", "route", "replace", "default", "dev",
             "hidt1", "metric", "10", "table", "2401"), commands)
        self.assertTrue(any("blackhole" in x for x in commands))

    def test_refuse_removal_without_readback_or_when_native_active(self):
        self.pilot.start(confirm=True)
        with self.assertRaisesRegex(DataplaneError, "inventory"):
            self.pilot.stop(confirm=True)
        own = [{"_id": "a" * 24,
                "wireguard_client_configuration_filename": "hiddify-unifi-1.conf",
                "enabled": True}]
        with self.assertRaisesRegex(DataplaneError, "Disable native"):
            self.pilot.stop(api=FakeAPI(networks=own), udapi=lambda: [],
                            confirm=True)
        self.assertTrue(self.pilot.marker.exists())

    def test_stop_when_exactly_disabled_or_absent_and_owner_verified(self):
        self.pilot.start(confirm=True)
        result = self.pilot.stop(api=FakeAPI(), udapi=lambda: [],
                                 confirm=True)
        self.assertEqual(result["state"], "stopped")
        self.assertFalse(self.pilot.marker.exists())
        commands = [args for args, _ in self.runner.commands]
        self.assertIn(("systemctl", "stop", "hiddify-unifi-tun@1.service"), commands)
        self.assertIn(("nft", "delete", "table", "inet", "hiddify_unifi"), commands)
        idx_block = next(i for i, x in enumerate(commands)
                         if x[:5] == ("ip", "-4", "route", "replace", "blackhole")
                         and "metric" in x and x[x.index("metric")+1] == "1")
        idx_stop = commands.index(("systemctl", "stop", "hiddify-unifi-tun@1.service"))
        self.assertLess(idx_block, idx_stop)


if __name__ == "__main__":
    unittest.main()
