"""Offline local UniFi HTTP adapter contract tests.

The real socket client is fully mocked; no controller is contacted.
"""
import json
import unittest
from unittest.mock import patch

from hiddify_unifi.unifi_api import (
    LocalUniFiAPI, UniFiAPIError, extract_created, extract_list,
    NETWORK_PATH, ROUTE_PATH, object_id, valid_object_id,
)


class Response:
    def __init__(self, value, status=200):
        self.status = status
        self.payload = (json.dumps(value).encode("utf-8")
                        if not isinstance(value, bytes) else value)

    def read(self, length):
        return self.payload[:length]


class Connection:
    responses = []
    calls = []

    def __init__(self, host, port, timeout=30):
        assert (host, port) == ("127.0.0.1", 8081)
        self.calls.append(("connect", host, port, timeout))

    def request(self, method, path, body=None, headers=None):
        self.calls.append(("request", method, path, body, headers))

    def getresponse(self):
        return self.responses.pop(0)

    def close(self):
        self.calls.append(("close",))


class HTTPContractTests(unittest.TestCase):
    def setUp(self):
        Connection.responses = []
        Connection.calls = []
        hook = patch("hiddify_unifi.unifi_api.http.client.HTTPConnection", Connection)
        hook.start()
        self.addCleanup(hook.stop)
        self.api = LocalUniFiAPI({"id": "test_admin_123", "role": "owner"})

    def test_reads_both_legacy_and_v2_json_shapes(self):
        Connection.responses += [
            Response({"meta": {"rc": "ok"}, "data": [{"_id": "a" * 24}]}),
            Response([{"_id": "b" * 24, "kill_switch_enabled": True}]),
        ]
        self.assertEqual(self.api.networks()[0]["_id"], "a" * 24)
        self.assertEqual(self.api.routes()[0]["_id"], "b" * 24)
        requests = [r for r in Connection.calls if r[0] == "request"]
        self.assertEqual([x[1:3] for x in requests],
                         [("GET", NETWORK_PATH), ("GET", ROUTE_PATH)])
        for x in requests:
            headers = x[4]
            self.assertEqual(headers["X-UserId"], "test_admin_123")
            self.assertEqual(headers["X-UserRole"], "owner")
            self.assertEqual(headers["X-Expected-Csrf-Token"],
                             headers["X-Provided-Csrf-Token"])

    def test_creates_disabled_network_and_pbr_with_local_adapter(self):
        Connection.responses += [
            Response({"meta": {"rc": "ok"}, "data": [{"_id": "c" * 24}]}),
            Response({"_id": "d" * 24}),
        ]
        network = {"enabled": False, "name": "Hiddify VPN",
                   "purpose": "vpn-client", "vpn_type": "wireguard-client",
                   "wireguard_client_mode": "file",
                   "wireguard_client_configuration_filename": "hiddify-unifi-1.conf",
                   "wireguard_client_configuration_file": "SECRET"}
        route = {"enabled": False, "kill_switch_enabled": True,
                 "description": "hiddify-unifi-s1-pbr",
                 "matching_target": "INTERNET", "network_id": "c" * 24,
                 "target_devices": [{"type": "NETWORK", "network_id": "a" * 24}]}
        self.assertEqual(self.api.create_network(network)["_id"], "c" * 24)
        self.assertEqual(self.api.create_route(route)["_id"], "d" * 24)
        calls = [r for r in Connection.calls if r[0] == "request"]
        self.assertEqual([x[1:3] for x in calls],
                         [("POST", NETWORK_PATH), ("POST", ROUTE_PATH)])
        self.assertEqual(json.loads(calls[0][3]), network)
        self.assertEqual(json.loads(calls[1][3]), route)

    def test_reject_unsafe_mutations_at_adapter_boundary(self):
        for body in (
            {"enabled": True, "purpose": "vpn-client"},
            {"enabled": False, "purpose": "corporate"},
            {"enabled": False, "purpose": "vpn-client", "vpn_type": "wireguard-client",
             "wireguard_client_mode": "file",
             "wireguard_client_configuration_filename": "amneziawg-1.conf",
             "wireguard_client_configuration_file": "SECRET"},
        ):
            with self.subTest(body=body), self.assertRaises(UniFiAPIError):
                self.api.create_network(body)
        for body in (
            {"enabled": True, "kill_switch_enabled": True},
            {"enabled": False, "kill_switch_enabled": False},
            {"enabled": False, "kill_switch_enabled": True,
             "matching_target": "INTERNET", "description": "hiddify-unifi-s1-pbr",
             "network_id": "c" * 24, "target_devices": [{"type": "ALL_CLIENTS"}]},
        ):
            with self.subTest(body=body), self.assertRaises(UniFiAPIError):
                self.api.create_route(body)
        self.assertEqual(len([r for r in Connection.calls if r[0] == "request"]), 0)

    def test_network_11_uuid_create_readback_and_delete(self):
        lan = "11111111-2222-4333-8444-555555555555"
        profile = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        route = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
        Connection.responses += [
            Response({"meta": {"rc": "ok"}, "data": [{"_id": profile}]}),
            Response({"_id": route}),
            Response(b"", status=204), Response(b"", status=204),
        ]
        network = {"enabled": False, "name": "Hiddify VPN",
                   "purpose": "vpn-client", "vpn_type": "wireguard-client",
                   "wireguard_client_mode": "file",
                   "wireguard_client_configuration_filename": "hiddify-unifi-1.conf",
                   "wireguard_client_configuration_file": "PRIVATE_FIXTURE"}
        policy = {"enabled": False, "kill_switch_enabled": True,
                  "description": "hiddify-unifi-s1-pbr",
                  "matching_target": "INTERNET", "network_id": profile,
                  "target_devices": [{"type": "NETWORK", "network_id": lan}]}
        self.assertEqual(self.api.create_network(network)["_id"], profile)
        self.assertEqual(self.api.create_route(policy)["_id"], route)
        self.api.delete_route(route)
        self.api.delete_network(profile)
        requests = [r for r in Connection.calls if r[0] == "request"]
        self.assertEqual([x[1:3] for x in requests], [
            ("POST", NETWORK_PATH), ("POST", ROUTE_PATH),
            ("DELETE", ROUTE_PATH + "/" + route),
            ("DELETE", NETWORK_PATH + "/" + profile),
        ])
        self.assertEqual(json.loads(requests[1][3]), policy)

    def test_identifiers_remain_strict_for_both_supported_formats(self):
        uuid = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        for value in ("a" * 24, "ABCDEF" * 4, uuid, uuid.upper()):
            with self.subTest(valid=value):
                self.assertTrue(valid_object_id(value))
                self.assertEqual(object_id(value), value)
        for value in (None, True, 12, "", "a" * 23, "a" * 25,
                      uuid + "/extra", "../" + uuid, uuid + "\n", " " + uuid,
                      uuid + "?q=1", uuid.replace("-", ""),
                      "g" + uuid[1:]):
            with self.subTest(invalid=value):
                self.assertFalse(valid_object_id(value))
                with self.assertRaises(UniFiAPIError):
                    object_id(value)

    def test_delete_uses_verified_id_and_only_approved_path(self):
        Connection.responses.extend([Response(b"", status=204), Response(b"", status=204)])
        self.api.delete_route("d" * 24)
        self.api.delete_network("c" * 24)
        calls = [r for r in Connection.calls if r[0] == "request"]
        self.assertEqual([x[1:3] for x in calls], [
            ("DELETE", ROUTE_PATH + "/" + "d" * 24),
            ("DELETE", NETWORK_PATH + "/" + "c" * 24),
        ])
        with self.assertRaises(UniFiAPIError):
            self.api.delete_network("../admin")
        with self.assertRaises(UniFiAPIError):
            self.api._request("PUT", "networks")
        with self.assertRaises(UniFiAPIError):
            self.api._request("POST", "admin", {"a": 1})
        self.assertEqual(len([r for r in Connection.calls if r[0] == "request"]), 2)

    def test_managed_profile_create_and_typed_enable_without_policy_writes(self):
        profile = "a" * 24
        Connection.responses.extend([
            Response({"data": [{"_id": profile}]}),
            Response({"data": [{"_id": profile, "enabled": False}]}),
        ])
        payload = {"name": "Saved connection", "enabled": True,
                   "purpose": "vpn-client", "vpn_type": "wireguard-client",
                   "wireguard_client_mode": "file",
                   "wireguard_client_configuration_filename": "hiddify-unifi-1.conf",
                   "wireguard_client_configuration_file": "PRIVATE_FIXTURE",
                   "interface_mtu_enabled": True, "interface_mtu": 1280,
                   "mss_clamp": "auto", "mss_clamp_ipv6": "auto"}
        self.assertEqual(self.api.create_managed_network(payload)["_id"], profile)
        self.api.update_managed_network(profile, "Renamed", False)
        requests = [r for r in Connection.calls if r[0] == "request"]
        self.assertEqual(requests[0][1:3], ("POST", NETWORK_PATH))
        self.assertTrue(json.loads(requests[0][3])["enabled"])
        self.assertEqual(requests[1][1:3], ("PUT", NETWORK_PATH + "/" + profile))
        self.assertEqual(json.loads(requests[1][3]),
                         {"_id": profile, "name": "Renamed", "enabled": False})
        # The old experiment's API remains disabled-only.
        with self.assertRaises(UniFiAPIError):
            self.api.create_network(payload)
        for invalid in ({**payload, "enabled": "true"},
                        {**payload, "purpose": "wan"},
                        {**payload, "network_id": "b" * 24},
                        {**payload, "interface_mtu": 9000}):
            with self.subTest(payload=invalid), self.assertRaises(UniFiAPIError):
                self.api.create_managed_network(invalid)
        with self.assertRaises(UniFiAPIError):
            self.api.update_managed_network(profile, "Name", 1)
        self.assertEqual(len([r for r in Connection.calls if r[0] == "request"]), 2)

    def test_never_leak_unifi_error_body(self):
        Connection.responses.append(Response(
            {"meta": {"rc": "error"}, "data": {"privateKey": "SECRET_PRIVATE"}},
            status=403,
        ))
        with self.assertRaises(UniFiAPIError) as caught:
            self.api.networks()
        self.assertNotIn("SECRET_PRIVATE", str(caught.exception))

    def test_definitive_rejection_is_distinct_from_ambiguous_server_failure(self):
        for status, definitive in ((400, True), (403, True), (409, True),
                                   (408, False), (500, False), (502, False)):
            Connection.responses.append(Response({"privateKey": "SECRET"}, status=status))
            with self.subTest(status=status), self.assertRaises(UniFiAPIError) as caught:
                self.api.networks()
            self.assertEqual(getattr(caught.exception, "request_rejected", False), definitive)
            self.assertNotIn("SECRET", str(caught.exception))

    def test_reject_malformed_list_and_create_response(self):
        for value in (None, {}, {"meta": {"rc": "error"}, "data": []},
                      {"meta": {"rc": "ok"}, "data": {}}):
            with self.subTest(value=value), self.assertRaises(UniFiAPIError):
                extract_list(value, "network")
        for value in ({}, [], [{"_id": "oops"}], [{"_id": "a" * 24}, {}]):
            with self.subTest(value=value), self.assertRaises(UniFiAPIError):
                extract_created(value, "network")


if __name__ == "__main__":
    unittest.main()

