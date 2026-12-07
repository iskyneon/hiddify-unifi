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
