"""Read-only cryptographic binding verification for a staged native UniFi VPN client.

A local profile name, local port, stored network ID or claimed slot is NEVER
sufficient proof of ownership. Require the exact WireGuard private key,
bridge peer public key, loopback endpoint and local client interface IP.
This module is deliberately read-only and does not create profiles or PBR.
"""
from __future__ import annotations

import base64
import binascii
from pathlib import Path
import re
from typing import Any

from .engine import slot_spec
from .native import query_native_clients
from .bridge import BridgeError

class BindingError(ValueError):
    """Safe binding verification error; never render key material."""


def _wireguard_values(path: Path) -> dict[str, dict[str, str]]:
    """Read only the fields needed to identify an existing native profile."""
    if not path.is_file() or path.is_symlink():
        raise BindingError("Staged WireGuard client configuration is unavailable")
    try:
        if path.stat().st_size > 64 * 1024:
            raise BindingError("Staged WireGuard configuration is too large")
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise BindingError("Staged WireGuard client configuration cannot be read") from exc
    result: dict[str, dict[str, str]] = {}
    current = None
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", ";")):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1]
            if section in result or section not in ("Interface", "Peer"):
                raise BindingError("Invalid WireGuard configuration sections")
            result[section] = {}
            current = section
            continue
        if current is None or "=" not in stripped:
            raise BindingError("Invalid WireGuard configuration syntax")
        key, value = (part.strip() for part in stripped.split("=", 1))
        allowed = {"Interface": {"PrivateKey", "Address", "MTU"},
                   "Peer": {"PublicKey", "Endpoint", "AllowedIPs",
                            "PersistentKeepalive"}}
        if key not in allowed[current]:
            raise BindingError("Unexpected WireGuard configuration field")
        if key in result[current]:
            raise BindingError("Duplicated WireGuard configuration field")
        result[current][key] = value
    if set(result) != {"Interface", "Peer"}:
        raise BindingError("Incomplete staged WireGuard client configuration")
    return result


def _key(value: object) -> str:
    if not isinstance(value, str) or "\n" in value or "\r" in value:
        raise BindingError("Invalid local key format")
    try:
        if len(base64.b64decode(value, validate=True)) != 32:
            raise ValueError()
    except (ValueError, binascii.Error) as exc:
        raise BindingError("Invalid local key format") from exc
    return value


def staged_identity(root: Path | str, slot: int) -> dict:
    spec = slot_spec(slot)
    folder = Path(root) / "connections" / str(slot)
    parsed = _wireguard_values(folder / "native-client.conf")
    iface, peer = parsed["Interface"], parsed["Peer"]
    key = _key(iface.get("PrivateKey"))
    bridge_public = _key(peer.get("PublicKey"))
    if (iface.get("Address") != spec["client_ip"] + "/32"
            or peer.get("Endpoint") != "127.0.0.1:" + str(spec["bridge_port"])
            or peer.get("AllowedIPs") != "0.0.0.0/0"):
        raise BindingError("Staged WireGuard endpoint or address disagrees with slot")
    return {
        "slot": slot, "private_key": key, "bridge_public": bridge_public,
        "endpoint": "127.0.0.1", "port": spec["bridge_port"],
        "client_ip": spec["client_ip"] + "/32",
    }


def verify_native_binding(identity: dict, clients: object) -> dict:
    """Compare local cryptographic identity with UDAPI; return no secrets."""
    if not isinstance(identity, dict) or type(identity.get("slot")) is not int:
        raise BindingError("Invalid local identity")
    spec = slot_spec(identity["slot"])
    if not isinstance(clients, list) or len(clients) > 1024 or any(
            not isinstance(item, dict) for item in clients):
        raise BindingError("Invalid native UniFi client response")
    private = _key(identity.get("private_key"))
    public = _key(identity.get("bridge_public"))
    own_keys = [item for item in clients if item.get("privateKey") == private]
    slot_claims = []
    for item in clients:
        peers = item.get("remotePeers")
        if peers is None:
            peers = []
        if not isinstance(peers, list) or any(not isinstance(p, dict) for p in peers):
            raise BindingError("Invalid peer information in native VPN clients")
        if any(p.get("address") in ("127.0.0.1", "::1")
               and p.get("port") == spec["bridge_port"] for p in peers):
            slot_claims.append(item)
    if not own_keys and not slot_claims:
        return {"slot": identity["slot"], "state": "unbound", "verified": False}
    if (len(own_keys) != 1 or len(slot_claims) != 1 or own_keys[0] is not slot_claims[0]):
        raise BindingError("Native VPN slot has conflicting identity or duplicate clients")
    item = own_keys[0]
    peers = item.get("remotePeers")
    if (len(peers) != 1 or peers[0].get("address") != identity["endpoint"]
            or type(peers[0].get("port")) is not int or
            peers[0].get("port") != identity["port"]
            or peers[0].get("publicKey") != public
            or item.get("interfaceIPs") != [identity["client_ip"]]):
        raise BindingError("Native profile does not match local WireGuard identity")
    return {"slot": identity["slot"], "state": "verified", "verified": True}


def check_binding(root: Path | str, slot: int) -> dict:
    identity = staged_identity(root, slot)
    clients = query_native_clients_raw()
    return verify_native_binding(identity, clients)


def query_native_clients_raw() -> list:
    """Keep the upstream UDAPI secret-bearing response local to this function."""
    import json
    import subprocess
    try:
        response = subprocess.run(
            ["ubios-udapi-client", "-r", "GET", "/vpn/wireguard/clients"],
            capture_output=True, timeout=12, check=False,
        )
        if response.returncode != 0 or len(response.stdout) > 2 * 1024 * 1024:
            raise BindingError("Native UniFi VPN inventory is unavailable")
        clients = json.loads(response.stdout)
        if not isinstance(clients, list):
            raise ValueError()
        return clients
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise BindingError("Native UniFi VPN inventory is unavailable") from exc
