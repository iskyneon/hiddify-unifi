"""Continuously reconcile managed engines with actual native UniFi clients.

Native API observation, systemd operations and HTTPS checks happen without the
metadata lock. Per-slot service locks and record generations prevent a late
probe or start from reviving a connection changed by the administrator.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
import math
from pathlib import Path
import signal
import socket
import subprocess
import threading
import time

from .binding import BindingError, query_native_clients_raw
from .connections import (ConnectionError, ConnectionManager, HANDSHAKE_MAX_AGE, bundle, clean_owned,
                          folder, locked, native_match, read_file, read_record, records,
                          sha, slot_number, write_record)
from .subscriptions import atomic_write

DEFAULT_ROOT = Path("/data/hiddify-native")
HEALTH_URL = "https://1.1.1.1/cdn-cgi/trace"
LOCAL_WIREGUARD_ERROR = "local-wireguard-listener"
LOCAL_WIREGUARD_MESSAGE = "Local WireGuard listener is unavailable"


class LocalWireGuardUnavailable(ConnectionError):
    def __init__(self):
        super().__init__(LOCAL_WIREGUARD_MESSAGE)


def process_owns_udp_port(pid: int, port: int, proc_root=Path("/proc")) -> bool:
    """Require a UDP socket in this process's namespace and its own fd table.

    /proc/PID/net/udp lists the entire network namespace, so a port match alone
    could belong to another process. Neither socket addresses nor fd contents
    are returned or logged.
    """
    if type(pid) is not int or pid <= 0 or type(port) is not int or not 1 <= port <= 65535:
        return False
    path = Path(proc_root) / str(pid)
    try:
        owned = set()
        for descriptor in (path / "fd").iterdir():
            try:
                target = str(descriptor.readlink())
            except OSError:
                continue  # A descriptor may close while the directory is read.
            if target.startswith("socket:[") and target.endswith("]") and target[8:-1].isdigit():
                owned.add(target[8:-1])
        if not owned:
            return False
        for table in ("udp", "udp6"):
            try:
                lines = (path / "net" / table).read_text(encoding="ascii").splitlines()
            except FileNotFoundError:
                continue  # IPv6 may be disabled on this kernel.
            for line in lines[1:]:
                fields = line.split()
                if len(fields) >= 10 and fields[9] in owned:
                    if int(fields[1].rsplit(":", 1)[1], 16) == port:
                        return True
    except (OSError, ValueError, IndexError, UnicodeError):
        return False
    return False


def read_native_handshakes(runner=None) -> list[tuple[str, str, int]]:
    """Read public peer identities/timestamps only; never use wg's private dump."""
    try:
        result = (runner or subprocess.run)(["wg", "show", "all", "latest-handshakes"],
                                             capture_output=True, timeout=6, check=False)
        if result.returncode or len(result.stdout) > 2 * 1024 * 1024:
            raise ValueError()
        body = result.stdout.decode("ascii") if isinstance(result.stdout, bytes) else result.stdout
        values = []
        for line in body.splitlines():
            fields = line.split()
            if len(fields) != 3 or not fields[2].isdigit():
                raise ValueError()
            values.append((fields[0], fields[1], int(fields[2])))
        return values
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError) as error:
        raise ConnectionError("Native WireGuard handshake observation is unavailable") from error


def handshake_for(identity: dict, values, now) -> dict:
    if values is None:
        return {"native_handshake": None, "native_handshake_state": "unavailable"}
    matches = [item for item in values if item[1] == identity["bridge_public_key"]]
    if len(matches) > 1:
        return {"native_handshake": None, "native_handshake_state": "ambiguous"}
    if not matches or matches[0][2] == 0:
        return {"native_handshake": None, "native_handshake_state": "pending"}
    timestamp = matches[0][2]
    fresh = type(timestamp) is int and timestamp > 0 and 0 <= now - timestamp <= HANDSHAKE_MAX_AGE
    return {"native_handshake": timestamp, "native_handshake_state": "fresh" if fresh else "stale"}


def connection_state(record, now):
    if not record.get("native_available"):
        return "unavailable", "Native VPN observation is unavailable; the current engine is retained"
    if not record.get("native_verified"):
        return "unbound", "Native VPN Client is missing"
    if not record.get("enabled"):
        return "disabled", ""
    if not record.get("native_enabled"):
        return "connecting", "Waiting for native VPN provisioning"
    if record.get("engine_error") == LOCAL_WIREGUARD_ERROR:
        return "offline", LOCAL_WIREGUARD_MESSAGE
    checked = record.get("health_checked")
    fresh = type(checked) in (float, int) and 0 <= now - checked <= 45
    if record.get("healthy") is not True or not fresh:
        return ("offline", "Remote HTTPS check failed; the connection will be checked again") if fresh else (
            "connecting", "Checking remote HTTPS connectivity")
    handshake = record.get("native_handshake_state")
    if handshake == "ambiguous":
        return "conflict", "More than one native WireGuard interface uses this peer; review the native profiles"
    if handshake == "unavailable":
        return "unavailable", "Native WireGuard handshake could not be observed; remote connectivity is available"
    timestamp = record.get("native_handshake")
    if handshake == "fresh" and type(timestamp) is int and 0 <= now - timestamp <= HANDSHAKE_MAX_AGE:
        return "online", ""
    return "connecting", "Waiting for a fresh native WireGuard handshake; remote connectivity is available"


class SystemRuntime:
    def __init__(self, runner=None, *, proc_root=Path("/proc")):
        self.runner = runner or subprocess.run
        self.proc_root = Path(proc_root)

    @staticmethod
    def unit(slot):
        return "hiddify-unifi-connection@" + str(slot_number(slot)) + ".service"

    def _run(self, argv, timeout=30):
        try:
            return self.runner(argv, capture_output=True, timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            raise ConnectionError("Managed engine control is temporarily unavailable") from error

    def active(self, slot):
        return self._run(["systemctl", "is-active", "--quiet", self.unit(slot)], 8).returncode == 0

    def _main_pid(self, slot):
        result = self._run(["systemctl", "show", "--property=MainPID", "--value", self.unit(slot)], 8)
        try:
            pid = int(result.stdout.strip())
            return pid if result.returncode == 0 and pid > 0 else None
        except (ValueError, TypeError):
            return None

    def ensure_local_listener(self, slot, *, expected_pid=None):
        """Check readiness without starting or restarting a process after health."""
        try:
            pid = self._main_pid(slot)
            ready = (pid is not None and (expected_pid is None or pid == expected_pid)
                     and self.active(slot)
                     and process_owns_udp_port(pid, 53000 + slot, self.proc_root)
                     and self._main_pid(slot) == pid)
        except ConnectionError:
            ready = False
        if not ready:
            raise LocalWireGuardUnavailable()
        return pid

    def start(self, slot):
        if not self.active(slot):
            self._run(["systemctl", "reset-failed", self.unit(slot)], 8)
            if self._run(["systemctl", "start", self.unit(slot)]).returncode:
                raise ConnectionError("The managed Hiddify engine could not start")
        deadline = time.monotonic() + 10
        local_ready = False
        while time.monotonic() < deadline:
            if not self.active(slot):
                raise ConnectionError("The managed Hiddify engine exited during startup")
            pid = self._main_pid(slot)
            local_ready = process_owns_udp_port(pid, 53000 + slot, self.proc_root)
            try:
                with socket.create_connection(("127.0.0.1", 53100 + slot), timeout=.25):
                    if local_ready and self.active(slot) and self._main_pid(slot) == pid:
                        return pid
            except OSError:
                pass
            time.sleep(.2)
        if not local_ready:
            raise LocalWireGuardUnavailable()
        raise ConnectionError("The managed Hiddify engine did not open its local health port")

    def stop(self, slot):
        if self._run(["systemctl", "stop", self.unit(slot)]).returncode:
            raise ConnectionError("The managed Hiddify engine did not stop")

    def probe(self, port):
        if type(port) is not int or not 53101 <= port <= 53104:
            raise ConnectionError("Invalid managed health-check endpoint")
        # Explicit SOCKS and an empty no-proxy list prevent environment proxy
        # exclusions from silently turning a health check into a direct request.
        result = self._run(["curl", "--silent", "--fail", "--connect-timeout", "3", "--max-time", "8",
                            "--proxy", "socks5h://127.0.0.1:" + str(port), "--noproxy", "",
                            "--write-out", "\nhiddify_time=%{time_starttransfer}", HEALTH_URL], 10)
        if result.returncode or len(result.stdout) > 16384:
            return {"healthy": False, "public_ip": None, "latency_ms": None}
        try:
            body = result.stdout.decode() if isinstance(result.stdout, bytes) else result.stdout
            values = dict(line.split("=", 1) for line in body.splitlines() if "=" in line)
            address = ipaddress.ip_address(values["ip"])
            latency = float(values["hiddify_time"]) * 1000
            if not address.is_global or not math.isfinite(latency) or not 0 <= latency <= 10000:
                raise ValueError()
            return {"healthy": True, "public_ip": str(address), "latency_ms": round(latency)}
        except (ValueError, KeyError, TypeError, UnicodeError):
            return {"healthy": False, "public_ip": None, "latency_ms": None}


class ConnectionRuntime:
    def __init__(self, root=DEFAULT_ROOT, *, native_reader=None, handshake_reader=None, runtime=None, clock=None,
                 executor=None):
        self.root = Path(root)
        self.native_reader = native_reader or query_native_clients_raw
        self.handshake_reader = handshake_reader or read_native_handshakes
        self.runtime = runtime or SystemRuntime()
        self.clock = clock or time.time
        self.pool = executor or ThreadPoolExecutor(max_workers=4, thread_name_prefix="hiddify-health")
        self.futures = {}
        self.next_probe = {}
        self.stop_event = threading.Event()

    def _save(self, record, **changes):
        record.update(changes, updated_at=self.clock())
        write_record(self.root, record)

    def _worker(self, snapshot, enabled, delete=False):
        slot = snapshot["slot"]
        with locked(self.root, slot, timeout=35):
            with locked(self.root):
                current = read_record(self.root, slot)
                if current["generation"] != snapshot["generation"] or current["connection_id"] != snapshot["connection_id"]:
                    return {"stale": True}
                if enabled and current.get("native_available") is not True:
                    return {"stale": True}
                identity, _, _ = bundle(self.root, current)
            if not enabled:
                if delete and native_match(identity, self.native_reader()) is not None:
                    return {"waiting": True}
                self.runtime.stop(slot)
                if delete:
                    if native_match(identity, self.native_reader()) is not None:
                        return {"waiting": True}
                    with locked(self.root):
                        current = read_record(self.root, slot)
                        if current["generation"] != snapshot["generation"] or current["connection_id"] != snapshot["connection_id"]:
                            return {"stale": True}
                        transaction = current.get("transaction") or {}
                        if transaction.get("kind") != "delete" or not transaction.get("native_removed"):
                            return {"stale": True}
                        clean_owned(self.root, current)
                    return {"deleted": True}
                return {"stopped": True, "delete": delete}
            pid = self.runtime.start(slot)
            result = self.runtime.probe(snapshot["health_port"])
            self.runtime.ensure_local_listener(slot, expected_pid=pid)
            return result if self.runtime.active(slot) else {"healthy": False, "engine_error": True}

    def _collect(self):
        for slot, (future, generation, connection_id) in list(self.futures.items()):
            if not future.done():
                continue
            del self.futures[slot]
            self.next_probe[slot] = self.clock() + 10
            try:
                result = future.result()
            except LocalWireGuardUnavailable:
                result = {"healthy": False, "engine_error": LOCAL_WIREGUARD_ERROR}
            except Exception:
                result = {"healthy": False, "engine_error": True}
            if result.get("stale"):
                self.next_probe[slot] = 0
                continue
            if result.get("waiting") or result.get("deleted"):
                continue
            with locked(self.root):
                if not folder(self.root, slot).exists():
                    continue
                record = read_record(self.root, slot)
                if record["generation"] != generation or record["connection_id"] != connection_id:
                    self.next_probe[slot] = 0
                    continue
                transaction = record.get("transaction") or {}
                if transaction and transaction.get("kind") != "delete":
                    continue
                if result.get("stopped"):
                    state = "deleting" if transaction.get("kind") == "delete" else "disabled" if record.get("native_verified") else "unbound"
                    self._save(record, state=state, healthy=False, public_ip=None, latency_ms=None)
                    continue
                healthy = result.get("healthy") is True
                record.update(healthy=healthy, health_checked=self.clock(), engine_error=result.get("engine_error"))
                state, message = connection_state(record, self.clock())
                self._save(record, state=state, message=message, healthy=healthy,
                           health_checked=self.clock(), public_ip=result.get("public_ip") if healthy else None,
                           latency_ms=result.get("latency_ms") if healthy else None)

    def _recover_interrupted_transaction(self, record):
        transaction = record.get("transaction") or {}
        creating = transaction.get("kind") == "create" and not transaction.get("post_attempted")
        updating = transaction.get("kind") == "update" and not transaction.get("submitted")
        if not (creating or updating):
            return record
        # A manager process stopped before a native write. Restore the last
        # committed core/selection; a running manager owns the slot service lock.
        if self.clock() - record.get("updated_at", self.clock()) < 120:
            return record
        try:
            with locked(self.root, timeout=0, operation=True), locked(self.root, record["slot"], timeout=0):
                path = folder(self.root, record["slot"])
                if creating:
                    # The durable before-POST marker is still false and no
                    # manager owns the lifecycle lock: no native write began.
                    self.runtime.stop(record["slot"])
                    with locked(self.root):
                        current = read_record(self.root, record["slot"])
                        if current["generation"] != record["generation"] or current["connection_id"] != record["connection_id"]:
                            return current
                        clean_owned(self.root, current)
                    return None
                before = json.loads(read_file(path / "rollback.json", 65536))
                core = read_file(path / "core.previous.json")
                if (before.get("owner") != record["owner"] or before.get("slot") != record["slot"]
                        or before.get("connection_id") != record["connection_id"]
                        or sha(core) != before.get("files", {}).get("core.json")):
                    raise ConnectionError("Interrupted update recovery is unavailable")
                self.runtime.stop(record["slot"])
                with locked(self.root):
                    current = read_record(self.root, record["slot"])
                    if current["generation"] != record["generation"] or current["connection_id"] != record["connection_id"]:
                        return current
                    atomic_write(path / "core.json", core)
                    before["generation"] = current["generation"] + 1
                    self._save(before, transaction=None, state="connecting" if before["enabled"] else "disabled",
                               message="Previous server restored after an interrupted update")
                    for name in ("core.previous.json", "rollback.json"):
                        (path / name).unlink(missing_ok=True)
                    return before
        except (ConnectionError, OSError, ValueError):
            return record

    def tick(self):
        self._collect()
        with locked(self.root):
            snapshots = records(self.root)
        try:
            clients = self.native_reader()
            if not isinstance(clients, list) or any(not isinstance(item, dict) for item in clients):
                raise ValueError()
            available = True
        except Exception:
            clients, available = [], False
        try:
            handshakes = self.handshake_reader() if available else None
        except Exception:
            handshakes = None
        for snapshot in snapshots:
            snapshot = self._recover_interrupted_transaction(snapshot)
            if snapshot is None:
                continue
            slot = snapshot["slot"]
            transaction = snapshot.get("transaction") or {}
            # User transactions own startup/probing until native mutation has
            # been verified. An uncertain POST is never repeated by the daemon.
            if transaction and transaction.get("kind") != "delete":
                continue
            if not available:
                with locked(self.root):
                    current = read_record(self.root, slot)
                    if current["generation"] == snapshot["generation"] and current["connection_id"] == snapshot["connection_id"]:
                        self._save(current, native_available=False, state="unavailable",
                                   message="Native VPN observation is unavailable; the current engine is retained")
                continue
            try:
                identity, _, _ = bundle(self.root, snapshot)
                match = native_match(identity, clients)
            except (BindingError, ConnectionError, OSError, ValueError):
                with locked(self.root):
                    current = read_record(self.root, slot)
                    if current["generation"] == snapshot["generation"] and current["connection_id"] == snapshot["connection_id"]:
                        self._save(current, native_available=True, native_verified=False, state="conflict",
                                   message="Native WireGuard identity does not match; automatic changes are paused")
                continue
            delete = transaction.get("kind") == "delete"
            if delete and (match is not None or not transaction.get("native_removed")):
                continue
            observed = match is not None and match["enabled"] is True
            desired = observed
            pending = snapshot.get("pending_enabled")
            if type(pending) is bool and pending != observed and self.clock() - snapshot.get("pending_since", 0) < 120:
                desired = pending
            with locked(self.root):
                current = read_record(self.root, slot)
                if (current["generation"] != snapshot["generation"] or current["connection_id"] != snapshot["connection_id"]
                        or current.get("transaction") != snapshot.get("transaction")):
                    continue
                if type(pending) is bool and (pending == observed or self.clock() - snapshot.get("pending_since", 0) >= 120):
                    current.pop("pending_enabled", None)
                    current.pop("pending_since", None)
                if (current.get("enabled") != (desired and not delete)
                        or current.get("native_enabled") is not None and current["native_enabled"] != observed
                        or current.get("native_verified") is not None and current["native_verified"] != (match is not None)):
                    current["generation"] += 1
                    current.update(healthy=False, health_checked=None, public_ip=None, latency_ms=None)
                    self.next_probe[slot] = 0
                current.update(enabled=desired and not delete, native_enabled=observed, native_verified=match is not None,
                               native_available=True, **handshake_for(identity, handshakes, self.clock()))
                state, message = ("deleting", "Waiting for native VPN removal") if delete else connection_state(current, self.clock())
                self._save(current, state=state, message=message)
                snapshot = current
            enabled = desired and not delete
            if slot in self.futures:
                continue
            # Disabled/missing states need only stop once; health/start checks
            # repeat independently of the two-second native observation loop.
            if self.clock() < self.next_probe.get(slot, 0) and not delete:
                continue
            future = self.pool.submit(self._worker, snapshot, enabled, delete)
            self.futures[slot] = (future, snapshot["generation"], snapshot["connection_id"])

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.tick()
            except (ConnectionError, OSError, ValueError):
                # Unknown ownership is retained for an administrator; never
                # dump raw config, keys, subprocess stderr or API responses.
                pass
            self.stop_event.wait(2)

    def close(self):
        self.stop_event.set()
        self.pool.shutdown(wait=True, cancel_futures=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args()
    if args.status:
        try:
            print(json.dumps({"mode": "native-connections", "connections": ConnectionManager(args.root, None).list()}))
        except (ConnectionError, OSError, ValueError):
            print(json.dumps({"mode": "native-connections", "error": "Managed connection state could not be verified"}))
            raise SystemExit(1)
        return
    runtime = ConnectionRuntime(args.root)
    signal.signal(signal.SIGTERM, lambda *_: runtime.stop_event.set())
    signal.signal(signal.SIGINT, lambda *_: runtime.stop_event.set())
    try:
        runtime.run()
    finally:
        runtime.close()


if __name__ == "__main__":
    main()
