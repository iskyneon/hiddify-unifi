"""Persistent diagnostic jobs, cross-request cancellation and daemon leases."""
import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from hiddify_unifi.diagnostics import DiagnosticJobs, DiagnosticError

ENTRY = {"id": "a" * 16, "endpoint_id": "a" * 16, "name": "West", "protocol": "vless", "transport": "ws", "security": "tls", "compatible": True, "reason": ""}


class Scanner:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = 0
        self.digest = "b" * 64
        self.revision = "d" * 32

    def candidates(self, alias, candidate_ids=None):
        return {"alias": alias, "subscription_sha256": self.digest, "subscription_revision": self.revision,
                "candidates": [copy.deepcopy(ENTRY)]}

    def scan(self, alias, candidate_ids=None, **options):
        self.calls += 1
        self.started.set()
        deadline = time.monotonic() + 3
        row = {**ENTRY, "state": "checking", "healthy": False, "sample_count": 0, "success_count": 0,
               "requested_samples": 3, "latency_ms": None, "public_ip": None, "checked_at": None, "error_code": None}
        options["on_progress"](row)
        while not self.release.is_set() and not options["cancelled"]() and time.monotonic() < deadline:
            time.sleep(.005)
        cancelled = options["cancelled"]()
        row.update(state="cancelled" if cancelled else "healthy", healthy=not cancelled,
                   sample_count=0 if cancelled else 3, success_count=0 if cancelled else 3,
                   latency_ms=None if cancelled else 42, checked_at=time.time(), error_code="cancelled" if cancelled else None)
        options["on_result"](row)
        return {"subscription_sha256": self.digest, "results": [row], "ranked": [] if cancelled else [row],
                "cancelled": cancelled, "error_code": None}


class DiagnosticJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.scanner = Scanner()
        self.jobs = DiagnosticJobs(self.root, scanner=self.scanner)
        self.addCleanup(self.jobs.close)

    def test_job_survives_http_object_and_executes_once_with_worker_lease(self):
        job = self.jobs.start("demo", [ENTRY["id"]])
        self.assertEqual(DiagnosticJobs(self.root).status()["job_id"], job["job_id"])
        self.assertEqual(DiagnosticJobs(self.root).status()["candidate_ids"], [ENTRY["id"]])
        self.jobs.tick()
        self.assertTrue(self.scanner.started.wait(1))
        competing = DiagnosticJobs(self.root, scanner=self.scanner)
        self.addCleanup(competing.close)
        competing.tick()
        with self.assertRaisesRegex(DiagnosticError, "in progress"):
            competing.start("demo")
        self.scanner.release.set()
        self.jobs.thread.join(2)
        result = competing.status(job["job_id"])
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["results"][0]["latency_ms"], 42)
        self.assertEqual(result["results"][0]["transport"], "ws")
        self.assertEqual(result["results"][0]["security"], "tls")
        self.assertEqual(result["subscription_revision"], "d" * 32)
        self.assertEqual(self.scanner.calls, 1)
        self.assertNotIn("subscription_sha256", result)
        self.assertEqual(self.jobs.path.stat().st_mode & 0o777, 0o600)

    def test_completed_results_keep_the_original_revision_and_legacy_jobs_are_unknown(self):
        job = self.jobs.start("demo")
        self.scanner.release.set()
        self.jobs.tick()
        self.jobs.thread.join(2)
        self.scanner.revision = "e" * 32
        result = DiagnosticJobs(self.root).status(job["job_id"])
        self.assertEqual(result["subscription_revision"], "d" * 32)
        self.assertEqual(self.scanner.calls, 1)
        stored = json.loads(self.jobs.path.read_text())
        stored.pop("subscription_revision")
        self.jobs._save(stored)
        legacy = DiagnosticJobs(self.root).status(job["job_id"])
        self.assertIsNone(legacy["subscription_revision"])
        self.assertEqual(legacy["results"], result["results"])

    def test_cancel_from_another_http_request_reaches_running_worker(self):
        job = self.jobs.start("demo")
        self.jobs.tick()
        self.assertTrue(self.scanner.started.wait(1))
        other = DiagnosticJobs(self.root)
        self.assertEqual(other.cancel(job["job_id"])["state"], "cancelling")
        self.jobs.thread.join(2)
        self.assertFalse(self.jobs.thread.is_alive())
        self.assertEqual(other.status(job["job_id"])["state"], "cancelled")

    def test_cancel_queued_job_never_launches_core(self):
        job = self.jobs.start("demo")
        self.assertEqual(self.jobs.cancel(job["job_id"])["state"], "cancelled")
        self.jobs.tick()
        self.assertEqual(self.scanner.calls, 0)
        next_job = self.jobs.start("demo")
        with self.assertRaisesRegex(DiagnosticError, "replaced"):
            self.jobs.status(job["job_id"])
        self.assertNotEqual(job["job_id"], next_job["job_id"])

    def test_worker_crash_is_reported_and_changed_subscription_is_not_run(self):
        job = self.jobs.start("demo")
        payload = json.loads(self.jobs.path.read_text())
        payload["state"] = "running"
        self.jobs._save(payload)
        failed = DiagnosticJobs(self.root).status(job["job_id"])
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(failed["error_code"], "worker-interrupted")
        next_job = self.jobs.start("demo")
        self.scanner.digest = "c" * 64
        self.jobs.tick()
        self.jobs.thread.join(2)
        self.assertEqual(self.jobs.status(next_job["job_id"])["error_code"], "subscription-changed")
        self.assertEqual(self.scanner.calls, 0)

    def test_close_cancels_worker_and_unavailable_daemon_expires_queue(self):
        job = self.jobs.start("demo")
        self.jobs.tick()
        self.assertTrue(self.scanner.started.wait(1))
        self.jobs.close()
        self.assertEqual(self.jobs.status(job["job_id"])["state"], "cancelled")
        replacement = DiagnosticJobs(self.root, scanner=self.scanner)
        next_job = replacement.start("demo")
        payload = json.loads(replacement.path.read_text())
        payload["created_at"] -= 181
        replacement._save(payload)
        self.assertEqual(replacement.status(next_job["job_id"])["error_code"], "worker-unavailable")
