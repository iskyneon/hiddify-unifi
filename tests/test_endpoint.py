import base64
import copy
import json
from pathlib import Path
import tempfile
import unittest

from hiddify_unifi.endpoint import (
    EndpointError, OWNER, migrate_managed_config, new_identity, prepare, render,
    validate_identity,
)
from hiddify_unifi.subscriptions import SubscriptionStore, endpoints_from_config


def key(value):
    return base64.b64encode(bytes([value]) * 32).decode("ascii")


def identity(slot=1):
    pairs = iter([(key(1), key(2)), (key(3), key(4))])
    return new_identity(slot, lambda: next(pairs))


def source():
    return {
        "outbounds": [
            {"type": "direct", "tag": "bypass"},
            {"type": "vless", "tag": "private server name", "server": "198.51.100.10",
             "server_port": 443, "uuid": "11111111-1111-4111-8111-111111111111",
             "transport": {"type": "ws", "path": "/private-ws-path"}},
        ],
        "route": {"final": "bypass", "rules": [{"outbound": "bypass"}]},
        "endpoints": [{"type": "wireguard", "listen_port": 12345}],
        "inbounds": [{"type": "mixed", "listen": "0.0.0.0", "listen_port": 9090}],
        "dns": {"servers": [{"type": "local"}]},
        "experimental": {"clash_api": {"external_controller": "0.0.0.0:9091"}},
    }


def selected_id(parsed):
    return endpoints_from_config(parsed)[0]["id"]


def legacy_config():
    """The released alpha.6-dev.1 shape, independent of today's renderer."""
    selected = source()["outbounds"][1]
    selected.update(tag="selected-proxy", server="private-proxy.example.org")
    return {
        "log": {"level": "warn", "timestamp": True},
        "endpoints": [{
            "type": "wireguard", "tag": "native-wireguard", "system": False,
            "address": ["10.254.244.5/32"], "mtu": 1280,
            "private_key": key(3), "listen_port": 53001, "bind_interface": "lo",
            "peers": [{"public_key": key(2), "allowed_ips": ["0.0.0.0/0"]}],
        }],
        "inbounds": [{"type": "mixed", "tag": "local-health",
                      "listen": "127.0.0.1", "listen_port": 53101}],
        "outbounds": [selected],
        "route": {"rules": [
            {"ip_version": 6, "action": "reject"},
            {"ip_cidr": ["10.254.244.5/32", "127.0.0.0/8"], "action": "reject"},
        ], "final": "selected-proxy"},
    }


class EndpointTests(unittest.TestCase):
    def test_only_selected_proxy_and_owned_listeners_survive(self):
        parsed = source()
        before = copy.deepcopy(parsed)
        result = render(parsed, selected_id(parsed), 1, identity())
        actual = json.loads(result["config"])
        self.assertEqual(parsed, before)
        self.assertEqual(len(actual["outbounds"]), 1)
        self.assertEqual(actual["outbounds"][0]["type"], "vless")
        self.assertEqual(actual["route"]["final"], actual["outbounds"][0]["tag"])
        self.assertEqual(actual["route"]["default_interface"], "lo")
        self.assertEqual(actual["route"]["default_domain_resolver"], {"server": "system-dns"})
        self.assertEqual(actual["outbounds"][0]["inet4_bind_address"], "0.0.0.0")
        self.assertEqual(actual["outbounds"][0]["inet6_bind_address"], "::")
        self.assertEqual(actual["dns"], {
            "servers": [{"type": "local", "tag": "system-dns",
                         "inet4_bind_address": "0.0.0.0", "inet6_bind_address": "::"}],
            "final": "system-dns",
        })
        self.assertNotIn("experimental", actual)
        self.assertEqual(actual["inbounds"], [{"type": "mixed", "tag": "local-health",
                          "listen": "127.0.0.1", "listen_port": 53101}])
        endpoint = actual["endpoints"][0]
        self.assertFalse(endpoint["system"])
        self.assertEqual(endpoint["bind_interface"], "lo")
        self.assertEqual(endpoint["listen_port"], 53001)
        self.assertEqual(endpoint["mtu"], 1280)
        self.assertEqual(endpoint["peers"], [{"public_key": key(2), "allowed_ips": ["0.0.0.0/0"]}])
        self.assertEqual(endpoint["private_key"], key(3))
        self.assertNotIn(key(1), result["config"].decode())
        self.assertNotIn("inet4_bind_address", endpoint)
        self.assertEqual(actual["route"]["rules"], [
            {"ip_version": 6, "action": "reject"},
            {"ip_cidr": ["10.254.244.5/32", "127.0.0.0/8"], "action": "reject"},
        ])

    def test_slots_keep_distinct_native_identity_and_ports(self):
        parsed = source()
        for slot in range(1, 5):
            with self.subTest(slot=slot):
                result = render(parsed, selected_id(parsed), slot, identity(slot))
                self.assertEqual(result["health_port"], 53100 + slot)
                self.assertIn(f"Endpoint = 127.0.0.1:{53000 + slot}", result["native_config"])
                self.assertIn(f"Address = 10.254.244.{slot * 4 + 2}/32", result["native_config"])
                self.assertIn("AllowedIPs = 0.0.0.0/0", result["native_config"])
                self.assertIn("MTU = 1280", result["native_config"])
                self.assertIn("DNS = 1.1.1.1", result["native_config"])
                self.assertNotIn(key(3), result["native_config"])
        for invalid in (True, 0, 5, "1"):
            with self.assertRaises(EndpointError):
                new_identity(invalid)

    def test_rejects_foreign_or_malformed_identity_without_key_in_error(self):
        original = identity()
        invalid = [None, {}, {**original, "owner": "foreign"},
                   {**original, "schema": True}, {**original, "slot": 2},
                   {**original, "extra": "unowned"},
                   {**original, "client_private_key": "private-invalid-key"},
                   {**original, "bridge_private_key": key(0)},
                   {**original, "client_public_key": original["bridge_public_key"]}]
        for value in invalid:
            with self.subTest(value_type=type(value).__name__):
                with self.assertRaises(EndpointError) as error:
                    validate_identity(value, 1)
                self.assertNotIn("private-invalid-key", str(error.exception))
                self.assertNotIn(key(3), str(error.exception))
        validated = validate_identity(original, 1)
        validated["owner"] = "changed"
        self.assertEqual(original["owner"], OWNER)

    def test_remote_server_change_preserves_native_profile_and_keys(self):
        parsed = source()
        owned = identity()
        first = render(parsed, selected_id(parsed), 1, owned)
        parsed["outbounds"][1]["tag"] = "replacement server"
        parsed["outbounds"][1]["server"] = "198.51.100.20"
        parsed["outbounds"][1]["transport"] = {"type": "xhttp", "path": "/replacement"}
        second = render(parsed, selected_id(parsed), 1, owned)
        self.assertEqual(first["identity"], second["identity"])
        self.assertEqual(first["native_config"], second["native_config"])
        self.assertNotEqual(first["config"], second["config"])
        self.assertEqual(second["metadata"]["transport"], "xhttp")
        self.assertNotIn("private-ws-path", str(first["metadata"]))
        self.assertNotIn("198.51.100", str(first["metadata"]))
        for value in owned.values():
            if isinstance(value, str) and value != OWNER:
                self.assertNotIn(value, str(first["metadata"]))

    def test_unsafe_chained_or_unregistered_server_is_rejected(self):
        for modification in ({"detour": "bypass"}, {"bind_interface": "eth0"},
                             {"tls": {"nested": {"detour": "bypass"}}},
                             {"network_strategy": "fallback"}, {"network_type": ["wifi"]}):
            parsed = source()
            parsed["outbounds"][1].update(modification)
            with self.assertRaises(EndpointError):
                render(parsed, selected_id(parsed), 1, identity())
        with self.assertRaises(EndpointError):
            render(source(), "0" * 16, 1, identity())
        with self.assertRaises(EndpointError):
            render({"outbounds": [{"type": "direct", "tag": "direct"}]}, "0" * 16, 1, identity())

    def test_manager_shadowtls_keeps_only_its_closed_transport_pair(self):
        parsed = json.loads((Path(__file__).parent / "fixtures/multiprotocol_subscription.json").read_bytes())
        entry = next(row for row in endpoints_from_config(parsed) if row["name"] == "Shadowsocks ShadowTLS")
        result = render(parsed, entry["id"], 1, identity())
        actual = json.loads(result["config"])
        self.assertEqual([row["type"] for row in actual["outbounds"]], ["shadowsocks", "shadowtls"])
        self.assertEqual(actual["outbounds"][0]["detour"], actual["outbounds"][1]["tag"])
        self.assertEqual(actual["route"]["final"], actual["outbounds"][0]["tag"])
        self.assertTrue(all(row["inet4_bind_address"] == "0.0.0.0" for row in actual["outbounds"]))
        self.assertEqual(result["metadata"]["transport"], "shadowtls")
        self.assertEqual(migrate_managed_config(result["config"], 1, identity()), result["config"])
        leaf = next(row for row in parsed["outbounds"] if row.get("type") == "shadowtls")
        for mutation in ({"type": "direct"}, {"detour": "direct"}, {"private_key_path": "/private/key"}):
            changed = copy.deepcopy(parsed)
            next(row for row in changed["outbounds"] if row.get("tag") == leaf["tag"]).update(mutation)
            with self.assertRaises(EndpointError):
                render(changed, entry["id"], 1, identity())
        duplicate = copy.deepcopy(parsed)
        duplicate["outbounds"].append(copy.deepcopy(leaf))
        with self.assertRaises(EndpointError):
            render(duplicate, entry["id"], 1, identity())

    def test_proxy_specific_credentials_and_transport_are_preserved_for_each_protocol(self):
        from hiddify_unifi.candidates import candidate_metadata
        parsed = json.loads((Path(__file__).parent / "fixtures/multiprotocol_subscription.json").read_bytes())
        native = None
        for entry in endpoints_from_config(parsed):
            if not candidate_metadata(entry)["compatible"]:
                with self.assertRaises(EndpointError):
                    render(parsed, entry["id"], 1, identity())
                continue
            with self.subTest(protocol=entry["protocol"], name=entry["name"]):
                result = render(parsed, entry["id"], 1, identity())
                original = next(row for row in parsed["outbounds"] if row.get("tag") == entry["name"])
                selected = json.loads(result["config"])["outbounds"][0]
                for field in set(original) - {"tag", "detour"}:
                    self.assertEqual(selected[field], original[field])
                self.assertEqual(result["metadata"]["protocol"], entry["protocol"])
                self.assertNotIn("fixture-password", json.dumps(result["metadata"]))
                native = native or result["native_config"]
                self.assertEqual(result["native_config"], native)

    def test_saved_subscription_prepare_reads_source_and_reuses_owned_identity(self):
        parsed = source()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = SubscriptionStore(root, fetcher=lambda _: b"private subscription content",
                                      parser=lambda _: endpoints_from_config(parsed))
            store.add("saved", "https://example.org/private-subscription-token")
            calls = []

            def parser(content, binary):
                calls.append((content, binary))
                return parsed

            def must_not_regenerate():
                self.fail("Changing a remote server must not regenerate owned native keys")

            result = prepare(root, 1, "saved", selected_id(parsed), identity(),
                             parser=parser, key_generator=must_not_regenerate)
            self.assertEqual(calls, [(b"private subscription content", str(root / "bin/hiddify-core"))])
            self.assertEqual(result["metadata"]["alias"], "saved")
            self.assertFalse((root / "managed").exists())
            self.assertNotIn("private-subscription-token", str(result))
            with self.assertRaises(EndpointError):
                prepare(root, 1, "saved", "0" * 16, identity(), parser=parser)
            self.assertEqual(len(calls), 1)

    def test_migration_preserves_proxy_and_identity_and_is_idempotent(self):
        legacy = legacy_config()
        original = copy.deepcopy(legacy)
        owned = identity()
        before_identity = copy.deepcopy(owned)
        payload = json.dumps(legacy).encode()
        upgraded = migrate_managed_config(payload, 1, owned)
        actual = json.loads(upgraded)
        selected = dict(actual["outbounds"][0])
        self.assertEqual(selected.pop("inet4_bind_address"), "0.0.0.0")
        self.assertEqual(selected.pop("inet6_bind_address"), "::")
        self.assertEqual(selected, original["outbounds"][0])
        self.assertEqual(actual["endpoints"], original["endpoints"])
        self.assertEqual(actual["inbounds"], original["inbounds"])
        self.assertEqual(actual["route"]["rules"], original["route"]["rules"])
        self.assertEqual(owned, before_identity)
        self.assertEqual(legacy, original)
        self.assertEqual(migrate_managed_config(upgraded, 1, owned), upgraded)
        parsed = {"outbounds": [original["outbounds"][0]]}
        self.assertEqual(upgraded, render(parsed, selected_id(parsed), 1, owned)["config"])

    def test_migration_refuses_changed_owned_boundary_and_partial_changes(self):
        original = legacy_config()
        modifications = [
            lambda value: value.update(experimental={"clash_api": {}}),
            lambda value: value["endpoints"][0].update(bind_interface="eth0"),
            lambda value: value["endpoints"][0].update(system=0),
            lambda value: value["endpoints"][0].update(private_key=key(9)),
            lambda value: value["endpoints"][0]["peers"][0].update(public_key=key(9)),
            lambda value: value["inbounds"][0].update(listen="0.0.0.0"),
            lambda value: value["route"].update(rules=[]),
            lambda value: value["route"].update(final="direct"),
            lambda value: value["route"].update(default_interface="lo"),
            lambda value: value["outbounds"].append({"type": "direct", "tag": "direct"}),
            lambda value: value["outbounds"][0].update(tag="foreign"),
            lambda value: value["outbounds"][0].update(inet4_bind_address="192.0.2.1"),
            lambda value: value["outbounds"][0].update(inet4_bind_address="0.0.0.0"),
            lambda value: value.update(dns={"servers": [{"type": "local"}]}),
        ]
        for index, modify in enumerate(modifications):
            changed = copy.deepcopy(original)
            modify(changed)
            with self.subTest(change=index), self.assertRaises(EndpointError) as error:
                migrate_managed_config(json.dumps(changed).encode(), 1, identity())
            self.assertNotIn("private-proxy.example.org", str(error.exception))
            self.assertNotIn(key(3), str(error.exception))
        with self.assertRaises(EndpointError):
            migrate_managed_config(json.dumps(original).encode(), 2, identity(2))

    def test_migration_rejects_duplicate_keys_and_invalid_json(self):
        duplicate = json.dumps(legacy_config())[:-1] + ', "log": {"level": "warn"}}'
        for payload in (b"", b"not JSON", b"[]", b"{\"x\": NaN}",
                        duplicate.encode(), b"\xff", b" " * (2 * 1024 * 1024 + 1)):
            with self.subTest(length=len(payload)), self.assertRaises(EndpointError):
                migrate_managed_config(payload, 1, identity())


if __name__ == "__main__":
    unittest.main()
