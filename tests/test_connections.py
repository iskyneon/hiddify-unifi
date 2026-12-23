"""Managed lifecycle: native identity, ambiguous writes and local rollback."""
import base64
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest

from hiddify_unifi import connections as managed
from hiddify_unifi.bridge import configs
from hiddify_unifi.endpoint import OWNER as IDENTITY_OWNER
from hiddify_unifi.engine import slot_spec
from hiddify_unifi.unifi_api import UniFiRejectedError
from hiddify_unifi.subscriptions import SubscriptionStore

A, B = "a" * 16, "b" * 16


def key(number):
    return base64.b64encode(bytes([number]) * 32).decode()


def render(root, slot, alias, endpoint_id, existing_identity=None):
    identity = existing_identity or {"schema": 1, "owner": IDENTITY_OWNER, "slot": slot,
                                    "client_private_key": key(slot * 4 + 1), "client_public_key": key(slot * 4 + 2),
                                    "bridge_private_key": key(slot * 4 + 3), "bridge_public_key": key(slot * 4 + 4)}
    native, _ = configs(slot, (identity["client_private_key"], identity["client_public_key"]),
                        (identity["bridge_private_key"], identity["bridge_public_key"]))
    return {"config": json.dumps({"selected": endpoint_id}).encode(), "identity": identity,
            "native_config": native, "metadata": {"name": "Server " + endpoint_id[0], "protocol": "vless"},
            "health_port": 53100 + slot}


def udapi(network):
    private, address, public, endpoint = managed.config_identity(network["wireguard_client_configuration_file"])
    host, port = endpoint.split(":")
    return {"privateKey": private, "interfaceIPs": [address], "enabled": network["enabled"],
            "remotePeers": [{"address": host, "port": int(port), "publicKey": public}]}


class FakeAPI:
    def __init__(self):
        self.items, self.policies, self.calls = [], [], []
        self.fail_create = ""
        self.create_hook = None
        self.last_payload = None
        self.inventory_error = False
        self.reject_update = False
        self.next_id = 1

    def networks(self):
        if self.inventory_error:
            raise RuntimeError("secret native response")
        return copy.deepcopy(self.items)

    def routes(self):
        return copy.deepcopy(self.policies)

    def commit(self, payload):
        record = {**copy.deepcopy(payload), "_id": format(self.next_id, "024x")}
        self.next_id += 1
        self.items.append(record)
        return copy.deepcopy(record)

    def create_managed_network(self, payload):
        self.calls.append(("create",))
        self.last_payload = copy.deepcopy(payload)
        if self.create_hook:
            self.create_hook()
        if self.fail_create == "before":
            raise TimeoutError("secret remote address")
        if self.fail_create == "rejected":
            raise UniFiRejectedError("UniFi rejected the request (HTTP 400)")
        result = self.commit(payload)
        if self.fail_create == "rejected-after":
            raise UniFiRejectedError("UniFi rejected the request (HTTP 409)")
        if self.fail_create == "after":
            raise TimeoutError("response was lost")
        return result

    def update_managed_network(self, identifier, name, enabled):
        self.calls.append(("update", identifier, name, enabled))
        if self.reject_update:
            raise UniFiRejectedError("UniFi rejected the request (HTTP 400)")
        record = next(n for n in self.items if n["_id"] == identifier)
        record.update(name=name, enabled=enabled)
        return {"_id": identifier}

    def delete_network(self, identifier):
        self.calls.append(("delete", identifier))
        self.items = [n for n in self.items if n["_id"] != identifier]

    def native(self):
        return [udapi(n) for n in self.items if managed.config_identity(n.get("wireguard_client_configuration_file"))]


class FakeRuntime:
    def __init__(self, root):
        self.root, self.running, self.calls = root, set(), []
        self.fail_endpoint = None
        self.healthy = True
        self.exit_after_probe = False
        self.probe_hook = None
        self.local_available = True
        self.endpoint_health = {}
        self.starts = {}

    def active(self, slot):
        return slot in self.running

    def start(self, slot):
        self.calls.append(("start", slot))
        config = json.loads((self.root / "managed" / str(slot) / "core.json").read_bytes())
        if config["selected"] == self.fail_endpoint:
            raise managed.ConnectionError("Core failed to start")
        if slot not in self.running:
            self.starts[slot] = self.starts.get(slot, 0) + 1
        self.running.add(slot)
        return slot

    def engine_state(self, slot, *, expected_pid):
        if expected_pid != slot or slot not in self.running:
            raise managed.ConnectionError("Managed engine process could not be verified")
        return {"engine_pid": slot, "engine_start": f"fake-{slot}-{self.starts[slot]}"}

    def ensure_local_listener(self, slot, *, expected_pid=None):
        from hiddify_unifi.connection_runtime import LocalWireGuardUnavailable
        self.calls.append(("local-ready", slot, expected_pid))
        if (not self.active(slot) or not self.local_available
                or expected_pid is not None and expected_pid != slot):
            raise LocalWireGuardUnavailable()
        return slot

    def stop(self, slot):
        self.calls.append(("stop", slot))
        self.running.discard(slot)

    def probe(self, port):
        # A second descriptor must acquire the global metadata lock even while
        # this potentially slow health request is running.
        with managed.locked(self.root, timeout=0):
            pass
        self.calls.append(("probe", port))
        if self.probe_hook:
            self.probe_hook()
        if self.exit_after_probe:
            self.running.clear()
        selected = json.loads((self.root / "managed" / str(port - 53100) / "core.json").read_bytes())["selected"]
        healthy = self.endpoint_health.get(selected, self.healthy)
        return {"healthy": healthy, "public_ip": "203.0.113.8" if healthy else None,
                "latency_ms": 19 if healthy else None}


class FakeScanner:
    def __init__(self, root, winner=A):
        self.root, self.winner, self.calls, self.hook = root, winner, [], None
        SubscriptionStore(root, fetcher=lambda _: b"saved-source",
                          parser=lambda _: [{"id": A, "name": "A", "protocol": "vless"},
                                            {"id": B, "name": "B", "protocol": "vless"}]).add(
                              "main", "https://example.org/subscription")

    def scan(self, alias, candidate_ids=None, exclude_ids=None, **options):
        self.calls.append((alias, list(candidate_ids or []), list(exclude_ids or [])))
        path = SubscriptionStore(self.root).config_path(alias)
        digest = managed.sha(path.read_bytes())
        if self.hook:
            self.hook()
        ranked = [] if self.winner is None or self.winner in (exclude_ids or []) else [
            {"endpoint_id": self.winner, "healthy": True, "latency_ms": 10, "public_ip": None}]
        return {"ranked": ranked, "subscription_sha256": digest, "cancelled": False}


class ManagedConnectionsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.api = FakeAPI()
        self.runtime = FakeRuntime(self.root)
        self.now = 1000
        self.manager = managed.ConnectionManager(self.root, self.api, renderer=render, runtime=self.runtime,
                                                 native_reader=self.api.native, clock=lambda: self.now)

    def create(self, enabled=True):
        return self.manager.create("Home VPN", "main", A, enabled)

    def test_create_probes_and_provisions_one_enabled_native_profile_privately(self):
        result = self.create()
        self.assertEqual(result["state"], "connecting")
        self.assertTrue(result["enabled"])
        self.assertEqual(len(self.api.items), 1)
        self.assertEqual(self.api.items[0]["interface_mtu"], 1280)
        self.assertEqual(self.api.policies, [])
        self.assertEqual(self.api.calls, [("create",)])
        record = managed.read_record(self.root, 1)
        self.assertIsNone(record["transaction"])
        for path in (self.root / "managed/1").iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(key(5), json.dumps(self.manager.list()))
        self.assertNotIn("native-client.conf", json.dumps(result))

    def test_create_disabled_checks_remote_then_stops_without_policies(self):
        result = self.create(False)
        self.assertEqual(result["state"], "disabled")
        self.assertFalse(self.api.items[0]["enabled"])
        self.assertFalse(self.runtime.running)
        self.assertIn(("probe", 53101), self.runtime.calls)

    def test_automatic_create_selects_real_healthy_id_before_native_provisioning(self):
        scanner = FakeScanner(self.root, B)
        self.manager.scanner = scanner
        row = self.manager.create("Automatic VPN", "main", "", True,
                                  selection_mode="automatic", candidate_ids=[A, B])
        self.assertEqual(row["endpoint_id"], B)
        self.assertEqual(row["selection_mode"], "automatic")
        self.assertFalse(row["failover_active"])
        self.assertEqual(scanner.calls, [("main", [A, B], [])])
        self.assertEqual(len(self.api.items), 1)

    def test_disabled_automatic_stages_without_probe_and_connect_rescans(self):
        self.manager.scanner = FakeScanner(self.root, B)
        row = self.manager.create("Automatic VPN", "main", A, False, selection_mode="automatic")
        before = managed.read_record(self.root, 1)
        identity = (self.root / "managed/1/identity.json").read_bytes()
        native = (self.root / "managed/1/native-client.conf").read_bytes()
        self.assertFalse(any(call[0] == "probe" for call in self.runtime.calls))
        self.assertFalse(self.manager.scanner.calls)
        self.assertIsNone(row["health_checked"])
        row = self.manager.set_enabled(1, True)
        self.assertEqual(row["endpoint_id"], B)
        self.assertEqual(row["network_id"], before["network_id"])
        self.assertEqual((self.root / "managed/1/identity.json").read_bytes(), identity)
        self.assertEqual((self.root / "managed/1/native-client.conf").read_bytes(), native)
        self.assertEqual(len(self.manager.scanner.calls), 1)

    def test_disabled_automatic_rejects_an_oversized_pool_before_reservation(self):
        candidates = [A] + [f"{index:016x}" for index in range(100)]
        with self.assertRaisesRegex(managed.ConnectionError, "at most 100"):
            self.manager.create("Automatic VPN", "main", A, False,
                                selection_mode="automatic", candidate_ids=candidates)
        self.assertFalse(self.api.calls)
        self.assertFalse(self.runtime.calls)
        self.assertFalse((self.root / "managed/1").exists())

    def test_auto_selection_rejects_stale_subscription_and_unhealthy_candidates_before_post(self):
        scanner = FakeScanner(self.root, None)
        self.manager.scanner = scanner
        with self.assertRaisesRegex(managed.ConnectionError, "No healthy"):
            self.manager.create("Automatic VPN", "main", "", True, selection_mode="automatic")
        self.assertFalse(self.api.calls)
        scanner.winner = B
        scanner.hook = lambda: SubscriptionStore(self.root).config_path("main").write_bytes(b"changed-source")
        with self.assertRaisesRegex(managed.ConnectionError, "subscription changed"):
            self.manager.create("Automatic VPN", "main", "", True, selection_mode="automatic")
        self.assertFalse(self.api.calls)
        self.assertFalse((self.root / "managed/1").exists())

    def test_initial_candidate_scan_allows_stopping_another_connection(self):
        self.create()
        scanner = FakeScanner(self.root, B)
        self.manager.scanner = scanner
        scanner.hook = lambda: self.manager.set_enabled(1, False)
        row = self.manager.create("Automatic VPN", "main", "", True, selection_mode="automatic")
        self.assertEqual(row["slot"], 2)
        self.assertEqual(row["endpoint_id"], B)
        self.assertFalse(self.api.items[0]["enabled"])
        self.assertNotIn(1, self.runtime.running)

    def test_connect_scan_is_cancelled_by_a_newer_stop_on_the_same_record(self):
        scanner = FakeScanner(self.root, B)
        self.manager.scanner = scanner
        self.manager.create("Automatic VPN", "main", A, False, selection_mode="automatic")
        before = (self.root / "managed/1/core.json").read_bytes()
        scanner.hook = lambda: self.manager.set_enabled(1, False)
        with self.assertRaisesRegex(managed.ConnectionError, "cancelled"):
            self.manager.set_enabled(1, True)
        self.assertFalse(self.api.items[0]["enabled"])
        self.assertFalse(self.runtime.running)
        self.assertFalse(any(call[0] == "update" and call[-1] is True for call in self.api.calls))
        self.assertEqual((self.root / "managed/1/core.json").read_bytes(), before)

    def test_native_stop_during_connect_scan_is_not_overwritten(self):
        scanner = FakeScanner(self.root, A)
        self.manager.scanner = scanner
        self.manager.create("Automatic VPN", "main", "", True, selection_mode="automatic")
        before = (self.root / "managed/1/core.json").read_bytes()
        scanner.winner = B
        scanner.hook = lambda: self.api.items[0].update(enabled=False)
        with self.assertRaisesRegex(managed.ConnectionError, "native connection changed"):
            self.manager.set_enabled(1, True)
        self.assertFalse(self.api.items[0]["enabled"])
        self.assertEqual(self.api.calls, [("create",)])
        self.assertEqual((self.root / "managed/1/core.json").read_bytes(), before)

    def test_connect_reports_provisioning_during_native_peer_gap_then_online(self):
        from hiddify_unifi.connection_runtime import ConnectionRuntime
        from test_connection_runtime import Executor
        self.create(False)
        native_id = self.api.items[0]["_id"]
        peer = managed.config_identity(self.api.items[0]["wireguard_client_configuration_file"])[2]
        daemon = ConnectionRuntime(self.root, native_reader=self.api.native, runtime=self.runtime,
                                   handshake_reader=lambda: [("wgclt0", peer, int(self.now))],
                                   clock=lambda: self.now, executor=Executor())
        self.addCleanup(daemon.close)
        daemon.tick()
        daemon.tick()
        self.manager.set_enabled(1, True)
        daemon.native_reader = lambda: []
        daemon.tick()
        daemon.tick()
        row = self.manager.status(1)
        self.assertEqual(row["state"], "connecting")
        self.assertEqual(row["message"], "Waiting for native VPN provisioning")
        self.assertFalse(row["native_verified"])
        self.assertIsNone(row["public_ip"])
        self.assertIsNone(row["latency_ms"])
        self.assertEqual(row["network_id"], native_id)
        self.now += 6
        daemon.native_reader = self.api.native
        daemon.tick()
        daemon.tick()
        self.assertEqual(self.manager.status(1)["state"], "online")
        self.assertEqual(self.api.calls, [("create",), ("update", native_id, "Home VPN", True)])

    def test_connect_grace_preserves_missing_expired_and_conflicting_profiles(self):
        self.create(False)
        self.manager.set_enabled(1, True)
        record = managed.read_record(self.root, 1)
        record.update(state="unbound", message="Native VPN Client is missing",
                      native_verified=False, native_enabled=False, native_available=True)
        managed.write_record(self.root, record)
        profiles = copy.deepcopy(self.api.items)
        for scenario, expected in (("missing", "unbound"), ("expired", "unbound"),
                                   ("conflicting", "conflict")):
            with self.subTest(scenario=scenario):
                self.now = 1000
                self.api.items = copy.deepcopy(profiles)
                if scenario == "missing":
                    self.api.items.clear()
                elif scenario == "expired":
                    self.now += 120
                else:
                    self.api.items[0]["wireguard_client_configuration_file"] = "foreign configuration"
                self.assertEqual(self.manager.status(1)["state"], expected)

    def test_listener_lost_during_successful_health_prevents_native_creation(self):
        self.runtime.probe_hook = lambda: setattr(self.runtime, "local_available", False)
        with self.assertRaisesRegex(managed.ConnectionError, "preparation failed"):
            self.create()
        self.assertIn(("probe", 53101), self.runtime.calls)
        self.assertIn(("local-ready", 1, 1), self.runtime.calls)
        self.assertFalse(self.api.calls)
        self.assertFalse(self.runtime.running)
        self.assertFalse((self.root / "managed/1").exists())

    def test_legacy_and_native_ports_are_reserved_without_adoption(self):
        (self.root / "connections/1").mkdir(parents=True)
        foreign = render(self.root, 2, "main", A)
        self.api.commit({"purpose": "vpn-client", "vpn_type": "wireguard-client", "enabled": False,
                         "wireguard_client_configuration_file": foreign["native_config"]})
        result = self.create()
        self.assertEqual(result["slot"], 3)
        self.assertFalse((self.root / "managed/1").exists())
        self.assertFalse((self.root / "managed/2").exists())

    def test_active_capacity_counts_foreign_vpns_but_allows_disabled_creation(self):
        self.api.items = [{"_id": format(100 + index, "024x"), "purpose": "vpn-client", "enabled": True} for index in range(4)]
        with self.assertRaisesRegex(managed.ConnectionError, "four active"):
            self.create()
        self.assertFalse(self.api.calls)
        result = self.create(False)
        self.assertFalse(result["enabled"])
        with self.assertRaisesRegex(managed.ConnectionError, "four active"):
            self.manager.set_enabled(1, True)
        for item in self.api.items:
            item["enabled"] = False
        self.assertTrue(self.manager.set_enabled(1, True)["enabled"])

    def test_lost_post_response_is_recovered_by_identity_without_duplicate(self):
        self.api.fail_create = "after"
        result = self.create()
        self.assertEqual(result["network_id"], self.api.items[0]["_id"])
        self.manager.list()
        self.assertEqual(self.api.calls.count(("create",)), 1)

    def test_definitive_rejection_reclaims_only_after_absent_identity_readback(self):
        self.api.fail_create = "rejected"
        with self.assertRaisesRegex(managed.ConnectionError, "UniFi rejected"):
            self.create()
        self.assertFalse((self.root / "managed/1").exists())
        self.assertFalse(self.runtime.running)
        self.api.fail_create = "rejected-after"
        result = self.create()
        self.assertEqual(result["network_id"], self.api.items[0]["_id"])
        self.assertEqual(len(self.api.items), 1)

    def test_stale_browser_identity_cannot_mutate_another_connection_reusing_the_slot(self):
        old = self.create()
        self.manager.delete(1, expected_id=old["connection_id"])
        new = self.create()
        self.assertNotEqual(old["connection_id"], new["connection_id"])
        before = list(self.api.calls)
        for operation in (lambda: self.manager.update(1, "Wrong", "main", B, True, expected_id=old["connection_id"]),
                          lambda: self.manager.set_enabled(1, False, expected_id=old["connection_id"]),
                          lambda: self.manager.delete(1, expected_id=old["connection_id"])):
            with self.assertRaisesRegex(managed.ConnectionError, "replaced"):
                operation()
        self.assertEqual(self.api.calls, before)
        self.assertEqual(self.manager.status(1)["connection_id"], new["connection_id"])

    def test_uncertain_post_is_never_retried_and_later_readback_attaches_it(self):
        self.api.fail_create = "before"
        with self.assertRaisesRegex(managed.ConnectionError, "could not be verified"):
            self.create()
        record = managed.read_record(self.root, 1)
        self.assertTrue(record["transaction"]["post_attempted"])
        with self.assertRaisesRegex(managed.ConnectionError, "incomplete"):
            self.create()
        self.api.commit(self.api.last_payload)
        result = self.manager.list()[0]
        self.assertEqual(result["network_id"], self.api.items[0]["_id"])
        self.assertEqual(self.api.calls.count(("create",)), 1)

    def test_delete_cannot_race_a_native_post_and_orphan_its_profile(self):
        def while_posting():
            with self.assertRaisesRegex(managed.ConnectionError, "operation is running"):
                self.manager.delete(1)
            self.assertTrue((self.root / "managed/1/identity.json").exists())
        self.api.create_hook = while_posting
        result = self.create()
        self.assertEqual(result["network_id"], self.api.items[0]["_id"])

    def test_cancelling_unknown_post_retains_identity_even_if_current_inventory_is_empty(self):
        self.api.fail_create = "before"
        with self.assertRaises(managed.ConnectionError):
            self.create()
        result = self.manager.delete(1)
        self.assertEqual(result["state"], "deleting")
        self.assertFalse(self.runtime.running)
        self.assertTrue((self.root / "managed/1/identity.json").exists())
        self.api.commit(self.api.last_payload)
        self.assertEqual(self.manager.list()[0]["state"], "deleting")
        result = self.manager.delete(1)
        self.assertTrue(result["deleted"])
        self.assertEqual(self.api.calls.count(("create",)), 1)

    def test_server_change_preserves_native_id_and_every_wireguard_key(self):
        first = self.create()
        path = self.root / "managed/1"
        keys, native = (path / "identity.json").read_bytes(), (path / "native-client.conf").read_bytes()
        result = self.manager.update(1, "New name", "main", B, True)
        self.assertEqual(result["network_id"], first["network_id"])
        self.assertEqual((path / "identity.json").read_bytes(), keys)
        self.assertEqual((path / "native-client.conf").read_bytes(), native)
        self.assertEqual(json.loads((path / "core.json").read_bytes())["selected"], B)
        self.assertEqual(len(self.api.items), 1)
        self.assertEqual(self.api.items[0]["name"], "New name")

    def test_failed_server_start_restores_previous_core_and_selection(self):
        self.create()
        before = (self.root / "managed/1/core.json").read_bytes()
        self.runtime.fail_endpoint = B
        with self.assertRaisesRegex(managed.ConnectionError, "previous configuration was restored"):
            self.manager.update(1, "Broken server", "main", B, True)
        self.assertEqual((self.root / "managed/1/core.json").read_bytes(), before)
        record = managed.read_record(self.root, 1)
        self.assertEqual(record["endpoint_id"], A)
        self.assertIsNone(record["transaction"])
        self.assertIn(1, self.runtime.running)
        self.assertEqual(self.api.calls, [("create",)])

    def test_native_stop_during_server_probe_wins_without_enable_put_or_old_core_restart(self):
        first = self.create()
        record = managed.read_record(self.root, 1)
        record.update(pending_enabled=True, pending_since=self.now)
        managed.write_record(self.root, record)
        before = (self.root / "managed/1/core.json").read_bytes()
        self.api.calls.clear()
        self.runtime.calls.clear()

        def native_stop():
            self.assertEqual(managed.read_record(self.root, 1)["transaction"]["kind"], "update")
            self.api.items[0].update(enabled=False, name="Stopped directly in UniFi")

        self.runtime.probe_hook = native_stop
        with self.assertRaisesRegex(managed.ConnectionError, "Native settings changed"):
            self.manager.update(1, "Changed server", "main", B, True, expected_id=first["connection_id"])
        record = managed.read_record(self.root, 1)
        self.assertFalse(record["enabled"])
        self.assertEqual(record["name"], "Stopped directly in UniFi")
        self.assertEqual(record["endpoint_id"], A)
        self.assertIsNone(record["transaction"])
        self.assertNotIn("pending_enabled", record)
        self.assertNotIn("pending_since", record)
        self.assertEqual((self.root / "managed/1/core.json").read_bytes(), before)
        self.assertFalse(self.api.items[0]["enabled"])
        self.assertEqual(self.api.items[0]["name"], "Stopped directly in UniFi")
        self.assertEqual(self.api.calls, [])
        self.assertEqual(self.runtime.calls.count(("start", 1)), 1)
        self.assertFalse(self.runtime.running)

    def test_failed_last_ownership_read_before_put_restores_local_config_and_remains_editable(self):
        self.create()
        core = (self.root / "managed/1/core.json").read_bytes()
        original_read = self.api.networks
        def fail_only_at_mutation_boundary():
            transaction = managed.read_record(self.root, 1).get("transaction") or {}
            if transaction.get("kind") == "update" and not transaction.get("submitted"):
                raise TimeoutError("private server response")
            return original_read()
        self.api.networks = fail_only_at_mutation_boundary
        with self.assertRaisesRegex(managed.ConnectionError, "previous local configuration was restored"):
            self.manager.update(1, "Renamed", "main", B, True)
        self.assertEqual(self.api.calls, [("create",)])
        self.assertIsNone(managed.read_record(self.root, 1)["transaction"])
        self.assertEqual((self.root / "managed/1/core.json").read_bytes(), core)
        self.api.networks = original_read
        self.assertFalse(self.manager.set_enabled(1, False)["enabled"])

    def test_definitively_rejected_put_restores_previous_selection_and_engine(self):
        self.create()
        self.api.reject_update = True
        with self.assertRaisesRegex(managed.ConnectionError, "UniFi rejected the update"):
            self.manager.update(1, "Renamed", "main", B, False)
        record = managed.read_record(self.root, 1)
        self.assertIsNone(record["transaction"])
        self.assertEqual(record["endpoint_id"], A)
        self.assertTrue(record["enabled"])
        self.assertIn(1, self.runtime.running)
        self.assertEqual(self.api.items[0]["name"], "Home VPN")

    def test_delete_rechecks_ownership_after_the_policy_read(self):
        created = self.create()
        replacement = render(self.root, 2, "main", B)["native_config"]
        def replace_while_reading_policies():
            self.api.items[0]["wireguard_client_configuration_file"] = replacement
            return []
        self.api.routes = replace_while_reading_policies
        with self.assertRaisesRegex(managed.ConnectionError, "no profile was deleted"):
            self.manager.delete(1, expected_id=created["connection_id"])
        self.assertEqual(self.api.calls, [("create",)])
        self.assertEqual(self.api.items[0]["wireguard_client_configuration_file"], replacement)
        self.assertTrue((self.root / "managed/1/identity.json").exists())

    def test_native_ownership_is_rechecked_before_update_or_delete(self):
        self.create()
        self.api.items[0]["wireguard_client_configuration_file"] = self.api.items[0]["wireguard_client_configuration_file"].replace(key(5), key(99))
        with self.assertRaisesRegex(managed.ConnectionError, "identity changed"):
            self.manager.set_enabled(1, False)
        with self.assertRaisesRegex(managed.ConnectionError, "identity changed"):
            self.manager.delete(1)
        self.assertEqual(self.api.calls, [("create",)])

    def test_disable_keeps_policies_and_delete_refuses_even_disabled_references(self):
        created = self.create()
        self.api.policies = [{"_id": "b" * 24, "network_id": created["network_id"], "enabled": False,
                              "description": "My LAN", "kill_switch_enabled": True}]
        before = copy.deepcopy(self.api.policies)
        self.manager.set_enabled(1, False)
        self.assertFalse(self.runtime.running)
        self.assertEqual(self.api.policies, before)
        with self.assertRaisesRegex(managed.ConnectionError, "traffic policies"):
            self.manager.delete(1)
        self.assertEqual(len(self.api.items), 1)

    def test_delete_waits_for_actual_native_disappearance_before_local_cleanup(self):
        self.create()
        lingering = self.api.native()
        self.manager.native_reader = lambda: lingering
        result = self.manager.delete(1)
        self.assertEqual(result["state"], "deleting")
        self.assertTrue((self.root / "managed/1/identity.json").exists())
        self.assertFalse(self.api.items)
        self.manager.native_reader = lambda: []
        self.assertTrue(self.manager.delete(1)["deleted"])
        self.assertFalse((self.root / "managed/1").exists())

    def test_good_proxy_response_after_owned_core_exit_does_not_create_profile(self):
        self.runtime.exit_after_probe = True
        with self.assertRaisesRegex(managed.ConnectionError, "preparation failed"):
            self.create()
        self.assertEqual(self.api.calls, [])
        self.assertFalse((self.root / "managed/1").exists())

    def test_uncommitted_atomic_write_does_not_invalidate_owned_profile(self):
        result = self.create()
        path = self.root / "managed/1"
        record = managed.read_record(self.root, 1)
        committed = {name: (path / name).read_bytes() for name in record["files"]}
        self.api.policies = [{"_id": "pbr", "name": "VPN policy",
                              "network_id": result["network_id"], "enabled": True}]
        # Simulate SIGKILL/power loss after mkstemp and a partial write.
        with tempfile.NamedTemporaryFile(prefix=".pending-", dir=path, delete=False) as pending:
            pending.write(b'{"uncommitted":"secret')
        orphan = Path(pending.name)
        row = self.manager.status(1)
        self.assertEqual(row["name"], "Home VPN")
        self.assertTrue(row["activation_supported"])
        self.assertEqual(row["network_id"], result["network_id"])
        self.assertEqual(row["policies"][0]["id"], "pbr")
        self.assertEqual(managed.records(self.root, strict=True)[0]["connection_id"], record["connection_id"])
        managed.bundle(self.root, managed.read_record(self.root, 1))
        self.assertEqual({name: (path / name).read_bytes() for name in committed}, committed)
        self.assertEqual(orphan.read_bytes(), b'{"uncommitted":"secret')
        self.assertNotIn("secret", json.dumps(row))
        self.assertEqual(self.api.calls, [("create",)])

    def test_pending_lookalikes_are_not_accepted_as_owned_files(self):
        self.create()
        path = self.root / "managed/1"
        target = path / "core.json"
        cases = [
            (".pending-unexpected-name", lambda p: p.touch(mode=0o600)),
            (".pending-abcdefgh", lambda p: p.symlink_to(target)),
            (".pending-abcdefgh", lambda p: p.mkdir(mode=0o700)),
            (".pending-abcdefgh", lambda p: p.touch(mode=0o644)),
            (".pending-abcdefgh", lambda p: os.link(target, p)),
            ("unrecognized.json", lambda p: p.touch(mode=0o600)),
        ]
        for name, create in cases:
            with self.subTest(name=name, create=create):
                item = path / name
                create(item)
                try:
                    row = self.manager.status(1)
                    self.assertEqual(row["state"], "conflict")
                    self.assertFalse(row["activation_supported"])
                    self.assertIn("unexpected or unsafe slot entry", row["message"])
                    self.assertTrue(item.exists())
                    with self.assertRaises(managed.ConnectionError):
                        managed.records(self.root, strict=True)
                finally:
                    if item.is_dir() and not item.is_symlink():
                        item.rmdir()
                    else:
                        item.unlink()
        self.assertEqual(self.api.calls, [("create",)])

    def test_pending_file_never_replaces_invalid_committed_data(self):
        self.create()
        path = self.root / "managed/1"
        with tempfile.NamedTemporaryFile(prefix=".pending-", dir=path, delete=False) as pending:
            pending.write((path / "connection.json").read_bytes())
        (path / "connection.json").write_text("not JSON")
        row = self.manager.status(1)
        self.assertEqual(row["state"], "conflict")
        self.assertFalse(row["activation_supported"])
        self.assertTrue(Path(pending.name).exists())
        self.assertEqual(self.api.calls, [("create",)])

    def test_pending_file_never_masks_bundle_integrity_failure(self):
        self.create()
        path = self.root / "managed/1"
        with tempfile.NamedTemporaryFile(prefix=".pending-", dir=path, delete=False) as pending:
            pending.write((path / "core.json").read_bytes())
        (path / "core.json").write_bytes(b"damaged")
        row = self.manager.status(1)
        self.assertEqual(row["state"], "conflict")
        with self.assertRaisesRegex(managed.ConnectionError, "integrity"):
            managed.bundle(self.root, managed.read_record(self.root, 1))
        self.assertEqual((path / "core.json").read_bytes(), b"damaged")
        self.assertTrue(Path(pending.name).exists())
        self.assertEqual(self.api.calls, [("create",)])

    def test_corrupt_slot_is_reported_without_hiding_other_connections(self):
        self.create()
        second = self.root / "managed/2"
        second.mkdir()
        (second / "connection.json").write_text("not JSON")
        result = self.manager.list()
        self.assertEqual([row["slot"] for row in result], [1, 2])
        self.assertEqual(result[1]["state"], "conflict")
        self.assertEqual(result[0]["network_id"], self.api.items[0]["_id"])

    def test_missing_committed_file_proof_cannot_be_treated_as_unsubmitted_preparation(self):
        self.create()
        record = managed.read_record(self.root, 1)
        record.pop("files")
        (self.root / "managed/1/connection.json").write_text(json.dumps(record))
        with self.assertRaisesRegex(managed.ConnectionError, "ownership record"):
            self.manager.delete(1)
        self.assertEqual(len(self.api.items), 1)
        self.assertTrue((self.root / "managed/1/identity.json").exists())
        self.assertEqual(self.api.calls, [("create",)])


if __name__ == "__main__":
    unittest.main()
