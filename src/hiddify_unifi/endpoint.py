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
import json
from pathlib import Path
import re
from typing import Callable

from .bridge import BridgeError, configs, generate_keypair
from .engine import (EngineConfigError, MAX_CONFIG_BYTES, TUN_MTU, config_bytes,
                     render_core_config, slot_spec)
from .subscriptions import (SubscriptionError, SubscriptionStore,
                            endpoints_from_config, parse_config_with_core)

OWNER = "iskyneon/hiddify-unifi-managed"
IDENTITY_FIELDS = frozenset({
    "schema", "owner", "slot", "client_private_key", "client_public_key",
    "bridge_private_key", "bridge_public_key",
})
WG_TAG = "native-wireguard"
HEALTH_TAG = "local-health"
PROXY_TAG = "selected-proxy"
SHADOWTLS_TAG = "selected-shadowtls"
DNS_TAG = "system-dns"
KERNEL_BIND_ADDRESSES = {"inet4_bind_address": "0.0.0.0", "inet6_bind_address": "::"}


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


def render_proxy(parsed: object, endpoint_id: str, health_port: int) -> dict:
    """Render one real proxy with the same DNS/egress policy as managed VPNs.

    This loopback-only form has no WireGuard endpoint or TUN and can therefore
    run as a temporary candidate check without touching an active connection.
    """
    if (type(health_port) is not int or not 1024 <= health_port <= 65535
            or not isinstance(endpoint_id, str)
            or not re.fullmatch(r"[a-f0-9]{16}", endpoint_id)):
        raise EndpointError("Invalid proxy probe identity or local port")
    try:
        outbounds = render_core_config(parsed, endpoint_id, 1)["outbounds"]
    except EngineConfigError as exc:
        raise EndpointError(str(exc)) from exc
    selected = outbounds[0]
    name, protocol = selected["tag"], selected["type"]
    selected["tag"] = PROXY_TAG
    if len(outbounds) == 2:
        selected["detour"] = SHADOWTLS_TAG
        outbounds[1]["tag"] = SHADOWTLS_TAG
    for outbound in outbounds:
        outbound.update(KERNEL_BIND_ADDRESSES)
    transport = selected.get("transport")
    transport_name = ("shadowtls" if len(outbounds) == 2 else
                      transport.get("type", "tcp") if isinstance(transport, dict) else "tcp")
    if not isinstance(transport_name, str) or not re.fullmatch(r"[a-zA-Z0-9]{1,24}", transport_name):
        transport_name = "other"
    config = {
        "log": {"level": "warn", "timestamp": True},
        "inbounds": [{"type": "mixed", "tag": HEALTH_TAG,
                      "listen": "127.0.0.1", "listen_port": health_port}],
        "outbounds": outbounds,
        "dns": {"servers": [{"type": "local", "tag": DNS_TAG,
                              **KERNEL_BIND_ADDRESSES}], "final": DNS_TAG},
        "route": {
            "default_interface": "lo",
            "default_domain_resolver": {"server": DNS_TAG},
            "rules": [
                {"ip_version": 6, "action": "reject"},
                {"ip_cidr": ["127.0.0.0/8"], "action": "reject"},
            ],
            "final": PROXY_TAG,
        },
    }
    # The pinned monitor only recognizes main-table defaults. Loopback keeps
    # the local listener available on UniFi policy routing. Explicit wildcard
    # binds make BOTH the proxy and system DNS use ordinary kernel routing.
    try:
        payload = config_bytes(config)
    except EngineConfigError as exc:
        raise EndpointError("Managed connection configuration is too large") from exc
    return {"config": payload, "health_port": health_port,
            "metadata": {"endpoint_id": endpoint_id, "name": name,
                         "protocol": protocol, "transport": transport_name,
                         "health_port": health_port}}


def render(parsed: object, endpoint_id: str, slot: int, identity: dict) -> dict:
    """Add the stable native WireGuard identity to the common proxy renderer."""
    spec = _slot(slot)
    identity = validate_identity(identity, slot)
    health_port = 53100 + slot
    proxy = render_proxy(parsed, endpoint_id, health_port)
    try:
        native, _ = configs(slot,
                            (identity["client_private_key"], identity["client_public_key"]),
                            (identity["bridge_private_key"], identity["bridge_public_key"]))
        native = native.replace(f"MTU = {TUN_MTU}\n", f"DNS = 1.1.1.1\nMTU = {TUN_MTU}\n")
    except BridgeError as exc:
        raise EndpointError(str(exc)) from exc
    config = json.loads(proxy["config"])
    config["endpoints"] = [{
        "type": "wireguard", "tag": WG_TAG, "system": False,
        "address": [spec["bridge_ip"] + "/32"], "mtu": TUN_MTU,
        "private_key": identity["bridge_private_key"],
        "listen_port": spec["bridge_port"], "bind_interface": "lo",
        "peers": [{"public_key": identity["client_public_key"],
                   "allowed_ips": ["0.0.0.0/0"]}],
    }]
    # A userspace endpoint rewrites its own address to loopback before routing.
    # Block both forms and never register a host TUN forwarding shortcut.
    config["route"]["rules"][1]["ip_cidr"].insert(0, spec["bridge_ip"] + "/32")
    try:
        payload = config_bytes(config)
    except EngineConfigError as exc:
        raise EndpointError("Managed connection configuration is too large") from exc
    metadata = {**proxy["metadata"], "slot": slot, "bridge_port": spec["bridge_port"]}
    return {"config": payload, "identity": identity, "native_config": native,
            "metadata": metadata, "health_port": health_port}


def migrate_managed_config(payload: bytes, slot: int, identity: dict) -> bytes:
    """Upgrade only an exact old or current generated configuration, in memory.

    The caller must verify its managed ownership and recorded content hash
    before saving this result. Rebuilding the complete boundary with the saved
    identity rejects changed listeners, peers, routes, or added config sections.
    The selected proxy is retained, including its hostname and credentials;
    only our exact wildcard bind fields may be removed before re-rendering.
    """
    _slot(slot)
    identity = validate_identity(identity, slot)
    message = "Existing managed configuration is not recognized; refusing migration"

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError()
            result[key] = value
        return result

    def invalid_constant(_):
        raise ValueError()

    try:
        if not isinstance(payload, bytes) or not payload or len(payload) > MAX_CONFIG_BYTES:
            raise ValueError()
        actual = json.loads(payload.decode("utf-8"), object_pairs_hook=unique_object,
                            parse_constant=invalid_constant)
        if (not isinstance(actual, dict) or not isinstance(actual.get("outbounds"), list)
                or len(actual["outbounds"]) not in (1, 2)
                or not isinstance(actual["outbounds"][0], dict)
                or actual["outbounds"][0].get("tag") != PROXY_TAG):
            raise ValueError()
        outbounds = copy.deepcopy(actual["outbounds"])
        for selected in outbounds:
            if not isinstance(selected, dict):
                raise ValueError()
            for field, value in KERNEL_BIND_ADDRESSES.items():
                if field in selected:
                    if selected[field] != value:
                        raise ValueError()
                    del selected[field]
        parsed = {"outbounds": outbounds}
        endpoint_id = endpoints_from_config(parsed)[0]["id"]
        current_payload = render(parsed, endpoint_id, slot, identity)["config"]
        legacy = json.loads(current_payload)
        del legacy["dns"]
        del legacy["route"]["default_interface"]
        del legacy["route"]["default_domain_resolver"]
        for outbound in legacy["outbounds"]:
            for field in KERNEL_BIND_ADDRESSES:
                del outbound[field]
        # Canonical JSON comparison also distinguishes true from 1 and false
        # from 0; ordinary Python container equality would accept those changes.
        if config_bytes(actual) not in (current_payload, config_bytes(legacy)):
            raise ValueError()
        return current_payload
    except (UnicodeError, ValueError, TypeError, IndexError, RecursionError, SubscriptionError,
            EngineConfigError) as exc:
        raise EndpointError(message) from exc


def prepare(root: str | Path, slot: int, alias: str, endpoint_id: str,
            existing_identity: dict | None = None, *, parser: Callable | None = None,
            key_generator: Callable | None = None) -> dict:
    """Read a saved subscription and build a managed connection without writes.

    Reusing the owned identity keeps the native VPN profile valid when its
    remote server changes. The manager serializes writes and enforces 0700
    directories / 0600 identity, Core, and native client configuration files.
    Core's subscription parser is used for source conversion. A successful
    parse alone does not establish remote connectivity or a native handshake.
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
