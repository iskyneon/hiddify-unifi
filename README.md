# Hiddify UniFi

![Hiddify UniFi panel](assets/panel.png)

**Native Hiddify VPN client integration for UniFi gateways.**

Manage subscription servers through native UniFi VPN profiles, assign routing policies, select healthy servers automatically, and monitor connection events and availability.

[![release](https://img.shields.io/badge/release-0.3.3-blue)](https://github.com/iskyneon/hiddify-unifi/releases/latest)
![engine](https://img.shields.io/badge/engine-Hiddify%20Core-blue)
![platform](https://img.shields.io/badge/platform-UniFi%20OS-informational)
![architecture](https://img.shields.io/badge/architecture-ARM64-informational)

---

## Contents

- [Features](#features)
- [Compatibility](#compatibility)
- [Quick start](#quick-start)
- [Management interface](#management-interface)
- [Server selection and Health Check](#server-selection-and-health-check)
- [Subscriptions](#subscriptions)
- [Policy-based routing](#policy-based-routing)
- [Architecture](#architecture)
- [Management access](#management-access)
- [Maintenance and recovery](#maintenance-and-recovery)
- [Troubleshooting](#troubleshooting)
- [Uninstall](#uninstall)
- [Building and testing](#building-and-testing)
- [Upstream and forks](#upstream-and-forks)

## Features

| Area | Capabilities |
| --- | --- |
| **UniFi integration** | Dedicated Hiddify Client section in local VPN settings and native VPN Client profiles |
| **VPN connections** | Up to four saved connections; manual or automatic server selection |
| **Subscriptions** | Import, refresh, rename, replace the private URL and delete unused subscriptions |
| **Automatic recovery** | Select a healthy server at connection time and switch after repeated failures |
| **Diagnostics** | Check candidate servers through real HTTPS requests and compare response times |
| **Health Check** | Configurable monitoring, public IP, latency and availability history |
| **Policy management** | Search, filter and bulk reassign native PBR rules; enable or disable rules and Kill Switch |
| **Events** | Connection, server selection and recovery events |
| **Persistence** | Gateway-local configuration, subscriptions, history and UI recovery services |

## Compatibility

### Gateways

| Gateway | Architecture | Hiddify compatibility |
| --- | --- | --- |
| [UDM Pro](https://techspecs.ui.com/unifi/cloud-gateways/udm-pro) | ARM64 | Connection confirmed |
| [UDM](https://techspecs.ui.com/unifi/cloud-gateways/udm) | ARM64 | Not yet confirmed |
| [UDM SE](https://techspecs.ui.com/unifi/cloud-gateways/udm-se) | ARM64 | Not yet confirmed |
| [UDM Pro Max](https://techspecs.ui.com/unifi/cloud-gateways/udm-pro-max) | ARM64 | Not yet confirmed |
| [UCG Ultra](https://techspecs.ui.com/unifi/cloud-gateways/ucg-ultra) | ARM64 | Not yet confirmed |
| [UCG Max](https://techspecs.ui.com/unifi/cloud-gateways/ucg-max) | ARM64 | Not yet confirmed |
| [UDR7](https://techspecs.ui.com/unifi/cloud-gateways/udr7) | ARM64 | Not yet confirmed |

**Requirements:** ARM64 UniFi gateway, root shell access, locally installed UniFi Network, Python 3.10 or later, native WireGuard support and an available VPN client slot. Compatibility also depends on the installed UniFi OS and Network interface assets; architecture alone does not establish support.

The limit is four active native VPN clients, including clients managed by other applications, and four saved Hiddify connections. Client traffic uses IPv4. Configure LAN DNS and traffic selection in UniFi.

### Hiddify Manager protocols

Hiddify subscriptions are converted by the bundled Hiddify Core. The connection manager selects individual servers from the subscription.

| Protocol | Compatibility | Notes |
| --- | --- | --- |
| VLESS | Supported | Includes WebSocket and XHTTP servers |
| VMess | Supported | Server options must be supported by Core |
| Trojan | Supported | Server options must be supported by Core |
| Shadowsocks | Supported | Standalone proxy or paired with ShadowTLS |
| Hysteria / Hysteria 2 | Supported | Requires reachability to the server's UDP port |
| TUIC | Supported | Requires reachability to the server's UDP port |
| Mieru | Supported | Server options must be supported by Core |
| HTTP CONNECT | Supported | HTTP or HTTPS proxy |
| SOCKS | Supported | Server settings supplied by the subscription |
| SSH | Supported | Server settings supplied by the subscription |
| AnyTLS | Supported | Server options must be supported by Core |
| Snell 4 / 6 | Supported | Server options must be supported by Core |
| ShadowTLS | Supported with Shadowsocks | The subscription must provide the linked Shadowsocks and ShadowTLS pair |
| Naive | Not supported | Not included in the bundled Core |
| Other chained proxies | Not supported | Arbitrary outbound detours are not imported |
| Remote WireGuard / AmneziaWG | Not supported | The local native WireGuard bridge is managed separately |

Use **Diagnostics → Test servers** to check the actual server configuration and reachability. HTTP CONNECT carries TCP; UDP support depends on the selected protocol and server. Subscription routing rules and DNS settings are not imported into UniFi policies.

## Quick start

### Install or upgrade

Choose either access method below. Both use the same installer and require a root shell on the gateway.

#### Option A — UniFi Debug Console

1. Sign in to the local UniFi Network interface as an administrator.
2. Open **Settings → System → Advanced** and enable **Debug Tools** if required.
3. Open **UniFi Devices** and select the **gateway**.
4. In its **Settings** tab, scroll to **Manage** and choose **Debug**.
5. Confirm that `id -u` returns `0` before running the installer.

#### Option B — SSH

Enable SSH under UniFi OS **Settings → Control Plane → Console → SSH**, then connect:

```sh
ssh root@YOUR_GATEWAY_IP
```

Access instructions: [Ubiquiti — Connecting to UniFi with Debug Tools & SSH](https://help.ui.com/hc/en-us/articles/204909374-Connecting-to-UniFi-with-Debug-Tools-SSH).

#### Run the installer

In either root terminal, run this single command:

```bash
curl -fsSL https://raw.githubusercontent.com/iskyneon/hiddify-unifi/main/install-0.3.3.sh -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh
```

The installer handles installation and upgrades automatically, verifies the downloaded package and preserves saved connections, subscriptions, settings and history. No compiler is required on the gateway. Reload the UniFi page afterward and refresh saved subscriptions under **Subscriptions**.

### Configure a connection

1. Open the **local gateway address** and navigate to **Settings → VPN → Hiddify Client**.
2. Under **Subscriptions**, add a name and your private HTTPS subscription URL.
3. Select **Add connection**, choose the subscription and a server. The server name fills the connection name until you enter your own.
4. Choose **Manual** to keep that server, or **Automatic** to select a healthy candidate. You can restrict the candidate pool.
5. Enable the connection and save it. Hiddify creates the corresponding native **VPN Client**.
6. Assign that VPN Client to the required devices or networks in UniFi policies and configure **Kill Switch** where appropriate.

Adding a connection does not automatically route a LAN through it. Online status requires a native WireGuard handshake and a successful request through the selected server.

## Management interface

| Section | Purpose |
| --- | --- |
| **Connections** | Create, edit and manage VPN profiles; view the selected server, status, public IP, latency and Health Check history |
| **Subscriptions** | Manage subscription names, private URLs and server lists |
| **Events** | Inspect connection, server selection and recovery events |
| **Policies** | View native routing rules, filter by interface and apply reviewed bulk changes |
| **Diagnostics** | Test candidate servers, compare response times and cancel a scan |
| **Settings** | Configure health checks and recovery thresholds; view version information |

Status updates automatically. Open Settings using the gear beside **Add connection**. The panel image above uses illustrative data.

## Server selection and Health Check

**Manual** keeps the selected server. **Automatic** checks the candidate pool and chooses the fastest healthy result. Repeated connection failures trigger another selection; a healthy working server remains selected until recovery is needed.

Selection runs in the background with progress shown on the connection card. You can navigate while it runs, cancel before configuration changes begin, or select **Stop** to cancel selection and disable the connection. Closing the page does not cancel the operation.

| Setting | Default behavior |
| --- | --- |
| Check endpoint | `https://1.1.1.1/cdn-cgi/trace` |
| Check interval | 10 seconds |
| Request timeout | 8 seconds |
| Recovery threshold | Three consecutive failed checks |
| Recovery cooldown | 60 seconds between recovery attempts |
| Candidate pool | All compatible servers, or an explicitly selected set |

Monitoring settings are editable in **Settings**. Automatic recovery retains the native VPN profile and its policy assignments. Monitoring and recovery run on the gateway without an open browser. Existing sessions may be interrupted when the public exit changes.

**Diagnostics** checks servers with HTTPS requests through the actual proxy and ranks healthy results by response time. A scan can include up to 100 compatible servers; narrow the pool for faster selection. Failed and untested candidates are shown separately.

**Health Check** offers **1 h** and **24 h** views. Green indicates Online, blue indicates working Failover, red indicates Offline, and gray indicates Disabled or No data. Availability includes working failover periods and excludes disabled periods and missing observations. Hover over a segment to inspect its time and state.

Each connection card shows a **latency graph for the last five minutes**. New measurements appear automatically; hover over a point for its response time and timestamp. Gaps indicate missing or failed measurements. The graph uses saved checks and remains available after reloading the page.

## Subscriptions

**Refresh** downloads the server list while retaining the display name. **Edit** changes the name or private URL; leave the replacement URL blank to keep it. The saved private URL is not displayed in the panel.

**Delete** removes an unused subscription. If a saved connection still uses it, change or remove that connection first. A failed refresh keeps the previous server list.

## Policy-based routing

Open **Settings → VPN → Hiddify Client → Policies**.

1. Search for rules or filter by their current interface.
2. Select individual rules or all visible rules.
3. Choose **Reassign VPN**, **Enable**, **Disable**, **Enable Kill Switch** or **Disable Kill Switch**.
4. Select the destination VPN if required, then click **Review changes**.
5. Review the proposed changes and select **Apply changes**.

The integration retains other rule fields and verifies each update. An incomplete batch keeps a browser-local recovery journal; restore or discard it before starting another batch. Rules are changed individually, so a batch can complete only partially.

The **Policies** button on a connection card filters the table to that profile. Create rules and edit their source devices, networks or matching conditions in UniFi. Disabling a rule or Kill Switch can send traffic outside the VPN. Policy editing requires the local UniFi interface.

## Architecture

```mermaid
flowchart TD
    LAN[LAN clients] --> PBR[UniFi routing policies]
    PBR --> WG[Native WireGuard VPN Client]
    WG --> Core[Local Hiddify Core]
    Core --> Proxy[Selected subscription server]
    Proxy --> Internet[Internet]
    UI[UniFi Network panel] -. management .-> Manager[Connection manager]
    Manager -. health checks and recovery .-> Core
```

UniFi owns the native VPN profiles and routing policies. Hiddify manages the local WireGuard endpoint, selected proxy, health checks and server recovery. Configuration and operational data are stored on the gateway.

## Management access

Use the gateway's local UniFi address and administrator session. The embedded panel is at **Settings → VPN → Hiddify Client**. The standalone page uses the same UniFi session:

```text
https://YOUR_GATEWAY_IP/proxy/network/hiddify-native/ui
```

Native policy editing is available in the embedded UniFi panel.

## Maintenance and recovery

| Component | Location |
| --- | --- |
| Configuration and subscriptions | `/data/hiddify-native/` |
| Core binary | `/data/hiddify-native/bin/hiddify-core` |
| Saved VPN identities | `/data/hiddify-native/managed/` |
| Health Check settings | `/data/hiddify-native/settings.json` |
| Events and Health Check database | `/data/hiddify-native/telemetry.sqlite3` |
| Panel service | `hiddify-unifi-panel.service` |
| Connection manager | `hiddify-unifi-connections.service` |
| Core process for slot N | `hiddify-unifi-connection@N.service` |
| UI recovery timer | `hiddify-unifi-panel-maintain.timer` |

The connection manager follows native enable/disable changes and resumes saved enabled connections after restarting. The UI recovery timer restores supported integration assets. Keep separate backups of gateway configuration and private subscription data.

## Troubleshooting

If the menu is missing, use the local gateway address, reload browser assets and check the installed version in Settings.

```sh
systemctl status hiddify-unifi-panel.service hiddify-unifi-connections.service hiddify-unifi-panel-maintain.timer --no-pager
journalctl -u hiddify-unifi-panel.service -u hiddify-unifi-connections.service -u hiddify-unifi-panel-maintain.service -n 100 --no-pager
PYTHONPATH=/opt/hiddify-unifi/lib python3 -m hiddify_unifi.connection_runtime --status
```

For connection problems, inspect **Events**, then check the subscription in **Diagnostics**. Verify that the native VPN Client is enabled and that the intended UniFi policy selects it.

Report the gateway model, UniFi OS version, Network version and Hiddify version in [Issues](https://github.com/iskyneon/hiddify-unifi/issues). Remove private subscription URLs, keys and credentials before attaching logs.

## Uninstall

Reassign or remove policies referring to Hiddify profiles, then delete the saved Hiddify connections in the panel. Run as root:

```bash
curl -fsSL https://raw.githubusercontent.com/iskyneon/hiddify-unifi/main/install-0.3.3.sh -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh --remove
```

Removal restores owned UI changes and stops Hiddify services. Subscriptions, settings and history are retained. Reload the UniFi page afterward.

## Building and testing

See [Development](docs/development.md) for source setup, package builds and test commands.

## Upstream and forks

- [Hiddify Core](https://github.com/hiddify/hiddify-core)
- [Hiddify sing-box](https://github.com/hiddify/hiddify-sing-box)
- [Amnezia UniFi](https://github.com/iskyneon/amnezia-unifi)

Independent community project, not affiliated with Ubiquiti or Hiddify.
