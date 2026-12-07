"""Offline, single-endpoint Hiddify Core configuration renderer.

No core subprocess is started as a VPN. Rendered TUN has auto_route and
auto_redirect disabled: a separate, verified namespace-local route guard must
deliver packets to it. This module never creates UniFi profiles or PBR rules.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import tempfile
from typing import Callable

from .subscriptions import (SubscriptionError, SubscriptionStore,
                            atomic_write, endpoints_from_config,
                            parse_config_with_core)

# Conservative allowlist for the initial experimental dataplane. A "direct"
# outbound is NEVER a valid choice for a Hiddify UniFi native VPN profile.
PROXY_TYPES = frozenset({
    "vless", "vmess", "trojan", "shadowsocks", "hysteria2",
    "hysteria", "tuic", "naive", "mieru", "shadowtls",
})
MAX_CONFIG_BYTES = 2 * 1024 * 1024
TUN_MTU = 1280


class EngineConfigError(ValueError):
    """User-safe error: never include raw endpoint configuration in messages."""


def slot_spec(slot: int) -> dict:
    """Collision-resistant names and subnets, distinct from Amnezia UniFi."""
    if type(slot) is not int or not 1 <= slot <= 4:
        raise EngineConfigError("Only slots 1-4 are supported")
    return {
        "slot": slot,
        "tun": f"hidt{slot}",
        "bridge": f"hidb{slot}",
        "bridge_ip": f"10.254.244.{slot * 4 + 1}",
        "client_ip": f"10.254.244.{slot * 4 + 2}",
        "bridge_port": 53000 + slot,
        "tun_address": f"172.30.240.{slot * 4 + 1}/30",
        "route_table": 2400 + slot,
        "rule_priority": 5400 + slot,
    }


def _has_detour(value: object) -> bool:
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "detour" and child:
                return True
            if _has_detour(child):
                return True
    if isinstance(value, list):
        return any(_has_detour(child) for child in value)
    return False


def render_core_config(parsed: object, endpoint_id: str, slot: int) -> dict:
    """Select one concrete proxy, with no inherited direct/bypass rules."""
    spec = slot_spec(slot)
    try:
        entries = endpoints_from_config(parsed)
    except SubscriptionError as exc:
        raise EngineConfigError("Invalid upstream proxy configuration") from exc
    selected = [e for e in entries if e["id"] == endpoint_id]
    if len(selected) != 1:
        raise EngineConfigError("Selected endpoint is not present in the subscription")
    candidate = selected[0]
    if candidate["protocol"] not in PROXY_TYPES:
        raise EngineConfigError("Protocol is not yet supported by the isolated renderer")
    raw = parsed.get("outbounds")
    matching = [o for o in raw if isinstance(o, dict) and o.get("type") == candidate["protocol"]
                and o.get("tag") == candidate["name"]]
    if len(matching) != 1:
        raise EngineConfigError("Ambiguous endpoint identity")
    outbound = copy.deepcopy(matching[0])
    if _has_detour(outbound):
        raise EngineConfigError("Chained outbound detours require a separate validation stage")
    for field in ("bind_interface", "routing_mark", "inet4_bind_address",
                  "inet6_bind_address"):
        if outbound.get(field):
            raise EngineConfigError("Endpoint overrides the isolated egress interface")
    # Keep only this proxy: no selectors, automatic best-server, or direct bypass.
    # Do NOT copy the source inbound, route, DNS, Clash API or experimental settings.
    return {
        "log": {"level": "warn", "timestamp": True},
        "inbounds": [{
            "type": "tun",
            "tag": "hiddify-native-in",
            "interface_name": spec["tun"],
            "address": [spec["tun_address"]],
            "mtu": TUN_MTU,
            "auto_route": False,
            "auto_redirect": False,
            "strict_route": False,
        }],
        "outbounds": [outbound],
        "route": {"final": candidate["name"]},
    }


def config_bytes(config: dict) -> bytes:
    payload = (json.dumps(config, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":")) + "\n").encode("utf-8")
    if len(payload) > MAX_CONFIG_BYTES:
        raise EngineConfigError("Generated engine configuration is too large")
    return payload


def stage_engine_config(root: Path | str, alias: str, endpoint_id: str,
                        slot: int, core_binary: str, replace: bool = False,
                        parser: Callable[[bytes, str], dict] | None = None) -> dict:
    """Validate (with Hiddify Core), then write private offline staging files.

    Does not start Hiddify Core. Does not provision a native UniFi profile.
    Does not change network interfaces, routes, firewall or DNS.
    """
    spec = slot_spec(slot)
    root = Path(root)
    store = SubscriptionStore(root, core_binary=core_binary)
    record = store.show(alias)
    if not any(item.get("id") == endpoint_id for item in record["endpoints"]):
        raise EngineConfigError("Endpoint is not registered under the saved subscription")
    raw = store.config_path(alias).read_bytes()
    parse = parser or parse_config_with_core
    config = render_core_config(parse(raw, core_binary), endpoint_id, slot)
    payload = config_bytes(config)
    # Upstream parse validates that generated JSON can be read by the core.
    # A fixture parser can be injected by unit tests without a live subprocess.
    validated = parse(payload, core_binary)
    if (not isinstance(validated, dict) or not isinstance(validated.get("outbounds"), list)
            or not any(isinstance(item, dict) and item.get("tag") == config["route"]["final"]
                       and item.get("type") == config["outbounds"][0]["type"]
                       for item in validated["outbounds"])):
        raise EngineConfigError("Generated outbound configuration validation failed")
    folder = root / "connections" / str(slot)
    manifest_path = folder / "staging.json"
    if manifest_path.exists():
        try:
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise EngineConfigError("Existing staging record is not readable") from exc
        if not replace:
            raise EngineConfigError("Slot already has staged configuration; use --replace")
    elif (folder / "engine.json").exists():
        raise EngineConfigError("Unknown existing engine configuration; refusing overwrite")
    digest = hashlib.sha256(payload).hexdigest()
    manifest = {
        "schema": 1, "slot": slot, "alias": alias, "endpoint_id": endpoint_id,
        "protocol": next(x["protocol"] for x in record["endpoints"] if x["id"] == endpoint_id),
        "tun": spec["tun"], "bridge": spec["bridge"], "sha256": digest,
        "status": "staged-only",
    }
    atomic_write(folder / "engine.json", payload)
    atomic_write(manifest_path, (json.dumps(manifest, indent=2) + "\n").encode())
    return manifest
