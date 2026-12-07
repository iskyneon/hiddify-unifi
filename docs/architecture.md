# Hiddify UniFi architecture

This document describes the managed native-connection runtime used by the Beta
application. The earlier namespace, kernel WireGuard bridge and TUN prototypes
remain in the repository as separate development paths.

## Managed traffic path

```mermaid
flowchart TD
    LAN[LAN clients] --> PBR[UniFi native PBR]
    PBR --> WG[UniFi WireGuard client]
    WG --> Core[Core userspace WireGuard endpoint]
    Core --> Proxy[Selected remote proxy]
    Proxy --> Internet[Internet]
    Panel[Authenticated panel] -. operations .-> Manager[Connection manager]
    Manager -. configuration and health .-> Core
    Manager -. isolated checks .-> Candidates[Temporary candidate Core instances]
```

UniFi owns the native VPN Client and Traffic Route objects. The integration
creates and reconciles its own profiles through the local Network API. It
does not create a LAN policy when adding a connection. Administrators select
the devices, networks and conditions in UniFi; Hiddify's Policies tab manages
reviewed changes to existing rules.

Each saved connection has its own native WireGuard peer and userspace
WireGuard endpoint inside Hiddify Core. The endpoint accepts one authenticated
peer on the loopback interface and forwards its TCP/UDP traffic through one
selected proxy. Both the native client's IPv4 source and forwarded LAN IPv4
sources are accepted. The managed path does not create a host TUN or inherit
subscription routing, direct outbounds, DNS policy or public listeners.

The supported application limit is four saved Hiddify slots and four enabled
native VPN clients including other applications. Disabled foreign profiles
do not consume the active count, but their identities and occupied resources
remain reserved.

| Slot | Native peer destination | Private health listener | Endpoint IPv4 | Native client IPv4 |
| --- | --- | --- | --- | --- |
| 1 | `127.0.0.1:53001` | `127.0.0.1:53101` | `10.254.244.5/32` | `10.254.244.6/32` |
| 2 | `127.0.0.1:53002` | `127.0.0.1:53102` | `10.254.244.9/32` | `10.254.244.10/32` |
| 3 | `127.0.0.1:53003` | `127.0.0.1:53103` | `10.254.244.13/32` | `10.254.244.14/32` |
| 4 | `127.0.0.1:53004` | `127.0.0.1:53104` | `10.254.244.17/32` | `10.254.244.18/32` |

The UDP endpoint uses `bind_interface: lo`. Its systemd unit grants
`CAP_NET_RAW` for that bind and does not grant `CAP_NET_ADMIN`. Core's local
listener availability uses loopback, while the selected proxy and system DNS
resolver use explicit wildcard source addresses and the kernel's existing
egress routing. This allows upstream access when UniFi's WAN default lives in
a policy table. The configuration rejects IPv6 client traffic, loopback
destinations and access to the endpoint's own host address.

## Identity and connection lifecycle

`/data/hiddify-native/managed/N/` contains the protected connection record,
WireGuard identity, native client configuration and generated Core
configuration. Identity is established once for the saved connection.
Changing a server preserves that identity and the native Network profile ID,
so referring policies continue to select the same profile.

Connection operations check the expected connection identity, current native
state, source subscription and saved configuration before committing changes.
An uncertain creation response is reconciled by exact identity; it is not
blindly repeated. Deletion refuses a profile referenced by policies and
retains local identity until native removal is observed. A failed server
replacement restores the previous owned configuration.

Automatic Connect and enabled Automatic edits are accepted as short authenticated requests and executed by a separate background worker. Private operation state under `/data/hiddify-native/connection-jobs/` retains the accepted administrator identity, immutable target, request identifier and input revisions. Public progress omits administrator and subscription secrets. Cancellation is allowed before the managed/native commit boundary; an interrupted committed operation is observed and reconciled, never blindly replayed.

The background manager observes native enable/disable changes independently
of the browser. Slow candidate checks do not hold the connection operation
lock. Before committing a result, the manager rechecks generation and native
state so that a later Stop or another edit takes precedence over stale work.

## Health and automatic selection

An Online result requires an enabled owned native peer, a fresh WireGuard
handshake, the expected UDP listener owned by the managed Core process and a
recent successful HTTPS request through the selected proxy. Core process
identity includes the PID, process start time and boot identity. A prior
process's handshake cannot establish Online after a restart.

`https_probe.py` sends an actual HTTPS request through an explicitly selected
local SOCKS proxy. It removes inherited proxy settings and forbids proxy
bypass. Public IP, when available, and latency are obtained from the response.
The configured check URL must be a public HTTPS endpoint on port 443 without
embedded credentials.

`candidates.py` renders temporary loopback proxy instances using the same
selected-proxy and upstream DNS configuration as managed connections. These
instances have no WireGuard endpoint, TUN interface, native VPN profile or PBR
rule. File-based permits limit temporary Core processes to two across callers.
Port ownership is verified before measuring a candidate. All three requested
samples must pass; latency is their median time to first response byte.

Automatic mode selects a healthy tested candidate at Connect. Repeated remote
health failures trigger recovery, subject to the configured cooldown. A
working connection stays on its current server. Stale subscription results
are rejected, and replacement preserves the existing native identity.
Diagnostics jobs persist on the gateway and can be observed or cancelled from
another page session. Interrupted jobs are reconciled on manager restart.

Checks establish upstream connectivity. They do not prove the actual policy,
DNS or Kill Switch behavior of every LAN device. Those depend on the gateway's
native configuration and require an on-device test.

## API, interface and native policies

The panel API uses the local UniFi administrator session, same-origin checks
and UniFi CSRF protection. It listens through a Unix socket behind the owned
nginx route. Public summaries omit subscription URLs, raw proxy configuration
and key material. The native and standalone panels use the same backend.

Both panels embed one shared Policies controller. Each batch requires Review
and Apply. The controller reads the current full rule, rejects intervening
edits, changes only the selected field, then reads it back. Incomplete writes
retain a site-scoped browser recovery journal. Restoration proceeds in reverse
order and stops if a rule changed independently. Native policy creation and
arbitrary matching-condition edits remain in UniFi.

## Storage and services

| Component | Purpose |
| --- | --- |
| `/data/hiddify-native/subscriptions/` | Private subscription content, source URLs and registry |
| `/data/hiddify-native/managed/` | Saved connection identities and Core configuration |
| `/data/hiddify-native/settings.json` | Health and recovery configuration with revision checks |
| `/data/hiddify-native/telemetry.sqlite3` | Events and actual connection observations |
| `/data/hiddify-native/connection-jobs/` | Accepted automatic connection operations and progress |
| `/data/hiddify-native/diagnostics/` | Persistent candidate test job state |
| `/data/hiddify-native/ui/` | Integrity-checked native module and manifest |
| `hiddify-unifi-panel.service` | Authenticated application API |
| `hiddify-unifi-connections.service` | Native-state reconciliation, health and recovery |
| `hiddify-unifi-connection@N.service` | One managed Core process per saved connection |
| `hiddify-unifi-panel-maintain.timer` | Reconcile supported native UI and panel routes |

Subscriptions use a versioned pair of private content/URL files and an atomic
registry pointer. Replacement is downloaded and parsed before changing that
pointer. A blank edited URL retains the current address. Deletion checks
saved connection dependencies, including stopped connections.

Settings use atomic writes, a lock and an optimistic revision. Telemetry
stores bounded events and 48 hours of observations; the UI exposes one-hour
and 24-hour views. Missing observation intervals remain unknown.
Availability includes Online and working Failover time, and excludes Disabled
and unknown time. The API bounds long histories for display while preserving
availability calculations from the underlying observations.

## Independent installation and coexistence

The complete release contains the precompiled ARM64 Core, Python backend,
frontend and service units. Installation and upgrade check compatibility and
existing native profiles before updating components. The gateway does not
compile Core or run the development test suite.

Hiddify can own and maintain its native UI without Amnezia. If an installed
Amnezia compositor owns the shared Network assets, the Hiddify module is
registered with that owner so both tabs remain available. The VPN engines,
state, native identities and ports remain separate. Existing legacy Hiddify
slots and foreign resources are reserved rather than adopted.

Removal requires deleting saved Hiddify connections first. It verifies
ownership, restores the owned UI integration and retains subscriptions,
settings and telemetry. Updates preserve native identities and policy
references; they do not apply a policy batch.

## Historical experiments

The earlier kernel WireGuard bridge, `hidunifi` namespace, route guard and
TUN staging modules are separate prototypes. Their commands are documented
in [Functional test](functional-test.md) and [Native UniFi pilot](native-unifi-pilot.md).
They are not the current managed native-connection runtime and are not
activated by a normal product installation.

The current release and validation paths are described in [Development](development.md).
