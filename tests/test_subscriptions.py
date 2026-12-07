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
        output = b'Convert using singbox\\n{"outbounds":[{"type":"vless","tag":"NL"}]}'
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
