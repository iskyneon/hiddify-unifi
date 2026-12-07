import base64
import json
from pathlib import Path
import tempfile
import unittest

from hiddify_unifi.binding import (
    BindingError, staged_identity, verify_native_binding,
)


def key(byte):
    return base64.b64encode(bytes([byte]) * 32).decode()


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        path = Path(self.home.name, "connections", "1")
        path.mkdir(parents=True)
        self.file = path / "native-client.conf"
        self.file.write_text(
            "[Interface]\n"
            f"PrivateKey = {key(1)}\n"
            "Address = 10.254.244.6/32\n"
            "[Peer]\n"
            f"PublicKey = {key(2)}\n"
            "Endpoint = 127.0.0.1:53001\n"
            "AllowedIPs = 0.0.0.0/0\n"
        )
        self.identity = staged_identity(self.home.name, 1)
        self.client = {
            "privateKey": key(1),
            "interfaceIPs": ["10.254.244.6/32"],
            "remotePeers": [{"address": "127.0.0.1", "port": 53001,
                             "publicKey": key(2)}],
        }

    def test_exact_native_binding_and_no_secret_in_summary(self):
        result = verify_native_binding(self.identity, [self.client])
        self.assertEqual(result, {"slot": 1, "state": "verified", "verified": True})
        self.assertNotIn(key(1), json.dumps(result))
        self.assertEqual(
            verify_native_binding(self.identity, []),
            {"slot": 1, "state": "unbound", "verified": False},
        )

    def test_foreign_claim_to_same_port_is_rejected(self):
        other = dict(self.client, privateKey=key(9))
        with self.assertRaises(BindingError):
            verify_native_binding(self.identity, [other])

    def test_own_key_at_other_endpoint_is_rejected(self):
        other = dict(self.client, remotePeers=[{"address": "127.0.0.1",
                                                "port": 53003, "publicKey": key(2)}])
        with self.assertRaises(BindingError):
            verify_native_binding(self.identity, [other])

    def test_duplicate_key_and_claim_are_rejected(self):
        with self.assertRaises(BindingError):
            verify_native_binding(self.identity, [self.client, self.client])

    def test_peer_ip_and_public_key_required(self):
        wrong = dict(self.client, interfaceIPs=["10.254.244.7/32"])
        with self.assertRaises(BindingError):
            verify_native_binding(self.identity, [wrong])
        wrong_peer = dict(self.client, remotePeers=[{
            "address": "127.0.0.1", "port": 53001, "publicKey": key(5),
        }])
        with self.assertRaises(BindingError):
            verify_native_binding(self.identity, [wrong_peer])

    def test_staged_file_must_match_slot(self):
        self.file.write_text(self.file.read_text().replace("53001", "52001"))
        with self.assertRaises(BindingError):
            staged_identity(self.home.name, 1)

    def test_duplicate_sensitive_fields_rejected(self):
        self.file.write_text(self.file.read_text() + "PrivateKey = forbidden\n")
        with self.assertRaises(BindingError):
            staged_identity(self.home.name, 1)

    def test_foreign_staged_symlink_rejected(self):
        self.file.unlink()
        self.file.symlink_to("/etc/passwd")
        with self.assertRaises(BindingError):
            staged_identity(self.home.name, 1)


if __name__ == "__main__":
    unittest.main()
