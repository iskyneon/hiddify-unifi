import copy
import unittest

from hiddify_unifi.live_dataplane import (
    LiveDataplaneError, choose_endpoint, pin_egress_hostname,
)


def endpoint(tag, transport, server):
    return {"type": "vless", "tag": tag, "server": server, "server_port": 443,
            "uuid": "11111111-1111-4111-8111-111111111111",
            "tls": {"enabled": True},
            "transport": {"type": transport, "path": "/test", "headers": {"Host": "host.example.org"}}}


class LiveDataplaneTests(unittest.TestCase):
    def test_selects_ws_without_modifying_input(self):
        items = {"outbounds": [
            endpoint("First XHTTP", "xhttp", "edge.example.org"),
            endpoint("Second WS", "ws", "ws.example.org"),
        ]}
        original = copy.deepcopy(items)
        config, transport = choose_endpoint(items, "ws")
        self.assertEqual(transport, "ws")
        self.assertEqual(config["outbounds"][0]["tag"], "Second WS")
        xhttp, xtransport = choose_endpoint(items, "xhttp")
        self.assertEqual(xtransport, "xhttp")
        self.assertEqual(xhttp["outbounds"][0]["tag"], "First XHTTP")
        with self.assertRaises(LiveDataplaneError):
            choose_endpoint(items, "http")
        with self.assertRaises(LiveDataplaneError):
            choose_endpoint(items, "direct")
        self.assertEqual(items, original)

    def test_pins_remote_ip_but_preserves_original_host(self):
        item = {"inbounds": [{"type": "tun"}],
                "outbounds": [endpoint("WS", "ws", "edge.example.org")]}
        def lookup(host, port, *, family, type):
            self.assertEqual(host, "edge.example.org")
            self.assertEqual(port, 443)
            return [(2, 1, 6, "", ("203.0.113.8", 443))]
        result = pin_egress_hostname(item, resolver=lookup)
        proxy = result["outbounds"][0]
        self.assertEqual(proxy["server"], "203.0.113.8")
        self.assertEqual(proxy["tls"]["server_name"], "edge.example.org")
        self.assertEqual(proxy["transport"]["headers"], {"Host": "host.example.org"})
        self.assertEqual(item["outbounds"][0]["server"], "edge.example.org")

    def test_refuses_ipv6_remote_and_invalid_hostname(self):
        with self.assertRaises(LiveDataplaneError):
            pin_egress_hostname({"outbounds": [endpoint("IPv6", "ws", "2001:db8::1")]})
        with self.assertRaises(LiveDataplaneError):
            pin_egress_hostname({"outbounds": [endpoint("None", "ws", "a" * 255)]})


if __name__ == "__main__":
    unittest.main()
