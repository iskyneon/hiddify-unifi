# Hiddify UniFi

![Hiddify UniFi panel](assets/panel.png)

**Native Hiddify VPN client integration for UniFi gateways.**

Manage subscription servers through native UniFi VPN profiles, assign routing policies, select healthy servers automatically, and monitor connection events and availability.

[![release](https://img.shields.io/badge/release-0.3.1b-blue)](https://github.com/iskyneon/hiddify-unifi/releases/tag/v0.3.1b)
![channel](https://img.shields.io/badge/channel-Beta-orange)
![platform](https://img.shields.io/badge/platform-UniFi%20OS-informational)
![architecture](https://img.shields.io/badge/architecture-ARM64-informational)

**Release status:** `0.3.1b` is the published installer. The `0.3.2b` background-selection fix is in the source tree and awaits CI and package publication. The command below installs `0.3.1b`, which still waits for candidate selection when saving an enabled Automatic connection.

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
| **UniFi integration** | Dedicated Hiddify Client section in local VPN settings and actual native VPN Client profiles |
| **VPN connections** | Up to four saved Hiddify connections; manual or automatic server selection |
| **Subscriptions** | Import, refresh, rename, replace the private URL and delete unused subscriptions |
| **Automatic recovery** | Select a healthy server at Connect and recover after repeated upstream failures |
| **Diagnostics** | Test subscription servers with real HTTPS requests and rank healthy candidates by response time |
| **Health Check** | Editable monitoring settings, public IP, request latency and 1-hour / 24-hour availability history |
| **Policy management** | Search, filter and bulk reassign native PBR rules; enable or disable rules and Kill Switch |
| **Events** | Connection state, automatic selection and recovery events |
| **Persistence** | Gateway-local subscriptions, VPN identities, settings and history; UI maintenance service |

Hiddify installs independently. **Amnezia UniFi is not required.** When both are installed, their native UI integration cooperates while their VPN engines and connection data remain separate.

## Compatibility

Current verification scope:

| Environment | Verified scope |
| --- | --- |
| **UDM Pro — SkyHome** | The operator confirmed that an earlier managed connection build reached Online. The new Beta workflows require acceptance on the gateway. |
| **Network 11.1.61 UI fixture** | Automated installation, upgrade and removal against stock assets, including installation without Amnezia |
| **Linux ARM64 runners** | Native WireGuard to VLESS WS / XHTTP, HTTPS and UDP DNS traffic, candidate checks and complete package builds |

**Requirements:** ARM64 UniFi gateway, root shell access, supported UniFi Network assets and an available native VPN client slot. The installer checks the installed assets before applying its UI integration.

The supported limit is four active native VPN clients, including clients managed by other applications, and four saved Hiddify connections. The managed traffic path currently supports IPv4. LAN DNS and traffic selection remain under UniFi's configuration. See [verification details](docs/development.md#verification-scope).

## Quick start

### Install or upgrade

Open a root terminal on the gateway using either method below.

#### Option A — UniFi Debug Console

In **UniFi Devices**, select the **gateway**, open its **Settings** and choose **Debug** near the bottom of the panel. Confirm that `id -u` returns `0` before running the installer.

#### Option B — SSH

Enable SSH under UniFi OS **Settings → Control Plane → Console → SSH**, then connect:

```sh
ssh root@YOUR_GATEWAY_IP
```

Access instructions: [Ubiquiti — Connecting to UniFi with Debug Tools & SSH](https://help.ui.com/hc/en-us/articles/204909374-Connecting-to-UniFi-with-Debug-Tools-SSH).

#### Run the installer

In either root terminal, run this single command:

```bash
curl -fsSL https://raw.githubusercontent.com/iskyneon/hiddify-unifi/v0.3.1b/install.sh -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh
```

The installer selects installation or upgrade automatically, downloads the complete precompiled ARM64 package and verifies its SHA-256 checksum. Existing native VPN IDs, WireGuard keys, subscriptions, settings and history are retained. The gateway does not need a compiler.

Reload the UniFi page after updating. Open the **Settings gear** in Hiddify Client to check that the interface and backend versions match the installed release. See [Releases](https://github.com/iskyneon/hiddify-unifi/releases) and the [upcoming 0.3.2b release notes](docs/releases/v0.3.2b.md).

### Configure a connection

1. Open the **local gateway address** and navigate to **Settings → VPN → Hiddify Client**.
2. Under **Subscriptions**, add a name and your private HTTPS subscription URL.
3. Select **Add connection**, choose the subscription and a server, and enter a connection name. Selecting a server fills the name until you enter your own.
4. Choose **Manual** to keep that server, or **Automatic** to select a healthy candidate from the subscription. You can restrict the automatic candidate pool.
5. Enable the connection and save it. Hiddify creates the corresponding native **VPN Client**.
6. In UniFi's policy editor, assign that VPN Client to the devices or networks that should use it. Configure the policy's **Kill Switch** for the required behavior when its VPN is unavailable.

The native profile can appear before it reaches Online. Online requires both native WireGuard evidence and a successful request through the selected server. Adding a connection does not automatically route a LAN through it.

## Management interface

| Section | Purpose |
| --- | --- |
| **Connections** | Create, edit, connect, stop and delete profiles; view the selected server, public IP, latency and Health Check history |
| **Subscriptions** | Manage subscription names, private URLs and server lists |
| **Events** | Inspect recorded connection and recovery events |
| **Policies** | View native routing rules, filter by interface and apply reviewed bulk changes |
| **Diagnostics** | Check candidate servers, inspect results and cancel a test |
| **Settings** | Configure health checks and recovery thresholds; view release and Core information |

Status updates automatically. The image above uses illustrative data rendered with the shipped interface; it is not a capture of a customer's gateway. Health Check displays connection availability. Bandwidth charts and monthly traffic accounting are outside this Beta.

## Server selection and Health Check

### Manual and Automatic

**Manual** keeps the selected server. **Automatic** checks the selected candidate pool at Connect and chooses the fastest healthy result. During operation, repeated failed checks trigger another selection. A healthy working server remains selected until recovery is needed.

**In 0.3.2b (pending release)**, saving or connecting in Automatic mode starts a background operation. Its card shows the selection phase and actual candidate progress while navigation and status updates remain available. Cancel is available before configuration changes begin; Stop cancels selection for the connection before disabling it. Closing the page does not cancel accepted work.

Automatic recovery replaces the selected Core configuration while retaining the native VPN profile, WireGuard identity and PBR references. If replacement fails, the previous configuration is restored. Existing connections retain Manual after upgrading; select Automatic in **Edit** to enable recovery.

| Setting | Default behavior |
| --- | --- |
| Check endpoint | `https://1.1.1.1/cdn-cgi/trace` |
| Check interval | 10 seconds between scheduled connection checks |
| Request timeout | 8 seconds |
| Recovery threshold | Three consecutive failed connection checks |
| Recovery cooldown | 60 seconds between recovery attempts |
| Candidate pool | All compatible servers, or an explicitly selected set |

The health endpoint, interval, timeout, threshold and cooldown are editable in **Settings**. Monitoring and recovery run on the gateway and continue after the browser is closed. A change of public exit can interrupt existing sessions.

### Diagnostics

Select a subscription and click **Test servers**. Each candidate is checked with three HTTPS requests through an isolated instance of the bundled Core. A healthy candidate passes all three; **Latency** is the median time to the first response byte.

Up to two temporary Core instances run concurrently. A scan accepts up to 100 compatible candidates and has a fixed time budget; untested candidates are shown separately from failed ones. The selected pool can be narrowed for a large subscription. A diagnostic job continues after leaving the page and can be reopened or cancelled.

### Availability history

Health Check offers **1 h** and **24 h** views:

| Color / state | Meaning |
| --- | --- |
| **Green — Online** | Verified connection health |
| **Blue — Failover** | Service is working through an automatically selected replacement |
| **Red — Offline** | An enabled connection has no verified working service |
| **Gray — Disabled** | Connection is stopped |
| **No data** | No observation was recorded, including time before monitoring began |

Availability includes Online and working Failover periods; Disabled and No data are excluded. Hover over a segment to inspect its interval. A successful upstream check does not by itself establish that every LAN client's policy and DNS configuration are correct.

## Subscriptions

**Refresh** downloads and validates the server list while retaining the subscription's display name. **Edit** changes the display name or replaces the private URL; leave the replacement URL blank to keep the current one. The existing private URL is never displayed in the panel.

**Delete** is available for subscriptions that no saved connection uses. If a subscription is still referenced, the panel identifies those connections so they can be changed or removed first. A failed download or validation keeps the previous saved subscription.

## Policy-based routing

Open **Settings → VPN → Hiddify Client → Policies**.

1. Search for rules or filter by their current interface.
2. Select individual rules or all visible rules.
3. Choose **Reassign VPN**, **Enable**, **Disable**, **Enable Kill Switch** or **Disable Kill Switch**.
4. Select the destination VPN if needed, then choose **Review changes**.
5. Check the before and after values and select **Apply changes**.

Each update retains the other native rule fields, checks for intervening edits and reads the rule back to verify the result. A completed batch clears its recovery journal. An incomplete or unverified batch retains a browser-local journal; restore the previous settings or explicitly discard that journal before starting another batch.

The **Policies** button on a connection card opens the table filtered to that profile. Creating rules and editing their source devices, networks or matching conditions remain in UniFi. Policy batches apply one rule at a time; disabling a rule or its Kill Switch changes the affected traffic's fallback behavior.

## Architecture

```mermaid
flowchart TD
    LAN[LAN clients] --> PBR[UniFi routing policies]
    PBR --> WG[Native WireGuard VPN Client]
    WG --> Core[Core WireGuard endpoint on loopback]
    Core --> Proxy[Selected subscription server]
    Proxy --> Internet[Internet]
    Panel[Hiddify management panel] -. management .-> Manager[Connection manager]
    Manager -. health and recovery .-> Core
```

UniFi owns the native VPN profiles and routing policies. Hiddify manages the selected proxy, local WireGuard endpoint, connection health and recovery. Configuration and operational data stay on the gateway. The current managed path uses Core's userspace WireGuard endpoint; implementation details and the distinction from earlier TUN prototypes are documented in [Architecture](docs/architecture.md).

## Management access

Use the gateway's **local UniFi address** and administrator session. The embedded panel is available at **Settings → VPN → Hiddify Client**. The authenticated standalone page is also available on the same gateway at:

```text
/proxy/network/hiddify-native/ui
```

The standalone page uses the existing UniFi session. This release does not provision a separate remote-access password or public HTTPS listener. Native policy editing requires the local UniFi context.

## Maintenance and recovery

| Component | Location |
| --- | --- |
| Private application data | `/data/hiddify-native/` |
| Core binary | `/data/hiddify-native/bin/hiddify-core` |
| Saved VPN identities and configurations | `/data/hiddify-native/managed/` |
| Subscriptions | `/data/hiddify-native/subscriptions/` |
| Health and recovery settings | `/data/hiddify-native/settings.json` |
| Events and Health Check database | `/data/hiddify-native/telemetry.sqlite3` |
| Panel service | `hiddify-unifi-panel.service` |
| Connection manager | `hiddify-unifi-connections.service` |
| Core process for slot N | `hiddify-unifi-connection@N.service` |
| Native UI maintenance timer | `hiddify-unifi-panel-maintain.timer` |

The connection manager observes native enable/disable changes and resumes saved enabled connections after restarting. The UI maintenance timer reconciles supported integration assets. Compatibility with a new firmware or Network build is checked separately.

### Existing connections during upgrades

Updates preserve saved connection identities and referring policies. Existing foreign profiles and occupied ports are reserved; Hiddify does not adopt them. If ownership or saved configuration cannot be established, the operation reports the conflict instead of replacing that profile. Keep backups of private subscription and VPN data with the gateway backup.

## Troubleshooting

If the Hiddify menu is missing, open the local gateway address, reload browser assets and check the installed interface/backend versions in Settings.

```sh
systemctl status hiddify-unifi-panel.service hiddify-unifi-connections.service hiddify-unifi-panel-maintain.timer --no-pager
journalctl -u hiddify-unifi-panel.service -u hiddify-unifi-connections.service -u hiddify-unifi-panel-maintain.service -n 100 --no-pager
PYTHONPATH=/opt/hiddify-unifi/lib python3 -m hiddify_unifi.connection_runtime --status
```

For a connection problem, check **Events**, then test its subscription in **Diagnostics**. Verify that the native VPN Client is enabled and that the intended UniFi policy selects it. **Connecting** can indicate that the native handshake or upstream check is still pending.

Report the gateway model, UniFi OS version, Network version and Hiddify release in [Issues](https://github.com/iskyneon/hiddify-unifi/issues). Remove private subscription URLs, keys and credentials before attaching logs.

## Uninstall

Reassign or remove policies referring to Hiddify profiles, then delete the saved Hiddify connections in the panel. Run as root:

```bash
curl -fsSL https://raw.githubusercontent.com/iskyneon/hiddify-unifi/v0.3.2b/install.sh -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh --remove
```

Removal restores the owned UI changes and stops Hiddify services. Subscriptions, settings and Events/history are retained. Reload the UniFi page afterward.

## Building and testing

The [managed WireGuard workflow](.github/workflows/managed-wireguard.yml) checks the bundled ARM64 Core with real WS / XHTTP traffic, candidate probes and both interfaces in Chromium before building the complete installer. The [publication workflow](.github/workflows/publish-managed-installer.yml) promotes that exact artifact and verifies anonymous public installation, upgrade and removal.

See [Development](docs/development.md) for local checks, package construction, source pins and the scope of gateway acceptance. Detailed release changes are recorded under [docs/releases](docs/releases).

## Upstream and forks

- [Hiddify Core](https://github.com/hiddify/hiddify-core)
- [Hiddify sing-box](https://github.com/hiddify/hiddify-sing-box)
- [Amnezia UniFi](https://github.com/iskyneon/amnezia-unifi)

Independent community project, not affiliated with Ubiquiti or Hiddify.
