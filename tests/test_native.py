import json
import unittest
from unittest.mock import patch
from hiddify_unifi.native import NativeInventoryError, summarize_clients, query_native_clients


class InventoryTests(unittest.TestCase):
    def test_coexistence_and_capacity(self):
        clients = [
            {"privateKey": "DO_NOT_LEAK_PRIVATE_KEY",
             "remotePeers": [{"address": "127.0.0.1", "port": 52001}]},
            {"privateKey": "DO_NOT_LEAK_PRIVATE_KEY",
             "remotePeers": [{"address": "198.51.100.11", "port": 51820}]},
        ]
        result = summarize_clients(clients)
        self.assertEqual(result["native_clients"], 2)
        self.assertEqual(result["free_client_profiles"], 2)
        self.assertEqual(result["awg_range_occupied"], [52001])
        self.assertEqual(result["candidate_hiddify_ports"], [53001, 53002, 53003, 53004])
        self.assertNotIn("DO_NOT_LEAK", json.dumps(result))

    def test_hiddify_conflicting_port(self):
        record = {"remotePeers": [{"address": "127.0.0.1", "port": 53002}]}
        result = summarize_clients([record])
        self.assertEqual(result["hiddify_range_occupied"], [53002])
        self.assertNotIn(53002, result["candidate_hiddify_ports"])

    def test_full_native_capacity(self):
        result = summarize_clients([{}] * 4)
        self.assertEqual(result["free_client_profiles"], 0)
        self.assertFalse(result["can_attempt_new_profile"])

    def test_invalid_profiles_fail_closed(self):
        for value in (None, {}, [None], [{"remotePeers": {}}]):
            with self.assertRaises(NativeInventoryError):
                summarize_clients(value)

    @patch("hiddify_unifi.native.subprocess.run")
    def test_query_returns_only_safe_fields(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = b'[{"privateKey":"PRIVATE","remotePeers":[]}]'
        result = query_native_clients()
        self.assertNotIn("PRIVATE", json.dumps(result))
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0],
                         ["ubios-udapi-client", "-r", "GET", "/vpn/wireguard/clients"])


if __name__ == "__main__":
    unittest.main()
