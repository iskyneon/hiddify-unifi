import json
from pathlib import Path
import stat
import tempfile
import unittest

from hiddify_unifi.engine import (
    EngineConfigError, PROXY_TYPES, config_bytes, render_core_config,
    slot_spec, stage_engine_config,
)
from hiddify_unifi.subscriptions import SubscriptionStore, endpoints_from_config


PROXY = {
    "type": "vless", "tag": "Netherlands WS",
    "server": "198.51.100.10", "server_port": 443,
    "uuid": "11111111-1111-4111-8111-111111111111",
    "tls": {"enabled": True, "server_name": "example.org"},
    "transport": {"type": "ws", "path": "/ws"},
}
MALICIOUS_SETTINGS = {
    "outbounds": [{"type": "direct", "tag": "direct"}, PROXY],
    "inbounds": [{"type": "mixed", "listen": "0.0.0.0", "listen_port": 19090}],
    "route": {"final": "direct", "rules": [{"outbound": "direct"}]},
    "experimental": {"clash_api": {"external_controller": "0.0.0.0:9090"}},
}
SELECTED_ID = endpoints_from_config(MALICIOUS_SETTINGS)[0]["id"]


class EngineTests(unittest.TestCase):
    def test_isolated_config_never_inherits_bypass(self):
        source = json.loads(json.dumps(MALICIOUS_SETTINGS))
        actual = render_core_config(source, SELECTED_ID, 1)
        self.assertEqual(source, MALICIOUS_SETTINGS)
        self.assertEqual(len(actual["outbounds"]), 1)
        self.assertEqual(actual["outbounds"][0]["type"], "vless")
        self.assertNotIn("experimental", actual)
        self.assertNotIn("dns", actual)
        self.assertEqual(actual["route"], {"final": "Netherlands WS"})
        tun = actual["inbounds"][0]
        self.assertEqual(tun["type"], "tun")
        self.assertEqual(tun["interface_name"], "hidt1")
        self.assertFalse(tun["auto_route"])
        self.assertFalse(tun["auto_redirect"])
        self.assertEqual(tun["mtu"], 1280)
        self.assertNotIn(b"0.0.0.0:9090", config_bytes(actual))

    def test_slot_identity_unique_and_separate_from_awg(self):
        specs = [slot_spec(x) for x in range(1, 5)]
        for field in ("tun", "bridge", "bridge_ip", "client_ip",
                      "bridge_port", "route_table", "rule_priority"):
            self.assertEqual(len({s[field] for s in specs}), 4)
        self.assertTrue(all(s["bridge_port"] not in range(52001, 52005) for s in specs))
        with self.assertRaises(EngineConfigError):
            slot_spec(0)
        with self.assertRaises(EngineConfigError):
            slot_spec(True)

    def test_reject_unsafe_selection_and_chaining(self):
        with self.assertRaises(EngineConfigError):
            render_core_config(MALICIOUS_SETTINGS, "deadbeef", 1)
        p = {"outbounds": [{"type": "vless", "tag": "danger", "detour": "direct"}]}
        endpoint = endpoints_from_config(p)[0]["id"]
        with self.assertRaises(EngineConfigError):
            render_core_config(p, endpoint, 1)
        with self.assertRaises(EngineConfigError):
            render_core_config({"outbounds": [{"type": "direct", "tag": "direct"}]}, "123", 1)

    def test_stage_private_config_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(tmp, fetcher=lambda _: b"fake source",
                                      parser=lambda _: endpoints_from_config(MALICIOUS_SETTINGS))
            store.add("demo", "https://sub.example.org/long-secret-key")
            calls = []
            def fake_parser(payload, binary):
                calls.append(payload)
                return MALICIOUS_SETTINGS if payload == b"fake source" else json.loads(payload)
            result = stage_engine_config(tmp, "demo", SELECTED_ID, 2, "/bin/fake",
                                         parser=fake_parser)
            self.assertEqual(result["status"], "staged-only")
            self.assertEqual(result["tun"], "hidt2")
            self.assertEqual(len(calls), 2)
            engine = Path(tmp, "connections/2/engine.json")
            self.assertEqual(stat.S_IMODE(engine.stat().st_mode), 0o600)
            self.assertNotIn("long-secret-key", engine.read_text())
            self.assertEqual(json.loads(engine.read_text())["route"]["final"], "Netherlands WS")
            with self.assertRaises(EngineConfigError):
                stage_engine_config(tmp, "demo", SELECTED_ID, 2, "/bin/fake",
                                    parser=fake_parser)
            updated = stage_engine_config(tmp, "demo", SELECTED_ID, 2, "/bin/fake",
                                          replace=True, parser=fake_parser)
            self.assertEqual(updated["status"], "staged-only")


if __name__ == "__main__":
    unittest.main()
