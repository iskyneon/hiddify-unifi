"""Offline local WireGuard bridge configuration for a future UniFi VPN client.

No kernel interface is created and no native UniFi API is modified here.
The bridge's port is reserved on the HOST, distinct from Amnezia UniFi.
Do not start a live host-side listener without a separate firewall review.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Callable

from .engine import EngineConfigError, slot_spec, TUN_MTU
from .subscriptions import atomic_write


class BridgeError(ValueError):
    """Sanitized key configuration error."""


def _validate_key(value: str) -> str:
    if not isinstance(value, str) or "\n" in value or "\r" in value:
        raise BridgeError("WireGuard key has invalid syntax")
    try:
        if len(base64.b64decode(value, validate=True)) != 32:
            raise ValueError()
    except (ValueError, binascii.Error) as exc:
        raise BridgeError("WireGuard key must be 32 bytes in standard base64") from exc
    return value


def generate_keypair(runner: Callable[..., subprocess.CompletedProcess] | None = None) -> tuple[str, str]:
    run = runner or subprocess.run
    try:
        private = run(["wg", "genkey"], capture_output=True, timeout=8, check=True).stdout.decode().strip()
        public = run(["wg", "pubkey"], input=(private + "\n").encode(),
                     capture_output=True, timeout=8, check=True).stdout.decode().strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise BridgeError("Could not generate WireGuard key material") from exc
    return _validate_key(private), _validate_key(public)


def configs(slot: int, client: tuple[str, str],
            bridge: tuple[str, str]) -> tuple[str, str]:
    """Return client/bridge config. Caller MUST store both privately."""
    try:
        spec = slot_spec(slot)
    except EngineConfigError as exc:
        raise BridgeError("Invalid VPN client slot") from exc
    client_private, client_public = map(_validate_key, client)
    bridge_private, bridge_public = map(_validate_key, bridge)
    if client_public == bridge_public or client_private == bridge_private:
        raise BridgeError("Client and bridge must have separate keys")
    native = (
        "[Interface]\n"
        f"PrivateKey = {client_private}\n"
        f"Address = {spec['client_ip']}/32\n"
        f"MTU = {TUN_MTU}\n"
        "[Peer]\n"
        f"PublicKey = {bridge_public}\n"
        "AllowedIPs = 0.0.0.0/0\n"
        f"Endpoint = 127.0.0.1:{spec['bridge_port']}\n"
        "PersistentKeepalive = 15\n"
    )
    listen = (
        "[Interface]\n"
        f"PrivateKey = {bridge_private}\n"
        f"ListenPort = {spec['bridge_port']}\n"
        "[Peer]\n"
        f"PublicKey = {client_public}\n"
        f"AllowedIPs = {spec['client_ip']}/32\n"
    )
    return native, listen


def stage_bridge(root: str | Path, slot: int,
                 generator: Callable[[], tuple[str, str]] | None = None,
                 replace: bool = False) -> dict:
    """Stage two 0600 files; does not create VPN profiles or route packets."""
    spec = slot_spec(slot)
    root = Path(root)
    folder = root / "connections" / str(slot)
    marker = folder / "bridge-staging.json"
    native_path = folder / "native-client.conf"
    bridge_path = folder / "wg-bridge.conf"
    if not replace and any(p.exists() for p in (marker, native_path, bridge_path)):
        raise BridgeError("Bridge already staged in slot; use --replace")
    if replace and not marker.exists():
        raise BridgeError("Refusing to overwrite an unowned bridge configuration")
    if marker.exists():
        try:
            old = json.loads(marker.read_text(encoding="utf-8"))
            if old.get("schema") != 1 or old.get("slot") != slot:
                raise ValueError()
        except (OSError, ValueError, AttributeError) as exc:
            raise BridgeError("Existing bridge ownership record is invalid") from exc
    gen = generator or generate_keypair
    client = gen()
    bridge = gen()
    native, listen = configs(slot, client, bridge)
    # Changing a live bridge identity would strand native UniFi peers. There
    # is intentionally NO API call here that could change an active profile.
    atomic_write(native_path, native.encode("utf-8"))
    atomic_write(bridge_path, listen.encode("utf-8"))
    marker_data = {
        "schema": 1, "slot": slot, "status": "staged-only",
        "bridge": spec["bridge"], "tun": spec["tun"],
        "loopback_endpoint": f"127.0.0.1:{spec['bridge_port']}",
        "client_ip": spec["client_ip"],
        "bridge_ip": spec["bridge_ip"],
        "native_config_sha256": hashlib.sha256(native.encode()).hexdigest(),
    }
    atomic_write(marker, (json.dumps(marker_data, indent=2) + "\n").encode())
    return marker_data
