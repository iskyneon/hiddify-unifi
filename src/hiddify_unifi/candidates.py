"""Isolated real-proxy candidate checks, never managed VPN mutations."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import time

from .endpoint import EndpointError, render_proxy
from .protocols import metadata_reason, public_connection_metadata
from .https_probe import ProbeError, clean_environment, probe_https, run_capture, stop_process
from .subscriptions import (MAX_DOWNLOAD, SubscriptionError, SubscriptionStore,
                            atomic_write, check_alias, endpoints_from_config, record_revision)

MAX_CANDIDATES = 100
PROBE_OWNER = "hiddify-unifi-candidate-probe"
ID = re.compile(r"[a-f0-9]{16}\Z")


class CandidateError(ValueError):
    """Safe message and stable error code; neither contains a server address."""

    def __init__(self, message, code="candidate-failed"):
        super().__init__(message)
        self.code = code


def candidate_metadata(entry) -> dict:
    identifier = entry.get("id") if isinstance(entry, dict) else None
    name = entry.get("name") if isinstance(entry, dict) else None
    protocol = entry.get("protocol") if isinstance(entry, dict) else None
    valid = (isinstance(identifier, str) and ID.fullmatch(identifier)
             and isinstance(name, str) and 1 <= len(name) <= 160
             and not any(ord(char) < 32 or ord(char) == 127 for char in name)
             and isinstance(protocol, str) and 1 <= len(protocol) <= 32)
    reason = metadata_reason(entry) if valid else "invalid-endpoint"
    compatible = bool(valid and not reason)
    return {"id": identifier if isinstance(identifier, str) and ID.fullmatch(identifier) else "",
            "endpoint_id": identifier if isinstance(identifier, str) and ID.fullmatch(identifier) else "",
            "name": name if valid else "Unsupported server",
            "protocol": protocol if valid else "unknown", "compatible": compatible,
            "reason": reason, **public_connection_metadata(entry)}


def _settings(root):
    from .settings import load
    return load(root)


def _private_directory(path):
    if path.is_symlink():
        raise CandidateError("Private candidate storage is unavailable", "storage")
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        raise CandidateError("Private candidate storage is unavailable", "storage")
    path.chmod(0o700)


@contextmanager
def _file_lock(path, deadline, cancelled):
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise CandidateError("Candidate lock ownership is invalid", "storage")
        os.fchmod(descriptor, 0o600)
        while True:
            if cancelled():
                raise CandidateError("Candidate check cancelled", "cancelled")
            if time.monotonic() >= deadline:
                raise CandidateError("Candidate time budget was reached", "time-budget")
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(.05)
        yield descriptor
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


class CandidateScanner:
    def __init__(self, root, *, settings_loader=None, parser=None, probe=None,
                 clock=None):
        self.root = Path(root)
        self.core = self.root / "bin/hiddify-core"
        self.settings_loader = settings_loader or _settings
        self.parser = parser
        self.probe = probe
        self.clock = clock or time.time
        self.storage = self.root / "runtime/candidate-probes"

    def _storage(self):
        _private_directory(self.root)
        _private_directory(self.root / "runtime")
        _private_directory(self.storage)

    def _snapshot(self, alias, deadline, cancelled):
        try:
            check_alias(alias)
            self._storage()
            with _file_lock(self.root / ".client-control.lock", deadline, cancelled):
                store = SubscriptionStore(self.root)
                record = store.show(alias)
                path = store.config_path(alias)
                if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_DOWNLOAD:
                    raise ValueError()
                raw = path.read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                if not raw or record.get("sha256") != digest:
                    raise CandidateError("The subscription changed; refresh and retry", "subscription-changed")
                return record, raw, digest
        except CandidateError:
            raise
        except (OSError, ValueError, TypeError, SubscriptionError):
            raise CandidateError("The saved subscription is unavailable", "subscription-unavailable") from None

    @staticmethod
    def _selection(record, candidate_ids, exclude_ids):
        requested = [] if candidate_ids is None else candidate_ids
        excluded = [] if exclude_ids is None else exclude_ids
        for values in (requested, excluded):
            if (not isinstance(values, list) or len(values) > MAX_CANDIDATES
                    or any(not isinstance(value, str) or not ID.fullmatch(value) for value in values)
                    or len(values) != len(set(values))):
                raise CandidateError("Choose a valid candidate pool of at most 100 servers", "invalid-pool")
        entries = [candidate_metadata(entry) for entry in record.get("endpoints", [])]
        counts = {}
        for entry in entries:
            counts[entry["id"]] = counts.get(entry["id"], 0) + 1
        if requested and any(counts.get(identifier) != 1 for identifier in requested):
            raise CandidateError("A selected server is missing from this subscription", "invalid-pool")
        chosen = ([entry for identifier in requested for entry in entries if entry["id"] == identifier]
                  if requested else [entry for entry in entries if entry["compatible"] and counts[entry["id"]] == 1])
        chosen = [entry for entry in chosen if entry["id"] not in excluded]
        if not chosen or len(chosen) > MAX_CANDIDATES:
            raise CandidateError("Choose between 1 and 100 compatible candidate servers", "invalid-pool")
        return chosen

    def candidates(self, alias, candidate_ids=None, exclude_ids=None):
        record, _, digest = self._snapshot(alias, time.monotonic() + 5, lambda: False)
        return {"alias": alias, "subscription_sha256": digest,
                "subscription_revision": record_revision(record),
                "candidates": self._selection(record, candidate_ids, exclude_ids)}

    @contextmanager
    def _permit(self, limit, deadline, cancelled):
        descriptors = []
        selected = None
        try:
            for number in range(limit):
                path = self.storage / ("permit-" + str(number + 1) + ".lock")
                descriptor = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
                descriptors.append(descriptor)
                info = os.fstat(descriptor)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
                    raise CandidateError("Candidate lock ownership is invalid", "storage")
                os.fchmod(descriptor, 0o600)
            while selected is None:
                if cancelled():
                    raise CandidateError("Candidate check cancelled", "cancelled")
                if time.monotonic() >= deadline:
                    raise CandidateError("Candidate time budget was reached", "time-budget")
                for descriptor in descriptors:
                    try:
                        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        selected = descriptor
                        break
                    except BlockingIOError:
                        pass
                if selected is None:
                    time.sleep(.05)
            yield
        finally:
            if selected is not None:
                fcntl.flock(selected, fcntl.LOCK_UN)
            for descriptor in descriptors:
                os.close(descriptor)

    @contextmanager
    def _temporary(self):
        with tempfile.TemporaryDirectory(prefix="probe-", dir=self.storage) as value:
            path = Path(value)
            atomic_write(path / "owner.json", json.dumps({"schema": 1, "owner": PROBE_OWNER}).encode())
            yield path

    def cleanup_stale(self):
        """Reap only marked temporary directories when no scanner holds a permit."""
        self._storage()
        held = []
        try:
            for number in (1, 2):
                descriptor = os.open(self.storage / ("permit-" + str(number) + ".lock"),
                                     os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
                held.append(descriptor)
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return
            for path in self.storage.iterdir():
                if not path.name.startswith("probe-") or path.is_symlink() or not path.is_dir():
                    continue
                marker = path / "owner.json"
                try:
                    if (marker.is_symlink() or marker.stat().st_size > 4096
                            or path.stat().st_uid != os.geteuid()
                            or json.loads(marker.read_bytes()) != {"schema": 1, "owner": PROBE_OWNER}):
                        continue
                    shutil.rmtree(path)
                except (OSError, ValueError):
                    continue
        finally:
            for descriptor in held:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
                os.close(descriptor)

    def _parse(self, raw, limit, deadline, cancelled):
        if self.parser is not None:
            return self.parser(raw, str(self.core))
        with self._permit(limit, deadline, cancelled), self._temporary() as temporary:
            atomic_write(temporary / "subscription.txt", raw)
            result = run_capture([str(self.core), "parse", str(temporary / "subscription.txt")],
                                 timeout=max(.1, min(45, deadline - time.monotonic())),
                                 cancelled=cancelled, maximum=4 * 1024 * 1024, cwd=temporary)
            if result["error_code"]:
                raise CandidateError("Subscription candidate preparation did not finish", result["error_code"])
            if result["returncode"]:
                raise CandidateError("Core could not prepare the saved subscription", "parse-failed")
            value = result["stdout"].lstrip()
            for prefix in (b"Convert using singbox\n", b"Convert using clash\n", b"Convert using xray json\n"):
                if value.startswith(prefix):
                    value = value[len(prefix):]
                    break
            try:
                parsed = json.loads(value)
                endpoints_from_config(parsed)
                return parsed
            except (ValueError, UnicodeError, SubscriptionError):
                raise CandidateError("Core could not prepare the saved subscription", "parse-failed") from None

    @staticmethod
    def _owns_listener(process, port):
        if process.poll() is not None:
            return False
        try:
            root = Path("/proc") / str(process.pid)
            owned = set()
            for descriptor in (root / "fd").iterdir():
                try:
                    target = str(descriptor.readlink())
                except OSError:
                    continue
                if target.startswith("socket:[") and target.endswith("]"):
                    owned.add(target[8:-1])
            for line in (root / "net/tcp").read_text().splitlines()[1:]:
                values = line.split()
                if (len(values) >= 10 and values[9] in owned and values[3] == "0A"
                        and values[1] == "0100007F:" + format(port, "04X")):
                    return True
        except (OSError, ValueError):
            pass
        return False

    def _real_probe(self, parsed, entry, settings, samples, deadline, cancelled, progress):
        process = None
        reserve = None
        with self._temporary() as temporary:
            try:
                for _ in range(20):
                    reserve = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    reserve.bind(("127.0.0.1", 0))
                    port = reserve.getsockname()[1]
                    if not 53000 <= port <= 53200:
                        break
                    reserve.close()
                else:
                    raise CandidateError("No temporary probe port is available", "local-port")
                try:
                    prepared = render_proxy(parsed, entry["id"], port)
                    atomic_write(temporary / "core.json", prepared["config"])
                finally:
                    reserve.close()
                if cancelled():
                    raise CandidateError("Candidate check cancelled", "cancelled")
                process = subprocess.Popen(
                    [str(self.core), "srun", "-c", str(temporary / "core.json")],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    cwd=temporary, env=clean_environment(temporary), start_new_session=True,
                )
                startup = min(deadline, time.monotonic() + 8)
                while not self._owns_listener(process, port):
                    if cancelled():
                        raise CandidateError("Candidate check cancelled", "cancelled")
                    if process.poll() is not None:
                        raise CandidateError("Candidate Core exited during startup", "core-start")
                    if time.monotonic() >= startup:
                        raise CandidateError("Candidate Core did not open its local listener", "core-start")
                    time.sleep(.05)
                result = probe_https(port, url=settings["health_url"], timeout=settings["health_timeout"],
                                     samples=samples, cancelled=cancelled, clock=self.clock,
                                     on_sample=progress)
                if process.poll() is not None:
                    result.update(healthy=False, error_code="core-exit")
                return result
            finally:
                if reserve is not None:
                    reserve.close()
                stop_process(process)

    @staticmethod
    def _row(entry, samples, **changes):
        value = {**entry, "state": "queued", "healthy": False, "success_count": 0,
                 "sample_count": 0, "requested_samples": samples, "latency_ms": None,
                 "public_ip": None, "checked_at": None, "error_code": None}
        value.update(changes)
        return value

    def scan(self, alias, candidate_ids=None, exclude_ids=None, *, cancelled=None,
             on_result=None, on_progress=None, samples=3, time_budget=80):
        if type(samples) is not int or not 1 <= samples <= 5 or type(time_budget) not in (int, float) or not .1 <= time_budget <= 80:
            raise CandidateError("Invalid candidate check bounds", "invalid-request")
        deadline = time.monotonic() + time_budget

        def externally_cancelled():
            try:
                return bool(cancelled and cancelled())
            except Exception:
                return True

        def stop():
            return externally_cancelled() or time.monotonic() >= deadline

        record, raw, digest = self._snapshot(alias, deadline, externally_cancelled)
        entries = self._selection(record, candidate_ids, exclude_ids)
        try:
            settings = self.settings_loader(self.root)
            if not isinstance(settings, dict):
                raise ValueError()
        except (OSError, ValueError, TypeError):
            raise CandidateError("Candidate health-check settings are unavailable", "settings") from None
        limit = settings.get("candidate_concurrency", 2)
        if type(limit) is not int or not 1 <= limit <= 2:
            raise CandidateError("Invalid candidate concurrency setting", "settings")
        parsed = None
        preparation_error = None
        try:
            parsed = self._parse(raw, limit, deadline, stop)
            # A pre-metadata registry stays readable. Use the same parsed
            # snapshot already needed for probes, without downloading again,
            # changing the stored subscription, or guessing from server names.
            details = {row["id"]: public_connection_metadata(row)
                       for row in endpoints_from_config(parsed)}
            entries = [{**entry, **details.get(entry["id"], {})} for entry in entries]
        except CandidateError as error:
            preparation_error = error.code
        except SubscriptionError:
            preparation_error = "parse-failed"
        rows = {}

        def check(entry):
            current = self._row(entry, samples)
            try:
                if not entry["compatible"]:
                    raise CandidateError("Unsupported candidate protocol", "unsupported-protocol")
                if preparation_error:
                    raise CandidateError("Candidate preparation failed", preparation_error)
                with self._permit(limit, deadline, stop):
                    current.update(state="checking")
                    if on_progress:
                        on_progress(dict(current))

                    def progress(value):
                        current.update(value, state="checking")
                        if on_progress:
                            on_progress(dict(current))

                    result = (self.probe or self._real_probe)(parsed, entry, settings, samples,
                                                              deadline, stop, progress)
                    current.update(result)
                    current["state"] = "healthy" if result.get("healthy") is True else "failed"
            except (CandidateError, EndpointError, ProbeError) as error:
                code = error.code if isinstance(error, CandidateError) else "unsupported-configuration"
                current.update(error_code=code, healthy=False, state="failed", checked_at=self.clock())
            except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
                current.update(error_code="probe-unavailable", healthy=False, state="failed", checked_at=self.clock())
            if externally_cancelled():
                current.update(healthy=False, error_code="cancelled", state="cancelled")
            elif time.monotonic() >= deadline and current.get("error_code") in ("cancelled", "timeout", "core-start"):
                current.update(healthy=False, error_code="time-budget", state="skipped")
            if current.get("error_code") == "time-budget":
                current["state"] = "skipped"
            if on_result:
                on_result(dict(current))
            return current

        with ThreadPoolExecutor(max_workers=limit, thread_name_prefix="hiddify-candidate") as pool:
            futures = {pool.submit(check, entry): entry for entry in entries}
            for future in as_completed(futures):
                row = future.result()
                rows[row["endpoint_id"]] = row
        results = [rows[entry["id"]] for entry in entries]
        error_code = None
        is_cancelled = externally_cancelled()
        if not is_cancelled:
            try:
                _, _, current_digest = self._snapshot(alias, time.monotonic() + 2, externally_cancelled)
                if current_digest != digest:
                    error_code = "subscription-changed"
            except CandidateError:
                error_code = "subscription-changed"
        ranked = sorted((row for row in results if row.get("healthy") is True
                         and type(row.get("latency_ms")) in (int, float)),
                        key=lambda row: (row["latency_ms"], row["endpoint_id"])) if not error_code and not is_cancelled else []
        return {"alias": alias, "subscription_sha256": digest, "checked_at": self.clock(),
                "cancelled": is_cancelled, "results": results, "ranked": ranked,
                "error_code": error_code}
