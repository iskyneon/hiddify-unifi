# Hiddify UniFi read-only companion panel

Status: **experimental, not validated on UDM Pro hardware**.
The browser page works with UniFi's existing authenticated HTTPS reverse proxy;
it is NOT yet registered as a native Settings > VPN menu item.

## Why a separate panel first?

Amnezia UniFi v0.5.0 already manages shared UniFi Network UI bundles and
tracks them by checksum, restoring or detaching them during maintenance.
Writing a second patch into those same files would introduce an upgrade race
and could remove the working AmneziaWG tab. Hiddify's read-only preview uses
only its **own** nginx location block, its own service, and an isolated UNIX
socket. It never writes vendor JS, the portal index, or the AWG-NATIVE block.

Its route composer uses the same /run/awg-native-ui.lock file as Amnezia
UniFi's maintainer. An interrupted or invalid nginx update is rolled back.

## What the UI displays

Overview:
- Subscription count / endpoint count, from locally stored subscriptions
- Staged VPN slots (not evidence of an active tunnel)
- Native UniFi VPN client inventory and non-overlapping UDP ports
- Read-only namespace and UniFi API availability

Subscriptions:
- Alias, count and update time only; no URLs, keys or endpoint credentials

Connections:
- Per-slot Hiddify TUN, WireGuard bridge, local UDP port and native
  profile/PBR reconciliation, with **no** actual activation

UniFi Integration:
- Choose one staged slot and one existing LAN network
- Preview a **disabled** native WG client and **disabled** PBR
- Kill Switch is requested in the proposed PBR
- The preview checks the current Network API and cryptographic peer identity

There are intentionally no Apply, Enable, Delete or Rollback buttons yet.
Those mutations are **not exposed through the HTTP panel** until a full
on-device transaction and failure recovery audit is completed.

## Authentication and isolation

- Browser paths are served through UniFi nginx auth.conf and security.conf
  with same-origin requests. No public Hiddify TCP listening port is opened.
- The panel backend binds a root-owned Unix socket inside a systemd-created
  runtime directory. Socket permissions are 0660, with nginx group access.
- The server refuses requests without an admin/owner identity supplied by
  the trusted nginx proxy. POST /plan additionally checks HTTPS Origin and
  expected/provided CSRF tokens.
- Only GET /state and POST /plan exist. All mutation verbs are rejected.
- The local UniFi API adapter never returns raw private keys to the browser.
- Routes are only added to the independent HIDDIFY-NATIVE nginx block.

**Trust boundary:** The X-UserId/X-UserRole headers are only trusted on the
group-restricted Unix socket, after the UniFi nginx authentication chain.
Do not expose that socket as a TCP port or to arbitrary users. The upstream
nginx includes must be verified on each tested UniFi release.

## Build and preflight

On a checkout of the repository, using Python 3.10+:

    bash deploy/preview.sh --check

This verifies the nginx route composer, Python tests and JavaScript syntax
where Node is available. It does NOT install anything, even when run as root.

## Optional read-only UDM Pro pilot (not production)

**Do not install on a production gateway** until the current UniFi OS and
Network versions and nginx auth chain have been checked on a disposable
test device. This phase is tested on Linux CI only.

From a repo checkout copied onto a lab ARM64 UniFi gateway:

    bash deploy/preview.sh --check
    sudo bash deploy/preview.sh --install-readonly

Then sign into that gateway's UniFi web interface normally and visit:

    https://YOUR-UNIFI-GATEWAY/proxy/network/hiddify-native/ui

This is a full-page companion panel, **not** a Settings > VPN sub-menu.
It cannot start or alter VPN or PBR.

The script changes only these independently named paths:
- /opt/hiddify-unifi/ (Python package + own route template)
- /usr/share/hiddify-unifi-panel/ (static HTML/CSS/JS)
- /etc/systemd/system/hiddify-unifi-panel*.service and .timer
- One HIDDIFY-NATIVE block in shared-runnable-network.conf

It validates nginx -t, reloads nginx, and refuses an unknown pre-existing
Hiddify service or route. AmneziaWG and vendor JS/HTML files are never
overwritten. A separate timer restores only our route if UniFi regenerates
the shared nginx configuration.

To remove the panel without removing persistent Hiddify data:

    sudo bash deploy/preview.sh --remove-readonly

The removal refuses changed/unrecognized systemd units. The entire
/data/hiddify-native folder and Amnezia UniFi remain untouched.

## Still needed for native menu integration

Build a shared, authenticated UI extension/compositor compatible with
Amnezia UniFi's source integrity scheme, then verify registration in
Settings > VPN on the precise UniFi Network build. A second independent
patcher must NEVER modify files already managed by AmneziaWG v0.5.0.

After UI coexistence is confirmed, review provisioning on actual UDM Pro
and only then consider activation / live PBR buttons, installer and release.
