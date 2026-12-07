# Hiddify UniFi experimental gateway guide

The complete [v0.1.0-alpha.5 product](https://github.com/iskyneon/hiddify-unifi/releases/tag/v0.1.0-alpha.5)
contains the precompiled ARM64 Core, authenticated administrator panel and
native **Settings → VPN → Hiddify Client** tab. **Amnezia UniFi is not required.**

There are two separate operations:

| Operation | Result |
| --- | --- |
| Local proxy test | A loopback-only SOCKS5/HTTP proxy for testing one selected server |
| UniFi Integration | Staged Core/bridge files and, after confirmation, disabled native VPN Client/PBR objects |

Neither operation automatically redirects LAN traffic. Native activation and
the real gateway data path still require physical UDM Pro validation.

## Install or upgrade

Run the installer as root on the ARM64 UniFi gateway. It verifies the complete
release archive and embedded Core provenance before installation. It compiles
no source code on the gateway.

For a new installation:

```bash
curl -fsSL "https://raw.githubusercontent.com/iskyneon/hiddify-unifi/v0.1.0-alpha.5/install.sh" -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh --install-test
```

For an existing Hiddify installation, stop the local proxy in the panel first:

```bash
curl -fsSL "https://raw.githubusercontent.com/iskyneon/hiddify-unifi/v0.1.0-alpha.5/install.sh" -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh --upgrade-test
```

The upgrade replaces Core, backend and browser assets together, preserves
subscriptions, and synchronizes the native UI. It retains verified originals
and restores owned files when a synchronization step fails.

On gateways without AmneziaWG, Hiddify installs and maintains its own native
UI. If a compatible AmneziaWG compositor already owns the vendor assets,
Hiddify uses that owner to preserve both tabs without restarting its tunnels.
An unknown existing patch is reported rather than silently overwritten.

## Open the interface

Sign into the UniFi console as an administrator and reload UniFi Network.
Open **Settings → VPN → Hiddify Client → UniFi Integration**. Both displayed
versions must be `0.1.0-alpha.5`.

The same provisioning flow is also available at:

```text
https://YOUR-UNIFI-GATEWAY/proxy/network/hiddify-native/ui
```

If the two versions differ, complete the upgrade and reload the page without
cache. Merely finding `/settings/vpn/hiddify` in a JavaScript bundle does not
prove that the current Hiddify module is embedded.

## Add a subscription

Open **Subscriptions → Add a subscription**, enter an alias and your private
HTTPS subscription URL, then save. Subscription URLs and endpoint credentials
remain in private storage under `/data/hiddify-native/subscriptions/`.
The browser fragment is stripped from imported URLs.

A repository Actions secret is not copied to the gateway. Import the
subscription once through the administrator UI. Do not share that URL or raw
configuration files in diagnostics.

## Create the native VPN Client

In **UniFi Integration**:

1. Select the saved subscription and a concrete server.
2. Stage the private Core configuration and local WireGuard bridge identity.
3. Enter a profile name and explicitly select one existing LAN.
4. Preview the changes and review the profile name and LAN.
5. Check the confirmation and choose **Create disabled VPN Client + PBR**.

The verified result is `ready-disabled`. Open the regular
**Settings → VPN → VPN Client** list to inspect the new WireGuard client.
Its associated PBR is also disabled. The installer does not create these
objects automatically.

Changing the name, LAN, staged state or API compatibility invalidates the
preview and confirmation. A new preview is required before creation.
**Inspect** reads back existing objects; guarded removal deletes only the
owned, unchanged, disabled objects after a separate confirmation.

The presence of staged files is not proof of native object creation. A
missing transaction journal means no recorded provisioning transaction exists;
a failure may have happened before that point.

## Test only the local proxy

In the native panel use **Connections → Start local proxy**.
In the companion page use **Local proxy test → Connect**.
Select the subscription and server, start the proxy, then choose **Test HTTPS**.

A passing result means HTTPS 204 was reached through that selected server.
The listener is `127.0.0.1:53180` and accepts localhost clients only.
Stop it with **Stop local proxy** or **Disconnect** when finished.

Optional shell check while the local proxy is running:

```bash
curl --socks5-hostname 127.0.0.1:53180 -sS -o /dev/null -w '%{http_code}\n' https://cp.cloudflare.com/generate_204
```

Expected result: `204`. This does not verify native LAN forwarding.

## Status and removal

Read-only status, including installed version and native asset verification:

```bash
bash /tmp/hiddify-install.sh --status
```

The installed Python package is under `/opt/hiddify-unifi/lib/hiddify_unifi`.
It is not installed under `/opt/hiddify-unifi/src`.

Remove the product:

```bash
bash /tmp/hiddify-install.sh --remove-test
```

Removal restores verified owned native UI patches and removes Hiddify's
panel routes and services. Subscription data is preserved. Native VPN/PBR
objects are not automatically deleted by uninstall; inspect and remove owned
disabled objects in the panel first if needed.

If a step fails, provide the sanitized console error and displayed UI/API
versions. Do not share private subscription URLs, raw Core configuration,
WireGuard keys, or unredacted logs.

## Validation boundary

CI checks independent native UI install/update/removal without AmneziaWG,
shared-owner synchronization, authentication, UI confirmation behavior,
UUID/ObjectId API compatibility and disabled-object transaction safeguards.

The [main package validation](../.github/workflows/release.yml) verifies the
committed ARM64 Core and checks installation on a simulated UniFi filesystem.
The [managed WireGuard workflow](../.github/workflows/managed-wireguard.yml)
checks the actual native traffic path and builds the release candidate. The
[publication workflow](../.github/workflows/publish-managed-installer.yml)
promotes that exact tested artifact and checks the public installer. The
[published installer workflow](../.github/workflows/published-installer.yml)
can repeat the same public checks for an explicitly published release.

[Live WG → TUN transport tests](../.github/workflows/live-wg-tun.yml) run on
disposable ARM64 Linux runners. They do not establish native VPN/PBR
activation, firmware compatibility or live LAN forwarding on SkyHome.

