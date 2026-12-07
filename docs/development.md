# Hiddify UniFi development

The Beta application uses native UniFi VPN Client profiles backed by Core's
userspace WireGuard endpoint. Start with [Architecture](architecture.md) for
the current traffic path and ownership model. The older TUN and disabled-pilot
workflows remain historical experiments.

## Local checks

Use Python 3.10 or later and Node.js on a development machine:

```bash
python3 -m pip install -e .
python3 -m unittest discover -s tests -v
python3 scripts/sync_policy_core.py --check
node scripts/test_policies_core.js
node scripts/test_native_ui.js
node scripts/test_standalone_ui.js
```

The Python suite uses injected native APIs, processes and clocks to exercise
lifecycle behavior. The JavaScript behavior suites exercise the shipped
interfaces with synthetic data. They are separate from the real ARM64 packet
and Chromium checks in CI.

Edit `web/policies-core.js` for shared policy behavior, then run:

```bash
python3 scripts/sync_policy_core.py
```

That command embeds the same controller in both self-contained panels. CI and
the package builder check for divergence.

## Bundled Core

The package uses the committed precompiled Linux ARM64 Core:

| Item | Pin |
| --- | --- |
| Hiddify Core | `v6.0.0` |
| Core source commit | `e2975bc3daf6a7571623637deebd9beb54fcfaba` |
| Hiddify sing-box commit | `e4ec26bfb0fc0f2ff189612326e26070e8abe815` |
| Build | Native pure Go, `NAIVE=0` |
| Binary SHA-256 | `99e0e9b1be0e2be95f62fe221d2c57802ffc79f2fb4eb393ac43deebf12a828f` |

Provenance is recorded in [`src/bin/versions.json`](../src/bin/versions.json)
and [`BUILD-INFO.txt`](../src/bin/BUILD-INFO.txt). Their original product-release
field identifies the binary build's provenance; the application version is
defined separately. See [Binary policy](binary-policy.md) for packaging and
licensing details.

The subscription parser can recognize more configurations than this specific
binary and managed renderer can run. Runtime candidate checks establish actual
upstream responsiveness for a selected configuration. The release's real
traffic checks currently cover VLESS WS and XHTTP; they do not establish every
recognized protocol or transport.

## Browser checks

[`scripts/test_beta_browser.js`](../scripts/test_beta_browser.js) renders the
exact native and standalone assets in Chromium with public synthetic API
fixtures. The native test host provides the documented React/component adapter
surface; it is not a live UniFi controller. The script exercises settings,
events, history, diagnostics and policy review, captures desktop/mobile images
and checks browser errors and horizontal overflow.

The workflow pins React and Playwright versions and uploads the screenshots as
an artifact. Example data must remain clearly illustrative. Do not copy real
subscription URLs, credentials or customer gateway details into fixtures or
documentation images.

## ARM64 packet and candidate checks

The [managed WireGuard workflow](../.github/workflows/managed-wireguard.yml)
runs the production renderer and exact bundled Core on disposable ARM64
runners. Its checks include:

- A native kernel WireGuard peer and a forwarded LAN IPv4 source without NAT.
- Real HTTPS requests, UDP DNS and hostname resolution over VLESS WS and XHTTP.
- Core upstream routing when the main table has no default route and the WAN
  is available only through a policy table.
- Process-owned UDP and SOCKS listeners, fresh native handshake evidence,
  nonloopback ingress rejection and endpoint host-service isolation.
- Loss of VPN traffic after Core stops while the runner's ordinary WAN stays
  reachable.
- Actual candidate probes, negative proxy cases, process limits, cancellation
  and cleanup without modifying a managed endpoint.

Live checks read `HIDDIFY_SUBSCRIPTION_URL` from repository Actions secrets.
The URL is not committed, printed, copied to a gateway or included in an
artifact. Import the gateway's subscription separately through its authenticated
interface.

Networking scripts require an explicitly marked disposable CI environment and
create temporary namespaces and scoped forwarding rules. They are test
harnesses, not gateway installation steps.

## Package construction and publication

To build the complete self-extracting package from a checkout containing the
pinned binary:

```bash
python3 src/build.py
```

The builder creates a versioned `.run` file and SHA-256 manifest in `dist/`.
The package includes the Core, application, web assets and deployment scripts;
development tests are excluded. Product installation performs compatibility
and ownership checks on the target gateway.

The [main package workflow](../.github/workflows/release.yml) validates the
committed Core, current package version and independent installation lifecycle
with read-only repository permissions. It does not rebuild Core or create a
release.

The normal release path uses the package job after the managed WireGuard,
candidate and browser gates. The [publication workflow](../.github/workflows/publish-managed-installer.yml)
checks the source commit, successful run, immutable artifact identity and
digest, then promotes that exact package. It also checks that runtime and
packaging inputs have not changed between the tested source and publication.

The public-install job downloads the tag-pinned bootstrap and release assets
without an authentication header. On an Amnezia-free UniFi asset fixture, it
checks fresh installation, automatic upgrade of saved state, preserved native
identity/keys/subscriptions/settings/telemetry, exact restoration on removal
and refusal to overwrite a partial installation.

## Verification scope

| Evidence | What it establishes |
| --- | --- |
| Offline lifecycle tests | Ownership, lost responses, rollback, native toggles, generation checks, settings revisions and stale result handling under controlled scenarios |
| Chromium fixtures | Behavior and rendering of the shipped assets against known API data |
| Network 11.1.61 asset fixture | Independent native UI integration, upgrade and removal on that asset layout |
| ARM64 packet checks | The exact Core and production renderer carry actual tested traffic in the runner topology |
| Operator report from SkyHome | An earlier managed connection build reached Online on the UDM Pro |

The physical gateway's UniFi OS version is not established by the current
acceptance record. The Network 11.1.61 fixture is not a claim that the same
version is installed on SkyHome. New Beta workflows, actual LAN routing, DNS,
native Kill Switch behavior, reboot recovery and continued coexistence still
need their own on-device acceptance. A successful runner test cannot establish
those gateway-specific results.

## Earlier experiments

The repository retains SOCKS testing, kernel WireGuard bridge/TUN staging,
namespace guard and disabled native-pilot modules for development history.
Their guides are [Functional test](functional-test.md), [Live testing](live-testing.md)
and [Native UniFi pilot](native-unifi-pilot.md). They do not describe the current
managed connection installation path. Use the root [README](../README.md) for
the published one-command installation and removal procedures.
