"""Two-phase, non-activating UniFi VPN/PBR pilot.

Only creates DISABLED objects, never sends LAN traffic over a new VPN, never
changes existing profiles, and refuses to adopt a profile by name alone.

Hardware mutations are intentionally not wired to the CLI. The authenticated
local UniFi administrator panel invokes this service after explicit confirmation.
Mock API tests exercise create, conflict detection and conservative rollback.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
from contextlib import contextmanager

from .binding import staged_identity, verify_native_binding, query_native_clients_raw, BindingError
from .engine import slot_spec
from .native import MAX_NATIVE_CLIENTS
from .subscriptions import atomic_write
from .unifi_api import object_id, UniFiAPIError


class ProvisionError(ValueError):
    """Sanitized provision failure; no private keys, URLs or API error bodies."""


def _safe_name(value: str) -> str:
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 64
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ProvisionError("Profile name must be 1-64 printable characters")
    return value.strip()


def _resource_id(item: dict) -> str:
    try:
        return object_id(item.get("_id"))
    except UniFiAPIError as exc:
        raise ProvisionError("UniFi resource identifier is missing or invalid") from exc


def _target(networks: list[dict], kind: str, value: str) -> list[dict]:
    """Require one explicit client or LAN; never silently target ALL_CLIENTS."""
    if kind == "NETWORK":
        try:
            requested = object_id(value)
        except UniFiAPIError as exc:
            raise ProvisionError("Choose an existing UniFi LAN network ID") from exc
        matches = [item for item in networks if item.get("_id") == requested]
        if len(matches) != 1 or matches[0].get("purpose") not in ("corporate", "vlan-only"):
            raise ProvisionError("Selected LAN network is missing or is not eligible")
        return [{"type": "NETWORK", "network_id": requested}]
    if kind == "CLIENT" and isinstance(value, str):
        if not re.fullmatch(r"[a-fA-F0-9]{2}(:[a-fA-F0-9]{2}){5}", value):
            raise ProvisionError("Select one valid client MAC address")
        return [{"type": "CLIENT", "client_mac": value.lower()}]
    raise ProvisionError("Select one NETWORK or CLIENT target")


def _targets_overlap(existing: dict, selected: list[dict]) -> bool:
    if existing.get("matching_target") != "INTERNET":
        return False
    current = existing.get("target_devices")
    if not isinstance(current, list):
        # A malformed existing route must never be treated as non-conflicting.
        return True
    if any(isinstance(x, dict) and x.get("type") == "ALL_CLIENTS" for x in current):
        return True
    return any(a == b for a in current for b in selected)


def _profile_filename(slot: int) -> str:
    slot_spec(slot)
    return "hiddify-unifi-" + str(slot) + ".conf"


def _route_marker(slot: int) -> str:
    slot_spec(slot)
    return "hiddify-unifi-s" + str(slot) + "-pbr"


def _profile_matches(item: dict, identifier: str, filename: str) -> bool:
    return (
        item.get("_id") == identifier
        and item.get("purpose") == "vpn-client"
        and item.get("vpn_type") == "wireguard-client"
        and item.get("wireguard_client_configuration_filename") == filename
        and item.get("enabled") is False
    )


def _route_matches(item: dict, identifier: str, profile_id: str,
                   target_devices: list[dict], marker: str) -> bool:
    return (
        item.get("_id") == identifier
        and item.get("description") == marker
        and item.get("network_id") == profile_id
        and item.get("matching_target") == "INTERNET"
        and item.get("kill_switch_enabled") is True
        and item.get("enabled") is False
        and item.get("target_devices") == target_devices
    )


@contextmanager
def _exclusive(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    file = root / ".unifi-pilot.lock"
    descriptor = os.open(file, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.fchmod(descriptor, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


class NativePilot:
    """API is injected; live adapter requires trusted verified admin context.

    The implementation deliberately has no public HTTP server, background
    scheduler or CLI command capable of calling apply_disabled().
    """

    def __init__(self, root: Path | str, api, udapi=None):
        self.root = Path(root)
        self.api = api
        self.udapi = udapi if udapi is not None else query_native_clients_raw
        # The default inspects real UDAPI; tests explicitly inject fake data.

    def _folder(self, slot: int) -> Path:
        slot_spec(slot)
        return self.root / "connections" / str(slot)

    def _journal_path(self, slot: int) -> Path:
        return self._folder(slot) / "unifi-pilot-journal.json"

    def _read_journal(self, slot: int) -> dict | None:
        file = self._journal_path(slot)
        if file.is_symlink():
            raise ProvisionError("Pilot journal is not a regular file")
        if not file.exists():
            return None
        try:
            item = json.loads(file.read_text(encoding="utf-8"))
            if not isinstance(item, dict) or item.get("schema") != 1 or item.get("slot") != slot:
                raise ValueError()
            if item.get("state") not in (
                "started", "profile-created", "route-created", "ready-disabled",
                "rollback-pending"):
                raise ValueError()
            return item
        except (OSError, ValueError) as exc:
            raise ProvisionError("Pilot journal is unreadable; manual review required") from exc

    def _write_journal(self, slot: int, state: dict) -> None:
        atomic_write(
            self._journal_path(slot),
            (json.dumps(state, sort_keys=True, indent=2) + "\n").encode("utf-8"),
        )

    def _snapshot(self, slot: int, kind: str, value: str, name: str) -> tuple:
        spec = slot_spec(slot)
        _safe_name(name)
        identity = staged_identity(self.root, slot)
        file = self._folder(slot) / "native-client.conf"
        bridge_marker = self._folder(slot) / "bridge-staging.json"
        if bridge_marker.is_symlink() or not bridge_marker.is_file():
            raise ProvisionError("No owned staged WireGuard bridge configuration")
        try:
            marker = json.loads(bridge_marker.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ProvisionError("Invalid local bridge staging marker") from exc
        raw = file.read_bytes()
        if (not isinstance(marker, dict) or marker.get("schema") != 1
                or marker.get("slot") != slot
                or marker.get("status") != "staged-only"
                or marker.get("native_config_sha256") != hashlib.sha256(raw).hexdigest()):
            raise ProvisionError("Staged WireGuard bridge identity changed; refusing provision")
        networks = self.api.networks()
        routes = self.api.routes()
        native = self.udapi()
        if not isinstance(networks, list) or not isinstance(routes, list):
            raise ProvisionError("Cannot inventory native UniFi configuration")
        # No relying solely on a profile name or proposed slot.
        binding = verify_native_binding(identity, native)
        if binding["state"] != "unbound":
            raise ProvisionError("A native UniFi client is already bound to this local slot")
        filename = _profile_filename(slot)
        if any(x.get("wireguard_client_configuration_filename") == filename
               for x in networks):
            raise ProvisionError("Native UniFi VPN profile marker already exists")
        if any(x.get("description") == _route_marker(slot) for x in routes):
            raise ProvisionError("Existing Hiddify route marker requires manual reconciliation")
        active = sum(x.get("purpose") == "vpn-client" and x.get("enabled") is True
                     for x in networks)
        if active >= MAX_NATIVE_CLIENTS:
            raise ProvisionError("No free active VPN client capacity on UniFi")
        target = _target(networks, kind, value)
        if any(_targets_overlap(route, target) for route in routes
               if route.get("enabled") is True):
            raise ProvisionError("Existing enabled PBR route overlaps the selected target")
        return spec, identity, raw, target, networks, routes

    def inspect(self, slot: int) -> dict:
        """Read-only reconciliation report; never expose keys or raw payloads."""
        with _exclusive(self.root):
            journal = self._read_journal(slot)
            networks, routes = self.api.networks(), self.api.routes()
            filename, marker = _profile_filename(slot), _route_marker(slot)
            named_profiles = [x for x in networks
                              if x.get("wireguard_client_configuration_filename") == filename]
            named_routes = [x for x in routes if x.get("description") == marker]
            if journal is None:
                return {
                    "slot": slot,
                    "state": "unowned-objects-present" if named_profiles or named_routes
                             else "not-provisioned",
                    "native_profile": "unowned" if named_profiles else "absent",
                    "pbr": "unowned" if named_routes else "absent",
                    "changes_made": False,
                }
            profile_id, route_id = journal.get("profile_id"), journal.get("route_id")
            target = journal.get("target_devices")
            found_profile = [x for x in networks if x.get("_id") == profile_id] if profile_id else []
            found_route = [x for x in routes if x.get("_id") == route_id] if route_id else []
            native_status = ("disabled-owned" if len(found_profile) == 1 and
                             _profile_matches(found_profile[0], profile_id, filename)
                             else "absent" if profile_id and not found_profile
                             else "unknown-or-conflicting" if named_profiles or found_profile
                             else "not-created")
            route_status = ("disabled-owned" if len(found_route) == 1 and
                            _route_matches(found_route[0], route_id, profile_id,
                                           target, marker)
                            else "absent" if route_id and not found_route
                            else "unknown-or-conflicting" if named_routes or found_route
                            else "not-created")
            is_ready = (journal.get("state") == "ready-disabled"
                        and native_status == "disabled-owned"
                        and route_status == "disabled-owned")
            is_conflict = (
                native_status == "unknown-or-conflicting"
                or route_status == "unknown-or-conflicting"
            )
            state = ("ready-disabled" if is_ready else
                     "manual-review" if is_conflict else "incomplete")
            return {
                "slot": slot, "state": state,
                "transaction_state": journal.get("state"),
                "native_profile": native_status, "pbr": route_status,
                "changes_made": False,
                "activation_supported": False,
            }

    def plan(self, slot: int, name: str, kind: str, value: str) -> dict:
        with _exclusive(self.root):
            if self._read_journal(slot):
                raise ProvisionError("Pending pilot transaction exists; reconcile before another")
            spec, _, _, targets, networks, routes = self._snapshot(slot, kind, value, name)
            return {
                "slot": slot, "profile_name": _safe_name(name),
                "profile_filename": _profile_filename(slot),
                "profile_status": "disabled", "route_status": "disabled",
                "kill_switch": True, "target_type": kind,
                "native_clients_enabled": sum(
                    x.get("purpose") == "vpn-client" and x.get("enabled") is True
                    for x in networks
                ),
                "steps": [
                    "Create disabled native WireGuard VPN client",
                    "Verify created profile identifier and owner marker",
                    "Create disabled PBR for one explicit target with kill switch",
                    "Verify read-back and record rollback identifiers",
                ],
                "changes_made": False,
                "hardware_tested": False,
            }

    def apply_disabled(self, slot: int, name: str, kind: str, value: str,
                       *, confirmed: bool = False) -> dict:
        """Use ONLY from authenticated admin panel after hardware compatibility checks.

        Never enables the VPN or PBR. On an uncertain API response, leave the
        journal and disabled resources for an explicit guarded rollback.
        """
        if not confirmed:
            raise ProvisionError("Explicit local administrator confirmation required")
        with _exclusive(self.root):
            if self._read_journal(slot):
                raise ProvisionError("Pending pilot transaction must be reconciled first")
            spec, _, raw, targets, _, _ = self._snapshot(slot, kind, value, name)
            path = self._journal_path(slot)
            route_marker = _route_marker(slot)
            filename = _profile_filename(slot)
            journal = {
                "schema": 1, "slot": slot, "state": "started",
                "profile_filename": filename, "route_marker": route_marker,
                "profile_id": None, "route_id": None,
                "target_devices": targets,
                "staged_sha256": hashlib.sha256(raw).hexdigest(),
            }
            self._write_journal(slot, journal)
            profile_payload = {
                "name": _safe_name(name), "enabled": False,
                "purpose": "vpn-client", "vpn_type": "wireguard-client",
                "wireguard_client_mode": "file",
                "wireguard_client_configuration_file": raw.decode("utf-8"),
                "wireguard_client_configuration_filename": filename,
                "interface_mtu_enabled": True, "interface_mtu": 1280,
                "mss_clamp": "auto", "mss_clamp_ipv6": "auto",
            }
            try:
                created = self.api.create_network(profile_payload)
                profile_id = _resource_id(created)
                journal["profile_id"] = profile_id
                journal["state"] = "profile-created"
                self._write_journal(slot, journal)
                matches = [n for n in self.api.networks() if n.get("_id") == profile_id]
                if (len(matches) != 1 or
                        not _profile_matches(matches[0], profile_id, filename)):
                    raise ProvisionError("Created VPN profile read-back differs; review before rollback")
                route_payload = {
                    "description": route_marker, "enabled": False,
                    "matching_target": "INTERNET",
                    "network_id": profile_id, "next_hop": "",
                    "kill_switch_enabled": True,
                    "target_devices": targets,
                    "domains": [], "ip_addresses": [], "ip_ranges": [], "regions": [],
                }
                route = self.api.create_route(route_payload)
                route_id = _resource_id(route)
                journal["route_id"] = route_id
                journal["state"] = "route-created"
                self._write_journal(slot, journal)
                policy = [r for r in self.api.routes() if r.get("_id") == route_id]
                if (len(policy) != 1 or not _route_matches(
                        policy[0], route_id, profile_id, targets, route_marker)):
                    raise ProvisionError("PBR read-back or kill switch differs; review before rollback")
                journal["state"] = "ready-disabled"
                self._write_journal(slot, journal)
                return {"slot": slot, "state": "ready-disabled",
                        "profile_verified": True, "pbr_verified": True,
                        "pbr_kill_switch": True, "routing_enabled": False}
            except Exception as exc:
                # The API may have accepted an operation before the exception.
                # Never blindly retry or auto-delete a potentially foreign ID.
                raise ProvisionError("Provision did not complete; disabled objects may require "
                                     "an explicit guarded rollback") from exc

    def rollback_disabled(self, slot: int, *, confirmed: bool = False) -> dict:
        """Conservative reverse-order delete, only for exact disabled resources."""
        if not confirmed:
            raise ProvisionError("Explicit local administrator confirmation required")
        with _exclusive(self.root):
            journal = self._read_journal(slot)
            if journal is None:
                raise ProvisionError("No owned provisioning journal exists")
            filename = _profile_filename(slot)
            marker = _route_marker(slot)
            if journal.get("profile_filename") != filename or journal.get("route_marker") != marker:
                raise ProvisionError("Provision journal ownership mismatch")
            local = self._folder(slot) / "native-client.conf"
            if local.is_symlink() or not local.is_file():
                raise ProvisionError("Staged WireGuard client config is missing")
            if hashlib.sha256(local.read_bytes()).hexdigest() != journal.get("staged_sha256"):
                raise ProvisionError("Staged VPN identity changed; refusing to remove resources")
            networks = self.api.networks()
            routes = self.api.routes()
            profile_id, route_id = journal.get("profile_id"), journal.get("route_id")
            targets = journal.get("target_devices")
            if profile_id is not None:
                profile_id = object_id(profile_id)
            if route_id is not None:
                route_id = object_id(route_id)
            if not isinstance(targets, list) or len(targets) != 1:
                raise ProvisionError("Invalid PBR owner marker in journal")
            existing_marked_routes = [x for x in routes if x.get("description") == marker]
            if route_id is None and existing_marked_routes:
                raise ProvisionError("Unknown PBR object detected; manual review required")
            owned_policy = [x for x in routes if x.get("_id") == route_id] if route_id else []
            if len(owned_policy) > 1 or (
                    owned_policy and not _route_matches(
                        owned_policy[0], route_id, profile_id, targets, marker)):
                raise ProvisionError("PBR identity or state changed; refusing deletion")
            if any(x.get("_id") != route_id for x in existing_marked_routes):
                raise ProvisionError("Duplicate or unknown marked PBR object")
            owned_profile = ([x for x in networks if x.get("_id") == profile_id]
                             if profile_id else [])
            if len(owned_profile) > 1 or (
                    owned_profile and not _profile_matches(
                        owned_profile[0], profile_id, filename)):
                raise ProvisionError("Native VPN profile identity or state changed")
            if any(x.get("wireguard_client_configuration_filename") == filename
                   and x.get("_id") != profile_id for x in networks):
                raise ProvisionError("Foreign native VPN profile claims the same marker")
            if profile_id is not None:
                if any(x.get("network_id") == profile_id and x.get("_id") != route_id
                       for x in routes):
                    raise ProvisionError("Other PBR rules still reference the native VPN profile")
            # Verify cryptographic identity when UDAPI has provisioned the peer.
            state = verify_native_binding(staged_identity(self.root, slot), self.udapi())
            if state["state"] not in ("unbound", "verified"):
                raise ProvisionError("Native peer identity could not be verified")
            journal["state"] = "rollback-pending"
            self._write_journal(slot, journal)
            if owned_policy:
                self.api.delete_route(route_id)
                if any(x.get("_id") == route_id for x in self.api.routes()):
                    raise ProvisionError("PBR still exists after deletion")
            journal["route_id"] = None
            self._write_journal(slot, journal)
            if owned_profile:
                self.api.delete_network(profile_id)
                if any(x.get("_id") == profile_id for x in self.api.networks()):
                    raise ProvisionError("VPN client still exists after deletion")
            path = self._journal_path(slot)
            path.unlink()
            return {"slot": slot, "state": "rolled-back",
                    "pbr_removed": bool(owned_policy),
                    "profile_removed": bool(owned_profile)}

