"""Automatic Save remains observable/cancellable before any managed write."""
import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from hiddify_unifi import connections as managed, settings
from hiddify_unifi.connection_jobs import ConnectionJobs, ConnectionJobError
from hiddify_unifi.subscriptions import SubscriptionStore
from test_connections import A, B, FakeAPI, FakeRuntime, FakeScanner, render

ADMIN = {"id": "verified-admin", "role": "owner"}


class BlockingScanner(FakeScanner):
    def __init__(self, root):
        super().__init__(root, B)
        self.started = threading.Event()
        self.release = threading.Event()

    def scan(self, alias, candidate_ids=None, exclude_ids=None, **options):
        self.calls.append((alias, candidate_ids, exclude_ids))
        digest = managed.sha(SubscriptionStore(self.root).config_path(alias).read_bytes())
        self.started.set()
        if options.get("on_progress"):
            options["on_progress"]({"endpoint_id": B, "state": "checking", "healthy": False})
        deadline = time.monotonic() + 5
        while not self.release.is_set() and not options["cancelled"]() and time.monotonic() < deadline:
            time.sleep(.005)
        cancelled = options["cancelled"]()
        row = {"endpoint_id": B, "healthy": not cancelled, "latency_ms": 10}
        if options.get("on_result"):
            options["on_result"](row)
        return {"ranked": [] if cancelled else [row], "subscription_sha256": digest, "cancelled": cancelled}


class ConnectionJobTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.api = FakeAPI()
        self.runtime = FakeRuntime(self.root)
        self.scanner = BlockingScanner(self.root)
        self.now = 1000
        self.owners = []
        self.manager = managed.ConnectionManager(self.root, self.api, renderer=render,
            runtime=self.runtime, native_reader=self.api.native, scanner=self.scanner, clock=lambda: self.now)
        self.saved = self.manager.create("Stopped VPN", "main", A, False)
        self.api.calls.clear()
        self.runtime.calls.clear()
        self.jobs = ConnectionJobs(self.root, manager_factory=self.factory, clock=lambda: self.now)
        self.addCleanup(self.jobs.close)

    def factory(self, owner):
        self.owners.append(owner)
        return self.manager

    def command(self):
        return {"slot": 1, "connection_id": self.saved["connection_id"], "name": "Automatic VPN",
                "alias": "main", "endpoint_id": A, "enabled": True,
                "selection_mode": "automatic", "candidate_ids": []}

    def start(self, **kwargs):
        return self.jobs.start(ADMIN, "update", self.command(), **kwargs)

    def files(self):
        return {path.name: path.read_bytes() for path in (self.root / "managed/1").iterdir()}

    def finish(self):
        self.jobs.thread.join(2)
        self.assertFalse(self.jobs.thread.is_alive())
        return self.jobs.status()

    def test_enqueue_has_no_scan_or_native_call_and_status_stays_live_during_scan(self):
        before = self.files()
        began = time.monotonic()
        job = self.start()
        self.assertLess(time.monotonic() - began, 1)
        self.assertEqual(job["state"], "queued")
        self.assertEqual(self.owners, [])
        self.assertEqual(self.scanner.calls, [])
        self.assertEqual(self.api.calls, [])
        self.assertEqual(self.files(), before)
        self.jobs.tick()
        self.assertTrue(self.scanner.started.wait(1))
        other = ConnectionJobs(self.root, clock=lambda: self.now)
        began = time.monotonic()
        status = other.status(job["job_id"])
        self.assertLess(time.monotonic() - began, .5)
        self.assertEqual(status["state"], "running")
        self.assertEqual(status["phase"], "selecting")
        self.assertEqual(status["total"], 2)
        self.assertTrue(status["cancellable"])
        self.assertEqual(managed.read_record(self.root, 1)["enabled"], False)
        self.assertEqual(other.cancel(job["job_id"])["state"], "cancelling")
        self.assertEqual(self.finish()["state"], "cancelled")
        self.assertEqual(self.files(), before)
        self.assertEqual(self.api.calls, [])
        self.assertEqual(self.runtime.calls, [])

    def test_success_preserves_native_identity_and_records_only_safe_result(self):
        before = self.files()
        job = self.start()
        self.scanner.release.set()
        self.jobs.tick()
        result = self.finish()
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["result"], {"slot": 1, "connection_id": self.saved["connection_id"]})
        self.assertFalse(result["cancellable"])
        self.assertEqual(result["tested"], 1)
        self.assertEqual(result["healthy"], 1)
        self.assertEqual(self.files()["identity.json"], before["identity.json"])
        self.assertEqual(self.files()["native-client.conf"], before["native-client.conf"])
        self.assertEqual(len(self.api.items), 1)
        self.assertEqual(self.api.items[0]["_id"], self.saved["network_id"])
        self.assertEqual(self.owners, [ADMIN])
        self.assertEqual(ConnectionJobs(self.root).status(job["job_id"])["state"], "completed")

    def test_request_id_is_idempotent_even_after_record_changes_and_other_jobs(self):
        request_id = "a" * 32
        first = self.start(request_id=request_id)
        self.assertEqual(self.start(request_id=request_id), first)
        with self.assertRaisesRegex(ConnectionJobError, "another command"):
            self.jobs.start(ADMIN, "update", {**self.command(), "name": "Different"}, request_id)
        with self.assertRaisesRegex(ConnectionJobError, "in progress"):
            self.start()
        self.jobs.cancel(first["job_id"])
        record = managed.read_record(self.root, 1)
        record["generation"] += 1
        managed.write_record(self.root, record)
        next_job = self.start()
        self.assertEqual(self.start(request_id=request_id)["state"], "cancelled")
        self.assertEqual(self.jobs.status()["job_id"], next_job["job_id"])

    def test_private_admin_is_never_returned_and_invalid_authority_is_rejected(self):
        job = self.start()
        self.assertNotIn("verified-admin", json.dumps(job))
        self.assertNotIn("subscription_sha256", job)
        self.assertNotIn("payload", job)
        self.assertNotIn("admin", job)
        self.assertEqual(self.jobs.directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.jobs.path.stat().st_mode & 0o777, 0o600)
        private = json.loads(self.jobs.path.read_bytes())["jobs"][0]
        self.assertEqual(private["admin"], ADMIN)
        for owner in ({"id": "guest", "role": "viewer"}, {**ADMIN, "cookie": "private"}, {}):
            with self.assertRaises(ValueError):
                self.jobs.start(owner, "update", self.command())

    def test_cancel_queued_and_expired_jobs_never_run(self):
        first = self.start()
        self.assertEqual(self.jobs.cancel(first["job_id"])["state"], "cancelled")
        self.jobs.tick()
        self.assertEqual(self.owners, [])
        self.start()
        self.now += 181
        self.jobs.tick()
        self.assertEqual(self.jobs.status()["error_code"], "queue-expired")
        self.assertEqual(self.owners, [])

    def test_changed_generation_subscription_or_settings_refuse_before_worker_mutation(self):
        def generation():
            record = managed.read_record(self.root, 1)
            record["generation"] += 1
            managed.write_record(self.root, record)
        def subscription():
            SubscriptionStore(self.root, fetcher=lambda _: b"new source", parser=lambda _: [
                {"id": A, "name": "A", "protocol": "vless"}, {"id": B, "name": "B", "protocol": "vless"}]).refresh("main")
        def configuration():
            values = settings.snapshot(self.root)
            settings.update(self.root, {**values["settings"], "failure_threshold": 4}, values["revision"])
        for change, code in ((generation, "connection-changed"), (subscription, "subscription-changed"),
                             (configuration, "settings-changed")):
            with self.subTest(code=code):
                self.start()
                change()
                before = self.files()
                self.jobs.tick()
                self.assertEqual(self.finish()["error_code"], code)
                self.assertEqual(self.files(), before)
                self.assertEqual(self.api.calls, [])
        self.assertEqual(self.owners, [])

    def test_change_during_selection_cannot_cross_original_snapshot_commit_barrier(self):
        self.start()
        self.jobs.tick()
        self.assertTrue(self.scanner.started.wait(1))
        record = managed.read_record(self.root, 1)
        record["generation"] += 1
        managed.write_record(self.root, record)
        before = self.files()
        self.scanner.release.set()
        self.assertEqual(self.finish()["state"], "failed")
        self.assertEqual(self.files(), before)
        self.assertEqual(self.api.calls, [])

    def test_atomic_commit_barrier_refuses_cancel_after_applying_without_false_cancelled_result(self):
        entered, release = threading.Event(), threading.Event()
        self.scanner.release.set()
        def blocked_probe():
            entered.set()
            self.assertTrue(release.wait(2))
        self.runtime.probe_hook = blocked_probe
        job = self.start()
        self.jobs.tick()
        self.assertTrue(entered.wait(1))
        other = ConnectionJobs(self.root, clock=lambda: self.now)
        status = other.status()
        self.assertEqual(status["phase"], "applying")
        self.assertFalse(status["cancellable"])
        with self.assertRaisesRegex(ConnectionJobError, "being applied"):
            other.cancel(job["job_id"])
        with self.assertRaisesRegex(ConnectionJobError, "being applied"):
            other.cancel_for(1, self.saved["connection_id"])
        release.set()
        self.assertEqual(self.finish()["state"], "completed")

    def test_stop_cancels_exact_selection_then_generation_guard_prevents_late_connect(self):
        self.start()
        self.jobs.tick()
        self.assertTrue(self.scanner.started.wait(1))
        other = ConnectionJobs(self.root, clock=lambda: self.now)
        self.assertIsNone(other.cancel_for(1, "f" * 32))
        self.assertEqual(other.cancel_for(1, self.saved["connection_id"])["state"], "cancelling")
        self.manager.set_enabled(1, False, expected_id=self.saved["connection_id"])
        self.assertEqual(self.finish()["state"], "cancelled")
        self.assertFalse(self.api.items[0]["enabled"])
        self.assertFalse(managed.read_record(self.root, 1)["enabled"])
        self.assertFalse(any(call[0] == "update" and call[-1] is True for call in self.api.calls))

    def test_worker_lease_and_crash_recovery_never_replay_running_or_uncertain_apply(self):
        job = self.start()
        self.jobs.tick()
        self.assertTrue(self.scanner.started.wait(1))
        other = ConnectionJobs(self.root, manager_factory=self.factory, clock=lambda: self.now)
        self.addCleanup(other.close)
        other.tick()
        self.assertEqual(len(self.scanner.calls), 1)
        other.cancel(job["job_id"])
        self.finish()
        for phase in ("selecting", "applying"):
            with self.subTest(phase=phase):
                self.start()
                state = json.loads(self.jobs.path.read_bytes())
                current = self.jobs._current(state)
                current.update(state="running", phase=phase, cancellable=phase != "applying")
                self.jobs._save(state)
                other.tick()
                self.assertEqual(other.status()["error_code"], "worker-interrupted")
                self.assertEqual(len(self.scanner.calls), 1)

    def test_optional_update_fields_resolve_saved_automatic_mode_and_pool(self):
        record = managed.read_record(self.root, 1)
        record.update(selection_mode="automatic", candidate_ids=[B])
        managed.write_record(self.root, record)
        command = self.command()
        del command["selection_mode"]
        del command["candidate_ids"]
        job = self.jobs.start(ADMIN, "update", command)
        self.assertEqual(job["total"], 1)
        self.scanner.release.set()
        self.jobs.tick()
        self.assertEqual(self.finish()["state"], "completed")
        self.assertEqual(managed.read_record(self.root, 1)["candidate_ids"], [B])

    def test_cancel_at_precommit_barrier_leaves_entire_managed_bundle_unmodified(self):
        self.scanner.release.set()
        before = self.files()
        original_render = self.manager.renderer
        def cancelling_render(*args, **kwargs):
            result = original_render(*args, **kwargs)
            self.jobs.cancel(self.jobs.status()["job_id"])
            return result
        self.manager.renderer = cancelling_render
        self.start()
        self.jobs.tick()
        self.assertEqual(self.finish()["state"], "cancelled")
        self.assertEqual(self.files(), before)
        self.assertEqual(self.api.calls, [])

    def test_automatic_enable_and_create_use_same_worker_and_return_exact_result_identity(self):
        record = managed.read_record(self.root, 1)
        record.update(selection_mode="automatic", candidate_ids=[B])
        managed.write_record(self.root, record)
        self.scanner.release.set()
        enabled = self.jobs.start(ADMIN, "enable", {"slot": 1, "connection_id": record["connection_id"], "enabled": True})
        self.assertEqual(enabled["state"], "queued")
        self.jobs.tick()
        self.assertEqual(self.finish()["result"], {"slot": 1, "connection_id": record["connection_id"]})
        self.assertTrue(self.api.items[0]["enabled"])
        created = self.jobs.start(ADMIN, "create", {"name": "Second automatic VPN", "alias": "main",
            "endpoint_id": "", "enabled": True, "selection_mode": "automatic", "candidate_ids": [B]})
        self.assertIsNone(created["slot"])
        self.jobs.tick()
        result = self.finish()
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["result"]["slot"], 2)
        self.assertEqual(result["result"]["connection_id"], managed.read_record(self.root, 2)["connection_id"])
        self.assertEqual(len(self.api.items), 2)

    def test_settings_changed_after_scan_are_rechecked_at_last_commit_barrier(self):
        self.scanner.release.set()
        before = self.files()
        original_render = self.manager.renderer
        def changed_settings(*args, **kwargs):
            result = original_render(*args, **kwargs)
            values = settings.snapshot(self.root)
            settings.update(self.root, {**values["settings"], "failure_threshold": 5}, values["revision"])
            return result
        self.manager.renderer = changed_settings
        self.start()
        self.jobs.tick()
        result = self.finish()
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["error_code"], "settings-changed")
        self.assertEqual(self.files(), before)
        self.assertEqual(self.api.calls, [])

    def test_lost_native_create_response_is_retained_without_replaying_same_request(self):
        self.scanner.release.set()
        self.api.fail_create = "before"
        command = {"name": "Uncertain create", "alias": "main", "endpoint_id": "", "enabled": True,
                   "selection_mode": "automatic", "candidate_ids": [B]}
        job = self.jobs.start(ADMIN, "create", command, request_id="e" * 32)
        self.jobs.tick()
        self.assertEqual(self.finish()["state"], "failed")
        self.assertTrue(managed.read_record(self.root, 2)["transaction"]["post_attempted"])
        restarted = ConnectionJobs(self.root, manager_factory=self.factory, clock=lambda: self.now)
        self.addCleanup(restarted.close)
        same = restarted.start(ADMIN, "create", command, request_id="e" * 32)
        self.assertEqual(same["job_id"], job["job_id"])
        self.assertEqual(same["state"], "failed")
        restarted.tick()
        self.assertEqual(self.api.calls.count(("create",)), 1)


if __name__ == "__main__":
    unittest.main()
