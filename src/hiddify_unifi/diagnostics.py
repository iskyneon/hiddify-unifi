"""One persistent, bounded diagnostic job executed by the connection daemon.

HTTP requests only enqueue, observe or cancel. A separate file lease makes a
daemon restart detectable and prevents two workers from executing the same job.
Only public candidate measurements are retained; temporary Core files belong
to CandidateScanner and are removed after the process stops.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
import fcntl
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid

from .candidates import CandidateScanner, CandidateError
from .subscriptions import atomic_write

OWNER = "hiddify-unifi-diagnostics"
ACTIVE = {"queued", "running", "cancelling"}
ROW_KEYS = {"id", "endpoint_id", "name", "protocol", "transport", "security", "compatible", "reason", "state", "healthy",
            "success_count", "sample_count", "requested_samples", "latency_ms", "public_ip", "checked_at", "error_code"}
PUBLIC_KEYS = {"job_id", "alias", "candidate_ids", "subscription_revision", "state", "created_at", "started_at", "finished_at", "updated_at", "error_code"}


class DiagnosticError(ValueError):
    """An operator-safe job error."""


class DiagnosticJobs:
    def __init__(self, root, scanner=None):
        self.root = Path(root)
        self.directory = self.root / "diagnostics"
        self.path = self.directory / "job.json"
        self.scanner = scanner or CandidateScanner(self.root)
        self.thread = None
        self.stop_event = threading.Event()
        self.worker_id = None
        self.next_cleanup = 0

    def _storage(self):
        if self.root.is_symlink() or self.directory.is_symlink():
            raise DiagnosticError("Diagnostic storage could not be verified")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not self.directory.is_dir():
            raise DiagnosticError("Diagnostic storage is unavailable")
        self.directory.chmod(0o700)

    def _descriptor(self, name):
        self._storage()
        fd = os.open(self.directory / name, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        os.fchmod(fd, 0o600)
        return fd

    @contextmanager
    def _lock(self):
        fd = self._descriptor(".job.lock")
        deadline = time.monotonic() + 3
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise DiagnosticError("Diagnostic state is busy; retry shortly")
                    time.sleep(.02)
            yield
        finally:
            os.close(fd)

    def _lease(self):
        fd = self._descriptor(".worker.lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return None
        return fd

    def _read(self):
        if not self.path.exists() and not self.path.is_symlink():
            return None
        try:
            if self.path.is_symlink() or self.path.stat().st_size > 256 * 1024:
                raise ValueError()
            body = json.loads(self.path.read_text())
            if (not isinstance(body, dict) or body.get("owner") != OWNER or body.get("schema") != 1
                    or not re.fullmatch(r"[a-f0-9]{32}", str(body.get("job_id", "")))
                    or body.get("state") not in ACTIVE | {"completed", "cancelled", "failed"}
                    or not isinstance(body.get("results"), list) or len(body["results"]) > 100):
                raise ValueError()
            candidates = body.get("candidate_ids", [])
            if (not isinstance(candidates, list) or len(candidates) > 100
                    or any(not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{16}", value) for value in candidates)
                    or len(candidates) != len(set(candidates))):
                raise ValueError()
            body["candidate_ids"] = candidates
            return body
        except (OSError, ValueError, TypeError) as error:
            raise DiagnosticError("Saved diagnostic state could not be verified") from error

    def _save(self, job):
        job["updated_at"] = time.time()
        atomic_write(self.path, (json.dumps(job, ensure_ascii=False, separators=(",", ":")) + "\n").encode())

    @staticmethod
    def _public(job):
        if job is None:
            return None
        return {**{key: job.get(key) for key in PUBLIC_KEYS},
                "results": [{key: value for key, value in row.items() if key in ROW_KEYS} for row in job["results"]]}

    @staticmethod
    def _job_id(value):
        if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
            raise DiagnosticError("Select the current diagnostic job")
        return value

    def _recover(self, job):
        if job is None or job["state"] not in ACTIVE:
            return job
        expired_queue = job["state"] == "queued" and time.time() - job.get("created_at", 0) > 180
        if job["state"] == "queued" and not expired_queue:
            return job
        lease = self._lease()
        if lease is None:
            return job
        try:
            job.update(state="failed", error_code="worker-unavailable" if expired_queue else "worker-interrupted", finished_at=time.time())
            for row in job["results"]:
                if row.get("state") in ("queued", "checking"):
                    row.update(state="skipped", healthy=False, error_code=job["error_code"])
            self._save(job)
            return job
        finally:
            os.close(lease)

    def start(self, alias, candidate_ids=None):
        with self._lock():
            existing = self._recover(self._read())
            if existing and existing["state"] in ACTIVE:
                raise DiagnosticError("A server check is already in progress; wait or cancel it first")
        # Subscription parsing/locking never blocks a progress/status request.
        selection = self.scanner.candidates(alias, candidate_ids)
        now = time.time()
        rows = [{**entry, "state": "queued", "healthy": False, "success_count": 0, "sample_count": 0,
                 "requested_samples": 3, "latency_ms": None, "public_ip": None,
                 "checked_at": None, "error_code": None} for entry in selection["candidates"]]
        job = {"schema": 1, "owner": OWNER, "job_id": uuid.uuid4().hex, "alias": alias,
               "candidate_ids": [] if candidate_ids is None else list(candidate_ids),
               "subscription_revision": selection.get("subscription_revision"),
               "subscription_sha256": selection["subscription_sha256"], "state": "queued",
               "created_at": now, "updated_at": now, "started_at": None, "finished_at": None,
               "results": rows, "error_code": None}
        with self._lock():
            existing = self._recover(self._read())
            if existing and existing["state"] in ACTIVE:
                raise DiagnosticError("Another server check started; reopen Diagnostics")
            self._save(job)
        return self._public(job)

    def status(self, job_id=None):
        if job_id is not None:
            self._job_id(job_id)
        with self._lock():
            job = self._recover(self._read())
            if job_id and (job is None or job["job_id"] != job_id):
                raise DiagnosticError("This check was replaced; reopen Diagnostics to see the current job")
            return self._public(job)

    def cancel(self, job_id):
        self._job_id(job_id)
        with self._lock():
            job = self._recover(self._read())
            if job is None or job["job_id"] != job_id:
                raise DiagnosticError("Select the current diagnostic job")
            if job["state"] == "queued":
                job.update(state="cancelled", finished_at=time.time(), error_code="cancelled")
                for row in job["results"]:
                    row.update(state="cancelled", healthy=False, error_code="cancelled")
            elif job["state"] in ("running", "cancelling"):
                job["state"] = "cancelling"
            self._save(job)
            return self._public(job)

    def _progress(self, identifier, row):
        with self._lock():
            job = self._read()
            if job is None or job["job_id"] != identifier or job["state"] not in ("running", "cancelling"):
                return
            for index, previous in enumerate(job["results"]):
                if previous.get("endpoint_id") == row.get("endpoint_id"):
                    job["results"][index] = {key: value for key, value in row.items() if key in ROW_KEYS}
                    self._save(job)
                    break

    def _event(self, message):
        try:
            from .telemetry import event
            event(self.root, None, "diagnostics", message)
        except Exception:
            pass

    def _run(self, job, lease):
        identifier = job["job_id"]
        def cancelled():
            if self.stop_event.is_set():
                return True
            with self._lock():
                current = self._read()
                return current is None or current["job_id"] != identifier or current["state"] != "running"
        result = None
        error_code = None
        finished_state = None
        try:
            current = self.scanner.candidates(job["alias"], job["candidate_ids"])
            if current["subscription_sha256"] != job["subscription_sha256"]:
                error_code = "subscription-changed"
            else:
                result = self.scanner.scan(job["alias"], job["candidate_ids"], samples=3, time_budget=80,
                                           cancelled=cancelled, on_result=lambda row: self._progress(identifier, row),
                                           on_progress=lambda row: self._progress(identifier, row))
                error_code = result.get("error_code")
                if result.get("subscription_sha256") != job["subscription_sha256"]:
                    error_code = "subscription-changed"
        except CandidateError as error:
            error_code = error.code
        except Exception:
            error_code = "probe-unavailable"
        finally:
            try:
                with self._lock():
                    current = self._read()
                    if current and current["job_id"] == identifier:
                        was_cancelled = self.stop_event.is_set() or current["state"] == "cancelling" or bool(result and result.get("cancelled"))
                        if result and isinstance(result.get("results"), list):
                            allowed = {row["endpoint_id"] for row in current["results"]}
                            rows = [row for row in result["results"] if row.get("endpoint_id") in allowed]
                            if len(rows) == len(allowed):
                                current["results"] = [{key: value for key, value in row.items() if key in ROW_KEYS} for row in rows]
                        current.update(state="cancelled" if was_cancelled else "failed" if error_code else "completed",
                                       finished_at=time.time(), error_code="cancelled" if was_cancelled else error_code)
                        for row in current["results"]:
                            if row.get("state") in ("queued", "checking"):
                                row.update(state="cancelled" if was_cancelled else "skipped", healthy=False,
                                           error_code=current["error_code"] or "not-checked")
                        self._save(current)
                        finished_state = current["state"]
                if finished_state:
                    self._event("Server checks were cancelled" if finished_state == "cancelled" else
                                "Server checks could not complete" if finished_state == "failed" else "Server checks completed")
            finally:
                os.close(lease)

    def tick(self):
        if self.stop_event.is_set() or self.thread is not None and self.thread.is_alive():
            return
        if time.monotonic() >= self.next_cleanup:
            cleanup = getattr(self.scanner, "cleanup_stale", None)
            if cleanup:
                cleanup()
            self.next_cleanup = time.monotonic() + 60
        lease = self._lease()
        if lease is None:
            return
        try:
            with self._lock():
                job = self._read()
                if job is None or job["state"] not in ACTIVE:
                    return
                if job["state"] != "queued":
                    job.update(state="failed", finished_at=time.time(), error_code="worker-interrupted")
                    for row in job["results"]:
                        if row.get("state") in ("queued", "checking"):
                            row.update(state="skipped", healthy=False, error_code="worker-interrupted")
                    self._save(job)
                    return
                job.update(state="running", started_at=time.time())
                self._save(job)
            self.worker_id = job["job_id"]
            self.thread = threading.Thread(target=self._run, args=(copy.deepcopy(job), lease), name="hiddify-diagnostics", daemon=True)
            self.thread.start()
            lease = None  # The worker owns and releases its process lease.
        finally:
            if lease is not None:
                os.close(lease)

    def close(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=10)
