# Hiddify UniFi

**Experimental native Hiddify VPN client integration for UniFi gateways.**

[![Python CI](https://github.com/iskyneon/hiddify-unifi/actions/workflows/ci.yml/badge.svg)](https://github.com/iskyneon/hiddify-unifi/actions/workflows/ci.yml)
[![Routing Integration](https://github.com/iskyneon/hiddify-unifi/actions/workflows/route-guard.yml/badge.svg)](https://github.com/iskyneon/hiddify-unifi/actions/workflows/route-guard.yml)
[![ARM64 Core](https://github.com/iskyneon/hiddify-unifi/actions/workflows/core-bundle.yml/badge.svg)](https://github.com/iskyneon/hiddify-unifi/actions/workflows/core-bundle.yml)
[![Live WG to TUN](https://github.com/iskyneon/hiddify-unifi/actions/workflows/live-wg-tun.yml/badge.svg)](https://github.com/iskyneon/hiddify-unifi/actions/workflows/live-wg-tun.yml)
![status](https://img.shields.io/badge/status-pre--alpha-orange)
![target](https://img.shields.io/badge/target-Linux%20ARM64-blue)

**Status: pre-alpha — not a production installer.**
The official ARM64 Core and real WS/XHTTP/HTTP forwarding have passed live CI.
The gateway control plane includes a **disabled-only** native UniFi VPN Client
and PBR provisioning module with guarded rollback. A new read-only companion
panel exposes a sanitized overview and a PBR **preview** via the authenticated
UniFi nginx proxy. No web endpoint can activate or delete VPN/PBR objects.
No gateway configuration has been changed by this project.

## One-command UDM Pro **preview** (not yet a VPN)

The one-command bootstrap is now committed as [install.sh](install.sh).
It has passed a real GitHub source-download + read-only preflight on an ARM64
CI runner. **No live UniFi gateway has been used to verify installation.**
Run only on a test gateway or after a configuration backup.

Check without installation:

```bash
curl -fsSL "https://raw.githubusercontent.com/iskyneon/hiddify-unifi/main/install.sh" -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh --check
```

To install the **read-only** diagnostics/UI page after preflight:

```bash
curl -fsSL "https://raw.githubusercontent.com/iskyneon/hiddify-unifi/main/install.sh" -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh --check && bash /tmp/hiddify-install.sh --install-readonly
```

Open: `https://YOUR-UNIFI-GATEWAY/proxy/network/hiddify-native/ui`
while authenticated in UniFi. This standalone companion is **not** registered
under Settings > VPN, cannot activate Hiddify Core, and cannot create
or enable PBR. The subscription secret used by GitHub Actions is not
transferred to the gateway.

Check installation:

```bash
bash /tmp/hiddify-install.sh --status
```

Remove only the read-only preview (preserves AmneziaWG and
`/data/hiddify-native`):

```bash
bash /tmp/hiddify-install.sh --remove-readonly
```

See [panel setup and security limitations](docs/ui-preview.md).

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
| Read-only UniFi environment checks | Implemented |
| Native WireGuard client/port inventory | Implemented (no mutation) |
| Offline single-endpoint TUN config renderer | Implemented; no engine start on gateway |
| Local WireGuard bridge configuration staging | Implemented; no host listener |
| Namespace-only ingress route guard | Linux namespace integration tested |
| Official ARM64 Hiddify Core test bundle | GitHub Actions, verified on Linux ARM64; UniFi untested |
| Kernel WG -> Core TUN local dataplane | Verified on isolated Linux ARM64 CI; test harness only |
| VLESS WS + XHTTP profile parsing | Verified on Linux ARM64 |
| **Live remote HTTPS and UDP DNS over WG → TUN** | **Verified on separate Linux ARM64 runners: VLESS WS, XHTTP, HTTP** |
| **Crash fail-closed with working namespace WAN** | **Verified for all three transports on CI** |
| Native UniFi profile cryptographic identity check | Implemented read-only; hardware pending |
| Native VPN Client + PBR create (disabled only) | **Implemented in control module; 100% mocked UniFi API tests** |
| Scoped conflict check and rollback journal | **Implemented and tested; hardware pending** |
| Read-only authenticated UniFi companion panel | **Implemented, Linux CI-tested; UDM Pro hardware pending** |
| LAN-specific VPN/PBR preview endpoint | **Implemented without mutation** |
| AWG-safe nginx route composition and rollback | **Implemented and tested; on-device pending** |
| Read-only preview installer and removal | **Opt-in script; not run on a gateway** |
| Native Settings → VPN menu entry | Not installed; requires AWG-compatible compositor |
| Production gateway egress and PBR activation | Not implemented |
| Production installer / release | Not implemented |

## Native UniFi integration (experimental)

The [native UniFi pilot](docs/native-unifi-pilot.md) adds:
- Strict localhost-only API transport targeting the Network backend.
- Offline planning, explicit-target selection and collision checks.
- Creation of a **disabled** native WireGuard client and a **disabled** PBR
  with `kill_switch_enabled=true`.
- Private transaction journal and reverse-order, identity-checked rollback.
- Refusal to modify Amnezia UniFi objects or enable all-client routing.

All writes are exercised only with a simulated API in CI. The module is **not**
called from the command line and must only be integrated with a locally
authenticated administrator panel after on-device compatibility checks.

## Read-only UniFi companion panel

A new [read-only web panel](docs/ui-preview.md) is available in source under
[web/](web/). It contains Overview, Subscriptions, Connections and
UniFi Integration previews. It uses a dedicated authenticated nginx route and
a restricted Unix socket and does not change native VPN profiles, PBR or
AmneziaWG. A safe, disabled-only PBR preview is available; **no activation or
deletion endpoint exists**.

Read-only local preflight, without installation:

    bash deploy/preview.sh --check

An optional lab-only installation is documented in [UI preview guide](docs/ui-preview.md).
It does **not** register a new Settings > VPN menu item: doing so safely
requires composing with Amnezia UniFi's existing managed JS patch. The
read-only route and service have not been tested on physical UDM Pro hardware.

## Private live subscription tests

A manual GitHub Actions workflow can check actual Hiddify Manager subscription
parsing and send bounded HTTPS requests through real VLESS/WS, XHTTP and other
compatible endpoints. **The subscription URL is never committed or printed.**

1. Add repository Actions secret `HIDDIFY_SUBSCRIPTION_URL` using
   [GitHub Settings → Actions secrets](https://github.com/iskyneon/hiddify-unifi/settings/secrets/actions).
   Paste the private URL there, not into a commit or workflow input.
2. Run [Private Live Hiddify Subscription Test](https://github.com/iskyneon/hiddify-unifi/actions/workflows/live-subscription.yml).
3. Review only sanitized transport results in the workflow log.

See [Live subscription testing](docs/live-testing.md). Without the secret,
the manual workflow explicitly refuses to run. The separate
[Live WG → TUN end-to-end workflow](https://github.com/iskyneon/hiddify-unifi/actions/workflows/live-wg-tun.yml)
runs only on changes to its own test files (or manual dispatch) and uses
the existing secret. It makes actual outbound connections from disposable
ARM64 GitHub runners; no gateway is modified.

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

Choose an endpoint ID from the subscription listing. Stage an isolated TUN
configuration and a local native WireGuard profile **offline**:

    hiddify-unifi --home /tmp/hiddify-dev --core /path/to/hiddify-core engine render myvpn ENDPOINT_ID 1
    hiddify-unifi --home /tmp/hiddify-dev bridge render 1

The bridge step requires `wg` from wireguard-tools. Nothing is installed into
UniFi Network by these commands.

A staged profile can be compared *read-only* to native UniFi WireGuard
client identity (key, peer, loopback endpoint and interface IP):

    hiddify-unifi --home /data/hiddify-native native verify 1

This command requires a staged native WireGuard config and an accessible
UDAPI. It cannot create, overwrite or delete any native VPN or PBR object.

For the isolated namespace and route-guard preview:

    hiddify-unifi namespace plan
    hiddify-unifi guard plan 1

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
