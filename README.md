# Hiddify UniFi

Native Hiddify client integration for UniFi gateways.

**Development status:** pre-alpha. Not installable on production gateways yet.

## Goals

- Import Hiddify Manager subscriptions and select individual endpoints.
- Integrate with native UniFi policy-based routing using isolated local adapters.
- Independent connection health, failover, traffic statistics and events.
- Coexist with [Amnezia UniFi](https://github.com/iskyneon/amnezia-unifi) without overwriting its services, profiles or UI assets.

## Initial target

UDM Pro, UniFi OS 6.0.19, Network 11.1.61, Linux ARM64. Compatibility is not yet verified.

## Development

The first milestone is an isolated Hiddify Core runtime and validation of subscription parsing, TCP/UDP forwarding, DNS and fail-closed routing before native UI integration.

See [architecture](docs/architecture.md).

## Upstream

- [Hiddify Core](https://github.com/hiddify/hiddify-core)
- [Hiddify CLI documentation](https://hiddify.com/core/cli/)

Independent project; not affiliated with Ubiquiti or Hiddify.
