# Live subscription end-to-end testing

This workflow verifies **actual outbound HTTPS through real Hiddify nodes**,
using a short-lived Linux ARM64 GitHub Actions runner and the pinned official
Hiddify Core v6.0.0. It is manually triggered; it cannot start automatically.

## Secure setup

In the **iskyneon/hiddify-unifi** repository:

1. Open Settings → Secrets and variables → Actions → New repository secret.
2. Name: `HIDDIFY_SUBSCRIPTION_URL`.
3. Paste your **complete private HTTPS subscription URL** as the value.
   The optional `#334` fragment can remain; it is a browser/client-side
   fragment and is removed before the HTTPS request.
4. Save the secret. Never put this URL into workflow inputs, issues, commits,
   Actions logs, pull requests or public files.
5. Open Actions → **Private Live Hiddify Subscription Test** → Run workflow.

## What is actually tested

- Fetch the private subscription over HTTPS (no redirect, 1 MiB maximum).
- Parse it using the official Hiddify Core ARM64 executable.
- Select up to 6 compatible single-hop nodes, favoring different transports.
- For each node start Hiddify Core with a private temporary configuration
  and a **127.0.0.1-only SOCKS5/HTTP mixed listener**. No WireGuard or PBR
  is changed in this test, and no gateway needs to be connected.
- Send one HTTPS request through `socks5h://127.0.0.1` to
  `https://cp.cloudflare.com/generate_204` and require HTTP 204.
- Stop the Core process and delete the temporary configuration/log file.
- Print only node index, protocol/transport, test result and totals. No server
  addresses, proxy keys, actual endpoint names or subscription URLs are printed.

A successful HTTPS response verifies that the remote proxy can be used for
that TCP request from the GitHub-hosted runner. It does **not** prove TUN,
WireGuard, DNS leak prevention, UDP forwarding, RF network reachability or
operation on UDM Pro. Separate ARM64 CI jobs cover local WG → TUN packet flow
and crash fail-closed routing; the remote server test does not combine them.

## Safety and caveats

- The URL is a **credential**. Rotate it if you suspect exposure.
- Real servers will see the runner's IP and test traffic. Each selected node
  receives one bounded probe (12 seconds by default).
- Only a subset of nodes is sampled. Failure of an individual node is recorded;
  the workflow succeeds only when at least one node verifies successfully.
- GitHub Actions stores the secret; it cannot be programmatically populated
  by this repository's current GitHub connector integration.
- Never paste subscription tokens into runner arguments or artifacts.

Workflow: [Private Live Hiddify Subscription Test](../.github/workflows/live-subscription.yml).


## Full encrypted dataplane test (WS / XHTTP / HTTP)

Workflow: [Private Live WG to Hiddify End-to-End](../.github/workflows/live-wg-tun.yml).

Uses the same HIDDIFY_SUBSCRIPTION_URL secret. On an isolated, disposable
GitHub Linux ARM64 runner, each transport gets its own test job:

1. Fetch and parse the private subscription, selecting the matching VLESS
   transport without logging endpoint labels, keys or addresses.
2. Start a synthetic UniFi-like native WireGuard client in a separate
   namespace and a WireGuard bridge connected to the hidunifi namespace.
3. Arm independent IPv4 and IPv6 blocking routes in the ingress table.
4. Create test-only WAN egress via a dedicated veth pair and scoped NAT on
   the disposable GitHub runner. The runner's default route is not changed.
5. Start the genuine Hiddify Core TUN and verify that the simulated UniFi
   client can send an HTTPS request to Cloudflare through the real proxy
   (HTTP 204 expected); verify packets enter the Hiddify TUN.
6. Verify real UDP DNS traffic from the simulated client passes through
   the same WireGuard and Core TUN path.
7. Terminate Core with SIGKILL and verify the ingress table falls back to
   blackhole/unreachable even though the namespace still has WAN egress.

This is a live functional test of Linux networking, not a UDM Pro
installation. The NAT/firewall/route commands are **test-only** and must
not be copied to a UniFi gateway. Production-ready egress reconciliation,
native PBR ownership, UI and rollback remain separate milestones.

Real-world result, 2026-12-07:
[Three successful live transport jobs](https://github.com/iskyneon/hiddify-unifi/actions/runs/47833361840).

No private URL or remote server IP is published.
