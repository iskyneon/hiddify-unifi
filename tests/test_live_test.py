"""Offline tests for secret-safe live subscription testing; no internet required."""
import copy
import unittest
from unittest.mock import patch

from hiddify_unifi.live_test import (
    LiveTestError, local_proxy_config, select_candidates,
    subscription_from_environment, transport_description,
)
from hiddify_unifi.subscriptions import endpoints_from_config


PROXY = {
    "type": "vless", "tag": "Example WS", "server": "198.51.100.10",
    "server_port": 443,
    "uuid": "11111111-1111-4111-8111-111111111111",
    "transport": {"type": "ws", "path": "/test"},
    "tls": {"enabled": True, "server_name": "example.org"},
}
PROXY_X = {
    **PROXY, "tag": "Example XHTTP",
    "transport": {"type": "http", "path": "/test"},
}


class LiveTestTests(unittest.TestCase):
    def test_strip_only_fragment_keep_token_private(self):
        value = "https://test.example.org/very-secret-token/sub?key=private#334"
        result = subscription_from_environment({"HIDDIFY_SUBSCRIPTION_URL": value})
        self.assertEqual(result, "https://test.example.org/very-secret-token/sub?key=private")
        with self.assertRaises(LiveTestError) as caught:
            subscription_from_environment({})
        self.assertNotIn("very-secret-token", str(caught.exception))

    def test_reject_insecure_or_private(self):
        for url in ("http://test.example.org/token", "https://127.0.0.1/sub#334"):
            with self.subTest(url=url), self.assertRaises(LiveTestError):
                subscription_from_environment({"HIDDIFY_SUBSCRIPTION_URL": url})

    def test_select_distinct_protocol_transports(self):
        source = {
            "outbounds": [
                {"type": "direct", "tag": "direct"},
                PROXY, {**PROXY, "tag": "Second WS"}, PROXY_X,
            ],
            "inbounds": [{"type": "mixed", "listen": "0.0.0.0"}],
            "route": {"final": "direct"},
        }
        original = copy.deepcopy(source)
        chosen = select_candidates(source, 2)
        self.assertEqual(len(chosen), 2)
        self.assertEqual({name for _, name in chosen}, {"ws", "http"})
        self.assertEqual(source, original)

    def test_mixed_loopback_and_one_proxy_only(self):
        source = {"outbounds": [PROXY]}
        ident = endpoints_from_config(source)[0]["id"]
        from hiddify_unifi.engine import render_core_config
        tun = render_core_config(source, ident, 1)
        test_config = local_proxy_config(tun, 17001)
        self.assertEqual(test_config["inbounds"][0]["type"], "mixed")
        self.assertEqual(test_config["inbounds"][0]["listen"], "127.0.0.1")
        self.assertNotIn("tun", str(test_config["inbounds"]))
        self.assertEqual(len(test_config["outbounds"]), 1)
        self.assertEqual(test_config["route"], {"final": "Example WS"})
        self.assertEqual(tun["inbounds"][0]["type"], "tun")
        with self.assertRaises(LiveTestError):
            local_proxy_config(tun, 0)

    def test_no_direct_fallback_and_invalid_limit(self):
        config = {"outbounds": [PROXY, {"type": "direct", "tag": "direct"}]}
        with self.assertRaises(LiveTestError):
            local_proxy_config(config, 17001)
        with self.assertRaises(LiveTestError):
            select_candidates({"outbounds": [PROXY]}, 999)
        with self.assertRaises(Exception):
            select_candidates({"outbounds": [{"type": "direct", "tag": "direct"}]}, 1)


if __name__ == "__main__":
    unittest.main()
