"""Read-only inventory of UniFi native WireGuard VPN clients.

The UniFi UDAPI response may contain private keys. Never serialize or log the
full response; callers only receive derived, non-secret counts and port numbers.
"""
from __future__ import annotations

import json
import subprocess

MAX_NATIVE_CLIENTS = 4  # Tested Amnezia UniFi compatibility constraint.
AWG_BRIDGE_PORTS = frozenset(range(52001, 52005))
HIDDIFY_BRIDGE_PORTS = frozenset(range(53001, 53005))


class NativeInventoryError(ValueError):
    pass


def summarize_clients(clients: object, max_clients: int = MAX_NATIVE_CLIENTS) -> dict:
    if not isinstance(clients, list):
        raise NativeInventoryError("Invalid UniFi WireGuard client response")
    if len(clients) > 1024 or any(not isinstance(client, dict) for client in clients):
        raise NativeInventoryError("Invalid UniFi WireGuard client entries")
    if not isinstance(max_clients, int) or max_clients < 1:
        raise NativeInventoryError("Invalid profile capacity")
    loopback_ports: set[int] = set()
    for client in clients:
        peers = client.get("remotePeers")
        if peers is None:
            peers = []
        if not isinstance(peers, list):
            raise NativeInventoryError("Invalid peer list in UniFi response")
        for peer in peers:
            if not isinstance(peer, dict):
                raise NativeInventoryError("Invalid peer record in UniFi response")
            port, address = peer.get("port"), peer.get("address")
            if address in ("127.0.0.1", "::1") and type(port) is int and 1 <= port <= 65535:
                loopback_ports.add(port)
    awg = sorted(loopback_ports & AWG_BRIDGE_PORTS)
    hiddify = sorted(loopback_ports & HIDDIFY_BRIDGE_PORTS)
    free = max(0, max_clients - len(clients))
    return {
        "native_clients": len(clients),
        "assumed_capacity": max_clients,
        "free_client_profiles": free,
        "loopback_ports": sorted(loopback_ports),
        "awg_range_occupied": awg,
        "hiddify_range_occupied": hiddify,
        "candidate_hiddify_ports": sorted(HIDDIFY_BRIDGE_PORTS - loopback_ports),
        "can_attempt_new_profile": free > 0 and bool(HIDDIFY_BRIDGE_PORTS - loopback_ports),
        "read_only": True,
        "ownership_verified": False,
    }


def query_native_clients() -> dict:
    try:
        result = subprocess.run(
            ["ubios-udapi-client", "-r", "GET", "/vpn/wireguard/clients"],
            capture_output=True, timeout=12, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NativeInventoryError("Could not read UniFi VPN clients") from exc
    if result.returncode or len(result.stdout) > 2 * 1024 * 1024:
        raise NativeInventoryError("UniFi VPN client inventory unavailable")
    try:
        clients = json.loads(result.stdout)
    except ValueError as exc:
        raise NativeInventoryError("UniFi VPN client response is invalid") from exc
    return summarize_clients(clients)
