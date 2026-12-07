import base64
from pathlib import Path
import stat
import tempfile
import unittest

from hiddify_unifi.bridge import BridgeError, configs, stage_bridge


def key(n: int) -> str:
    return base64.b64encode(bytes([n] * 32)).decode("ascii")


class BridgeTests(unittest.TestCase):
    def test_native_client_and_listener_are_separate(self):
        client, bridge = configs(1, (key(1), key(2)), (key(3), key(4)))
        self.assertIn("Endpoint = 127.0.0.1:53001", client)
        self.assertIn("Address = 10.254.244.6/32", client)
        self.assertIn("MTU = 1280", client)
        self.assertIn("ListenPort = 53001", bridge)
        self.assertIn("AllowedIPs = 10.254.244.6/32", bridge)
        self.assertNotIn("ListenIP", bridge)
        self.assertNotIn(key(1), bridge)
        self.assertNotIn(key(3), client)

    def test_stage_private_keys_without_exposing_them(self):
        with tempfile.TemporaryDirectory() as temp:
            values = iter([(key(1), key(2)), (key(3), key(4))])
            metadata = stage_bridge(temp, 2, generator=lambda: next(values))
            self.assertEqual(metadata["loopback_endpoint"], "127.0.0.1:53002")
            self.assertEqual(metadata["status"], "staged-only")
            self.assertNotIn(key(1), str(metadata))
            for filename in ("native-client.conf", "wg-bridge.conf", "bridge-staging.json"):
                path = Path(temp, "connections/2", filename)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            with self.assertRaises(BridgeError):
                stage_bridge(temp, 2, generator=lambda: (key(5), key(6)))
            values2 = iter([(key(5), key(6)), (key(7), key(8))])
            replaced = stage_bridge(temp, 2, generator=lambda: next(values2), replace=True)
            self.assertEqual(replaced["slot"], 2)

    def test_malformed_key_or_same_identity_rejected(self):
        with self.assertRaises(BridgeError):
            configs(1, ("garbage", key(2)), (key(3), key(4)))
        with self.assertRaises(BridgeError):
            configs(1, (key(1), key(2)), (key(3), key(2)))


if __name__ == "__main__":
    unittest.main()
