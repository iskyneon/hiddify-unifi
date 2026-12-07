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
import os
from pathlib import Path
import re
import secrets
import shutil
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


def read_record(root: Path, slot: int) -> dict:
    path = folder(root, slot)
    try:
        value = json.loads(read_file(path / "connection.json", 65536))
        if (not isinstance(value, dict) or value.get("schema") != 1 or value.get("owner") != OWNER
                or value.get("slot") != slot or type(value.get("generation")) is not int
                or not isinstance(value.get("connection_id"), str) or not re.fullmatch(r"[a-f0-9]{32}", value["connection_id"])
                or value["generation"] < 1 or type(value.get("enabled")) is not bool
                or value.get("network_id") and not valid_object_id(value["network_id"])
                or any(p.name not in FILES or p.is_symlink() or not p.is_file() for p in path.iterdir())):
            raise ValueError()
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
        return value
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise ConnectionError("Managed connection ownership record is invalid") from error


def write_record(root: Path, record: dict):
    path = folder(root, record["slot"]) / "connection.json"
    if path.is_symlink():
        raise ConnectionError("Managed connection ownership record is symlinked")
    atomic_write(path, (json.dumps(record, sort_keys=True) + "\n").encode())


def records(root: Path, *, strict=False) -> list[dict]:
    managed = Path(root) / "managed"
    if managed.is_symlink():
        raise ConnectionError("Managed connection storage is symlinked")
    result = []
    for slot in range(1, 5):
        try:
            if folder(root, slot).exists():
                result.append(read_record(root, slot))
        except (ConnectionError, OSError):
            if strict:
                raise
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


def public(record: dict, policies: list | None = None, now=None) -> dict:
    keys = ("slot", "connection_id", "name", "alias", "endpoint_id", "endpoint_name", "protocol", "network_id", "enabled",
            "state", "message", "public_ip", "latency_ms", "health_checked", "native_verified",
            "native_enabled", "native_available", "native_handshake", "native_handshake_state")
    result = {**{key: record.get(key) for key in keys}, "policies": policies or [], "activation_supported": True}
    now = time.time() if now is None else now
    checked = record.get("health_checked")
    fresh = type(checked) in (float, int) and 0 <= now - checked <= 45
    handshake = record.get("native_handshake")
    local_tunnel = (record.get("native_handshake_state") == "fresh" and type(handshake) is int
                    and handshake > 0 and 0 <= now - handshake <= HANDSHAKE_MAX_AGE)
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
                 clock=None):
        self.root, self.api = Path(root), api
        if renderer is None:
            from .endpoint import prepare
            renderer = prepare
        if runtime is None:
            from .connection_runtime import SystemRuntime
            runtime = SystemRuntime()
        self.renderer, self.runtime = renderer, runtime
        self.native_reader = native_reader or query_native_clients_raw
        self.clock = clock or time.time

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
            result = self.runtime.probe(record["health_port"])
            self.runtime.ensure_local_listener(record["slot"], expected_pid=pid)
            if result.get("healthy") is not True or not self.runtime.active(record["slot"]):
                raise ConnectionError("The selected server did not pass the remote HTTPS connectivity check")
            return result

    def _health(self, record, result):
        record.update(public_ip=result.get("public_ip"), latency_ms=result.get("latency_ms"),
                      health_checked=self.clock(), healthy=result.get("healthy") is True,
                      engine_error=None)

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
            values = records(self.root)
            invalid = []
            valid_slots = {r["slot"] for r in values}
            for slot in range(1, 5):
                path = self.root / "managed" / str(slot)
                if slot not in valid_slots and (path.exists() or path.is_symlink()):
                    invalid.append({"slot": slot, "name": "Connection " + str(slot), "state": "conflict", "enabled": False,
                                    "message": "Managed ownership record is invalid; files were retained", "policies": [],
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

    def create(self, name, alias, endpoint_id, enabled=True) -> dict:
        with locked(self.root, timeout=0, operation=True):
            return self._create(name, alias, endpoint_id, enabled)

    def _create(self, name, alias, endpoint_id, enabled=True) -> dict:
        name, alias, endpoint_id, enabled = selection(name, alias, endpoint_id, enabled)
        networks = self._inventory()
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
            record = {"schema": 1, "owner": OWNER, "slot": slot, "generation": 1, "name": name,
                      "connection_id": secrets.token_hex(16),
                      "alias": alias, "endpoint_id": endpoint_id, "enabled": enabled, "network_id": "",
                      "state": "creating", "message": "Checking the selected server", "created_at": self.clock(),
                      "transaction": {"kind": "create", "post_attempted": False}}
            self._save(record)
        try:
            prepared = self.renderer(self.root, slot, alias, endpoint_id)
            with locked(self.root):
                self._current(record)
                self._store_bundle(record, prepared)
            health = self._probe(record, restart=True)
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
                self._health(record, health)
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

    def _expected(self, slot, expected_id):
        if expected_id is None:
            return
        with locked(self.root):
            record = read_record(self.root, slot_number(slot))
            if not isinstance(expected_id, str) or record["connection_id"] != expected_id:
                raise ConnectionError("This connection was replaced; refresh before applying changes")

    def update(self, slot, name, alias, endpoint_id, enabled, *, expected_id=None) -> dict:
        with locked(self.root, timeout=0, operation=True):
            self._expected(slot, expected_id)
            return self._update(slot, name, alias, endpoint_id, enabled)

    def _update(self, slot, name, alias, endpoint_id, enabled) -> dict:
        name, alias, endpoint_id, enabled = selection(name, alias, endpoint_id, enabled)
        record, identity, native, core, profile = self._ready(slot)
        self._capacity(self._inventory(), enabled, profile["_id"])
        changed = (alias, endpoint_id) != (record["alias"], record["endpoint_id"])
        prepared = self.renderer(self.root, slot, alias, endpoint_id, existing_identity=identity) if changed else None
        if prepared and (prepared["identity"] != identity or config_identity(prepared["native_config"]) != config_identity(native)):
            raise ConnectionError("Changing the remote server must retain the native WireGuard identity")
        if prepared:
            # A renderer upgrade must not reformat or add fields to the native
            # configuration during an upstream-only change.
            prepared = {**prepared, "identity": identity, "native_config": native}
        before = copy.deepcopy(record)
        with locked(self.root):
            self._current(record)
            path = folder(self.root, slot)
            atomic_write(path / "core.previous.json", core)
            atomic_write(path / "rollback.json", (json.dumps(before, sort_keys=True) + "\n").encode())
            record.update(generation=record["generation"] + 1, name=name, alias=alias, endpoint_id=endpoint_id, enabled=enabled)
            self._save(record, transaction={"kind": "update", "submitted": False}, state="connecting",
                       message="Checking the selected server" if changed else "Applying native connection settings")
            if prepared:
                self._store_bundle(record, prepared)
        if changed:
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
        try:
            latest = self._inventory()
            current_profile = profile_for(record, native, latest)
            if current_profile is None:
                raise ConnectionError("The native VPN Client disappeared before the update")
            self._capacity(latest, enabled, current_profile["_id"])
        except Exception as error:
            self._restore(record, before, core)
            raise ConnectionError("Native settings could not be verified before the update; the previous local configuration was restored") from error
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
                           message="The previous server configuration was restored")
                for name in ("core.previous.json", "rollback.json"):
                    (folder(self.root, record["slot"]) / name).unlink(missing_ok=True)
            if before["enabled"]:
                try:
                    self.runtime.start(before["slot"])
                except Exception:
                    with locked(self.root):
                        current = self._current(before)
                        self._save(current, state="offline", message="Previous configuration restored; engine restart is pending")

    def set_enabled(self, slot, enabled, *, expected_id=None) -> dict:
        with locked(self.root, timeout=0, operation=True):
            self._expected(slot, expected_id)
            record, _, _, _, profile = self._ready(slot)
            return self._update(slot, profile.get("name", record["name"]), record["alias"], record["endpoint_id"], enabled)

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
