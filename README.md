## Native interface update fix (alpha.5)

Hiddify installs and updates its own native UniFi interface. **Amnezia UniFi is
not required.** Generated and served assets are verified after installation.
If AmneziaWG already owns the interface patches, Hiddify cooperates with its
compositor to preserve both tabs.
Previously, alpha.4 staged the new JavaScript but an already installed native
tab could continue showing the older embedded copy. A registered Hiddify route
alone did not prove the module had been updated.

The native panel displays its UI and backend versions and opens **UniFi
Integration**. The standalone page also supports the complete disabled-object
workflow. LAN selection is explicit, and changing a preview invalidates its
confirmation. Network API identifiers accept both ObjectId and UUID formats.

An upgrade does not create a VPN Client by itself. Complete the flow below to
create a profile visible in the native **Settings → VPN → VPN Client** list.

## Experimental native UniFi VPN/PBR pilot

This release includes a **disabled-only** native UniFi integration flow in
**Settings → VPN → Hiddify Client → UniFi Integration**. Administrators may:

1. Stage the selected subscription server's TUN configuration and a private
   kernel WireGuard bridge identity (no host networking changes).
2. Choose one existing corporate LAN, preview exact UniFi changes.
3. With explicit confirmation, create a **disabled** native WireGuard
   VPN Client and **disabled** kill-switch PBR policy in UniFi Network.
4. Inspect owned UniFi objects and roll them back only after exact identity,
   state and cryptographic binding verification.

**No client LAN traffic is redirected by this version**. This opt-in pilot is
for validating real UniFi Network API object creation on the UDM Pro, not for
production routing. Existing AWG profiles are never adopted or modified.

The experimental host-native Core TUN dataplane and its fail-closed routing
guard are implemented separately in
[src/hiddify_unifi/native_dataplane.py](src/hiddify_unifi/native_dataplane.py).
WS and XHTTP real WG → TUN → remote HTTPS + UDP DNS have passed
[isolated Linux ARM64 tests](https://github.com/iskyneon/hiddify-unifi/actions/runs/47858377317).
**Do not manually start this dataplane on a production UDM Pro.**
The on-gateway firewall interaction, real native VPN enable/disable, PBR
activation and reliable runtime recovery still need hardware verification.

On a gateway without AmneziaWG, Hiddify owns its generated UI assets, backups,
cache invalidation and periodic maintenance. When a compatible AmneziaWG
compositor already owns the vendor assets, Hiddify invokes that shared owner
under its locks. This coexistence path does not restart AmneziaWG tunnels.
An incomplete or incompatible existing patch causes an explicit error before
unknown files are overwritten.

# Hiddify UniFi

**Experimental native Hiddify VPN client integration for UniFi gateways.**

[![Python CI](https://github.com/iskyneon/hiddify-unifi/actions/workflows/ci.yml/badge.svg)](https://github.com/iskyneon/hiddify-unifi/actions/workflows/ci.yml)
[![Routing Integration](https://github.com/iskyneon/hiddify-unifi/actions/workflows/route-guard.yml/badge.svg)](https://github.com/iskyneon/hiddify-unifi/actions/workflows/route-guard.yml)
[![ARM64 Core](https://github.com/iskyneon/hiddify-unifi/actions/workflows/core-bundle.yml/badge.svg)](https://github.com/iskyneon/hiddify-unifi/actions/workflows/core-bundle.yml)
[![Live WG to TUN](https://github.com/iskyneon/hiddify-unifi/actions/workflows/live-wg-tun.yml/badge.svg)](https://github.com/iskyneon/hiddify-unifi/actions/workflows/live-wg-tun.yml)
![status](https://img.shields.io/badge/status-pre--alpha-orange)
![target](https://img.shields.io/badge/target-Linux%20ARM64-blue)

**Status: pre-alpha — functional test client and web UI, NOT production PBR.**
The official ARM64 Core and real WS/XHTTP/HTTP forwarding have passed live CI.
A functional, hardened on-gateway Core service now supports subscription
import, manual endpoint selection, Connect, Disconnect and real HTTPS probes
through a localhost-only SOCKS5/HTTP proxy. These same operations are exposed
in the authenticated UniFi companion panel. **Gateway LAN routing via native
UniFi VPN Client / PBR is not enabled.** Native object creation and traffic
forwarding still require physical UDM Pro validation.

## Native UniFi Network integration

**Hiddify UniFi v0.1.0-alpha.5** includes its own React module,
[web/native-panel.js](web/native-panel.js), with native UniFi controls.
The module is staged in private Hiddify-owned storage. Hiddify's own structural
adapter installs the native card and route, preserves verified original assets,
and refuses unfamiliar UI structures.

**Optional coexistence:** an already installed **Amnezia UniFi v0.5.1** supports
composing Hiddify's checksum-verified module alongside its own settings tab.
Hiddify uses that existing owner to avoid conflicting patches. A gateway with
no Amnezia installation uses the independent Hiddify adapter automatically.

The native Hiddify tab is located at:
`UniFi Network → Settings → VPN → Hiddify Client`.

**Scope:** real subscriptions, Connect/Disconnect and HTTPS 204 through
a local-only Hiddify proxy. Transparent LAN PBR is not active in this test
release. HTTP 400 during Connect is now reported with a sanitized systemd
result/exit code rather than disappearing after refresh; a real UDM Pro
process failure still needs on-device verification.

## Install functional client + web UI in one command (experimental)

The one-command bootstrap is [install.sh](install.sh).
Like `amnezia-unifi`, our ARM64 binary is committed to
[src/bin/hiddify-core](src/bin/hiddify-core), and the complete product
is published as **[Hiddify UniFi v0.1.0-alpha.5](https://github.com/iskyneon/hiddify-unifi/releases/tag/v0.1.0-alpha.5)**.
The installer downloads one verified `.run` containing the precompiled Core,
Python backend, HTML/CSS/JS panel and systemd services. It installs a hardened
systemd service and the authenticated UniFi companion web panel. The client
has a loopback-only SOCKS5/HTTP listener and does not change WAN, native UniFi
VPN Client, PBR, or existing AmneziaWG objects. Hardware compatibility is
unverified; make a gateway configuration backup first.

Check the environment without installation:

```bash
curl -fsSL "https://raw.githubusercontent.com/iskyneon/hiddify-unifi/main/install.sh" -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh --check
```

Install the test client **and** web interface in one command:

```bash
curl -fsSL "https://raw.githubusercontent.com/iskyneon/hiddify-unifi/main/install.sh" -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh --install-test
```

After installation open `https://YOUR-UNIFI-GATEWAY/proxy/network/hiddify-native/ui`
in an authenticated UniFi administrator session:

1. **Subscriptions → Add a subscription** (paste the private HTTPS URL).
2. **Local proxy test → choose subscription and endpoint → Connect** (or
   **Connections → Start local proxy** in the native panel).
3. Press **Test HTTPS**. A pass means HTTPS 204 was reached via the selected proxy.
4. Press **Disconnect** to stop Core.

To create the native UniFi VPN Client, open **UniFi Integration** instead:

1. Select the saved subscription and server, then stage the private configuration.
2. Enter a profile name and explicitly select one LAN for the disabled PBR.
3. Preview the changes, check the confirmation, and create the disabled VPN Client
   and PBR. The result must be `ready-disabled` with verified objects.
4. Open **Settings → VPN → VPN Client** to inspect the new profile. Activation
   and LAN traffic forwarding remain unavailable in this release.

The GitHub Actions subscription secret is **not** automatically copied to
the gateway. You must import your own subscription once through the UI.

To verify from the gateway shell when Core is connected:

```bash
curl --socks5-hostname 127.0.0.1:53180 -sS -o /dev/null -w '%{http_code}\n' https://cp.cloudflare.com/generate_204
```

Expected result: `204`.

If an older experimental client is **already installed**, disconnect from
the web UI first and update the **entire product together** from one
release (Core, backend and HTML/JS; subscriptions and AmneziaWG preserved):

```bash
bash /tmp/hiddify-install.sh --upgrade-test
```

Check status:

```bash
bash /tmp/hiddify-install.sh --status
```

Remove test client + web UI (preserves subscriptions and AmneziaWG):

```bash
bash /tmp/hiddify-install.sh --remove-test
```

The local proxy test and disabled native object provisioning are separate
operations. Transparent LAN routing still requires gateway validation.
See [functional test guide](docs/functional-test.md).

## Planned features

- Verified native VPN/PBR activation and traffic forwarding on the gateway.
- Multiple independent running connections.
- Health checks, failover, statistics and events.
- Automatic runtime recovery verified on physical UniFi hardware.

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
| Native VPN Client + PBR create (disabled only) | **Implemented in authenticated UI and control module; mocked UniFi API tests** |
| Scoped conflict check and rollback journal | **Implemented and tested; hardware pending** |
| Functional localhost Core test client (SOCKS5/HTTP) | **Implemented; live import/connect/HTTPS/stop passed ARM64 CI** |
| Web UI subscription import, endpoint selection, Connect/Disconnect/Test | **Implemented; UDM Pro hardware pending** |
| Authenticated UniFi companion panel | **Implemented and CI-tested; on-device pending** |
| LAN-specific VPN/PBR preview endpoint | **Implemented without gateway mutation** |
| AWG-safe nginx route composition and rollback | **Implemented and tested; on-device pending** |
| One-command complete test client + web UI .run release | **GitHub Actions build and bundled upgrade cycle tested; alpha.5 physical verification pending** |
| Native Settings → VPN menu entry | Independent Hiddify adapter; optional shared-owner coexistence |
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

CI exercises these writes with a simulated Network API. The installed local
administrator panel exposes this disabled-only flow with explicit confirmation;
the installer itself creates no native VPN/PBR objects.

## Authenticated UniFi companion panel

The authenticated [web panel](docs/functional-test.md) provides
Overview, Subscriptions, Connections, Local proxy test and UniFi Integration.
The local proxy test starts/stops a loopback-only Hiddify proxy. UniFi
Integration stages a server and provides preview, confirmed disabled creation,
inspection and guarded removal of owned native VPN/PBR objects. It uses a
dedicated authenticated nginx route and a restricted UNIX socket.

Read-only local preflight, without installation:

    bash deploy/preview.sh --check

The historical panel-only installation is documented in
[UI preview guide](docs/ui-preview.md). Use the complete product installer for
the native Settings → VPN tab and current provisioning workflow.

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
No dataplane compatibility claim is made until physical testing. Existing
AmneziaWG tunnels, namespaces and VPN slots are preserved. Interface updates
cooperate with its compositor only when it is already installed.

## Architecture

LAN → UniFi native PBR → local adapter → isolated namespace → Hiddify Core
→ selected endpoint. This is the intended future data path, not deployed code.

See [Architecture](docs/architecture.md).

## Upstream

- [Hiddify Core](https://github.com/hiddify/hiddify-core)
- [Hiddify Core router mode](https://github.com/hiddify/hiddify-core/blob/main/docs/router-mode.md)
- [Amnezia UniFi](https://github.com/iskyneon/amnezia-unifi)

Independent community project, not affiliated with Ubiquiti or Hiddify.

