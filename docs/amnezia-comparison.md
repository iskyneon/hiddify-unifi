# Connection lifecycle comparison

Reviewed against Amnezia UniFi `1fe68d175287a544e89e2280892a7947c9c30e04`
and Hiddify UniFi alpha.5 `33fd3df61867167ee995858e5c335e6cb897117c`.

## What was missing

Hiddify alpha.5 did not implement the connection lifecycle implied by its
native UI. Connect started a local SOCKS/HTTP proxy. A separate wizard staged
files and created disabled native VPN/PBR objects. The host TUN runtime had no
caller in the application, installer or background manager. An enabled native
profile was treated as a pilot conflict.

Independent UI installation fixed a real alpha.4 defect, but could not turn
these separate mechanisms into a LAN VPN. Unit-test count and hand-written
Linux networking experiments did not establish product behavior.

| Behavior | Amnezia reference | Hiddify alpha.5 | Managed implementation |
| --- | --- | --- | --- |
| Primary entity | Saved connection | Local test plus staged slot | Saved connection |
| Add | Start/check engine, create/attach profile | Stage, create disabled VPN and PBR | Check server, create/attach native profile |
| LAN selection | Separate UniFi policy | Mandatory disabled wizard target | Separate UniFi policy |
| Connect | Native flag drives runtime | Starts local proxy | Native flag drives per-connection Core |
| Browser closed | Runtime continues | Local test only | Independent background manager |
| Native switch | Reconciled continuously | Enabled state is a conflict | Observed continuously |
| Change server | Stable native identity | No ordinary lifecycle | Stable ID/keys; failed-edit rollback |
| Remove | Refuse policy dependencies; wait for removal | Disabled rollback leaves staged files | Refuse dependencies; wait for removal |
| Boot | Persistent connection manager | Panel/UI recovery only | Saved enabled connection reconciliation |
| Policy management | Native table, five bulk actions, review/apply and recovery journal | Disabled pilot only | Same five-action native workflow in dev.3 |
| Candidate selection/recovery | Primary/backup health management | Not implemented | Beta HTTPS candidate ranking and local-only automatic recovery |
| Events/Health Check | Bounded events and observed timeline | Not implemented | Beta sanitized events and 1h/24h observed timeline |
| Settings | Version information and mutable options | Not implemented | Beta About, health URL/timing and recovery controls |
| Traffic accounting | Interface counters/monthly totals | Not implemented | Not included in Beta0.3.1b |

Reference source: Amnezia `src/service.py` (`Connection`, `Manager`),
`src/panel_common.py` (`UniFi.save/profile/delete`), `src/panel-module.js`.
Old Hiddify: `client_runtime.py`, `web_panel.py`, `unifi_api.py`,
`unifi_pilot.py`, and the uncalled `NativeDataplane.start()`.

## Runtime choice

Amnezia creates its native ingress and protocol exit interfaces on the host,
then moves their packet interfaces into an isolated namespace. Their transport
sockets stay in the host namespace. Namespace routes and firewall rules connect
the ingress to the selected exit.

Hiddify Core already supports a userspace WireGuard endpoint that receives
TCP/UDP and forwards through a proxy. The managed renderer uses one endpoint,
one native peer and one proxy, removing the earlier host TUN experiment's custom
host routing and firewall choreography. It accepts both LAN and SNAT sources.

The pinned WG listener receives `bind_interface` through the socket control
callback. `inet4_bind_address` alone would not constrain that listener. The
pinned endpoint also rewrites its own address to loopback; explicit reject
rules prevent that from becoming a host-service path. No TUN inbound registers
a separate HostPort. The packet proof checks these properties with real sockets.

## Gateway acceptance boundary

The operator confirmed that dev.2 reached Online on SkyHome (UDM Pro,
UniFi OS 6.0.19 / Network 11.1.61). A six-second missing-peer interval during
Connect was reproduced and now displays Connecting while the exact owned
enabled Network API profile is present. It does not relax the Online checks.

The dev.3 policy editor follows the reference's `pbrPlan`, `pbrRun` and
`Policies` workflow. It reads native Traffic Routes through the administrator's
same-origin UniFi session, preserves complete rules except for the selected
field, and verifies each write. Native and standalone panels embed the same
controller. New policy creation and arbitrary matching-condition editing are
outside this table, just as in the Amnezia reference.

A listener, an enabled native object and a successful remote health probe are
separate facts. The UI does not invent a native handshake or claim a selected
LAN passed traffic based on a localhost proxy check.

The target gateway acceptance run must establish:

1. Installation without Amnezia displays the current native module.
2. Add creates a native VPN Client without automatically creating a PBR.
3. UniFi's switch and Hiddify's controls operate the same saved connection.
4. A selected LAN policy carries HTTPS/DNS through the chosen server while
   unrelated traffic follows its existing route.
5. Core failure, remote failure, native disable and recovery obey the actual
   native policy's Kill Switch behavior; runner isolation cannot prove this.
6. Editing retains the ID and policy references; a failed replacement restores
   the previous configuration.
7. Browser closure, service restart, reboot and upgrade retain identity and
   resume the observed enabled state.
8. Deletion refuses policy references and never removes a foreign profile.

Beta0.3.1b adds automatic selection/recovery, observed state history and Events.
It reuses the interaction model, while candidate checks establish HTTPS through
the selected proxy instead of assuming protocol-independent ICMP reachability.
Two isolated temporary Core processes at most scan candidates. Recovery keeps
the native identity and policy references and never calls the native API from
the background daemon. Traffic accounting remains separate follow-up scope.
