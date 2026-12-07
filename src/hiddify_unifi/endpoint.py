"""One native UniFi WireGuard client backed by one Hiddify proxy.

The WireGuard endpoint is a userspace listener restricted to the host loopback
interface. It does not create a TUN device, modify routes, or inherit routing
from a subscription. The connection manager owns all persistent files and
stores this module's results in its protected managed/<slot> directory.
"""
from __future__ import annotations

import base64
import binascii
import copy
from pathlib import Path
import re
from typing import Callable

from .bridge import BridgeError, configs, generate_keypair
from .engine import EngineConfigError, TUN_MTU, config_bytes, render_core_config, slot_spec
from .subscriptions import SubscriptionError, SubscriptionStore, parse_config_with_core

OWNER = "iskyneon/hiddify-unifi-managed"
IDENTITY_FIELDS = frozenset({
    "schema", "owner", "slot", "client_private_key", "client_public_key",
    "bridge_private_key", "bridge_public_key",
})
WG_TAG = "native-wireguard"
HEALTH_TAG = "local-health"
PROXY_TAG = "selected-proxy"


class EndpointError(ValueError):
    """A user-safe error; never contains configuration or key material."""


def _slot(slot: int) -> dict:
    try:
        return slot_spec(slot)
    except EngineConfigError as exc:
        raise EndpointError("Invalid managed connection slot") from exc


def validate_identity(identity: object, slot: int) -> dict:
    """Validate the complete owned identity without changing any key."""
    _slot(slot)
    if (not isinstance(identity, dict) or set(identity) != IDENTITY_FIELDS
            or type(identity.get("schema")) is not int or identity["schema"] != 1
            or identity.get("owner") != OWNER
            or type(identity.get("slot")) is not int or identity["slot"] != slot):
        raise EndpointError("Managed WireGuard identity is invalid")
    for field in IDENTITY_FIELDS - {"schema", "owner", "slot"}:
        value = identity[field]
        try:
            if not isinstance(value, str):
                raise ValueError()
            raw = base64.b64decode(value, validate=True)
            if (len(raw) != 32 or not any(raw)
                    or base64.b64encode(raw).decode("ascii") != value):
                raise ValueError()
        except (ValueError, binascii.Error) as exc:
            raise EndpointError("Managed WireGuard identity contains an invalid key") from exc
    if (identity["client_private_key"] == identity["bridge_private_key"]
            or identity["client_public_key"] == identity["bridge_public_key"]):
        raise EndpointError("Native client and local endpoint identities must be distinct")
    return copy.deepcopy(identity)


def new_identity(slot: int, generator: Callable | None = None) -> dict:
    """Generate a native peer and server pair, once for a managed slot."""
    _slot(slot)
    generate = generator or generate_keypair
    try:
        client_private, client_public = generate()
        bridge_private, bridge_public = generate()
    except (BridgeError, OSError, TypeError, ValueError) as exc:
        raise EndpointError("Could not generate the managed WireGuard identity") from exc
    return validate_identity({
        "schema": 1, "owner": OWNER, "slot": slot,
        "client_private_key": client_private, "client_public_key": client_public,
        "bridge_private_key": bridge_private, "bridge_public_key": bridge_public,
    }, slot)


def render(parsed: object, endpoint_id: str, slot: int, identity: dict) -> dict:
    """Render the production configuration; usable unchanged by the live test.

    All IPv4 source addresses are allowed for the *one authenticated peer*.
    UniFi may preserve a forwarded LAN source or translate it to the native
    WireGuard address; both use this same cryptographic peer and return path.
    No IPv6 route is advertised to the native client in this implementation.
    """
    spec = _slot(slot)
    identity = validate_identity(identity, slot)
    if not isinstance(endpoint_id, str) or not re.fullmatch(r"[a-f0-9]{16}", endpoint_id):
        raise EndpointError("Invalid selected server identity")
    try:
        selected = render_core_config(parsed, endpoint_id, slot)["outbounds"][0]
        name, protocol = selected["tag"], selected["type"]
        selected["tag"] = PROXY_TAG
        native, _ = configs(slot,
                            (identity["client_private_key"], identity["client_public_key"]),
                            (identity["bridge_private_key"], identity["bridge_public_key"]))
        native = native.replace(f"MTU = {TUN_MTU}\n", f"DNS = 1.1.1.1\nMTU = {TUN_MTU}\n")
    except (EngineConfigError, BridgeError) as exc:
        raise EndpointError(str(exc)) from exc
    transport = selected.get("transport")
    transport_name = transport.get("type", "tcp") if isinstance(transport, dict) else "tcp"
    if not isinstance(transport_name, str) or not re.fullmatch(r"[a-zA-Z0-9]{1,24}", transport_name):
        transport_name = "other"
    health_port = 53100 + slot
    config = {
        "log": {"level": "warn", "timestamp": True},
        "endpoints": [{
            "type": "wireguard", "tag": WG_TAG, "system": False,
            "address": [spec["bridge_ip"] + "/32"], "mtu": TUN_MTU,
            "private_key": identity["bridge_private_key"],
            "listen_port": spec["bridge_port"], "bind_interface": "lo",
            "peers": [{"public_key": identity["client_public_key"],
                       "allowed_ips": ["0.0.0.0/0"]}],
        }],
        "inbounds": [{"type": "mixed", "tag": HEALTH_TAG,
                      "listen": "127.0.0.1", "listen_port": health_port}],
        "outbounds": [selected],
        "route": {
            "rules": [
                {"ip_version": 6, "action": "reject"},
                {"ip_cidr": [spec["bridge_ip"] + "/32", "127.0.0.0/8"],
                 "action": "reject"},
            ],
            "final": PROXY_TAG,
        },
    }
    # In the pinned Core, an endpoint's own address is rewritten to loopback
    # before ordinary routing. Reject both forms and never register a host TUN
    # HostPort, which would give JudgeHostFlow a separate host forwarding path.
    try:
        payload = config_bytes(config)
    except EngineConfigError as exc:
        raise EndpointError("Managed connection configuration is too large") from exc
    metadata = {
        "slot": slot, "endpoint_id": endpoint_id, "name": name,
        "protocol": protocol, "transport": transport_name,
        "health_port": health_port, "bridge_port": spec["bridge_port"],
    }
    return {"config": payload, "identity": identity, "native_config": native,
            "metadata": metadata, "health_port": health_port}


def prepare(root: str | Path, slot: int, alias: str, endpoint_id: str,
            existing_identity: dict | None = None, *, parser: Callable | None = None,
            key_generator: Callable | None = None) -> dict:
    """Read a saved subscription and build a managed connection without writes.

    Reusing the owned identity keeps the native VPN profile valid when its
    remote server changes. The manager serializes writes and enforces 0700
    directories / 0600 identity, Core, and native client configuration files.
    Core's subscription parser is only used for source conversion: it strips
    endpoints, so generated endpoint validation must use a real ``srun``.
    """
    _slot(slot)
    root = Path(root)
    core_binary = str(root / "bin" / "hiddify-core")
    store = SubscriptionStore(root, core_binary=core_binary)
    try:
        record = store.show(alias)
        if not any(item.get("id") == endpoint_id for item in record["endpoints"]):
            raise EndpointError("Selected server is not registered in this subscription")
        raw = store.config_path(alias).read_bytes()
        parsed = (parser or parse_config_with_core)(raw, core_binary)
    except (SubscriptionError, OSError, KeyError, TypeError) as exc:
        raise EndpointError("Saved subscription could not be prepared") from exc
    identity = (new_identity(slot, key_generator) if existing_identity is None
                else validate_identity(existing_identity, slot))
    result = render(parsed, endpoint_id, slot, identity)
    result["metadata"]["alias"] = alias
    return result
