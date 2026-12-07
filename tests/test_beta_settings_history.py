"""Persisted settings conflicts and truthful observed history across gaps."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from hiddify_unifi import settings, telemetry


class BetaSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_edit_persists_but_stale_tab_cannot_overwrite(self):
        first = settings.snapshot(self.root)
        changed = {**first["settings"], "health_url": "https://cp.cloudflare.com/generate_204",
                   "health_interval": 20, "health_timeout": 12}
        saved = settings.update(self.root, changed, first["revision"])
        self.assertEqual(settings.load(self.root), changed)
        self.assertNotEqual(saved["revision"], first["revision"])
        with self.assertRaisesRegex(settings.SettingsError, "another session"):
            settings.update(self.root, first["settings"], first["revision"])
        self.assertEqual(settings.load(self.root), changed)
        self.assertEqual((self.root / "settings.json").stat().st_mode & 0o777, 0o600)

    def test_invalid_urls_and_timing_do_not_replace_settings(self):
        before = settings.snapshot(self.root)
        for change in ({"health_timeout": 20}, {"failure_threshold": True},
                       {"candidate_concurrency": 3}, {"health_url": "http://example.org/a"},
                       {"health_url": "https://127.0.0.1/a"},
                       {"health_url": "https://user:secret@example.org/a"},
                       {"health_url": "https://example.org:8443/a"}):
            with self.subTest(change=list(change)), self.assertRaises(settings.SettingsError) as error:
                settings.update(self.root, {**before["settings"], **change}, before["revision"])
            self.assertNotIn("secret", str(error.exception))
        self.assertEqual(settings.snapshot(self.root), before)
        (self.root / "settings.json").write_text('{"schema":1,"settings":{"health_url":"secret"}}')
        with self.assertRaisesRegex(settings.SettingsError, "verified"):
            settings.load(self.root)


class BetaHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.row = {"connection_id": "a" * 32, "slot": 1, "name": "My VPN", "state": "online", "enabled": True}

    def observe(self, at, **changes):
        self.row.update(changes)
        telemetry.record(self.root, [self.row], now=at, interval=2)

    def test_latency_records_checks_once_and_keeps_failures_as_gaps(self):
        verified = {"healthy": True, "native_available": True, "native_verified": True,
                    "native_enabled": True, "health_checked": 1000, "latency_ms": 24.5}
        self.observe(1000, **verified)
        self.observe(1002)
        self.observe(1010, health_checked=1010, healthy=False, state="offline", latency_ms=None)
        self.observe(1020, health_checked=1020, healthy=True, state="online", latency_ms=35)
        chart = telemetry.history(self.root, 24, now=1022, current=[self.row],
                                  health_interval=20, health_timeout=8)["connections"][0]["latency"]
        self.assertEqual((chart["start"], chart["end"], chart["gap_seconds"]), (722, 1022, 48))
        self.assertEqual(chart["points"], [{"timestamp": 1000, "latency_ms": 24.5},
                                         {"timestamp": 1010, "latency_ms": None},
                                         {"timestamp": 1020, "latency_ms": 35}])
        self.assertEqual(chart, telemetry.history(self.root, 1, now=1022, current=[self.row],
                          health_interval=20, health_timeout=8)["connections"][0]["latency"])

    def test_latency_rejects_stale_unverified_values_and_does_not_follow_slot_reuse(self):
        self.observe(1000, healthy=True, native_available=True, native_verified=True,
                     native_enabled=True, health_checked=800, latency_ms=8)
        self.observe(1002, health_checked=1002, native_verified=False, latency_ms=10)
        self.observe(1010, health_checked=1010, native_verified=True, latency_ms=float("nan"))
        points = telemetry.history(self.root, 1, now=1012, current=[self.row])["connections"][0]["latency"]["points"]
        self.assertEqual(points, [{"timestamp": 1002, "latency_ms": None},
                                  {"timestamp": 1010, "latency_ms": None}])
        other = {**self.row, "connection_id": "b" * 32}
        self.assertEqual(telemetry.history(self.root, 1, now=1012, current=[other])["connections"][0]["latency"]["points"], [])

    def test_latency_window_and_response_are_bounded_without_filling_missing_checks(self):
        with telemetry._database(self.root) as db:
            db.executemany("INSERT INTO latency_samples VALUES (?,?,?)",
                           [(self.row["connection_id"], at, float(at % 37)) for at in range(500, 1000)])
        chart = telemetry.history(self.root, 24, now=1000, current=[self.row])["connections"][0]["latency"]
        self.assertEqual(len(chart["points"]), telemetry.MAX_LATENCY_POINTS)
        self.assertEqual(chart["points"][0]["timestamp"], 900)
        self.assertEqual(chart["points"][-1]["timestamp"], 999)
        self.assertEqual((chart["start"], chart["end"]), (700, 1000))

    def test_gap_is_unknown_failover_blue_and_disabled_excluded(self):
        self.observe(1000)
        self.observe(1002)
        self.observe(1010, state="offline")
        self.observe(1012, state="online", failover_active=True)
        self.observe(1014, state="disabled", enabled=False)
        result = telemetry.history(self.root, 1, now=1016, current=[self.row])
        row = result["connections"][0]
        relevant = [x for x in row["segments"] if x["end"] > 1000]
        self.assertEqual([(x["start"], x["end"], x["state"]) for x in relevant],
                         [(1000, 1004, "online"), (1004, 1010, "unknown"), (1010, 1012, "offline"),
                          (1012, 1014, "failover"), (1014, 1016, "disabled")])
        self.assertEqual(row["availability"], 75)
        self.assertEqual(row["observed_seconds"], 10)
        self.assertFalse(row["summarized"])
        self.assertEqual(row["resolution_seconds"], 0)
        events = telemetry.events(self.root)["events"]
        self.assertEqual(len(events), 4)
        self.assertEqual(events[0]["message"], "Connection is stopped")

    def test_slot_reuse_does_not_inherit_history_and_events_are_bounded(self):
        self.observe(1000)
        next_connection = {**self.row, "connection_id": "b" * 32, "name": "Other VPN"}
        telemetry.record(self.root, [next_connection], now=1050)
        result = telemetry.history(self.root, 24, now=1052, current=[next_connection])
        row = result["connections"][0]
        self.assertEqual(row["observed_seconds"], 2)
        self.assertEqual(len(result["connections"]), 1)
        with telemetry._database(self.root) as db:
            db.executemany("INSERT INTO events(timestamp,name,kind,message) VALUES (?,?,?,?)",
                           [(1000 + i, "Hiddify Client", "state", "Connection is online") for i in range(1100)])
        telemetry.event(self.root, None, "settings", "Settings updated", now=2200)
        with sqlite3.connect(self.root / "telemetry.sqlite3") as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0], telemetry.MAX_EVENTS)
        self.assertEqual(len(telemetry.events(self.root)["events"]), 100)
        self.assertEqual((self.root / "telemetry.sqlite3").stat().st_mode & 0o777, 0o600)
        self.assertNotIn("health_url", json.dumps(telemetry.events(self.root)))

    def test_no_observations_never_imply_uptime(self):
        result = telemetry.history(self.root, 24, now=2000, current=[self.row])["connections"][0]
        self.assertIsNone(result["availability"])
        self.assertEqual(result["observed_seconds"], 0)
        self.assertEqual(result["segments"], [{"start": 2000 - 86400, "end": 2000, "state": "unknown"}])

    def test_high_churn_history_is_bounded_but_exact_availability_is_preserved(self):
        current = [{**self.row, "connection_id": str(slot) * 32, "slot": slot}
                   for slot in range(1, 5)]
        end = 1730000000.1234567
        start = end - 86400
        # Alternate whole buckets too, so reduction cannot rely on merging the
        # entire chart into one unknown segment to meet the HTTP response limit.
        with telemetry._database(self.root) as db:
            for item in current:
                rows = []
                for bucket in range(600):
                    a = start + bucket * 144
                    if bucket % 2:
                        rows.append((item["connection_id"], a, a + 144, "online"))
                    else:
                        rows.extend((item["connection_id"], a + second, a + second + 2,
                                     "online" if second % 4 == 0 else "offline")
                                    for second in range(0, 144, 2))
                db.executemany("INSERT INTO observations(connection_id,start,end,state) VALUES (?,?,?,?)", rows)
        result = telemetry.history(self.root, 24, now=end, current=current)
        self.assertLess(len(json.dumps(result).encode()), 256 * 1024)
        for item in result["connections"]:
            self.assertTrue(item["summarized"])
            self.assertEqual(item["resolution_seconds"], 144)
            self.assertEqual(len(item["segments"]), 600)
            self.assertEqual(item["availability"], 75)
            self.assertEqual(item["observed_seconds"], 86400)
            self.assertEqual([x["state"] for x in item["segments"][:4]],
                             ["unknown", "online", "unknown", "online"])

    def test_summarized_one_hour_retains_real_unknown_gaps(self):
        end, start = 10000, 6400
        with telemetry._database(self.root) as db:
            db.executemany("INSERT INTO observations(connection_id,start,end,state) VALUES (?,?,?,?)",
                           [(self.row["connection_id"], at, at + 2, "online")
                            for at in range(start, end, 4)])
        result = telemetry.history(self.root, 1, now=end, current=[self.row])["connections"][0]
        self.assertTrue(result["summarized"])
        self.assertEqual(result["resolution_seconds"], 6)
        self.assertEqual(result["segments"], [{"start": start, "end": end, "state": "unknown"}])
        self.assertEqual(result["availability"], 100)
        self.assertEqual(result["observed_seconds"], 1800)
