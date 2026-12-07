# Functional test client + web UI (UDM Pro, experimental)

This is the **first installable client**, not the previous monitoring-only panel.
It downloads our **complete application release**
([Hiddify UniFi v0.1.0-alpha.4](https://github.com/iskyneon/hiddify-unifi/releases/tag/v0.1.0-alpha.4)),
with the precompiled Core in `src/bin`, validates the .run SHA-256 and embedded
Core binary provenance, then installs an isolated
systemd service and adds a local web panel behind UniFi's authenticated nginx
proxy. Core starts only after clicking Connect.

**This is a gateway-local proxy test, not yet transparent LAN VPN/PBR.**
The service cannot alter the host default route, firewall, native UniFi
VPN Client or AmneziaWG. Native Settings → VPN registration is still pending.

**Status:** ARM64 Linux tests with a real private subscription passed;
actual UniFi OS 6.0.19 / Network 11.1.61 installation is not yet verified.
Back up the gateway before testing.

## 1. Install in one command

Connect to your ARM64 UDM Pro as root via the UniFi Debug Tools or SSH.
Execute this entire line:

```bash
curl -fsSL "https://raw.githubusercontent.com/iskyneon/hiddify-unifi/main/install.sh?nonce=$(date +%s)" -o /tmp/hiddify-install.sh && bash /tmp/hiddify-install.sh --install-test
```

The installer must show:
- Read-only compatibility checks and Python/JS tests passed
- Full product .run and Hiddify Core v6.0.0 **compiled in iskyneon/hiddify-unifi Actions**, with SHA-256 verified
- Core version check passed on this device
- Hiddify web panel installed; native VPN/PBR untouched

If it fails, do not manually copy binaries or overwrite AmneziaWG files.
Provide the **sanitized error text** from the console.

## 2. Open the web UI

Sign into the UDM Pro web console as an administrator. Visit:

    https://YOUR-UDM-PRO/proxy/network/hiddify-native/ui

This is a separate authenticated page, not yet a native Settings → VPN tab.

## 3. Add a real subscription

Go to **Subscriptions** → **Add a subscription**.
- Alias: `myvpn`
- HTTPS subscription URL: paste your private Hiddify subscription
- Click **Add subscription**

The URL (and all endpoint credentials) is kept under
`/data/hiddify-native/subscriptions/` with mode 0600.
The `#334` browser fragment is stripped automatically.
Never paste the subscription URL into GitHub issue/logs.

**Important:** a GitHub Actions Secret does not automatically sync to UDM Pro;
import the URL from the UI.

## 4. Connect and test

Go to **VPN Client**.
- Select `myvpn` in the subscription selector
- Select a concrete endpoint (WebSocket, XHTTP, HTTP etc.)
- Click **Connect**. The client should show `connected`, with local proxy
  `127.0.0.1:53180`.
- Click **Test HTTPS**. Expected result:
  `PASS — HTTPS 204 through selected Hiddify proxy`.
- Click **Disconnect** to terminate the Core process.

The local HTTP+SOCKS5 mixed proxy accepts only localhost clients.
The Core config has only one selected remote outbound, with no direct
fallback and no global TUN or host route changes.

Optional verification in the gateway shell when connected:

```bash
curl --socks5-hostname 127.0.0.1:53180 -sS -o /dev/null -w '%{http_code}\n' https://cp.cloudflare.com/generate_204
```

Expected: `204`.

## 5. Upgrade an already installed experimental Core

If Hiddify was installed before the GitHub source-built release became
available, first click **Disconnect** in the panel. Then from root run:

```bash
bash /tmp/hiddify-install.sh --upgrade-test
```

This validates the product archive and precompiled Core checksums, then upgrades
Core **and** the Python control plane and HTML/CSS/JS assets as one operation.
The existing Hiddify subscription data, UniFi routing and AmneziaWG remain
intact; the upgrade creates backups of owned files and restores them on error.
The Core service remains stopped afterward.

## 6. Status / removal

Inspect services and routes (no changes):

```bash
bash /tmp/hiddify-install.sh --status
```

Uninstall only this test client and web UI:

```bash
bash /tmp/hiddify-install.sh --remove-test
```

Existing Amnezia UniFi and UniFi Network configurations are preserved.
The `/data/hiddify-native/` directory, including saved subscriptions, is
also preserved, to avoid accidentally losing private configuration.

## Known limitations

- No native UniFi VPN Client/PBR activation yet. Other devices on the LAN
  still use the existing UniFi routing policies.
- No native Settings → VPN tab yet. This page is an independent companion.
- No multi-slot live Core manager, periodic refresh or failover.
- No automatic restart after gateway reboot by default (test service remains
  disabled until manually started in the UI).
- Web panel authentication and nginx composition have only passed CI; the
  actual UniFi nginx/auth implementation must be tested on-device.

Technical validation:
- [Managed real-core ARM64 smoke](../.github/workflows/managed-client.yml):
  subscription, endpoint, Connect, remote HTTPS and Disconnect
- [Full WG → TUN → real WS/XHTTP/HTTP tests](../.github/workflows/live-wg-tun.yml):
  kernel forwarding and fail-closed in disposable ARM64 CI, not a UDM Pro
- [Installer smoke](../.github/workflows/bootstrap.yml): public source
  download and zero-write preflight

The next stage is the native WireGuard/PBR gateway dataplane, after this
local client and the authenticated UI work on a real device.


## Native Settings → VPN with Amnezia UniFi 0.5.1

Hiddify UniFi v0.1.0-alpha.4 stages its own native module at
`/data/hiddify-native/ui/native-panel.js` with a SHA-256 manifest.
AmneziaWG v0.5.1's existing UI patch engine reads and composes it.
No second patcher overwrites UniFi's vendor bundles.

**Upgrade order on an existing UDM Pro:**
1. Disconnect Hiddify. Upgrade the full Hiddify product to alpha.2 with
   `sh /tmp/hiddify-install.sh --upgrade-test` after downloading the newest
   root installer from `main`.
2. Back up the gateway's UniFi configuration. The AmneziaWG upgrade briefly
   restarts its own service. Run the official Amnezia UniFi v0.5.1 installer.
3. Hard-refresh UniFi Network. Open **Settings → VPN → Hiddify Client**
   beside **AmneziaWG Client**.

The old standalone Hiddify page remains as a diagnostic fallback.

If Connect returns HTTP 400 again, capture only non-secret status:

`systemctl show hiddify-unifi-client.service --property=ActiveState,SubState,Result,ExecMainCode,ExecMainStatus,NRestarts --no-pager`

Never share the private subscription URL, raw client.json, or unredacted
Core logs.


## Alpha.4 native disabled-only provisioning test

Alpha.4 provides a new **UniFi Integration** tab inside the native Hiddify
page. It can stage one private Hiddify Core + WireGuard bridge pair and,
after an explicit preview and confirmation, create disabled native UniFi
VPN Client and kill-switched disabled PBR objects.

**Safety gates:** no native profile or PBR is enabled by these actions. Use
one explicitly selected LAN only. Check both objects remain disabled in
native UniFi Network before running any further tests.

The isolated host-core pilot is maintained separately in branch
`native-gateway-pilot`; its production activation has not been validated
on UniFi OS 6.0.19 / Network 11.1.61 and must not run on the production gateway.
