"""Durable, explicitly authorized automatic connection operations.

The HTTP panel validates and enqueues a command without probing or contacting
UniFi. The connection daemon executes one command on a separate worker. A
cancel/commit barrier keeps cancellation from racing a managed or native write;
an interrupted worker is never replayed automatically.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
import uuid

from . import settings
from .candidates import CandidateScanner, CandidateError
from .connections import (ConnectionError, ConnectionManager, locked, read_record,
                          selection, selection_options, slot_number)
from .subscriptions import MAX_DOWNLOAD, SubscriptionStore, atomic_write
from .unifi_api import LocalUniFiAPI

OWNER = "hiddify-unifi-connection-jobs"
ACTIVE = {"queued", "running", "cancelling"}
TERMINAL = {"completed", "cancelled", "failed"}
PHASES = {"queued", "preparing", "selecting", "applying", "finished"}
MAX_JOBS = 128
QUEUE_TIMEOUT = 180
PUBLIC = {"job_id", "request_id", "kind", "slot", "connection_id", "name", "state", "phase",
          "tested", "total", "healthy", "cancellable", "message", "error_code", "result"}
ID = re.compile(r"[a-f0-9]{32}\Z")


class ConnectionJobError(ConnectionError):
    """Safe operator-facing error with a stable diagnostic code."""

    def __init__(self, message, code="operation-failed"):
        super().__init__(message)
        self.code = code


class ConnectionJobs:
    def __init__(self, root, *, manager_factory=None, clock=None, settings_loader=None):
        self.root = Path(root)
        self.directory = self.root / "connection-jobs"
        self.path = self.directory / "state.json"
        self.manager_factory = manager_factory or (lambda owner: ConnectionManager(self.root, LocalUniFiAPI(owner)))
        self.clock = clock or time.time
        self.settings_loader = settings_loader or settings.load
        self.thread = None
        self.stop_event = threading.Event()

    def _storage(self):
        for path in (self.root, self.directory):
            if path.is_symlink():
                raise ConnectionJobError("Connection operation storage could not be verified", "storage")
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = path.stat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
                raise ConnectionJobError("Connection operation storage could not be verified", "storage")
            path.chmod(0o700)

    def _descriptor(self, path):
        fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            os.close(fd)
            raise ConnectionJobError("Connection operation lock could not be verified", "storage")
        os.fchmod(fd, 0o600)
        return fd

    @contextmanager
    def _lock(self, path=None, timeout=.25):
        self._storage()
        fd = self._descriptor(path or self.directory / ".state.lock")
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise ConnectionJobError("Connection operation state is busy; retry shortly", "busy")
                    time.sleep(.01)
            yield
        finally:
            os.close(fd)

    def _lease(self):
        self._storage()
        fd = self._descriptor(self.directory / ".worker.lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return None
        return fd

    @staticmethod
    def _owner(owner):
        if not isinstance(owner, dict) or set(owner) != {"id", "role"}:
            raise ConnectionJobError("A verified UniFi administrator is required", "authorization")
        # Constructor validation performs no request and accepts no cookie or
        # session credential. Only the trusted HTTP handler may supply owner.
        LocalUniFiAPI(owner)
        return {"id": owner["id"], "role": owner["role"]}

    @staticmethod
    def _identifier(value):
        if not isinstance(value, str) or not ID.fullmatch(value):
            raise ConnectionJobError("Select the current connection operation", "invalid-request")
        return value

    @staticmethod
    def _command(kind, payload):
        fields = {"create": {"name", "alias", "endpoint_id", "enabled"},
                  "update": {"slot", "connection_id", "name", "alias", "endpoint_id", "enabled"},
                  "enable": {"slot", "connection_id", "enabled"}}
        optional = {"selection_mode", "candidate_ids"} if kind in {"create", "update"} else set()
        if (kind not in fields or not isinstance(payload, dict) or not fields[kind] <= set(payload)
                or set(payload) - fields[kind] - optional or payload.get("enabled") is not True):
            raise ConnectionJobError("Only automatic enabled connection changes can be queued", "invalid-request")
        command = copy.deepcopy(payload)
        if kind != "create":
            slot_number(command["slot"])
            ConnectionJobs._identifier(command["connection_id"])
        if kind in {"create", "update"}:
            mode, candidates = selection_options(command.get("selection_mode", "manual" if kind == "create" else "automatic"),
                                                  command.get("candidate_ids", []))
            if mode != "automatic":
                raise ConnectionJobError("Only automatic enabled connection changes can be queued", "invalid-request")
            name, alias, _, _ = selection(command["name"], command["alias"], command["endpoint_id"] or "0" * 16, True)
            if not isinstance(command["endpoint_id"], str):
                raise ConnectionJobError("Select a saved server or an automatic candidate pool", "invalid-request")
            command.update(name=name, alias=alias)
            if kind == "create" or "selection_mode" in command:
                command["selection_mode"] = mode
            if kind == "create" or "candidate_ids" in command:
                command["candidate_ids"] = candidates
        return command

    def _read(self):
        if not self.path.exists() and not self.path.is_symlink():
            return {"schema": 1, "owner": OWNER, "current": None, "jobs": []}
        try:
            if (self.path.is_symlink() or not self.path.is_file() or self.path.stat().st_size > 2 * 1024 * 1024
                    or self.path.stat().st_uid != os.geteuid()):
                raise ValueError()
            value = json.loads(self.path.read_bytes())
            if (not isinstance(value, dict) or value.get("schema") != 1 or value.get("owner") != OWNER
                    or not isinstance(value.get("jobs"), list) or len(value["jobs"]) > MAX_JOBS):
                raise ValueError()
            ids, requests, active = set(), set(), []
            for job in value["jobs"]:
                if (not isinstance(job, dict) or not ID.fullmatch(str(job.get("job_id", "")))
                        or not ID.fullmatch(str(job.get("request_id", "")))
                        or job["job_id"] in ids or job["request_id"] in requests
                        or job.get("state") not in ACTIVE | TERMINAL or job.get("phase") not in PHASES
                        or type(job.get("cancellable")) is not bool
                        or type(job.get("created_at")) not in (int, float)
                        or any(type(job.get(key)) is not int or not 0 <= job[key] <= 100 for key in ("tested", "total", "healthy"))):
                    raise ValueError()
                self._owner(job.get("admin"))
                self._command(job.get("kind"), job.get("payload"))
                ids.add(job["job_id"])
                requests.add(job["request_id"])
                if job["state"] in ACTIVE:
                    active.append(job["job_id"])
            if value["current"] not in ids | {None} or len(active) > 1 or active and active != [value["current"]]:
                raise ValueError()
            return value
        except (OSError, ValueError, TypeError, KeyError):
            raise ConnectionJobError("Saved connection operations could not be verified", "storage") from None

    def _save(self, state):
        atomic_write(self.path, (json.dumps(state, sort_keys=True, separators=(",", ":")) + "\n").encode())

    @staticmethod
    def _current(state):
        return next((job for job in state["jobs"] if job["job_id"] == state["current"]), None)

    @staticmethod
    def _public(job):
        return None if job is None else {key: copy.deepcopy(job.get(key)) for key in PUBLIC}

    def _recover(self, state):
        job = self._current(state)
        if job is None or job["state"] not in ACTIVE:
            return
        expired = self.clock() - job["created_at"] > QUEUE_TIMEOUT
        if job["state"] == "queued" and not expired:
            return
        lease = self._lease()
        if lease is None:
            return
        try:
            self._fail(job, "queue-expired" if job["state"] == "queued" else "worker-interrupted",
                       "The queued operation expired; review and submit it again" if job["state"] == "queued" else
                       "The operation was interrupted; inspect the saved connection before retrying")
            self._save(state)
        finally:
            os.close(lease)

    @staticmethod
    def _fail(job, code, message):
        job.update(state="failed", phase="finished", cancellable=False, error_code=code, message=message)

    def _subscription(self, alias, candidates):
        try:
            with self._lock(self.root / ".client-control.lock", timeout=.5):
                store = SubscriptionStore(self.root)
                record = store.show(alias)
                path = store.config_path(alias)
                if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_DOWNLOAD:
                    raise ValueError()
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                if record.get("sha256") != digest:
                    raise ValueError()
                entries = CandidateScanner._selection(record, candidates, [])
                if any(entry["compatible"] is not True for entry in entries):
                    raise ValueError()
                return digest, len(entries)
        except ConnectionJobError:
            raise
        except (OSError, ValueError, TypeError, KeyError, CandidateError):
            raise ConnectionJobError("The saved subscription or candidate pool is unavailable", "subscription-changed") from None

    def _settings_revision(self):
        return settings.revision(self.settings_loader(self.root))

    def start(self, owner, kind, payload, request_id=None):
        admin = self._owner(owner)
        command = self._command(kind, payload)
        request_id = uuid.uuid4().hex if request_id is None else self._identifier(request_id)
        fingerprint = hashlib.sha256(json.dumps({"kind": kind, "payload": command, "admin": admin},
                                               sort_keys=True, separators=(",", ":")).encode()).hexdigest()

        def existing(state):
            found = next((job for job in state["jobs"] if job["request_id"] == request_id), None)
            if found:
                if found.get("fingerprint") != fingerprint:
                    raise ConnectionJobError("This request identifier belongs to another command", "request-conflict")
                return found
            current = self._current(state)
            if current and current["state"] in ACTIVE:
                raise ConnectionJobError("An automatic connection operation is already in progress", "busy")
            return None

        with self._lock():
            state = self._read()
            self._recover(state)
            found = existing(state)
            if found:
                return self._public(found)
        target = None
        if kind != "create":
            with locked(self.root, timeout=.5):
                target = read_record(self.root, command["slot"])
                if target["connection_id"] != command["connection_id"] or target.get("transaction"):
                    raise ConnectionJobError("The saved connection changed; refresh before submitting", "connection-changed")
            if kind == "enable":
                if target.get("selection_mode", "manual") != "automatic":
                    raise ConnectionJobError("This connection does not use automatic selection", "invalid-request")
                alias, candidates, name = target["alias"], target.get("candidate_ids", []), target["name"]
            else:
                mode, candidates = selection_options(command.get("selection_mode", target.get("selection_mode", "manual")),
                                                      command.get("candidate_ids", target.get("candidate_ids", [])))
                if mode != "automatic":
                    raise ConnectionJobError("Only automatic enabled connection changes can be queued", "invalid-request")
                alias, name = command["alias"], command["name"]
        else:
            alias, candidates, name = command["alias"], command["candidate_ids"], command["name"]
        digest, total = self._subscription(alias, candidates)
        revision = self._settings_revision()
        job = {"job_id": uuid.uuid4().hex, "request_id": request_id, "fingerprint": fingerprint,
               "kind": kind, "payload": command, "admin": admin, "alias": alias, "candidate_ids": candidates,
               "subscription_sha256": digest, "settings_revision": revision,
               "expected_generation": target["generation"] if target else None,
               "slot": target["slot"] if target else None, "connection_id": target["connection_id"] if target else None,
               "name": name, "created_at": self.clock(), "state": "queued", "phase": "queued",
               "tested": 0, "total": total, "healthy": 0, "cancellable": True,
               "message": "Automatic connection operation queued", "error_code": None, "result": None}
        with self._lock():
            state = self._read()
            self._recover(state)
            found = existing(state)
            if found:
                return self._public(found)
            state["jobs"] = (state["jobs"] + [job])[-MAX_JOBS:]
            state["current"] = job["job_id"]
            self._save(state)
        return self._public(job)

    def status(self, job_id=None):
        if job_id is not None:
            self._identifier(job_id)
        with self._lock():
            state = self._read()
            self._recover(state)
            job = self._current(state) if job_id is None else next((item for item in state["jobs"] if item["job_id"] == job_id), None)
            if job_id is not None and job is None:
                raise ConnectionJobError("This connection operation is no longer retained", "not-found")
            return self._public(job)

    def _cancel(self, state, job):
        if job["state"] not in ACTIVE:
            return self._public(job)
        if not job["cancellable"] or job["phase"] == "applying":
            raise ConnectionJobError("Connection changes are being applied; wait for completion before stopping", "applying")
        queued = job["state"] == "queued"
        job.update(state="cancelled" if queued else "cancelling", phase="finished" if queued else job["phase"],
                   cancellable=False if queued else True, error_code="cancelled" if queued else None,
                   message="Connection operation cancelled; no changes were applied" if queued else "Cancelling server selection")
        self._save(state)
        return self._public(job)

    def cancel(self, job_id):
        self._identifier(job_id)
        with self._lock():
            state = self._read()
            self._recover(state)
            job = next((item for item in state["jobs"] if item["job_id"] == job_id), None)
            if job is None:
                raise ConnectionJobError("Select the current connection operation", "not-found")
            return self._cancel(state, job)

    def cancel_for(self, slot, connection_id):
        slot_number(slot)
        self._identifier(connection_id)
        with self._lock():
            state = self._read()
            self._recover(state)
            job = self._current(state)
            if (job is None or job["state"] not in ACTIVE or job["slot"] != slot
                    or job["connection_id"] != connection_id):
                return None
            return self._cancel(state, job)

    def _verify(self, job, *, check_connection):
        if check_connection and job["slot"] is not None:
            with locked(self.root, timeout=.5):
                record = read_record(self.root, job["slot"])
                if (record["connection_id"] != job["connection_id"] or record["generation"] != job["expected_generation"]
                        or record.get("transaction")):
                    raise ConnectionJobError("The saved connection changed; submit a new operation", "connection-changed")
        digest, _ = self._subscription(job["alias"], job["candidate_ids"])
        if digest != job["subscription_sha256"]:
            raise ConnectionJobError("The subscription changed; submit a new operation", "subscription-changed")
        if self._settings_revision() != job["settings_revision"]:
            raise ConnectionJobError("Health settings changed; submit a new operation", "settings-changed")

    def _run(self, job, lease):
        identifier = job["job_id"]

        def cancelled():
            if self.stop_event.is_set():
                return True
            with self._lock():
                current = self._current(self._read())
                return current is None or current["job_id"] != identifier or current["state"] != "running"

        def progress(value):
            with self._lock():
                state = self._read()
                current = self._current(state)
                if current is None or current["job_id"] != identifier or current["state"] != "running" or not current["cancellable"]:
                    return
                tested = max(current["tested"], min(current["total"], int(value.get("tested", 0))))
                healthy = max(current["healthy"], min(tested, int(value.get("healthy", 0))))
                if current["phase"] == "selecting" and current["tested"] == tested and current["healthy"] == healthy:
                    return
                current.update(phase="selecting", tested=tested, healthy=healthy, message="Checking candidate servers")
                self._save(state)

        def before_commit():
            # The manager holds its metadata lock and verifies the original
            # generation. Do not recursively flock that lock here.
            with self._lock():
                state = self._read()
                current = self._current(state)
                if (self.stop_event.is_set() or current is None or current["job_id"] != identifier
                        or current["state"] != "running" or not current["cancellable"]):
                    raise ConnectionJobError("Connection operation was cancelled before applying changes", "cancelled")
                self._verify(job, check_connection=False)
                current.update(phase="applying", cancellable=False, message="Applying the checked connection settings")
                self._save(state)

        result, error = None, None
        try:
            if cancelled():
                raise ConnectionJobError("Connection operation cancelled; no changes were applied", "cancelled")
            self._verify(job, check_connection=True)
            manager = self.manager_factory(copy.deepcopy(job["admin"]))
            command = copy.deepcopy(job["payload"])
            identity = command.pop("connection_id", None)
            hooks = {"expected_generation": job["expected_generation"], "cancelled": cancelled,
                     "on_progress": progress, "before_commit": before_commit}
            if job["kind"] == "create":
                result = manager.create(**command, **hooks)
            elif job["kind"] == "update":
                result = manager.update(**command, expected_id=identity, **hooks)
            else:
                result = manager.set_enabled(**command, expected_id=identity, **hooks)
        except ConnectionJobError as caught:
            error = (caught.code, str(caught))
        except ConnectionError as caught:
            error = ("operation-failed", str(caught))
        except Exception:
            error = ("operation-failed", "The connection operation could not complete; inspect its saved state")
        finally:
            try:
                with self._lock():
                    state = self._read()
                    current = self._current(state)
                    if current and current["job_id"] == identifier:
                        was_cancelled = current["cancellable"] and (current["state"] == "cancelling" or self.stop_event.is_set())
                        if was_cancelled or error and error[0] == "cancelled":
                            current.update(state="cancelled", error_code="cancelled",
                                           message="Connection operation cancelled; no changes were applied")
                        elif error:
                            self._fail(current, *error)
                        elif (isinstance(result, dict) and type(result.get("slot")) is int and 1 <= result["slot"] <= 4
                              and isinstance(result.get("connection_id"), str) and ID.fullmatch(result["connection_id"])):
                            current.update(state="completed", error_code=None, message="Connection settings saved",
                                           result={"slot": result["slot"], "connection_id": result["connection_id"]})
                        else:
                            self._fail(current, "operation-failed", "The operation result could not be verified; inspect the saved connection")
                        current.update(phase="finished", cancellable=False)
                        self._save(state)
            finally:
                os.close(lease)

    def tick(self):
        if self.stop_event.is_set() or self.thread is not None and self.thread.is_alive():
            return
        lease = self._lease()
        if lease is None:
            return
        try:
            with self._lock():
                state = self._read()
                job = self._current(state)
                if job is None or job["state"] not in ACTIVE:
                    return
                if job["state"] != "queued":
                    self._fail(job, "worker-interrupted", "The operation was interrupted; inspect the saved connection before retrying")
                    self._save(state)
                    return
                if self.clock() - job["created_at"] > QUEUE_TIMEOUT:
                    self._fail(job, "queue-expired", "The queued operation expired; review and submit it again")
                    self._save(state)
                    return
                job.update(state="running", phase="preparing", message="Preparing automatic server selection")
                self._save(state)
            self.thread = threading.Thread(target=self._run, args=(copy.deepcopy(job), lease),
                                           name="hiddify-connection-operation", daemon=True)
            self.thread.start()
            lease = None
        finally:
            if lease is not None:
                os.close(lease)

    def close(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=10)
