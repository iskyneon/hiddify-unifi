# Hiddify UniFi

Native Hiddify connections for UniFi gateways, following the connection model
used by [Amnezia UniFi](https://github.com/iskyneon/amnezia-unifi).

**This development prerelease provides saved native connections.**
Version `0.1.0-alpha.6-dev.2` corrects a local WireGuard listener failure found
after the first SkyHome trial. ARM64 checks cover policy-routing-only egress;
physical gateway acceptance remains in progress. The main-branch bootstrap
still selects alpha.5; use the version-pinned command below.

## Install or upgrade this version

Run as root on the UniFi gateway:

```bash
curl -fsSL https://raw.githubusercontent.com/iskyneon/hiddify-unifi/v0.1.0-alpha.6-dev.2/install.sh -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh
```

The same command installs on a clean gateway or upgrades an existing complete
Hiddify installation. It downloads the full precompiled package, checks SHA-256
and preserves subscriptions. The upgrade also corrects owned saved connection
configs while retaining their native profile IDs and WireGuard keys.
See the [release notes](docs/releases/v0.1.0-alpha.6-dev.2.md).

## The connection model

1. Open **UniFi Network → Settings → VPN → Hiddify Client**.
2. Add a private HTTPS subscription under **Subscriptions**.
3. Under **Connections**, choose **Add connection**, enter its name, select a
   subscription and server, and choose whether to enable the connection.
4. The application validates the selected server and creates an actual native
   **VPN Client**. The saved connection appears in both Hiddify and UniFi.
5. In UniFi's policy editor, select that VPN Client and the devices or networks
   that should use it. Set the policy's **Kill Switch** for traffic that must
   not fall back to the WAN.

Adding a connection does not create a policy or select a LAN. Policy ownership
and traffic selection stay in UniFi, as in Amnezia UniFi.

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

The development product installer accepts `--install`, `--upgrade`, `--status`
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

The target **UDM Pro, UniFi OS 6.0.19 / Network 11.1.61** still requires an actual
acceptance run for native API compatibility, LAN policies, DNS, native Kill
Switch behavior, reboot recovery and coexistence with other VPN clients.
Linux runner isolation cannot establish the gateway's policy behavior.

This change supports IPv4. Amnezia's failover, traffic history, statistics and
event views are not implemented here. There are no placeholder statistics or
pretend failover controls. See the [implementation comparison](docs/amnezia-comparison.md).

## Development

```bash
python3 -m pip install -e .
python3 -m unittest discover -s tests -v
node scripts/test_native_ui.js
node scripts/test_standalone_ui.js
```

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
