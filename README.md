# Hiddify UniFi

Native Hiddify connections for UniFi gateways, following the connection model
used by [Amnezia UniFi](https://github.com/iskyneon/amnezia-unifi).

**Version `0.3.1b` begins the Beta channel.** It adds Events, editable Settings,
observed Health Check history, candidate diagnostics and automatic server
selection/recovery to the native connections and Policies workflow. Hiddify
installs independently; an Amnezia component is not required.

## Install or upgrade this version

Run as root on the UniFi gateway:

```bash
curl -fsSL https://raw.githubusercontent.com/iskyneon/hiddify-unifi/v0.3.1b/install.sh -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh
```

The same command installs on a clean gateway or upgrades an existing complete
Hiddify installation. It downloads the full precompiled package, checks SHA-256
and preserves subscriptions. The upgrade also corrects owned saved connection
configs while retaining their native profile IDs and WireGuard keys.
See the [release notes](docs/releases/v0.3.1b.md).

## The connection model

1. Open **UniFi Network → Settings → VPN → Hiddify Client**.
2. Add a private HTTPS subscription under **Subscriptions**.
3. Under **Connections**, choose **Add connection**, select a subscription and
   server, and choose whether to enable the connection. The name follows the
   server until you type a custom name. Choose **Automatic** to select a live
   candidate at Connect and recover automatically after a remote failure.
4. The application validates the selected server and creates an actual native
   **VPN Client**. The saved connection appears in both Hiddify and UniFi.
5. In UniFi's policy editor, select that VPN Client and the devices or networks
   that should use it. Set the policy's **Kill Switch** for traffic that must
   not fall back to the WAN.

Adding a connection does not create a policy or select a LAN. Policy ownership
and traffic selection stay in UniFi, as in Amnezia UniFi.

## Diagnostics and automatic recovery

**Diagnostics** runs real HTTPS requests through each candidate's isolated
loopback SOCKS proxy. It uses the same selected-proxy configuration as the
connection engine, with no inherited subscription routes or direct fallback.
Three successful requests qualify a healthy candidate; the table reports their
median time to first response byte. This measures HTTPS responsiveness, not
download bandwidth, ICMP ping or complete LAN policy correctness.

At most two temporary Core processes run concurrently across diagnostics and
automatic selection. Scans are bounded and cancellable. Closing the page does
not cancel an explicit diagnostic job; reopen Diagnostics to see its result.
The probe instances have no WireGuard endpoint, TUN interface or native profile.

Automatic mode uses the selected candidate pool from the same subscription;
an empty pool means all compatible servers. It checks candidates on Connect
and chooses the lowest-latency healthy result. During use, three consecutive
failed remote checks trigger another scan, with a default 60-second cooldown.
A working connection is not moved merely because a different server measures
slightly faster. A successful recovery replaces only the owned Core config;
the native VPN ID, WireGuard keys and policy references stay the same.
If the replacement fails, the previous Core configuration is restored.

Existing connections retain **Manual** mode after upgrade. Choose Automatic
explicitly in Edit to enable recovery. A stopped automatic connection selects
again on its next Connect, including a switch made directly in UniFi.

## Events, Settings and Health Check

- **Events** shows bounded, sanitized connection state and recovery events.
  It does not expose Core output, proxy credentials or subscription URLs.
- The **Settings** gear contains application/Core versions and health URL,
  interval, timeout, failure threshold and recovery cooldown. Changes persist
  across service restarts; a stale browser tab cannot overwrite newer settings.
- **Health Check** shows 1-hour or 24-hour observations. Online is green,
  working recovery is blue, Offline is red, Disabled is gray, and missing
  observations remain No data. Availability uses known active observations;
  it excludes Disabled and No data. No data before installation is invented.
- The page updates status automatically. The redundant header Refresh button
  is removed; the Policies table retains its own refresh operation.

Subscriptions have **Edit** and **Delete** controls. Edit changes the display
name or replaces the private URL; a blank replacement URL keeps the stored
one. Replacement is downloaded and parsed before the atomic registry change.
Refresh preserves the display name. Delete refuses subscriptions referenced
by saved connections and tells you which connections must be changed first.

## Policies

**Hiddify Client → Policies** manages existing native UniFi Traffic Routes.
It follows the [Amnezia Policies implementation](https://github.com/iskyneon/amnezia-unifi/blob/1fe68d175287a544e89e2280892a7947c9c30e04/src/panel-module.js):

- Search the policy table and filter by its current interface. The table shows
  each policy's interface, enabled state and Kill Switch setting.
- Select individual or visible policies. Selections remain visible in the
  selected count when a filter hides their rows.
- Choose **Reassign VPN**, **Enable**, **Disable**, **Enable Kill Switch** or
  **Disable Kill Switch**. Reassignment requires an explicitly selected,
  enabled native VPN destination; other VPN applications can be destinations.
- **Review changes** shows the before and after values. **Apply changes** is
  the separate action that writes the reviewed changes to UniFi.
- Each write preserves the rest of the full native rule, compares the current
  rule with the reviewed version, and reads it again to verify the result.

An incomplete or unverified batch remains in a browser recovery journal.
**Restore previous settings** works in reverse order and stops when a rule
has changed independently. **Discard journal** removes only the recovery
information after confirmation. A fully verified successful batch clears its
journal. Protected, ambiguous or unsupported policies cannot be changed here.

The Policies button on a connection card opens this table filtered to that
native profile. Creating rules and editing their source devices, networks or
matching conditions remain in UniFi's policy editor. No Amnezia component is
required, and installing an update does not apply any policy changes.

## Saved connection operations

- **Connect / Stop** changes the native VPN Client's enabled state.
- **Edit** changes the remote server while retaining the native profile ID,
  WireGuard identity and referring policies. Failed replacement restores the
  previous Core configuration.
- **Delete** checks exact ownership, refuses deletion while policies refer to
  the profile, and retains local identity until native removal is observed.
- A separate service observes switches made directly in UniFi and resumes
  saved enabled connections after a restart. Closing the browser does not stop
  a connection.

**Online** requires an enabled owned native peer, a fresh WireGuard handshake,
the expected UDP listener owned by the managed Core process, and a recent
successful HTTPS request through the selected proxy. Public IP and request
latency come from that request. This is upstream health; it does not establish
that a particular LAN policy is forwarding traffic. Missing or unavailable
native handshake evidence is not reported as Online.

## Traffic path

```mermaid
flowchart TD
  A[LAN device] --> B[UniFi policy and native WireGuard client]
  B --> C[Core userspace WireGuard endpoint on loopback]
  C --> D[Selected subscription server]
  D --> E[Internet]
```

Each connection uses the WireGuard endpoint in the pinned Hiddify Core. It
accepts one authenticated native peer and forwards TCP/UDP through one selected
proxy. No source subscription routes, direct fallback, public proxy listener or
host TUN are inherited. Both native-client SNAT and forwarded LAN IPv4 source
addresses are accepted for that peer.

The UDP listener binds to the loopback **interface** using `bind_interface`.
The service has `CAP_NET_RAW` for that bind and has no `CAP_NET_ADMIN`. Requests
to the endpoint's own address and loopback destinations are rejected.

Core uses loopback availability to keep this local listener open even when the
gateway's default route lives in a policy table. Explicit wildcard source
addresses on the selected proxy and the system DNS resolver keep their egress
under the kernel's existing routing. This does not install host routes or
change UniFi policy rules. Startup and the final HTTPS check both verify the
listener's process ownership; a SOCKS-only process reports a local WireGuard
failure.

## Independent installation and ownership

**Amnezia UniFi is not required.** Hiddify installs, verifies and maintains its
own native UI. If an installed Amnezia compositor already owns shared UniFi
assets, Hiddify cooperates with that owner to preserve both tabs. It does not
use Amnezia's VPN engine, connection storage, namespace or ports.

The package contains the precompiled ARM64 Core, Python backend, frontend and
systemd units. The gateway does not compile Core or run the CI suite.

- `hiddify-unifi-panel.service`: authenticated administrator API.
- `hiddify-unifi-connections.service`: background native-state reconciliation.
- `hiddify-unifi-connection@N.service`: one Core process per saved connection.
- Native UI maintenance remains independent of the VPN runtime.

The product installer accepts `--install`, `--upgrade`, `--status`
and `--remove`; former `*-test` names remain aliases. Upgrades retain IDs, keys
and policies. Uninstallation requires removing saved connections first and
preserves subscriptions.

Private data lives under `/data/hiddify-native`. Managed slots use `managed/N`;
old staged experiments use `connections/N`. Existing legacy slots and occupied
ports are reserved, never adopted or overwritten. A lost creation response is
reconciled by exact identity, never blindly posted again.

The supported compatibility limit is four enabled native VPN Client profiles,
including other applications, and four saved Hiddify slots. Disabled foreign
profiles do not consume the active limit. This follows the Amnezia compatibility
constraint, not hardware capacity discovery. Managed UDP ports are 53001–53004; private
health listeners are 53101–53104.

## Verification and remaining scope

The [managed WireGuard workflow](.github/workflows/managed-wireguard.yml) runs
the exact committed ARM64 Core with the production configuration renderer and
private WS/XHTTP subscriptions. It exercises a real kernel WireGuard peer and
an isolated forwarded LAN without source NAT: HTTPS, UDP DNS, an authenticated
handshake, nonloopback ingress rejection, host-service isolation and tunnel
failure with the runner's ordinary WAN still available. Consult the run result
before claiming a transport is verified.

Lifecycle tests exercise lost API responses, native ownership, stable server
edits, failed-edit recovery, observed native toggles, late health results and
delayed deletion. Installer tests use an independent disposable UniFi UI fixture.

The operator confirmed that dev.2 reached **Online** on SkyHome, an **UDM Pro,
UniFi OS 6.0.19 / Network 11.1.61**. The brief Profile missing status during
accepted native provisioning is corrected in dev.3. On-device policy editing,
LAN forwarding, DNS, native Kill Switch behavior, reboot recovery and continued
coexistence still need their own acceptance. Linux runner isolation cannot
establish the gateway's policy behavior.

This change supports IPv4. Candidate diagnostics have real ARM64 checks in
the same build gate; recovery transactions have targeted lifecycle tests.
On-device recovery and LAN policy
acceptance on SkyHome remain operator checks; a Linux runner cannot establish
UniFi gateway routing behavior. Monthly traffic accounting and a bandwidth
chart are not included in this Beta; the Health Check bar shows actual service
observations. See the [implementation comparison](docs/amnezia-comparison.md).

## Development

```bash
python3 -m pip install -e .
python3 -m unittest discover -s tests -v
python3 scripts/sync_policy_core.py --check
node scripts/test_policies_core.js
node scripts/test_native_ui.js
node scripts/test_standalone_ui.js
```

Edit `web/policies-core.js` for shared policy behavior, then run
`python3 scripts/sync_policy_core.py`. The command embeds the same controller
in both self-contained panels; CI and the package builder reject divergence.

Live workflows require `HIDDIFY_SUBSCRIPTION_URL` in repository Actions secrets.
The URL is never copied to the gateway, committed, printed or uploaded in an
artifact. Import the gateway subscription separately through its authenticated UI.

The previous SOCKS test, TUN staging, namespace guard and disabled pilot modules
remain for inspecting earlier experiments; they are not the saved connection
runtime. Their [functional test](docs/functional-test.md) and
[native pilot](docs/native-unifi-pilot.md) guides describe those earlier paths.

## Sources

- [Hiddify Core](https://github.com/hiddify/hiddify-core), pinned at
  `e2975bc3daf6a7571623637deebd9beb54fcfaba`.
- Its [sing-box fork](https://github.com/hiddify/hiddify-sing-box), pinned at
  `e4ec26bfb0fc0f2ff189612326e26070e8abe815`.
- [Amnezia UniFi](https://github.com/iskyneon/amnezia-unifi), reviewed at
  `1fe68d175287a544e89e2280892a7947c9c30e04`.

Independent community project, not affiliated with Ubiquiti or Hiddify.
