from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from hiddify_unifi.candidates import CandidateError, CandidateScanner, candidate_metadata
from hiddify_unifi.endpoint import render_proxy
from hiddify_unifi.subscriptions import SubscriptionStore, endpoints_from_config

SETTINGS = {"health_url": "https://1.1.1.1/cdn-cgi/trace", "health_timeout": 8,
            "candidate_concurrency": 2}


def saved(root, count=3):
    parsed = {"outbounds": [{"type": "vless", "tag": "Server " + str(number),
                             "server": "private-proxy.example", "server_port": 443,
                             "uuid": "11111111-1111-4111-8111-111111111111",
                             "transport": {"type": "ws", "path": "/private-ws"}}
                            for number in range(count)],
              "inbounds": [{"type": "tun"}], "route": {"final": "direct"},
              "dns": {"servers": [{"address": "private-dns.example"}]}}
    payload = json.dumps(parsed).encode()
    store = SubscriptionStore(root, fetcher=lambda _: payload,
                              parser=lambda _: endpoints_from_config(parsed))
    store.add("main", "https://subscription.example/private-token")
    return parsed, store


def success(value, samples=3):
    return {"healthy": True, "success_count": samples, "sample_count": samples,
            "requested_samples": samples, "latency_ms": value, "public_ip": None,
            "checked_at": 42, "error_code": None}


class CandidateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.parsed, self.store = saved(self.root)
        self.entries = endpoints_from_config(self.parsed)

    def scanner(self, probe, **kwargs):
        return CandidateScanner(self.root, settings_loader=lambda _: dict(SETTINGS),
                                parser=lambda *_: self.parsed, probe=probe, **kwargs)

    def test_proxy_renderer_is_isolated_and_keeps_production_dns_and_egress_policy(self):
        result = render_proxy(self.parsed, self.entries[0]["id"], 56001)
        config = json.loads(result["config"])
        self.assertNotIn("endpoints", config)
        self.assertEqual(config["inbounds"], [{"type": "mixed", "tag": "local-health",
                                             "listen": "127.0.0.1", "listen_port": 56001}])
        self.assertEqual(len(config["outbounds"]), 1)
        self.assertEqual(config["outbounds"][0]["type"], "vless")
        self.assertEqual(config["route"]["default_interface"], "lo")
        self.assertEqual(config["outbounds"][0]["inet4_bind_address"], "0.0.0.0")
        self.assertEqual(config["dns"]["servers"][0]["inet6_bind_address"], "::")
        self.assertNotIn("private-dns", result["config"].decode())
        self.assertNotIn("private-ws", str(result["metadata"]))

    def test_scan_ranks_actual_metrics_and_leaves_managed_identity_untouched(self):
        managed = self.root / "managed/1"
        managed.mkdir(parents=True)
        for filename in ("identity.json", "native-client.conf", "core.json"):
            (managed / filename).write_text("active managed sentinel " + filename)
        before = {path.name: path.read_bytes() for path in managed.iterdir()}
        progress = []
        def probe(parsed, entry, settings, samples, deadline, cancelled, on_progress):
            metric = {"Server 0": 60, "Server 1": 10, "Server 2": 30}[entry["name"]]
            result = success(metric, samples)
            on_progress(result)
            return result
        result = self.scanner(probe).scan("main", on_progress=progress.append)
        self.assertEqual([row["name"] for row in result["ranked"]], ["Server 1", "Server 2", "Server 0"])
        self.assertTrue(all(row["success_count"] == 3 for row in result["ranked"]))
        self.assertEqual(result["subscription_sha256"], hashlib.sha256(self.store.config_path("main").read_bytes()).hexdigest())
        self.assertEqual(before, {path.name: path.read_bytes() for path in managed.iterdir()})
        self.assertTrue(progress)
        self.assertNotIn("private-token", str(result))
        self.assertNotIn("private-proxy", str(result))

    def test_two_independent_scanners_share_the_global_two_probe_budget(self):
        mutex = threading.Lock()
        active = maximum = 0
        def probe(*args):
            nonlocal active, maximum
            with mutex:
                active += 1
                maximum = max(maximum, active)
            try:
                time.sleep(.04)
                return success(10)
            finally:
                with mutex:
                    active -= 1
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.scanner(probe).scan("main"), range(2)))
        self.assertEqual(maximum, 2)
        self.assertEqual(active, 0)
        self.assertTrue(all(len(result["ranked"]) == 3 for result in results))

    def test_cancel_and_time_budget_do_not_launch_remaining_candidates(self):
        calls = []
        def probe(parsed, entry, settings, samples, deadline, cancelled, progress):
            calls.append(entry["id"])
            while not cancelled():
                time.sleep(.01)
            return {"healthy": False, "error_code": "cancelled"}
        started = time.monotonic()
        result = self.scanner(probe).scan("main", time_budget=.15)
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["ranked"], [])
        self.assertTrue(all(row["state"] == "skipped" for row in result["results"]))
        cancelled = threading.Event()
        def stopping(*args):
            cancelled.set()
            return success(10)
        result = self.scanner(stopping).scan("main", cancelled=cancelled.is_set)
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["ranked"], [])

    def test_subscription_replacement_invalidates_ranking_without_rewriting_it(self):
        updated = False
        lock = threading.Lock()
        def probe(*args):
            nonlocal updated
            with lock:
                if not updated:
                    updated = True
                    payload = json.dumps({"outbounds": [{**self.parsed["outbounds"][0],
                                                        "server": "replacement.example"}]}).encode()
                    replacement = SubscriptionStore(self.root, fetcher=lambda _: payload,
                        parser=lambda _: endpoints_from_config(json.loads(payload)))
                    replacement.refresh("main")
            return success(10)
        result = self.scanner(probe).scan("main")
        self.assertEqual(result["error_code"], "subscription-changed")
        self.assertEqual(result["ranked"], [])
        self.assertIn(b"replacement.example", self.store.config_path("main").read_bytes())

    def test_pool_validation_and_safe_compatibility_metadata(self):
        self.assertFalse(candidate_metadata({"id": "a" * 16, "name": "Direct", "protocol": "direct"})["compatible"])
        self.assertTrue(candidate_metadata(self.entries[0])["compatible"])
        scanner = self.scanner(lambda *_: success(10))
        with self.assertRaises(CandidateError):
            scanner.scan("main", ["f" * 16])
        result = scanner.scan("main", exclude_ids=[self.entries[0]["id"]])
        self.assertNotIn(self.entries[0]["id"], [entry["endpoint_id"] for entry in result["results"]])
        with self.assertRaises(CandidateError):
            scanner.scan("main", [self.entries[0]["id"]] * 2)

    def test_candidate_metadata_preserves_only_actual_enum_transport_and_security(self):
        fresh = candidate_metadata({**self.entries[0], "transport": "xhttp", "security": "reality"})
        self.assertEqual((fresh["transport"], fresh["security"]), ("xhttp", "reality"))
        old = candidate_metadata({"id": "b" * 16, "name": "ws tls in name", "protocol": "vless"})
        self.assertEqual((old["transport"], old["security"]), ("unknown", "unknown"))
        untrusted = candidate_metadata({**self.entries[0], "transport": {"type": "private-secret"},
                                        "security": "private-key"})
        self.assertEqual((untrusted["transport"], untrusted["security"]), ("unknown", "unknown"))
        self.assertNotIn("private-secret", json.dumps(untrusted))
        self.assertNotIn("private-key", json.dumps(untrusted))

    def test_scan_results_preserve_saved_transport_and_tls_metadata(self):
        index_path = self.store.root / "index.json"
        index = json.loads(index_path.read_bytes())
        for row in index["items"]["main"]["endpoints"]:
            row.pop("transport", None)
            row.pop("security", None)
        index_path.write_text(json.dumps(index))
        before = index_path.read_bytes()
        result = self.scanner(lambda *_: success(10)).scan("main")
        self.assertTrue(result["results"])
        self.assertTrue(all(row["transport"] == "ws" and row["security"] == "none"
                            for row in result["results"]))
        self.assertEqual(index_path.read_bytes(), before)

    def test_multiprotocol_scan_checks_each_supported_candidate_using_its_own_proxy(self):
        parsed = json.loads((Path(__file__).parent / "fixtures/multiprotocol_subscription.json").read_bytes())
        payload = json.dumps(parsed).encode()
        store = SubscriptionStore(self.root, fetcher=lambda _: payload,
                                  parser=lambda _: endpoints_from_config(parsed))
        store.add("mixed", "https://subscription.example/mixed-private-token")
        checked = []
        def probe(config, entry, settings, samples, deadline, cancelled, progress):
            rendered = json.loads(render_proxy(config, entry["id"], 56001)["config"])
            self.assertEqual(rendered["outbounds"][0]["type"], entry["protocol"])
            self.assertNotIn("endpoints", rendered)
            self.assertNotIn("direct", [item["type"] for item in rendered["outbounds"]])
            checked.append(entry["name"])
            return success(10)
        scanner = CandidateScanner(self.root, settings_loader=lambda _: dict(SETTINGS),
                                   parser=lambda *_: parsed, probe=probe)
        result = scanner.scan("mixed")
        self.assertEqual(len(checked), 15)
        self.assertEqual(len(result["ranked"]), len(checked))
        self.assertEqual({row["protocol"] for row in result["ranked"]}, {
            "vless", "vmess", "trojan", "shadowsocks", "hysteria", "hysteria2",
            "tuic", "mieru", "http", "socks", "ssh", "anytls", "snell"})
        unsupported = [entry["id"] for entry in endpoints_from_config(parsed)
                       if not candidate_metadata(entry)["compatible"]]
        skipped = scanner.scan("mixed", unsupported)
        self.assertFalse(skipped["ranked"])
        self.assertEqual(len(checked), 15)
        self.assertTrue(all(row["error_code"] == "unsupported-protocol" for row in skipped["results"]))

    def test_crash_cleanup_respects_live_permits_and_foreign_directories(self):
        scanner = self.scanner(lambda *_: success(10))
        scanner._storage()
        owned = scanner.storage / "probe-owned"
        owned.mkdir()
        (owned / "owner.json").write_text('{"schema":1,"owner":"hiddify-unifi-candidate-probe"}')
        (owned / "core.json").write_text("private")
        foreign = scanner.storage / "probe-foreign"
        foreign.mkdir()
        (foreign / "sentinel").write_text("retain")
        with scanner._permit(2, time.monotonic() + 1, lambda: False):
            scanner.cleanup_stale()
            self.assertTrue(owned.exists())
        scanner.cleanup_stale()
        self.assertFalse(owned.exists())
        self.assertEqual((foreign / "sentinel").read_text(), "retain")

    def test_parser_failure_is_safe_and_does_not_launch_a_probe(self):
        scanner = CandidateScanner(self.root, settings_loader=lambda _: dict(SETTINGS),
                                   probe=lambda *_: self.fail("Probe must not start"))
        with patch("hiddify_unifi.candidates.run_capture",
                   return_value={"error_code": None, "returncode": 1, "stdout": b"private-key"}):
            result = scanner.scan("main")
        self.assertEqual(result["ranked"], [])
        self.assertTrue(all(row["error_code"] == "parse-failed" for row in result["results"]))
        self.assertFalse(any(path.name.startswith("probe-") for path in scanner.storage.iterdir()))
        self.assertNotIn("private-key", str(result))


if __name__ == "__main__":
    unittest.main()
