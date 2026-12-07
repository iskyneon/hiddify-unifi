# Hiddify UniFi

**Experimental native Hiddify VPN client integration for UniFi gateways.**

[![Python CI](https://github.com/iskyneon/hiddify-unifi/actions/workflows/ci.yml/badge.svg)](https://github.com/iskyneon/hiddify-unifi/actions/workflows/ci.yml)
![status](https://img.shields.io/badge/status-pre--alpha-orange)
![target](https://img.shields.io/badge/target-Linux%20ARM64-blue)

**Status: pre-alpha — not yet a functional VPN client or production installer.**
The initial code implements local subscription management and a fail-closed,
opt-in network namespace prototype. It does not modify native UniFi VPN clients,
firewall rules, routes, PBR, or Network UI assets.

## Planned features

- Dedicated Hiddify Client page in UniFi Network > Settings > VPN.
- Hiddify Manager subscriptions, endpoint selection, updates and metadata.
- VLESS, WebSocket, XHTTP, REALITY and other supported Hiddify Core transports.
- Independent connections, native UniFi policy routing and kill switch.
- Health Check, failover, statistics and events.
- Coexistence with [Amnezia UniFi](https://github.com/iskyneon/amnezia-unifi).

Actual protocol and hardware support must be verified; this is a roadmap.

## Implemented

| Component | State |
| --- | --- |
| Python management CLI | Implemented |
| HTTPS subscription fetch / last-good refresh | Implemented |
| Hiddify Core-powered parsing and endpoint inventory | Implemented |
| Private 0600 storage and offline unit tests | Implemented |
| Read-only UniFi environment checks | Implemented
| Native WireGuard client/port inventory | Implemented (no mutation) |
| Independent fail-closed namespace prototype | Experimental; explicit opt-in |
| Verified upstream Linux ARM64 binary bundle | GitHub Actions workflow; hardware untested |
| Native PBR / encrypted dataplane | Not implemented |
| UniFi Network settings panel | Not implemented |
| Installer / release | Not implemented |

## Development quick start

On a development machine with Python 3.10+:

    python3 -m pip install -e .
    python3 -m unittest discover -s tests -v
    hiddify-unifi --home /tmp/hiddify-dev doctor

On a UniFi gateway, native VPN capacity can be inspected without revealing keys:

    hiddify-unifi native inspect

For subscription validation, provide the official Hiddify Core CLI binary
and a file containing an HTTPS subscription URL:

    hiddify-unifi --home /tmp/hiddify-dev --core /path/to/hiddify-core subscription add myvpn --url-file /path/to/subscription-url.txt
    hiddify-unifi --home /tmp/hiddify-dev subscription list
    hiddify-unifi --home /tmp/hiddify-dev subscription show myvpn

For the isolated namespace preview:

    hiddify-unifi namespace plan

See [Development and safety](docs/development.md) before any test on a gateway.

## Platform target

Initial target: **UDM Pro — UniFi OS 6.0.19 / Network 11.1.61 (ARM64)**.
No compatibility claim is made until physical testing. Amnezia UniFi's
awgm namespace, settings assets and VPN slots are intentionally untouched.

## Architecture

LAN → UniFi native PBR → local adapter → isolated namespace → Hiddify Core
→ selected endpoint. This is the intended future data path, not deployed code.

See [Architecture](docs/architecture.md).

## Upstream

- [Hiddify Core](https://github.com/hiddify/hiddify-core)
- [Hiddify Core router mode](https://github.com/hiddify/hiddify-core/blob/main/docs/router-mode.md)
- [Amnezia UniFi](https://github.com/iskyneon/amnezia-unifi)

Independent community project, not affiliated with Ubiquiti or Hiddify.
