# Development and safety

Status: 0.1.0-alpha.5. The complete experimental installer includes a local
proxy client, authenticated panel and native Settings → VPN tab. Hiddify's
native UI works without Amnezia UniFi; an existing shared UI owner is optional.
Native VPN/PBR objects can be created disabled with explicit confirmation.
Automatic activation and production gateway traffic forwarding remain unverified.

## Offline Python tests

On a development machine with Python >= 3.10:

    python3 -m pip install -e .
    python3 -m unittest discover -s tests -v
    hiddify-unifi --home /tmp/hiddify-dev doctor

Use the Hiddify Core CLI binary (v6.0.0 currently) for actual parsing:

    hiddify-unifi --home /tmp/hiddify-dev --core /path/to/hiddify-core subscription add demo --url-file /path/to/secret-url.txt
    hiddify-unifi --home /tmp/hiddify-dev subscription list
    hiddify-unifi --home /tmp/hiddify-dev subscription show demo
    hiddify-unifi --home /tmp/hiddify-dev --core /path/to/hiddify-core subscription refresh demo

Do not paste credential-bearing subscription URLs in shell commands or logs.
The URL file should have mode 0600. Neither URL nor parsed proxy credentials
are returned by list/show. Raw subscription content remains in private storage.

## Offline engine and local WireGuard bridge

Choose an endpoint ID from `subscription show demo`:

    hiddify-unifi --home /tmp/hiddify-dev --core /path/to/hiddify-core engine render demo ENDPOINT_ID 1

This writes `connections/1/engine.json` (0600), using only the selected remote
outbound and an IPv4 TUN named `hidt1`. Its `auto_route` and `auto_redirect`
flags are **false**. The upstream `parse` command validates the outbound but
strips the routing/inbound fields, so full validation requires an isolated runtime
test. Chained detours are explicitly rejected in this milestone.

Stage a native WireGuard client profile and kernel peer offline (requires
`wg` from wireguard-tools):

    hiddify-unifi --home /tmp/hiddify-dev bridge render 1

Secret files `native-client.conf` and `wg-bridge.conf` are written 0600.
No UDP port is opened, and NO native VPN client or PBR rule is created. Do not
import the native profile before a trusted, isolated bridge listener and egress
firewall are implemented. The host-side kernel WireGuard listener will need
explicit access restrictions: upstream `wg` does not accept a generic
`ListenIP` setting.

## Network namespace prototype

Read-only preview:

    hiddify-unifi namespace plan
    hiddify-unifi namespace status

On a disposable Linux test gateway only, root can opt in to an isolated
namespace with no WAN connectivity and blocked IPv4/IPv6 default routes:

    hiddify-unifi namespace prepare --confirm-experimental

To remove the owned namespace when it contains no running processes:

    hiddify-unifi namespace remove --confirm-experimental

Namespace name is fixed to hidunifi and cannot overwrite the awgm namespace
managed by Amnezia UniFi. The implementation refuses to modify an existing
namespace or delete a namespace it cannot prove it owns.

### Namespace ingress route guard

This optional, explicitly confirmed operation applies only inside an owned
`hidunifi` namespace and first installs blackhole IPv4 / unreachable IPv6
defaults in per-slot tables:

    hiddify-unifi guard plan 1
    hiddify-unifi guard status 1
    hiddify-unifi guard arm 1 --confirm-experimental

The route rules use `iif hidb1 lookup 2401`, while the source namespace main
default remains blocked in this milestone. They are tested on Linux in
`.github/workflows/route-guard.yml`, with a simulated egress interface:
packets arriving on `hidb1` cannot select that egress route.

**Do not run upstream Hiddify Router Mode in the host network namespace.**
Its nftables rules would compete with UniFi-managed firewall and routing.
There is no veth, core process or native PBR binding in this prototype.

## ARM64 engine artifact

GitHub Actions > ARM64 Hiddify Core Bundle packages the **official released
binary**, not a locally compiled version. The pinned release is
hiddify/hiddify-core v6.0.0 with SHA-256
fa16d615468e15fff7b2e1da12b6c1d29864a0149e9ffd30a36bd08fdcc35cb5.
The script refuses a checksum mismatch or unexpected architecture. Additional jobs execute the binary and test rendering on actual Linux ARM64 runners.
The TUN startup smoke job uses its own disposable network namespace. Bundles are
CI test artifacts, not installation packages. The upstream license is included.

The official linux-arm64 release contains a standalone hiddify-core executable.
Its companion libcronet.so, when present, is preserved beside the executable.
Runtime library requirements still need target hardware verification.

## Linux-only dataplane integration tests

Three independent CI paths are available:

- `route-guard.yml`: real namespace route policy, IPv4/IPv6 fallbacks,
  and an injected dummy egress interface to detect unintended bypasses.
- `bridge-smoke.yml`: kernel WireGuard handshake from a simulated native
  UniFi client to a kernel WG interface moved into the `hidunifi` namespace.
- `core-bundle.yml`: official ARM64 Core v6.0.0 download/verification,
  VLESS WebSocket + XHTTP parsing, live TUN startup, and
  `scripts/test_wg_tun.sh` (test-only WG client packets delivered into
  the Core TUN). Test addresses are synthetic.

The test harness temporarily adds a route to the Core TUN *inside the test
namespace* and confirms its packet counters increase. It does **not** prove
remote VPN server access, DNS correctness or full TCP/UDP proxy traversal.
No installation or host WAN modification is performed on a UniFi gateway.

## Real proxy end-to-end verification (Linux CI only)

A separate opt-in/relevant-code-change workflow runs the full path with
an actual private subscription held as GitHub Actions Secret. Three jobs test
VLESS/WS, VLESS/XHTTP and VLESS/HTTP. The disposable runner has a simulated
native UniFi WireGuard client, isolated `hidunifi` WG bridge, real Core TUN,
dedicated Linux veth egress and test-scoped NAT. Each requires actual HTTPS 204,
UDP DNS and fail-closed routing after forced Core termination.

[Passed 3/3 on 2026-12-07](https://github.com/iskyneon/hiddify-unifi/actions/runs/47833361840).
This does not validate production UniFi OS integration or DNS leak protection
on the gateway itself. Do not copy the disposable runner NAT rules into UniFi.

## Remaining gateway milestones

1. Verify independent native UI installation and update on physical UDM Pro.
2. Verify disabled native VPN/PBR creation and scoped rollback against its real API.
3. Validate the existing WG → TUN runtime, DNS, MTU and fail-closed behavior with
   UniFi's actual firewall and routing on an isolated test LAN.
4. Add explicitly confirmed activation and reliable runtime recovery only after
   those checks. Existing Linux ARM64 CI does not establish gateway compatibility.

