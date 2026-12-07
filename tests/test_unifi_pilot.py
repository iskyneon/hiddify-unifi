"""Offline transactional UniFi integration tests. NO real gateway touched."""
from __future__ import annotations

import base64
import copy
import json
from pathlib import Path
import tempfile
import unittest

from hiddify_unifi.bridge import stage_bridge
from hiddify_unifi.unifi_pilot import NativePilot, ProvisionError
from hiddify_unifi.unifi_api import LocalUniFiAPI, UniFiAPIError, extract_list, extract_created
from hiddify_unifi.binding import BindingError

LAN_ID = "a" * 24
PROFILE_ID = "c" * 24
ROUTE_ID = "d" * 24
AWG_ID = "b" * 24


def key(n: int) -> str:
    return base64.b64encode(bytes([n] * 32)).decode("ascii")


class FakeUniFiAPI:
    def __init__(self):
        self.items = [
            {"_id": LAN_ID, "purpose": "corporate", "name": "Office LAN"},
            {"_id": AWG_ID, "name": "AmneziaWG existing", "enabled": True,
             "purpose": "vpn-client", "vpn_type": "wireguard-client",
             "wireguard_client_configuration_filename": "amneziawg-1.conf"},
        ]
        self.policies = []
        self.calls = []
        self.corrupt_pbr_kill_switch = False
        self.fail_after_profile = False

    def networks(self):
        return copy.deepcopy(self.items)

    def routes(self):
        return copy.deepcopy(self.policies)

    def create_network(self, payload):
        self.calls.append(("create_network", payload.get("enabled")))
        if payload["enabled"] is not False:
            raise AssertionError("Never enable native client in pilot")
        if payload["wireguard_client_configuration_filename"] != "hiddify-unifi-1.conf":
            raise AssertionError("Wrong profile ownership marker")
        created = {"_id": PROFILE_ID, **copy.deepcopy(payload)}
        self.items.append(created)
        if self.fail_after_profile:
            raise RuntimeError("Simulated write timeout")
        return copy.deepcopy(created)

    def create_route(self, payload):
        self.calls.append(("create_route", payload.get("enabled")))
        if payload["enabled"] is not False:
            raise AssertionError("Never enable traffic route in pilot")
        if payload["network_id"] != PROFILE_ID:
            raise AssertionError("PBR target is not the created native VPN client")
        created = {"_id": ROUTE_ID, **copy.deepcopy(payload)}
        if self.corrupt_pbr_kill_switch:
            created["kill_switch_enabled"] = False
        self.policies.append(created)
        return copy.deepcopy(created)

    def delete_route(self, identifier):
        self.calls.append(("delete_route", identifier))
        self.policies = [x for x in self.policies if x["_id"] != identifier]

    def delete_network(self, identifier):
        self.calls.append(("delete_network", identifier))
        self.items = [x for x in self.items if x["_id"] != identifier]


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        pairs = iter([(key(1), key(2)), (key(3), key(4))])
        stage_bridge(self.root, 1, generator=lambda: next(pairs))
        self.api = FakeUniFiAPI()
        self.pilot = NativePilot(self.root, self.api, udapi=lambda: [])

    def _plan(self, kind="NETWORK", value=LAN_ID):
        return self.pilot.plan(1, "Hiddify VPN", kind, value)

    def _apply(self, kind="NETWORK", value=LAN_ID):
        return self.pilot.apply_disabled(1, "Hiddify VPN", kind, value, confirmed=True)

    def _journal(self):
        file = self.root / "connections/1/unifi-pilot-journal.json"
        return json.loads(file.read_text()) if file.exists() else None

    def test_planning_creates_no_unifi_resources_and_no_secrets(self):
        result = self._plan()
        self.assertEqual(result["target_type"], "NETWORK")
        self.assertIs(result["pbr_kill_switch"] if "pbr_kill_switch" in result
                      else result["kill_switch"], True)
        self.assertEqual(result["profile_status"], "disabled")
        self.assertFalse(result["changes_made"])
        self.assertNotIn(key(1), json.dumps(result))
        self.assertNotIn("Office LAN", json.dumps(result))
        self.assertEqual(self.api.calls, [])

    def test_two_phase_creation_and_reverse_order_rollback(self):
        with self.assertRaises(ProvisionError):
            self.pilot.apply_disabled(1, "Hiddify VPN", "NETWORK", LAN_ID)
        result = self._apply()
        self.assertEqual(result["state"], "ready-disabled")
        self.assertFalse(result["routing_enabled"])
        self.assertTrue(result["pbr_kill_switch"])
        self.assertEqual([x[0] for x in self.api.calls],
                         ["create_network", "create_route"])
        self.assertEqual(len(self.api.policies), 1)
        self.assertEqual(self.api.policies[0]["target_devices"],
                         [{"type": "NETWORK", "network_id": LAN_ID}])
        self.assertEqual(self.api.policies[0]["matching_target"], "INTERNET")
        self.assertTrue(self.api.policies[0]["kill_switch_enabled"])
        self.assertFalse(self.api.policies[0]["enabled"])
        with self.assertRaises(ProvisionError):
            self._apply()
        with self.assertRaises(ProvisionError):
            self.pilot.rollback_disabled(1)
        rolled = self.pilot.rollback_disabled(1, confirmed=True)
        self.assertEqual(rolled["state"], "rolled-back")
        self.assertEqual([x[0] for x in self.api.calls][-2:],
                         ["delete_route", "delete_network"])
        self.assertFalse(self.api.policies)
        self.assertEqual(self.api.items[1]["_id"], AWG_ID)
        self.assertEqual(len(self.api.items), 2)
        self.assertIsNone(self._journal())
        self._plan()

    def test_read_only_reconciliation_reports_healthy_disabled_objects(self):
        before = self.pilot.inspect(1)
        self.assertEqual(before["state"], "not-provisioned")
        self.assertFalse(before["changes_made"])
        self.assertEqual(self.api.calls, [])
        self._apply()
        report = self.pilot.inspect(1)
        self.assertEqual(report["state"], "ready-disabled")
        self.assertEqual(report["native_profile"], "disabled-owned")
        self.assertEqual(report["pbr"], "disabled-owned")
        self.assertFalse(report["activation_supported"])
        self.assertNotIn(key(1), json.dumps(report))
        self.assertNotIn(PROFILE_ID, json.dumps(report))
        self.assertNotIn(ROUTE_ID, json.dumps(report))

    def test_read_only_reconciliation_detects_foreign_or_incomplete_resources(self):
        self.api.items.append({
            "_id": "e" * 24, "purpose": "vpn-client",
            "wireguard_client_configuration_filename": "hiddify-unifi-1.conf",
        })
        self.assertEqual(self.pilot.inspect(1)["state"], "unowned-objects-present")
        self.api.items.pop()
        self.api.corrupt_pbr_kill_switch = True
        with self.assertRaises(ProvisionError):
            self._apply()
        report = self.pilot.inspect(1)
        self.assertEqual(report["state"], "manual-review")
        self.assertEqual(report["pbr"], "unknown-or-conflicting")
        self.assertFalse(report["changes_made"])

    def test_client_mac_target_is_explicit_and_normalized(self):
        result = self._plan(kind="CLIENT", value="AA:BB:CC:DD:EE:FF")
        self.assertEqual(result["target_type"], "CLIENT")
        self._apply(kind="CLIENT", value="AA:BB:CC:DD:EE:FF")
        self.assertEqual(self.api.policies[0]["target_devices"],
                         [{"type": "CLIENT", "client_mac": "aa:bb:cc:dd:ee:ff"}])

    def test_reject_all_clients_and_wrong_lan_id(self):
        for kind, value in (
            ("ALL_CLIENTS", ""),
            ("NETWORK", "f" * 24),
            ("NETWORK", "not-an-id"),
            ("CLIENT", "00:11:22:33:44"),
        ):
            with self.subTest(kind=kind, value=value):
                with self.assertRaises(ProvisionError):
                    self._plan(kind, value)
        self.assertFalse(self.api.calls)

    def test_foreign_profile_marker_cannot_be_adopted(self):
        self.api.items.append({
            "_id": "e" * 24, "purpose": "vpn-client",
            "wireguard_client_configuration_filename": "hiddify-unifi-1.conf",
        })
        with self.assertRaises(ProvisionError):
            self._plan()
        self.assertFalse(self.api.calls)

    def test_occupied_native_slot_refused_even_when_marked_differently(self):
        self.pilot.udapi = lambda: [{
            "privateKey": key(7), "interfaceIPs": ["10.254.244.6/32"],
            "remotePeers": [{"address": "127.0.0.1", "port": 53001,
                             "publicKey": key(4)}],
        }]
        with self.assertRaises(BindingError):
            self._plan()
        self.assertFalse(self.api.calls)

    def test_full_active_unifi_capacity_refuses_apply(self):
        for i in range(3):
            self.api.items.append({
                "_id": str(i + 1) * 24, "purpose": "vpn-client", "enabled": True,
            })
        with self.assertRaises(ProvisionError):
            self._plan()

    def test_duplicate_or_overlapping_enabled_pbr_is_refused(self):
        self.api.policies.append({
            "_id": "e" * 24, "enabled": True, "matching_target": "INTERNET",
            "network_id": AWG_ID,
            "target_devices": [{"type": "NETWORK", "network_id": LAN_ID}],
        })
        with self.assertRaises(ProvisionError):
            self._plan()
        self.api.policies[0]["target_devices"] = [{"type": "ALL_CLIENTS"}]
        with self.assertRaises(ProvisionError):
            self._plan()

    def test_corrupted_pbr_killswitch_requires_manual_review(self):
        self.api.corrupt_pbr_kill_switch = True
        with self.assertRaises(ProvisionError):
            self._apply()
        self.assertEqual(self._journal()["state"], "route-created")
        self.assertFalse(self.api.policies[0]["enabled"])
        with self.assertRaises(ProvisionError):
            self.pilot.rollback_disabled(1, confirmed=True)
        self.assertEqual(len(self.api.items), 3)
        self.assertEqual(len(self.api.policies), 1)

    def test_foreign_pbr_reference_blocks_profile_deletion(self):
        self._apply()
        self.api.policies.append({
            "_id": "e" * 24, "description": "Foreign route", "enabled": False,
            "network_id": PROFILE_ID,
        })
        with self.assertRaises(ProvisionError):
            self.pilot.rollback_disabled(1, confirmed=True)
        self.assertEqual(len(self.api.policies), 2)
        self.assertEqual(len(self.api.items), 3)

    def test_live_profile_activation_is_not_modified_or_deleted(self):
        self._apply()
        for item in self.api.items:
            if item.get("_id") == PROFILE_ID:
                item["enabled"] = True
        with self.assertRaises(ProvisionError):
            self.pilot.rollback_disabled(1, confirmed=True)
        self.assertEqual(len(self.api.items), 3)

    def test_foreign_stage_key_rotation_blocks_rollback(self):
        self._apply()
        filename = self.root / "connections/1/native-client.conf"
        filename.write_text(filename.read_text().replace(key(1), key(6)))
        with self.assertRaises(ProvisionError):
            self.pilot.rollback_disabled(1, confirmed=True)
        self.assertEqual(len(self.api.items), 3)

    def test_staged_bridge_digest_must_match(self):
        filename = self.root / "connections/1/native-client.conf"
        filename.write_text(filename.read_text().replace("MTU = 1280", "MTU = 1281"))
        with self.assertRaises(ProvisionError):
            self._plan()
        self.assertFalse(self.api.calls)

    def test_symlink_journal_is_refused(self):
        journal = self.root / "connections/1/unifi-pilot-journal.json"
        journal.symlink_to("/etc/passwd")
        with self.assertRaises(ProvisionError):
            self._plan()

    def test_unexpected_api_failure_keeps_journal_and_no_automatic_delete(self):
        self.api.fail_after_profile = True
        with self.assertRaises(ProvisionError):
            self._apply()
        self.assertEqual(self._journal()["state"], "started")
        self.assertEqual(len(self.api.items), 3)
        with self.assertRaises(ProvisionError):
            self.pilot.rollback_disabled(1, confirmed=True)
        self.assertEqual(len(self.api.items), 3)

    def test_api_adapter_rejects_unknown_role_and_ids(self):
        with self.assertRaises(UniFiAPIError):
            LocalUniFiAPI({"id": "anonymous", "role": "viewer"})
        with self.assertRaises(UniFiAPIError):
            LocalUniFiAPI({"id": "x\nY", "role": "admin"})
        with self.assertRaises(UniFiAPIError):
            extract_created({"data": []}, "network")
        with self.assertRaises(UniFiAPIError):
            extract_list({"data": {}}, "network")


if __name__ == "__main__":
    unittest.main()
