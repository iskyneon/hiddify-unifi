"""Managed connections with stable native WireGuard identities.

Only this module mutates native VPN Client records. Policies belong to UniFi;
creating, stopping or deleting a connection never rewrites a traffic route.
Remote requests and health checks run outside the short metadata lock.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import threading
import time

from .binding import BindingError, query_native_clients_raw, verify_native_binding
from .engine import slot_spec
from .subscriptions import atomic_write, check_alias
from .unifi_api import valid_object_id

OWNER = "hiddify-unifi-managed-connection"
CAPACITY = 4
HANDSHAKE_MAX_AGE = 180
FILES = frozenset({"connection.json", "identity.json", "native-client.conf", "core.json",
                   "core.previous.json", "rollback.json"})


class ConnectionError(ValueError):
    """An operator-safe error; never include native responses or endpoint secrets."""


class _UnsafeSlotEntryError(ConnectionError):
    """Unexpected contents must not be discarded or treated as owned."""


def sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def slot_number(value) -> int:
    if type(value) is not int or not 1 <= value <= CAPACITY:
        raise ConnectionError("Select a managed connection in slots 1-4")
    return value


def selection(name, alias, endpoint_id, enabled):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64 or any(ord(c) < 32 for c in name):
        raise ConnectionError("Enter a connection name of up to 64 characters")
    if type(enabled) is not bool:
        raise ConnectionError("Connection enabled state must be a boolean")
    try:
        check_alias(alias)
    except (ValueError, TypeError) as error:
        raise ConnectionError("Select a saved subscription") from error
    if not isinstance(endpoint_id, str) or not re.fullmatch(r"[a-f0-9]{16}", endpoint_id):
        raise ConnectionError("Select a server from the saved subscription")
    return name.strip(), alias, endpoint_id, enabled


def selection_options(mode="manual", candidate_ids=None):
    candidates = [] if candidate_ids is None else candidate_ids
    if (mode not in ("manual", "automatic") or not isinstance(candidates, list)
            or len(candidates) > 100 or any(not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{16}", value)
                                          for value in candidates)
            or len(set(candidates)) != len(candidates)):
        raise ConnectionError("Select manual or automatic mode and at most 100 unique server candidates")
    return mode, list(candidates)


@contextmanager
def locked(root: Path, slot: int | None = None, timeout: float = 10, *, operation=False):
    root = Path(root)
    if root.is_symlink():
        raise ConnectionError("Connection storage is not a private directory")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / (".connection-operation.lock" if operation else ".connections.lock" if slot is None
                   else ".connection-" + str(slot_number(slot)) + ".lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.fchmod(fd, 0o600)
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ConnectionError("Another connection operation is running; refresh before retrying")
                time.sleep(.05)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def folder(root: Path, slot: int) -> Path:
    path = Path(root) / "managed" / str(slot_number(slot))
    if path.parent.is_symlink() or path.is_symlink():
        raise ConnectionError("Managed connection storage has unrecognized ownership")
    return path


def read_file(path: Path, maximum: int = 2 * 1024 * 1024) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
        raise ConnectionError("Managed connection file is missing or has unrecognized ownership")
    return path.read_bytes()


def _allowed_slot_entry(path: Path) -> bool:
    """Recognize only private, uncommitted mkstemp files left by atomic_write.

    A power loss can bypass its finally block. The contents are never read,
    promoted, or used to establish identity. All committed files must still
    pass the existing ownership and bundle integrity checks. Retain the
    temporary files for inspection; do not silently delete unknown data.
    """
    if path.name in FILES:
        return not path.is_symlink() and path.is_file()
    if not re.fullmatch(r"\.pending-[a-z0-9_]{8}", path.name):
        return False
    info = path.lstat()
    return (stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_uid == os.geteuid() and info.st_nlink == 1)


def read_record(root: Path, slot: int) -> dict:
    path = folder(root, slot)
    try:
        value = json.loads(read_file(path / "connection.json", 65536))
        if (not isinstance(value, dict) or value.get("schema") != 1 or value.get("owner") != OWNER
                or value.get("slot") != slot or type(value.get("generation")) is not int
                or not isinstance(value.get("connection_id"), str) or not re.fullmatch(r"[a-f0-9]{32}", value["connection_id"])
                or value["generation"] < 1 or type(value.get("enabled")) is not bool
                or value.get("network_id") and not valid_object_id(value["network_id"])):
            raise ValueError()
        if any(not _allowed_slot_entry(entry) for entry in path.iterdir()):
            raise _UnsafeSlotEntryError("Managed connection ownership record is invalid: unexpected or unsafe slot entry")
        transaction = value.get("transaction")
        if transaction is not None and not isinstance(transaction, dict):
            raise ValueError()
        preparing = (isinstance(transaction, dict) and transaction.get("kind") == "create"
                     and transaction.get("post_attempted") is False and not value.get("network_id"))
        hashes = value.get("files")
        if hashes is None:
            if not preparing:
                raise ValueError()
        elif (not isinstance(hashes, dict) or set(hashes) != {"identity.json", "native-client.conf", "core.json"}
              or any(not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest) for digest in hashes.values())
              or value.get("health_port") != 53100 + slot):
            raise ValueError()
        selection(value.get("name"), value.get("alias"), value.get("endpoint_id"), value["enabled"])
        selection_options(value.get("selection_mode", "manual"), value.get("candidate_ids", []))
        return value
    except _UnsafeSlotEntryError:
        raise
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise ConnectionError("Managed connection ownership record is invalid") from error


def write_record(root: Path, record: dict):
    path = folder(root, record["slot"]) / "connection.json"
    if path.is_symlink():
        raise ConnectionError("Managed connection ownership record is symlinked")
    atomic_write(path, (json.dumps(record, sort_keys=True) + "\n").encode())


def records(root: Path, *, strict=False, errors=None) -> list[dict]:
    managed = Path(root) / "managed"
    if managed.is_symlink():
        raise ConnectionError("Managed connection storage is symlinked")
    result = []
    for slot in range(1, 5):
        try:
            if folder(root, slot).exists():
                result.append(read_record(root, slot))
        except (ConnectionError, OSError) as error:
            if strict:
                raise
            if errors is not None:
                errors[slot] = error
    return result


def bundle(root: Path, record: dict) -> tuple[dict, str, bytes]:
    path = folder(root, record["slot"])
    raw = {name: read_file(path / name) for name in ("identity.json", "native-client.conf", "core.json")}
    if any(sha(data) != record.get("files", {}).get(name) for name, data in raw.items()):
        raise ConnectionError("Managed connection configuration integrity check failed")
    from .endpoint import validate_identity
    identity = validate_identity(json.loads(raw["identity.json"]), record["slot"])
    native = raw["native-client.conf"].decode()
    expected = binding_identity(identity)
    if config_identity(native) != (expected["private_key"], expected["client_ip"], expected["bridge_public"],
                                   expected["endpoint"] + ":" + str(expected["port"])):
        raise ConnectionError("Managed WireGuard client identity is inconsistent")
    return identity, native, raw["core.json"]


def binding_identity(identity: dict) -> dict:
    spec = slot_spec(identity["slot"])
    return {"slot": identity["slot"], "private_key": identity["client_private_key"],
            "bridge_public": identity["bridge_public_key"], "endpoint": "127.0.0.1",
            "port": spec["bridge_port"], "client_ip": spec["client_ip"] + "/32"}


def config_identity(config: object) -> tuple | None:
    if not isinstance(config, str) or not 1 <= len(config) <= 65536:
        return None
    sections, current = {}, None
    for raw in config.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("["):
            if line not in ("[Interface]", "[Peer]") or line in sections:
                return None
            current, sections[line] = line, {}
        elif current is None or "=" not in line:
            return None
        else:
            key, value = (part.strip() for part in line.split("=", 1))
            if key in sections[current]:
                return None
            sections[current][key] = value
    interface, peer = sections.get("[Interface]", {}), sections.get("[Peer]", {})
    if peer.get("AllowedIPs") != "0.0.0.0/0":
        return None
    values = (interface.get("PrivateKey"), interface.get("Address"), peer.get("PublicKey"), peer.get("Endpoint"))
    return values if all(isinstance(value, str) and value for value in values) else None


def native_match(identity: dict, clients: list) -> dict | None:
    proof = verify_native_binding(binding_identity(identity), clients)
    if not proof["verified"]:
        return None
    matches = [item for item in clients if item.get("privateKey") == identity["client_private_key"]]
    if len(matches) != 1 or type(matches[0].get("enabled")) is not bool:
        raise ConnectionError("Native VPN state has an unsupported enabled value")
    return matches[0]


def profile_for(record: dict, native: str, networks: list) -> dict | None:
    expected = config_identity(native)
    own = [n for n in networks if n.get("purpose") == "vpn-client"
           and n.get("vpn_type") == "wireguard-client"
           and config_identity(n.get("wireguard_client_configuration_file")) == expected]
    if expected is None or len(own) > 1:
        raise ConnectionError("Native VPN ownership is ambiguous; no profile was changed")
    saved = record.get("network_id")
    by_id = [n for n in networks if n.get("_id") == saved] if saved else []
    if saved and (len(by_id) > 1 or by_id and (not own or own[0] is not by_id[0])):
        raise ConnectionError("Native VPN identity changed; no profile was changed")
    if saved and own and own[0].get("_id") != saved:
        raise ConnectionError("Native VPN identity moved to another profile; review it in UniFi")
    if own and (not valid_object_id(own[0].get("_id")) or type(own[0].get("enabled")) is not bool):
        raise ConnectionError("Native VPN profile response is unsupported")
    return own[0] if own else None


def fresh_native_handshake(record, now):
    timestamp = record.get("native_handshake")
    after = record.get("native_handshake_after", 0)
    return (record.get("native_handshake_state") == "fresh" and type(timestamp) is int
            and timestamp > 0 and 0 <= now - timestamp <= HANDSHAKE_MAX_AGE
            and type(after) is int and 0 <= after <= timestamp)


def public(record: dict, policies: list | None = None, now=None) -> dict:
    keys = ("slot", "connection_id", "name", "alias", "endpoint_id", "endpoint_name", "protocol", "network_id", "enabled",
            "state", "message", "public_ip", "latency_ms", "health_checked", "native_verified",
            "native_enabled", "native_available", "native_handshake", "native_handshake_state")
    result = {**{key: record.get(key) for key in keys}, "policies": policies or [], "activation_supported": True}
    result.update(selection_mode=record.get("selection_mode", "manual"), candidate_ids=record.get("candidate_ids", []),
                  health_failures=record.get("health_failures", 0), failover_state=record.get("failover_state", "idle"),
                  last_switch_at=record.get("last_switch_at"), failover_retry_at=record.get("failover_retry_at"),
                  failover_active=record.get("failover_active") is True)
    now = time.time() if now is None else now
    checked = record.get("health_checked")
    maximum_age = record.get("health_valid_for", 45)
    maximum_age = maximum_age if type(maximum_age) is int and 45 <= maximum_age <= 180 else 45
    fresh = type(checked) in (float, int) and 0 <= now - checked <= maximum_age
    local_tunnel = fresh_native_handshake(record, now)
    verified = all(record.get(key) is True for key in ("healthy", "native_available", "native_verified", "native_enabled", "enabled"))
    if result["state"] == "online" and not (fresh and verified and local_tunnel):
        result.update(state="unavailable", message="Connection health has not been verified recently")
    if not fresh:
        result.update(public_ip=None, latency_ms=None)
    return result


def clean_owned(root: Path, record: dict):
    current = read_record(root, record["slot"])
    if current["generation"] != record["generation"] or current["connection_id"] != record["connection_id"]:
        raise ConnectionError("Connection changed while completing the operation")
    shutil.rmtree(folder(root, record["slot"]))


class ConnectionManager:
    def __init__(self, root: Path | str, api, *, renderer=None, runtime=None, native_reader=None,
                 clock=None, scanner=None):
        self.root, self.api = Path(root), api
        if renderer is None:
            from .endpoint import prepare
            renderer = prepare
        if runtime is None:
            from .connection_runtime import SystemRuntime
            runtime = SystemRuntime(root=self.root)
        self.renderer, self.runtime = renderer, runtime
        self.native_reader = native_reader or query_native_clients_raw
        self.clock = clock or time.time
        self.scanner = scanner

    def _verify_scan(self, alias, digest):
        from .subscriptions import SubscriptionStore
        try:
            if (not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
                    or sha(SubscriptionStore(self.root).config_path(alias).read_bytes()) != digest):
                raise ValueError()
        except (OSError, ValueError) as error:
            raise ConnectionError("The subscription changed during server selection; try again") from error

    @staticmethod
    def _cancelled(cancelled):
        if cancelled and cancelled():
            raise ConnectionError("Connection operation was cancelled before applying changes")

    @classmethod
    def _before_commit(cls, cancelled, before_commit):
        cls._cancelled(cancelled)
        if before_commit is not None:
            before_commit()

    def choose_candidate(self, alias, candidate_ids, *, exclude_ids=None, cancelled=None,
                         on_progress=None):
        if cancelled and cancelled():
            raise ConnectionError("Automatic server selection was cancelled")
        if self.scanner is None:
            from .candidates import CandidateScanner
            self.scanner = CandidateScanner(self.root)
        try:
            from .settings import load
            measured_settings = load(self.root)
            measured, progress_lock = {}, threading.Lock()

            def progress(row, completed=False):
                if on_progress is None:
                    return
                with progress_lock:
                    if completed and isinstance(row, dict) and isinstance(row.get("endpoint_id"), str):
                        measured[row["endpoint_id"]] = row.get("healthy") is True
                    on_progress({"phase": "selecting", "tested": len(measured),
                                 "total": len(candidate_ids or []), "healthy": sum(measured.values()),
                                 "message": "Checking candidate servers"})

            progress({})
            result = self.scanner.scan(alias, candidate_ids, exclude_ids or [], cancelled=cancelled,
                                       samples=3, time_budget=80,
                                       **({"on_progress": progress,
                                           "on_result": lambda row: progress(row, True)} if on_progress else {}))
            if load(self.root) != measured_settings:
                raise ConnectionError("Health settings changed during server selection; try again")
            if result.get("cancelled") or cancelled and cancelled():
                raise ConnectionError("Automatic server selection was cancelled")
            excluded = set(exclude_ids or [])
            ranked = [row for row in result.get("ranked", []) if row.get("healthy") is True
                      and isinstance(row.get("endpoint_id"), str) and re.fullmatch(r"[a-f0-9]{16}", row["endpoint_id"])
                      and row["endpoint_id"] not in excluded
                      and (not candidate_ids or row["endpoint_id"] in candidate_ids)]
            if not ranked:
                raise ConnectionError("No healthy server was found in the selected candidates")
            self._verify_scan(alias, result.get("subscription_sha256"))
            return ranked[0]["endpoint_id"], result["subscription_sha256"]
        except ConnectionError:
            raise
        except Exception as error:
            raise ConnectionError("Automatic server selection could not be completed") from error

    def _selection_cancelled(self, snapshot):
        try:
            with locked(self.root):
                self._current(snapshot)
            return False
        except (ConnectionError, OSError):
            return True

    def _inventory(self):
        if self.api is None:
            raise ConnectionError("An authenticated UniFi administrator session is required")
        try:
            networks = self.api.networks()
            if not isinstance(networks, list) or any(not isinstance(n, dict) for n in networks):
                raise ValueError()
            return networks
        except Exception as error:
            raise ConnectionError("UniFi network inventory is unavailable; no duplicate profile will be created") from error

    @staticmethod
    def _capacity(networks, enabled, own_id=None):
        if enabled and sum(n.get("purpose") == "vpn-client" and n.get("enabled") is True
                           and (own_id is None or n.get("_id") != own_id) for n in networks) >= CAPACITY:
            raise ConnectionError("The supported limit is four active UniFi VPN Clients; disable an unused connection first")

    def _save(self, record, **changes):
        record.update(changes, updated_at=self.clock())
        write_record(self.root, record)

    def _current(self, record):
        current = read_record(self.root, record["slot"])
        if current["generation"] != record["generation"] or current["connection_id"] != record["connection_id"]:
            raise ConnectionError("Connection changed while the operation was running")
        return current

    def _store_bundle(self, record, prepared):
        path = folder(self.root, record["slot"])
        payloads = {"core.json": prepared["config"], "native-client.conf": prepared["native_config"].encode(),
                    "identity.json": (json.dumps(prepared["identity"], sort_keys=True) + "\n").encode()}
        for name, data in payloads.items():
            if not isinstance(data, bytes) or (path / name).is_symlink():
                raise ConnectionError("Invalid managed endpoint output")
            atomic_write(path / name, data)
        metadata = prepared["metadata"]
        record.update(files={name: sha(data) for name, data in payloads.items()},
                      endpoint_name=str(metadata.get("name", ""))[:128], protocol=str(metadata.get("protocol", ""))[:32],
                      health_port=prepared["health_port"])
        self._save(record)

    def _probe(self, record, restart=False):
        with locked(self.root, record["slot"], timeout=35):
            with locked(self.root):
                self._current(record)
            if restart:
                self.runtime.stop(record["slot"])
            pid = self.runtime.start(record["slot"])
            engine = self._started(record, pid, restarted=restart)
            result = self.runtime.probe(record["health_port"])
            self.runtime.ensure_local_listener(record["slot"], expected_pid=pid)
            if result.get("healthy") is not True or not self.runtime.active(record["slot"]):
                raise ConnectionError("The selected server did not pass the remote HTTPS connectivity check")
            return {**result, **engine}

    def _started(self, record, pid, *, restarted=False):
        """Publish the new process barrier before waiting for a slow probe."""
        engine = self.runtime.engine_state(record["slot"], expected_pid=pid)
        token = engine.get("engine_start")
        if (type(engine.get("engine_pid")) is not int or engine["engine_pid"] <= 0
                or not isinstance(token, str) or not 1 <= len(token) <= 160):
            raise ConnectionError("Managed engine process could not be verified")
        started = engine.get("engine_started_at")
        now = self.clock()
        if type(started) not in (int, float) or not math.isfinite(started) or not 0 <= started <= now:
            started = now
        with locked(self.root):
            current = self._current(record)
            if restarted or current.get("engine_start") != token:
                current.update(native_handshake_after=math.floor(started), native_handshake=None,
                               native_handshake_state="pending", state="connecting",
                               message="Waiting for a fresh native WireGuard handshake")
            current.update(engine_pid=engine["engine_pid"], engine_start=token)
            self._save(current)
            record.update(current)
        return {"engine_start": token, "engine_pid": engine["engine_pid"]}

    def _health(self, record, result):
        record.update(public_ip=result.get("public_ip"), latency_ms=result.get("latency_ms"),
                      health_checked=self.clock(), healthy=result.get("healthy") is True,
                      engine_error=None, health_failures=0)

    def _selection_event(self, record):
        try:
            from .telemetry import event
            event(self.root, record, "selection", "An automatic server candidate was selected and checked", now=self.clock())
        except Exception:
            pass  # Valid VPN operations must not depend on telemetry storage.

    def _finish(self, record, profile):
        if record.get("cancel_requested"):
            self._save(record, network_id=profile["_id"], enabled=False, state="deleting",
                       transaction={"kind": "cancel", "submitted": False},
                       message="Native creation is now identified. Delete again to finish the requested removal")
            return
        record.update(network_id=profile["_id"], enabled=profile["enabled"], transaction=None,
                      pending_enabled=profile["enabled"], pending_since=self.clock(),
                      state="connecting" if profile["enabled"] else "disabled", message="Waiting for native VPN provisioning" if profile["enabled"] else "")
        self._save(record)
        for name in ("core.previous.json", "rollback.json"):
            (folder(self.root, record["slot"]) / name).unlink(missing_ok=True)

    def _reconcile(self, record, networks):
        _, native, _ = bundle(self.root, record)
        profile = profile_for(record, native, networks)
        transaction = record.get("transaction") or {}
        kind = transaction.get("kind")
        with locked(self.root):
            current = self._current(record)
            if kind == "create" and transaction.get("post_attempted") and profile:
                self._finish(current, profile)
            elif kind in ("update", "toggle") and transaction.get("submitted") and profile:
                if profile.get("name") == current["name"] and profile["enabled"] == current["enabled"]:
                    self._finish(current, profile)
            elif kind == "delete" and transaction.get("submitted") and profile is None:
                transaction = {**transaction, "native_removed": True}
                self._save(current, transaction=transaction)
            record = current
        return record, profile

    def list(self) -> list[dict]:
        with locked(self.root):
            errors = {}
            values = records(self.root, errors=errors)
            invalid = []
            valid_slots = {r["slot"] for r in values}
            for slot in range(1, 5):
                path = self.root / "managed" / str(slot)
                if slot not in valid_slots and (path.exists() or path.is_symlink()):
                    message = "Managed ownership record is invalid; files were retained"
                    if isinstance(errors.get(slot), _UnsafeSlotEntryError):
                        message = "Managed ownership record is invalid: unexpected or unsafe slot entry; files were retained"
                    invalid.append({"slot": slot, "name": "Connection " + str(slot), "state": "conflict", "enabled": False,
                                    "message": message, "policies": [],
                                    "activation_supported": False})
        networks = routes = None
        if self.api is not None:
            try:
                networks = self._inventory()
                routes = self.api.routes()
                if not isinstance(routes, list) or any(not isinstance(r, dict) for r in routes):
                    routes = None
            except Exception:
                pass
        result = []
        for record in values:
            profile = None
            if networks is not None and record.get("files"):
                try:
                    record, profile = self._reconcile(record, networks)
                except (ConnectionError, BindingError, ValueError, OSError):
                    record = {**record, "state": "conflict", "message": "Native profile or managed configuration ownership could not be verified"}
            policy_list = [{"id": r.get("_id"), "name": str(r.get("description") or r.get("name") or "Policy")[:128],
                            "enabled": r.get("enabled") is True, "kill_switch_enabled": r.get("kill_switch_enabled") is True}
                           for r in routes or [] if record.get("network_id") and r.get("network_id") == record["network_id"]]
            row = public(record, policy_list, self.clock())
            if self.api is not None and networks is None:
                row.update(state="unavailable", message="UniFi inventory is temporarily unavailable; the current engine is retained")
            elif profile and not record.get("transaction"):
                row["name"], row["enabled"] = profile.get("name", row["name"]), profile["enabled"]
                # The exact owned profile exists, but UDAPI may briefly omit
                # its peer while applying an accepted Connect operation.
                pending_since = record.get("pending_since")
                if (row["state"] == "unbound" and profile["enabled"] is True
                        and record.get("pending_enabled") is True
                        and type(pending_since) in (int, float)
                        and 0 <= self.clock() - pending_since < 120):
                    row.update(state="connecting", message="Waiting for native VPN provisioning",
                               public_ip=None, latency_ms=None)
            if routes is None and self.api is not None:
                row["policies_available"] = False
            result.append(row)
        return sorted(result + invalid, key=lambda row: row["slot"])

    def status(self, slot: int) -> dict:
        slot_number(slot)
        result = next((r for r in self.list() if r["slot"] == slot), None)
        if result is None:
            raise ConnectionError("Managed connection was not found")
        return result

    def create(self, name, alias, endpoint_id, enabled=True, *, selection_mode="manual", candidate_ids=None,
               expected_generation=None, cancelled=None, on_progress=None, before_commit=None) -> dict:
        if expected_generation is not None:
            raise ConnectionError("A new connection cannot have an existing generation")
        self._cancelled(cancelled)
        selection_mode, candidate_ids = selection_options(selection_mode, candidate_ids)
        scan_digest = None
        if selection_mode == "automatic" and enabled is True:
            selection(name, alias, endpoint_id or "0" * 16, enabled)
            self._capacity(self._inventory(), enabled)
            endpoint_id, scan_digest = self.choose_candidate(alias, candidate_ids, cancelled=cancelled,
                                                            on_progress=on_progress)
        with locked(self.root, timeout=0, operation=True):
            return self._create(name, alias, endpoint_id, enabled, selection_mode, candidate_ids, scan_digest,
                                cancelled=cancelled, before_commit=before_commit)

    def _create(self, name, alias, endpoint_id, enabled=True, selection_mode="manual", candidate_ids=None,
                scan_digest=None, *, cancelled=None, before_commit=None) -> dict:
        selection_mode, candidate_ids = selection_options(selection_mode, candidate_ids)
        name, alias, endpoint_id, enabled = selection(name, alias, endpoint_id, enabled)
        networks = self._inventory()
        self._capacity(networks, enabled)
        if selection_mode == "automatic" and enabled:
            self._verify_scan(alias, scan_digest)
        elif selection_mode == "automatic" and candidate_ids and endpoint_id not in candidate_ids:
            raise ConnectionError("The initial server must belong to the selected candidates")
        try:
            clients = self.native_reader()
            from .native import summarize_clients
            occupied = set(summarize_clients(clients)["loopback_ports"])
        except Exception as error:
            raise ConnectionError("Native VPN inventory is unavailable; no connection was created") from error
        for network in networks:
            identity = config_identity(network.get("wireguard_client_configuration_file"))
            if identity:
                match = re.fullmatch(r"127\.0\.0\.1:(\d+)", identity[3])
                if match:
                    occupied.add(int(match[1]))
        with locked(self.root):
            existing = records(self.root)
            unresolved = [r for r in existing if (r.get("transaction") or {}).get("kind") == "create"]
            if unresolved:
                raise ConnectionError("A connection creation is incomplete; refresh and resolve it before creating another")
            self._capacity(networks, enabled)
            slot = next((s for s in range(1, 5) if not folder(self.root, s).exists()
                         and not (self.root / "connections" / str(s)).exists()
                         and not (self.root / "connections" / str(s)).is_symlink()
                         and slot_spec(s)["bridge_port"] not in occupied), None)
            if slot is None:
                raise ConnectionError("No free managed connection slot; existing or legacy profiles are reserved")
            self._before_commit(cancelled, before_commit)
            record = {"schema": 1, "owner": OWNER, "slot": slot, "generation": 1, "name": name,
                      "connection_id": secrets.token_hex(16),
                      "alias": alias, "endpoint_id": endpoint_id, "enabled": enabled, "network_id": "",
                      "selection_mode": selection_mode, "candidate_ids": candidate_ids,
                      "auto_connect_pending": selection_mode == "automatic" and not enabled,
                      "failover_state": "idle", "health_failures": 0, "failover_active": False,
                      "state": "creating", "message": "Checking the selected server", "created_at": self.clock(),
                      "transaction": {"kind": "create", "post_attempted": False}}
            self._save(record)
        try:
            prepared = self.renderer(self.root, slot, alias, endpoint_id)
            if scan_digest:
                self._verify_scan(alias, scan_digest)
            with locked(self.root):
                self._current(record)
                self._store_bundle(record, prepared)
            health = self._probe(record, restart=True) if enabled or selection_mode == "manual" else None
            if not enabled:
                with locked(self.root, slot, timeout=35):
                    self.runtime.stop(slot)
            # Rendering and the connectivity check can take time. Recheck the
            # shared native capacity and endpoint reservation before POST.
            latest = self._inventory()
            self._capacity(latest, enabled)
            from .native import summarize_clients
            if slot_spec(slot)["bridge_port"] in summarize_clients(self.native_reader())["loopback_ports"]:
                raise ConnectionError("The native bridge endpoint was reserved by another profile")
            with locked(self.root):
                self._current(record)
                if health is not None:
                    self._health(record, health)
                else:
                    record.update(healthy=None, health_checked=None, public_ip=None, latency_ms=None)
                self._save(record, transaction={"kind": "create", "post_attempted": True},
                           message="Creating the native UniFi VPN Client")
        except Exception as error:
            try:
                with locked(self.root, slot, timeout=35):
                    self.runtime.stop(slot)
                with locked(self.root):
                    clean_owned(self.root, record)
            except Exception:
                with locked(self.root):
                    current = self._current(record)
                    self._save(current, state="offline", message="Server preparation failed; review or delete this connection")
            raise ConnectionError("Server preparation failed; no native VPN Client was created") from error
        payload = {"name": name, "enabled": enabled, "purpose": "vpn-client", "vpn_type": "wireguard-client",
                   "wireguard_client_mode": "file", "wireguard_client_configuration_file": prepared["native_config"],
                   "wireguard_client_configuration_filename": "hiddify-unifi-" + str(slot) + ".conf",
                   "interface_mtu_enabled": True, "interface_mtu": 1280, "mss_clamp": "auto", "mss_clamp_ipv6": "auto"}
        rejected = False
        try:
            self.api.create_managed_network(payload)
        except Exception as error:
            rejected = getattr(error, "request_rejected", False) is True
            # Other failures may mean the response was lost after commit.
        verified_absent = False
        try:
            record, profile = self._reconcile(record, self._inventory())
            if profile is not None:
                if selection_mode == "automatic" and enabled:
                    self._selection_event(record)
                return public(record, now=self.clock())
            verified_absent = True
        except Exception:
            pass
        if rejected and verified_absent:
            try:
                with locked(self.root, slot, timeout=35):
                    self.runtime.stop(slot)
                with locked(self.root):
                    clean_owned(self.root, record)
            except Exception:
                with locked(self.root):
                    current = self._current(record)
                    self._save(current, transaction={"kind": "create", "post_attempted": False},
                               state="offline", message="UniFi rejected creation; local engine cleanup is pending")
            raise ConnectionError("UniFi rejected connection creation; no matching native profile was created")
        with locked(self.root):
            current = self._current(record)
            self._save(current, state="unavailable", message="Native creation could not be verified. Refresh; the request will not be repeated automatically")
        raise ConnectionError("Native creation could not be verified; refresh the connection before retrying")

    def _ready(self, slot):
        with locked(self.root):
            record = read_record(self.root, slot_number(slot))
        if record.get("transaction"):
            record, _ = self._reconcile(record, self._inventory()) if record.get("files") else (record, None)
        if record.get("transaction"):
            raise ConnectionError("A connection operation is incomplete; refresh or delete it before editing")
        identity, native, core = bundle(self.root, record)
        profile = profile_for(record, native, self._inventory())
        if profile is None:
            raise ConnectionError("The native VPN Client is missing; no replacement profile will be created automatically")
        return record, identity, native, core, profile

    def _expected(self, slot, expected_id, expected_generation=None):
        if expected_id is None and expected_generation is None:
            return
        with locked(self.root):
            record = read_record(self.root, slot_number(slot))
            if expected_id is not None and (not isinstance(expected_id, str) or record["connection_id"] != expected_id):
                raise ConnectionError("This connection was replaced; refresh before applying changes")
            if expected_generation is not None and (type(expected_generation) is not int
                                                    or record["generation"] != expected_generation):
                raise ConnectionError("Connection settings changed while the operation was waiting")

    def update(self, slot, name, alias, endpoint_id, enabled, *, expected_id=None,
               selection_mode=None, candidate_ids=None, expected_generation=None,
               cancelled=None, on_progress=None, before_commit=None) -> dict:
        return self._perform_update(slot, name, alias, endpoint_id, enabled, expected_id=expected_id,
                                    selection_mode=selection_mode, candidate_ids=candidate_ids,
                                    expected_generation=expected_generation, cancelled=cancelled,
                                    on_progress=on_progress, before_commit=before_commit)

    def _perform_update(self, slot, name, alias, endpoint_id, enabled, *, expected_id=None,
                        selection_mode=None, candidate_ids=None, force_selection=False,
                        expected_generation=None, cancelled=None, on_progress=None, before_commit=None):
        self._cancelled(cancelled)
        scan = None
        with locked(self.root):
            snapshot = read_record(self.root, slot_number(slot))
        if expected_id is not None and snapshot["connection_id"] != expected_id:
            raise ConnectionError("This connection was replaced; refresh before applying changes")
        if expected_generation is not None and (type(expected_generation) is not int
                                                or snapshot["generation"] != expected_generation):
            raise ConnectionError("Connection settings changed while the operation was waiting")
        mode, candidates = selection_options(snapshot.get("selection_mode", "manual") if selection_mode is None else selection_mode,
                                              snapshot.get("candidate_ids", []) if candidate_ids is None else candidate_ids)
        if mode == "automatic" and enabled is True:
            selection(name, alias, endpoint_id or snapshot["endpoint_id"], enabled)
            if snapshot.get("transaction"):
                raise ConnectionError("A connection operation is incomplete; refresh before editing")
            _, native, _ = bundle(self.root, snapshot)
            profile = profile_for(snapshot, native, self._inventory())
            if profile is None:
                raise ConnectionError("The native VPN Client is missing")
            selecting = (force_selection or not profile["enabled"]
                         or snapshot.get("selection_mode", "manual") != "automatic"
                         or alias != snapshot["alias"] or candidates != snapshot.get("candidate_ids", []))
            if selecting:
                endpoint_id, digest = self.choose_candidate(alias, candidates,
                    cancelled=lambda: bool(cancelled and cancelled()) or self._selection_cancelled(snapshot),
                    on_progress=on_progress)
                scan = {"digest": digest, "snapshot": snapshot, "profile": profile}
                if force_selection:
                    name = profile.get("name", name)
        with locked(self.root, timeout=0, operation=True):
            self._cancelled(cancelled)
            self._expected(slot, expected_id, expected_generation)
            if scan:
                with locked(self.root):
                    self._current(scan["snapshot"])
            return self._update(slot, name, alias, endpoint_id, enabled, mode, candidates, scan,
                                expected_generation=expected_generation, cancelled=cancelled,
                                before_commit=before_commit)

    def _update(self, slot, name, alias, endpoint_id, enabled, selection_mode=None, candidate_ids=None,
                scan=None, *, expected_generation=None, cancelled=None, before_commit=None) -> dict:
        record, identity, native, core, profile = self._ready(slot)
        if expected_generation is not None and record["generation"] != expected_generation:
            raise ConnectionError("Connection settings changed while the operation was waiting")
        selection_mode, candidate_ids = selection_options(
            record.get("selection_mode", "manual") if selection_mode is None else selection_mode,
            record.get("candidate_ids", []) if candidate_ids is None else candidate_ids)
        if selection_mode == "automatic" and not endpoint_id:
            endpoint_id = record["endpoint_id"]
        name, alias, endpoint_id, enabled = selection(name, alias, endpoint_id, enabled)
        self._capacity(self._inventory(), enabled, profile["_id"])
        scan_digest = scan["digest"] if scan else None
        selecting = scan is not None
        if scan and any(profile.get(key) != scan["profile"].get(key) for key in ("_id", "name", "enabled")):
            raise ConnectionError("The native connection changed during server selection; refresh before retrying")
        if selection_mode == "automatic" and candidate_ids and endpoint_id not in candidate_ids:
            raise ConnectionError("The current server must belong to the selected candidates")
        changed = (alias, endpoint_id) != (record["alias"], record["endpoint_id"])
        prepared = self.renderer(self.root, slot, alias, endpoint_id, existing_identity=identity) if changed else None
        if scan_digest:
            self._verify_scan(alias, scan_digest)
        if prepared and (prepared["identity"] != identity or config_identity(prepared["native_config"]) != config_identity(native)):
            raise ConnectionError("Changing the remote server must retain the native WireGuard identity")
        if prepared:
            # A renderer upgrade must not reformat or add fields to the native
            # configuration during an upstream-only change.
            prepared = {**prepared, "identity": identity, "native_config": native}
        before = copy.deepcopy(record)
        with locked(self.root):
            self._current(record)
            self._before_commit(cancelled, before_commit)
            path = folder(self.root, slot)
            atomic_write(path / "core.previous.json", core)
            atomic_write(path / "rollback.json", (json.dumps(before, sort_keys=True) + "\n").encode())
            record.update(generation=record["generation"] + 1, name=name, alias=alias, endpoint_id=endpoint_id, enabled=enabled,
                          selection_mode=selection_mode, candidate_ids=candidate_ids, failover_state="idle",
                          auto_connect_pending=selection_mode == "automatic" and not enabled,
                          health_failures=0, failover_retry_at=None)
            if selecting or changed or selection_mode == "manual":
                record["failover_active"] = False
            self._save(record, transaction={"kind": "update", "submitted": False}, state="connecting",
                       message="Checking the selected server" if changed else "Applying native connection settings")
            if prepared:
                self._store_bundle(record, prepared)
        if (changed or selecting) and (enabled or selection_mode == "manual"):
            try:
                health = self._probe(record, restart=True)
                with locked(self.root):
                    self._current(record)
                    self._health(record, health)
                    self._save(record)
            except Exception as error:
                self._restore(record, before, core)
                raise ConnectionError("The new server failed; the previous configuration was restored") from error
        # Ownership was verified before this operation; refresh immediately
        # before mutation too, so another administrator's replacement is refused.
        restore_before, native_changed = before, False
        try:
            latest = self._inventory()
            current_profile = profile_for(record, native, latest)
            if current_profile is None:
                raise ConnectionError("The native VPN Client disappeared before the update")
            if any(current_profile.get(key) != profile.get(key) for key in ("_id", "name", "enabled")):
                # Native Stop/rename wins while the slow local probe is in
                # progress. The daemon deliberately skips this transaction,
                # so its generation counter alone cannot detect that change.
                native_changed = True
                restore_before = copy.deepcopy(before)
                restore_before.update(enabled=current_profile["enabled"], native_enabled=current_profile["enabled"])
                restore_before.pop("pending_enabled", None)
                restore_before.pop("pending_since", None)
                current_name = current_profile.get("name")
                if isinstance(current_name, str) and 1 <= len(current_name) <= 64 and not any(ord(c) < 32 for c in current_name):
                    restore_before["name"] = current_name
                raise ConnectionError("The native connection changed during server verification")
            self._capacity(latest, enabled, current_profile["_id"])
        except Exception as error:
            self._restore(record, restore_before, core)
            raise ConnectionError("Native settings changed during server verification; the previous server was restored and native changes were retained"
                                  if native_changed else "Native settings could not be verified before the update; the previous local configuration was restored") from error
        with locked(self.root):
            self._current(record)
            self._save(record, transaction={"kind": "update", "submitted": True})
        rejected = False
        try:
            self.api.update_managed_network(current_profile["_id"], name, enabled)
        except Exception as error:
            rejected = getattr(error, "request_rejected", False) is True
        if not enabled:
            with locked(self.root, slot, timeout=35):
                self.runtime.stop(slot)
        try:
            record, profile = self._reconcile(record, self._inventory())
            if profile and not record.get("transaction"):
                if selecting:
                    self._selection_event(record)
                return public(record, now=self.clock())
        except Exception:
            pass
        if rejected:
            self._restore(record, before, core)
            raise ConnectionError("UniFi rejected the update; the previous local configuration was restored")
        with locked(self.root):
            current = self._current(record)
            self._save(current, state="unavailable", message="Native settings could not be verified. Refresh before retrying")
        raise ConnectionError("Native settings could not be verified; the connection is retained for reconciliation")

    def _restore(self, record, before, core):
        with locked(self.root, record["slot"], timeout=35):
            self.runtime.stop(record["slot"])
            with locked(self.root):
                self._current(record)
                atomic_write(folder(self.root, record["slot"]) / "core.json", core)
                before["generation"] = record["generation"] + 1
                self._save(before, transaction=None, state="connecting" if before["enabled"] else "disabled",
                           healthy=False, health_checked=None, public_ip=None, latency_ms=None,
                           native_handshake=None, native_handshake_state="pending",
                           message="The previous server configuration was restored")
                for name in ("core.previous.json", "rollback.json"):
                    (folder(self.root, record["slot"]) / name).unlink(missing_ok=True)
            if before["enabled"]:
                try:
                    pid = self.runtime.start(before["slot"])
                    self._started(before, pid, restarted=True)
                except Exception:
                    with locked(self.root):
                        current = self._current(before)
                        self._save(current, state="offline", message="Previous configuration restored; engine restart is pending")

    def set_enabled(self, slot, enabled, *, expected_id=None, expected_generation=None,
                    cancelled=None, on_progress=None, before_commit=None) -> dict:
        self._cancelled(cancelled)
        if enabled is True:
            with locked(self.root):
                snapshot = read_record(self.root, slot_number(slot))
            if snapshot.get("selection_mode", "manual") == "automatic":
                return self._perform_update(slot, snapshot["name"], snapshot["alias"], snapshot["endpoint_id"], enabled,
                                            expected_id=expected_id, force_selection=True,
                                            expected_generation=expected_generation, cancelled=cancelled,
                                            on_progress=on_progress, before_commit=before_commit)
        with locked(self.root, timeout=0, operation=True):
            self._expected(slot, expected_id, expected_generation)
            record, _, _, _, profile = self._ready(slot)
            return self._update(slot, profile.get("name", record["name"]), record["alias"], record["endpoint_id"], enabled,
                                expected_generation=expected_generation, cancelled=cancelled,
                                before_commit=before_commit)

    def switch_local(self, snapshot, endpoint_id, subscription_digest, *, connecting=False):
        """Change only the owned Core configuration; never call the native API.

        Candidate checks run before this short commit phase. The operation and
        service locks serialize user actions; a native Stop is checked again
        after startup so a successful probe cannot revive a disabled profile.
        """
        slot = snapshot["slot"]
        with locked(self.root, timeout=0, operation=True), locked(self.root, slot, timeout=35):
            with locked(self.root):
                record = self._current(snapshot)
                if (record.get("transaction") or not record["enabled"]
                        or record.get("selection_mode", "manual") != "automatic"
                        or not connecting and record.get("healthy") is True):
                    raise ConnectionError("Automatic switch is no longer applicable")
                if record.get("candidate_ids") and endpoint_id not in record["candidate_ids"]:
                    raise ConnectionError("Automatic switch candidate is no longer selected")
                identity, native, core = bundle(self.root, record)
            match = native_match(identity, self.native_reader())
            if match is None or match["enabled"] is not True:
                raise ConnectionError("Native VPN is no longer enabled; automatic switching was cancelled")
            self._verify_scan(record["alias"], subscription_digest)
            prepared = self.renderer(self.root, slot, record["alias"], endpoint_id, existing_identity=identity)
            if (prepared["identity"] != identity
                    or config_identity(prepared["native_config"]) != config_identity(native)):
                raise ConnectionError("Automatic switching must preserve the native WireGuard identity")
            self._verify_scan(record["alias"], subscription_digest)
            before = copy.deepcopy(record)
            path = folder(self.root, slot)
            with locked(self.root):
                self._current(record)
                if any((path / name).exists() for name in ("core.previous.json", "rollback.json")):
                    raise ConnectionError("Previous local recovery must finish before automatic switching")
                atomic_write(path / "core.previous.json", core)
                atomic_write(path / "rollback.json", (json.dumps(before, sort_keys=True) + "\n").encode())
                record["generation"] += 1
                self._save(record, transaction={"kind": "update", "submitted": False},
                           failover_state="switching", state="connecting",
                           message="Checking an automatically selected server")
            try:
                with locked(self.root):
                    self._current(record)
                    atomic_write(path / "core.json", prepared["config"])
                    record["files"]["core.json"] = sha(prepared["config"])
                    self._save(record, endpoint_id=endpoint_id,
                               endpoint_name=str(prepared["metadata"].get("name", ""))[:128],
                               protocol=str(prepared["metadata"].get("protocol", ""))[:32])
                self.runtime.stop(slot)
                pid = self.runtime.start(slot)
                self._started(record, pid, restarted=True)
                health = self.runtime.probe(record["health_port"])
                self.runtime.ensure_local_listener(slot, expected_pid=pid)
                if health.get("healthy") is not True or not self.runtime.active(slot):
                    raise ConnectionError("The automatically selected server failed its live check")
                match = native_match(identity, self.native_reader())
                if match is None or match["enabled"] is not True:
                    raise ConnectionError("Native VPN was stopped during automatic switching")
                self._verify_scan(record["alias"], subscription_digest)
                with locked(self.root):
                    self._current(record)
                    self._health(record, health)
                    self._save(record, transaction=None, auto_connect_pending=False, failover_state="idle",
                               failover_active=not connecting, last_switch_at=self.clock(),
                               native_handshake=None, native_handshake_state="pending", state="connecting",
                               message="Waiting for a fresh native WireGuard handshake")
                    for name in ("core.previous.json", "rollback.json"):
                        (path / name).unlink(missing_ok=True)
                return {"switched": True, "generation": record["generation"], "connecting": connecting}
            except Exception as error:
                # Restore locally first; only an observed, verified enabled
                # binding can authorize a restart of the previous engine.
                self.runtime.stop(slot)
                try:
                    match = native_match(identity, self.native_reader())
                    observed = match is not None and match["enabled"] is True
                    available = True
                except Exception:
                    match, observed, available = None, False, False
                with locked(self.root):
                    self._current(record)
                    atomic_write(path / "core.json", core)
                    before["generation"] = record["generation"] + 1
                    before.update(healthy=False, health_checked=None, public_ip=None, latency_ms=None,
                                  enabled=observed, native_enabled=observed, native_available=available,
                                  native_verified=match is not None, transaction=None, failover_state="idle")
                    self._save(before, state="connecting" if observed else "disabled" if match else "unavailable",
                               message="Previous server restored after an unsuccessful automatic switch")
                    for name in ("core.previous.json", "rollback.json"):
                        (path / name).unlink(missing_ok=True)
                if observed:
                    try:
                        pid = self.runtime.start(slot)
                        self._started(before, pid, restarted=True)
                    except Exception:
                        pass  # The regular reconciliation loop retries the owned service.
                return {"failed": True, "generation": before["generation"]}

    def delete(self, slot, *, expected_id=None) -> dict:
        with locked(self.root, timeout=0, operation=True):
            self._expected(slot, expected_id)
            return self._delete(slot)

    def _delete(self, slot) -> dict:
        slot_number(slot)
        with locked(self.root):
            record = read_record(self.root, slot)
        if not record.get("files"):
            # Only a validated, never-submitted preparation may lack files.
            # No native identity has been sent to UniFi in this state.
            with locked(self.root, slot, timeout=35):
                self.runtime.stop(slot)
                with locked(self.root):
                    clean_owned(self.root, record)
            return {"slot": slot, "state": "deleted", "deleted": True}
        networks = self._inventory()
        identity, native, _ = bundle(self.root, record) if record.get("files") else (None, None, None)
        profile = profile_for(record, native, networks) if native else None
        transaction = record.get("transaction") or {}
        if transaction.get("kind") == "create" and transaction.get("post_attempted") and profile is None:
            # Absence after a timed-out POST is not proof that the server will
            # never commit it. Stop our engine but retain its cryptographic
            # identity until a subsequent read identifies that outcome.
            with locked(self.root, slot, timeout=35):
                self.runtime.stop(slot)
            with locked(self.root):
                self._current(record)
                self._save(record, cancel_requested=True, enabled=False, state="deleting",
                           message="Native creation remains uncertain; identity retained until its outcome is observed")
            return public(record, now=self.clock())
        network_id = (profile or {}).get("_id") or record.get("network_id")
        try:
            routes = self.api.routes()
            if not isinstance(routes, list) or any(not isinstance(r, dict) for r in routes):
                raise ValueError()
        except Exception as error:
            raise ConnectionError("Native policy inventory is unavailable; connection was not deleted") from error
        if network_id and any(r.get("network_id") == network_id for r in routes):
            raise ConnectionError("Reassign or remove the referring UniFi traffic policies before deleting this connection")
        # A policy read can overlap another administrator replacing the native
        # object. Verify its keys again at the actual deletion boundary.
        try:
            profile = profile_for(record, native, self._inventory()) if native else None
        except Exception as error:
            with locked(self.root):
                self._current(record)
                self._save(record, state="conflict", message="Native ownership changed before deletion; all profiles and local files were retained")
            raise ConnectionError("Native ownership could not be verified before deletion; no profile was deleted") from error
        with locked(self.root):
            self._current(record)
            record["generation"] += 1
            self._save(record, enabled=False, state="deleting", message="Waiting for native VPN removal",
                       transaction={"kind": "delete", "submitted": True, "native_removed": profile is None})
        if profile:
            try:
                self.api.delete_network(profile["_id"])
            except Exception:
                pass
            try:
                record, _ = self._reconcile(record, self._inventory())
            except Exception:
                return public(record, now=self.clock())
        if (record.get("transaction") or {}).get("native_removed"):
            try:
                clients = self.native_reader()
                if identity is not None and native_match(identity, clients) is not None:
                    return public(record, now=self.clock())
                with locked(self.root, slot, timeout=35):
                    self.runtime.stop(slot)
                    if identity is not None and native_match(identity, self.native_reader()) is not None:
                        return public(record, now=self.clock())
                    with locked(self.root):
                        clean_owned(self.root, record)
                return {"slot": slot, "state": "deleted", "deleted": True}
            except (BindingError, ConnectionError, OSError, ValueError):
                pass
        return public(record, now=self.clock())
