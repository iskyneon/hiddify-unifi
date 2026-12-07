# Architecture

Status: proposed, not validated on hardware.

## Data plane

LAN → native UniFi PBR → local WireGuard adapter → isolated network namespace → Hiddify Core → selected remote endpoint.

The host retains ownership of WAN, routing policy, firewall and native VPN objects. Do not start upstream router mode in the host namespace. Validate its nftables and NFQUEUE requirements in a disposable namespace before enabling it. An explicit namespace-local egress path must prevent routing recursion. Forwarded user traffic must never fall back to direct WAN on core failure.

## Control plane

Use distinct service names and persistent directory `/data/hiddify-native/`. Allocate native VPN slots cooperatively with existing profiles and Amnezia UniFi; detect collisions and refuse unsafe changes. No shared UI asset overwrite without a verified composition mechanism. Preserve existing PBR rules and profile identities.

Subscriptions and active interfaces are separate entities. Refresh subscriptions atomically; preserve selected endpoint identities and retain last-known-good configuration on failure. Never log subscription URLs or credentials. Allow manual endpoint selection and optional failover without rewriting PBR.

## Acceptance gates

1. ARM64 executable starts and reports its version on target gateway.
2. Namespace-only configuration parses a synthetic subscription and starts/stops cleanly.
3. TCP, UDP, DNS, MTU and IPv6 behavior are verified; unsupported traffic is blocked rather than leaked.
4. Core termination and upstream failure do not expose selected traffic to WAN.
5. Existing AWG and native VPN profiles, policies, WAN and management access remain intact.
6. UI integration, upgrades, rollback and uninstall are verified on the stated Network version.

No production installer or release until the relevant gates pass.
