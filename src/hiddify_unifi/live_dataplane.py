"""Prepare one real subscription endpoint for an opt-in isolated ARM64 dataplane test.

Never prints URLs, server IPs, UUIDs, endpoint names, credentials or raw
Hiddify Core logs. Test-only DNS bootstrap occurs before entering a namespace.
"""
from __future__ import annotations

import copy
import ipaddress
import json
import os
from pathlib import Path
import socket
import sys

from .engine import config_bytes
from .live_test import select_candidates, subscription_from_environment, transport_description
from .subscriptions import atomic_write, download_subscription, endpoints_from_config, parse_config_with_core


class LiveDataplaneError(ValueError):
    pass


def choose_endpoint(parsed: dict) -> tuple[dict, str]:
    candidates = select_candidates(parsed, max_nodes=6)
    # WS has already been verified over real HTTPS and is a conservative
    # baseline for the first WG->TUN->real-proxy test. Other transports
    # are eligible once this vertical slice is validated.
    order = {"ws": 0, "xhttp": 1, "http": 2, "tcp": 3}
    ranked = sorted(candidates, key=lambda x: (order.get(x[1], 10), x[1]))
    for config, transport in ranked:
        if config["outbounds"][0].get("type") == "vless":
            return copy.deepcopy(config), transport
    raise LiveDataplaneError("No compatible VLESS endpoint in live subscription")


def pin_egress_hostname(config: dict, resolver=None) -> dict:
    """Resolve the selected remote server before the network namespaces exist.

    Changing the dial destination to an IP preserves TLS SNI and the proxy's
    transport Host. Only affects disposable test configuration (not stored
    subscription).
    """
    resolve = resolver or socket.getaddrinfo
    item = copy.deepcopy(config)
    outbound = item["outbounds"][0]
    server = outbound.get("server")
    port = outbound.get("server_port")
    if not isinstance(server, str) or not server or type(port) is not int:
        raise LiveDataplaneError("Selected endpoint has no supported remote address")
    try:
        addr = ipaddress.ip_address(server)
        if addr.version == 4:
            return item
        raise LiveDataplaneError("IPv6 remote bootstrap is not supported in this test")
    except ValueError:
        pass
    if len(server) > 253:
        raise LiveDataplaneError("Invalid selected server hostname")
    try:
        addresses = resolve(server, port, family=socket.AF_INET, type=socket.SOCK_STREAM)
        ipv4 = next(address[4][0] for address in addresses if address[0] == socket.AF_INET)
        ipaddress.IPv4Address(ipv4)
    except (OSError, ValueError, StopIteration, IndexError, TypeError) as exc:
        raise LiveDataplaneError("Selected remote server could not be resolved on CI runner") from exc
    tls = outbound.get("tls")
    if isinstance(tls, dict) and tls.get("enabled") and not tls.get("server_name"):
        tls["server_name"] = server
    # Do not change the transport headers, e.g. WebSocket Host.
    outbound["server"] = ipv4
    return item


def prepare(core: str, target: str) -> str:
    url = subscription_from_environment()
    data = download_subscription(url)
    parsed = parse_config_with_core(data, core)
    raw, transport = choose_endpoint(parsed)
    result = pin_egress_hostname(raw)
    payload = config_bytes(result)
    atomic_write(Path(target), payload)
    # Do not print endpoint tags or resolved host/IP.
    return transport


def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: python -m hiddify_unifi.live_dataplane CORE TARGET", file=sys.stderr)
        return 2
    try:
        transport = prepare(sys.argv[1], sys.argv[2])
    except Exception:
        # Upstream exception messages can contain endpoint and subscription
        # details; don't let those escape into public CI output.
        print("Live dataplane preparation failed (sensitive details omitted)", file=sys.stderr)
        return 2
    print("Selected actual VLESS/" + transport + " proxy (sensitive fields hidden)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
