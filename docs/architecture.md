# Hiddify UniFi architecture

Status: pre-alpha, tested on Linux CI only; **not validated on UDM Pro**.

## Intended dataplane

LAN → native UniFi PBR → native WireGuard client to 127.0.0.1:53001–53004
→ kernel WireGuard bridge in `hidunifi` namespace → `iif` ingress rule
→ Hiddify Core TUN `hidt1`–`hidt4` → selected remote proxy → dedicated
namespace egress → host WAN.

The native UniFi VPN profile is not yet created by this project. The bridge
and selected-proxy configuration are only staged privately.

## Isolation and policy lookup

Hiddify uses independent namespace `hidunifi`, not Amnezia UniFi's `awgm`.
Each native WG client slot uses:

| Slot | Native UDP peer | Ingress | TUN | IPv4 guard table | Guard priority |
| --- | --- | --- | --- | --- | --- |
| 1 | 127.0.0.1:53001 | hidb1 | hidt1 | 2401 | 5401 |
| 2 | 127.0.0.1:53002 | hidb2 | hidt2 | 2402 | 5402 |
| 3 | 127.0.0.1:53003 | hidb3 | hidt3 | 2403 | 5403 |
| 4 | 127.0.0.1:53004 | hidb4 | hidt4 | 2404 | 5404 |

The guard first installs a blackhole (IPv4) and unreachable (IPv6)
default route for each ingress table at metric 8192, then registers its
source-interface-based rules. Future Hiddify TUN routes can only supersede
a blackhole with a lower metric while the engine is ready. TUN teardown must
leave the fallback in place. This activation is not yet implemented.

Hiddify Core TUN configurations set `auto_route: false` and
`auto_redirect: false`. Running upstream Router Mode in the *host*
network namespace is prohibited here: it can conflict with UniFi nftables,
firewall and routing policies.

## Still missing

- A production-safe host-to-namespace egress service with explicit outbound-only
  firewall rules and rollback. A disposable Linux ARM64 CI egress and real
  Hiddify transport have been verified; these test-specific NAT rules must not
  be installed on UniFi.
- Actual kernel WireGuard bridge *deployment* with host UDP listener restrictions.
  The kernel handshake and local WG-to-Core TUN packet delivery are verified
  on disposable GitHub runners, not yet on UniFi hardware. Standard wg
  configuration does not bind ListenPort to a chosen local IP.
- Engine lifecycle supervision, health checks, atomically switched tunnel
  routing, DNS bootstrap policy and blocking of IPv6 where unsupported.
- Native UniFi profile creation and ownership identity reconciliation.
- Verified TCP/UDP/DNS/MTU and fail-closed tests on hardware.
- UI patch composition with Amnezia UniFi assets, installer, rollback, recovery.

No production installer is published until these are verified.

## Control plane

Persistent directory: `/data/hiddify-native/`. Subscriptions and active
interfaces are distinct; a subscription may list many servers while only
a limited number of native UniFi VPN slots can be active. A failed refresh
keeps the previous saved subscription. Configurations, URLs and private keys
are stored with 0600 permissions and never returned in API summaries.

Native UniFi capacity is only inventoried. Existing Amnezia UniFi profiles
and UI assets must be preserved, and all mismatches must fail closed.

## Acceptance gates

1. Official ARM64 binary runs on the target UDM Pro.
2. Isolated Core TUN starts/stops on ARM64 with no host firewall or route changes.
3. WG ingress → Core TUN → remote proxy is validated for TCP, UDP and DNS.
4. Engine crash and upstream failure cannot expose selected traffic to WAN.
5. Native profile/PBR ownership and coexistence with Amnezia UniFi are verified.
6. Installer, UI changes, rollback and recovery are tested against the exact
   UniFi OS and Network versions.
