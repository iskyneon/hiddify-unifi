"""Offline unit tests. No network, root or UniFi device needed."""
import json
from pathlib import Path
import os
import stat
import tempfile
import unittest
from unittest.mock import patch

from hiddify_unifi.subscriptions import (
    SubscriptionError, SubscriptionStore, check_alias, check_url,
    endpoints_from_config, parse_with_core,
    record_revision, download_subscription, SUBSCRIPTION_USER_AGENT,
)

PROFILES = [{"id": "01", "name": "Netherlands", "protocol": "vless"}]


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.responses = [b"vless://example"]
        self.store = SubscriptionStore(
            self.root, fetcher=lambda url: self.responses.pop(0),
            parser=lambda content: PROFILES,
        )

    def test_roundtrip(self):
        created = self.store.add("corporate", "https://sub.example.org/sub?a=secret")
        self.assertEqual(created["count"], 1)
        self.assertEqual(self.store.show("corporate")["endpoints"], PROFILES)
        self.assertEqual(len(self.store.list()), 1)
        self.assertNotIn("secret", json.dumps(self.store.list()))
        self.assertEqual(self.store.config_path("corporate").read_bytes(), b"vless://example")
        for file in (self.root / "subscriptions").iterdir():
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        self.store.remove("corporate")
        self.assertEqual(self.store.list(), [])

    def test_failed_refresh_does_not_replace_last_good(self):
        self.store.add("prod", "https://sub.example.org/sub")
        before = self.store.config_path("prod").read_bytes()
        self.store.parser = lambda payload: (_ for _ in ()).throw(SubscriptionError("Rejected"))
        self.responses.append(b"invalid new payload")
        with self.assertRaises(SubscriptionError):
            self.store.refresh("prod")
        self.assertEqual(self.store.config_path("prod").read_bytes(), before)
        self.assertEqual(self.store.show("prod")["sha256"],
                         __import__("hashlib").sha256(before).hexdigest())

    def test_edit_name_keeps_secret_and_stale_editor_cannot_replace(self):
        first = self.store.add("prod", "https://sub.example.org/secret", "First name")
        before = self.store.config_path("prod").read_bytes()
        edited = self.store.update("prod", "New name", expected_revision=record_revision(first))
        self.assertEqual(edited["name"], "New name")
        self.assertEqual(self.store.config_path("prod").read_bytes(), before)
        self.assertNotIn("secret", json.dumps(edited))
        with self.assertRaisesRegex(SubscriptionError, "another session"):
            self.store.update("prod", "Stale name", expected_revision=record_revision(first))
        self.responses.append(b"new content")
        refreshed = self.store.refresh("prod")
        self.assertEqual(refreshed["name"], "New name")
        with self.assertRaisesRegex(SubscriptionError, "another session"):
            self.store.remove("prod", expected_revision=record_revision(edited))

    def test_replacement_is_atomic_when_registry_write_fails(self):
        from hiddify_unifi.subscriptions import atomic_write
        first = self.store.add("prod", "https://sub.example.org/old-secret")
        before = self.store.config_path("prod").read_bytes()
        self.responses.append(b"new content")
        def fail_index(path, content):
            if path.name == "index.json":
                raise OSError("disk write failed")
            return atomic_write(path, content)
        with patch("hiddify_unifi.subscriptions.atomic_write", side_effect=fail_index), self.assertRaises(OSError):
            self.store.update("prod", "Replacement", "https://sub.example.org/new-secret", expected_revision=record_revision(first))
        self.assertEqual(self.store.config_path("prod").read_bytes(), before)
        self.assertEqual(self.store.show("prod"), first)
        self.assertEqual(len(list((self.root / "subscriptions").iterdir())), 3)

    def test_post_commit_failure_never_deletes_the_live_generation(self):
        from hiddify_unifi.subscriptions import atomic_write
        for unavailable_readback in (False, True):
            with self.subTest(unavailable_readback=unavailable_readback):
                alias = "prod" + str(int(unavailable_readback))
                self.store.fetcher = lambda _: b"old content"
                first = self.store.add(alias, "https://sub.example.org/old-secret")
                self.store.fetcher = lambda _: b"new content"
                committed = False
                read_index = self.store._index
                def index():
                    if committed and unavailable_readback:
                        raise SubscriptionError("Subscription registry is invalid")
                    return read_index()
                def fail_after_replace(path, content):
                    nonlocal committed
                    atomic_write(path, content)
                    if path.name == "index.json":
                        committed = True
                        raise OSError("metadata update failed after registry replacement")
                with patch.object(self.store, "_index", side_effect=index), patch(
                        "hiddify_unifi.subscriptions.atomic_write", side_effect=fail_after_replace), self.assertRaises(OSError):
                    self.store.update(alias, "Replacement", "https://sub.example.org/new-secret",
                                      expected_revision=record_revision(first))
                current = self.store.show(alias)
                self.assertNotEqual(current["revision"], first["revision"])
                self.assertEqual(self.store.config_path(alias).read_bytes(), b"new content")
                url, _ = self.store._files(alias, current)
                self.assertEqual(url.read_text(), "https://sub.example.org/new-secret")

    def test_legacy_storage_remains_readable_and_migrates_on_refresh(self):
        import hashlib
        path = self.root / "subscriptions"
        path.mkdir()
        (path / "legacy.url").write_text("https://sub.example.org/old-secret")
        (path / "legacy.sub").write_bytes(b"old content")
        (path / "index.json").write_text(json.dumps({"schema": 1, "items": {"legacy": {
            "sha256": hashlib.sha256(b"old content").hexdigest(), "count": 1,
            "updated_utc": "2026-01-01T00:00:00+00:00", "endpoints": PROFILES}}}))
        self.assertEqual(self.store.config_path("legacy").read_bytes(), b"old content")
        record = self.store.refresh("legacy")
        self.assertIn("storage_revision", record)
        self.assertFalse((path / "legacy.url").exists())
        self.assertEqual(self.store.config_path("legacy").read_bytes(), b"vless://example")

    def test_duplicate_and_invalid_alias(self):
        self.store.add("one", "https://sub.example.org/sub")
        with self.assertRaises(SubscriptionError):
            self.store.add("one", "https://sub.example.org/sub")
        for candidate in ("../escape", "", "a/b", "-starting", "non space"):
            with self.assertRaises(SubscriptionError):
                check_alias(candidate)

    def test_reject_insecure_and_local_subscription_urls(self):
        for url in (
            "http://example.org/sub", "https://localhost/sub",
            "https://127.0.0.1/sub", "https://10.0.0.8/sub",
            "https://user:pass@example.org/sub", "https://example.org/sub#token",
            "https://example.org/sub\n", "https://example.org:0/sub",
        ):
            with self.subTest(url=url), self.assertRaises(SubscriptionError):
                check_url(url)
        self.assertEqual(check_url("https://sub.lg1.org:3443/sub?q=1"),
                         "https://sub.lg1.org:3443/sub?q=1")

    def test_endpoint_filtering(self):
        config = {"outbounds": [
            {"type": "selector", "tag": "select"},
            {"type": "direct", "tag": "direct"},
            {"type": "vless", "tag": "NL"},
            {"type": "vmess", "tag": "DE"},
            {"type": "vless", "tag": "NL"},
        ]}
        endpoints = endpoints_from_config(config)
        self.assertEqual([x["name"] for x in endpoints], ["NL", "DE"])
        self.assertEqual([x["protocol"] for x in endpoints], ["vless", "vmess"])
        with self.assertRaises(SubscriptionError):
            endpoints_from_config({"outbounds": [{"type": "direct", "tag": "direct"}]})

    def test_manager_auto_gets_complete_core_format_without_changing_url(self):
        from unittest.mock import MagicMock
        response = MagicMock()
        response.status = 200
        payload = (Path(__file__).parent / "fixtures/multiprotocol_subscription.json").read_bytes()
        response.read.return_value = payload
        response.__enter__.return_value = response
        with patch("hiddify_unifi.subscriptions.build_opener") as opener:
            opener.return_value.open.return_value = response
            url = "https://subscription.example/secret/auto?format=original"
            self.assertEqual(download_subscription(url), payload)
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, url)
            self.assertEqual(request.get_header("User-agent"), SUBSCRIPTION_USER_AGENT)
            # These are the Manager's actual /auto negotiation branches:
            # HiddifyNext receives Core JSON; generic Hiddify receives links.
            self.assertTrue(request.get_header("User-agent").startswith("HiddifyNext/6.0.0"))
            self.assertTrue(request.get_header("Accept").startswith("application/json"))

    def test_multiprotocol_inventory_keeps_endpoints_and_explicit_limitations(self):
        config = json.loads((Path(__file__).parent / "fixtures/multiprotocol_subscription.json").read_bytes())
        entries = endpoints_from_config(config)
        by_name = {entry["name"]: entry for entry in entries}
        self.assertNotIn("Select", by_name)
        self.assertNotIn("direct", by_name)
        self.assertEqual(by_name["Naive unavailable"]["reason"], "core-not-included")
        self.assertEqual(by_name["ShadowTLS transport"]["reason"], "transport-only")
        self.assertNotIn("reason", by_name["Shadowsocks ShadowTLS"])
        self.assertEqual(by_name["Remote WireGuard"]["protocol"], "wireguard")
        self.assertEqual(by_name["Remote WireGuard"]["reason"], "unsupported-endpoint")
        self.assertEqual(endpoints_from_config({"endpoints": config["endpoints"]})[0], by_name["Remote WireGuard"])
        self.assertNotIn("fixture-password", json.dumps(entries))
        self.assertNotIn("198.51.100.10", json.dumps(entries))

    def test_metadata_distinguishes_vless_transports_without_guessing_from_names(self):
        config = {"outbounds": [
            {"type": "vless", "tag": "arbitrary-one", "transport": {"type": "ws", "path": "/secret"},
             "tls": {"enabled": True, "server_name": "secret.example"}},
            {"type": "vless", "tag": "arbitrary-two", "transport": {"type": "xhttp"},
             "tls": {"enabled": True, "reality": {"enabled": True, "public_key": "secret-key"}}},
            {"type": "vless", "tag": "xhttp reality name is not evidence",
             "xray_fragment": {"secret": "not-a-transport"}},
            {"type": "vmess", "tag": "cipher", "security": "aes-128-gcm", "transport": {"type": "grpc"}},
        ]}
        rows = endpoints_from_config(config)
        self.assertEqual([(row["protocol"], row["transport"], row["security"]) for row in rows], [
            ("vless", "ws", "tls"), ("vless", "xhttp", "reality"),
            ("vless", "tcp", "none"), ("vmess", "grpc", "none"),
        ])
        self.assertNotIn("secret.example", json.dumps(rows))
        self.assertNotIn("secret-key", json.dumps(rows))
        self.assertNotIn("/secret", json.dumps(rows))

    def test_metadata_rejects_non_enum_values_and_reads_real_shadowtls_dependency(self):
        from hiddify_unifi.protocols import connection_metadata
        self.assertEqual(connection_metadata({"type": "vless", "transport": {"type": "private-token"},
                                              "tls": "private-key"}),
                         {"transport": "unknown", "security": "unknown"})
        self.assertEqual(connection_metadata({"type": "vless", "transport": ["ws"],
                                              "tls": {"enabled": 1}}),
                         {"transport": "unknown", "security": "unknown"})
        config = json.loads((Path(__file__).parent / "fixtures/multiprotocol_subscription.json").read_bytes())
        row = next(item for item in endpoints_from_config(config) if item["name"] == "Shadowsocks ShadowTLS")
        self.assertEqual((row["transport"], row["security"]), ("shadowtls", "tls"))

    def test_core_parser_integration(self):
        core = self.root / "fake-core"
        core.write_text(
            "#!/usr/bin/env python3\nimport json,sys\n"
            "assert sys.argv[1] == 'parse'\n"
            "assert open(sys.argv[2], 'rb').read() == b'test-config'\n"
            "print(json.dumps({'outbounds':[{'type':'vless','tag':'NL'}]}))\n"
        )
        core.chmod(0o755)
        actual = parse_with_core(b"test-config", str(core))
        self.assertEqual(actual[0]["name"], "NL")
        self.assertEqual(len(actual[0]["id"]), 16)

    def test_structured_core_diagnostic_prefix(self):
        from hiddify_unifi.subscriptions import parse_config_with_core
        from unittest.mock import patch
        output = b'Convert using singbox\n{"outbounds":[{"type":"vless","tag":"NL"}]}'
        with patch("hiddify_unifi.subscriptions.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = output
            self.assertEqual(parse_config_with_core(b'{"outbounds":[]}', "fake")["outbounds"][0]["tag"], "NL")

    def test_no_core_error_details_leaked(self):
        core = self.root / "bad-core"
        core.write_text("#!/usr/bin/env python3\nimport sys\nprint('secret',file=sys.stderr)\nsys.exit(1)\n")
        core.chmod(0o755)
        with self.assertRaisesRegex(SubscriptionError, "rejected") as caught:
            parse_with_core(b"secret", str(core))
        self.assertNotIn("secret", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
