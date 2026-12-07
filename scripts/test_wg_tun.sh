#!/usr/bin/env bash
# GitHub Actions only. TEST-ONLY kernel WireGuard to Hiddify TUN dataplane.
set -Eeuo pipefail

[[ "$(id -u)" -ne 0 ]] || { echo "Run the harness as a regular CI user with sudo"; exit 1; }
[[ -n "$GITHUB_WORKSPACE" && -n "$RUNNER_TEMP" ]] || {
    echo "GitHub Actions test environment required" >&2
    exit 1
}
BASE="$PWD"
HOME_DIR="$RUNNER_TEMP/wg-to-tun"
TMP="$(mktemp -d)"
cleanup() {
  sudo ip -4 route del 203.0.113.99/32 dev unici1 2>/dev/null || true
  sudo ip -4 route del 10.254.244.5/32 dev unici1 2>/dev/null || true
  sudo ip link del unici1 2>/dev/null || true
  sudo ip netns pids hidunifi 2>/dev/null | xargs -r sudo kill 2>/dev/null || true
  sudo ip netns del hidunifi 2>/dev/null || true
  rm -rf "$TMP"
}
trap cleanup EXIT
umask 077

cat > "$TMP/sub.txt" <<'SUB'
vless://11111111-1111-4111-8111-111111111111@198.51.100.10:443?encryption=none&security=tls&type=ws&host=example.org&path=%2Fws&sni=example.org#Test-WS
SUB

PYTHONPATH="$GITHUB_WORKSPACE/src" python3 - "$BASE/bin/hiddify-core" "$TMP/sub.txt" "$TMP/config.json" <<'PY'
from pathlib import Path
import sys
from hiddify_unifi.engine import render_core_config, config_bytes
from hiddify_unifi.subscriptions import parse_config_with_core, endpoints_from_config
binary, subscription, output = sys.argv[1:]
parsed = parse_config_with_core(Path(subscription).read_bytes(), binary)
selected = next(item for item in endpoints_from_config(parsed) if item["protocol"] == "vless")
target = Path(output)
target.write_bytes(config_bytes(render_core_config(parsed, selected["id"], 1)))
target.chmod(0o600)
PY

wg genkey > "$TMP/client.key"
wg pubkey < "$TMP/client.key" > "$TMP/client.pub"
wg genkey > "$TMP/bridge.key"
wg pubkey < "$TMP/bridge.key" > "$TMP/bridge.pub"

sudo env PYTHONPATH="$GITHUB_WORKSPACE/src" python3 -m hiddify_unifi.cli \
  --home "$HOME_DIR" namespace prepare --confirm-experimental
sudo env PYTHONPATH="$GITHUB_WORKSPACE/src" python3 -m hiddify_unifi.cli \
  --home "$HOME_DIR" guard arm 1 --confirm-experimental
# Forwarding is enabled only in the temporary, owned namespace.
sudo ip netns exec hidunifi sysctl -qw net.ipv4.ip_forward=1
sudo ip netns exec hidunifi sysctl -qw net.ipv4.conf.all.rp_filter=0

sudo ip link add hidb1 type wireguard
sudo wg set hidb1 private-key "$TMP/bridge.key" listen-port 53001 \
  peer "$(cat "$TMP/client.pub")" allowed-ips 10.254.244.6/32
sudo ip link set hidb1 netns hidunifi
sudo ip -n hidunifi addr add 10.254.244.5/30 dev hidb1
sudo ip -n hidunifi link set hidb1 mtu 1280 up

sudo ip link add unici1 type wireguard
sudo wg set unici1 private-key "$TMP/client.key" \
  peer "$(cat "$TMP/bridge.pub")" endpoint 127.0.0.1:53001 \
  allowed-ips 0.0.0.0/0 persistent-keepalive 2
sudo ip addr add 10.254.244.6/32 dev unici1
sudo ip link set unici1 mtu 1280 up
sudo ip -4 route add 10.254.244.5/32 dev unici1
sudo ip -4 route add 203.0.113.99/32 dev unici1

ping -c 1 -W 2 -I unici1 10.254.244.5

sudo ip netns exec hidunifi "$BASE/bin/hiddify-core" srun -c "$TMP/config.json" \
  >"$TMP/core.log" 2>&1 &
CORE_PID=$!
READY=0
for i in $(seq 1 36); do
  if sudo ip -n hidunifi link show dev hidt1 >/dev/null 2>&1; then
    READY=1
    break
  fi
  if ! kill -0 "$CORE_PID" 2>/dev/null; then
    break
  fi
  sleep 0.25
done
if [[ "$READY" != "1" ]]; then
  echo "Hiddify TUN did not appear; test-only log:" >&2
  tail -n 40 "$TMP/core.log" >&2
  exit 1
fi

# Enable only the namespace's test route (production must additionally verify
# engine identity and failover before adding any corresponding active route).
sudo ip -n hidunifi -4 route replace default dev hidt1 metric 10 table 2401
sudo ip -n hidunifi -4 route show table 2401 | grep 'blackhole default'
sudo ip -n hidunifi -4 route get 203.0.113.99 \
  from 10.254.244.6 iif hidb1 | grep 'hidt1'

BEFORE="$(sudo ip netns exec hidunifi cat /sys/class/net/hidt1/statistics/tx_packets)"
ping -c 3 -W 1 -I unici1 203.0.113.99 || true
AFTER="$(sudo ip netns exec hidunifi cat /sys/class/net/hidt1/statistics/tx_packets)"
if (( AFTER <= BEFORE )); then
  echo "No packets arrived at Hiddify Core TUN from the native test client" >&2
  exit 1
fi
echo "WG-to-TUN packet forwarding confirmed: $BEFORE -> $AFTER packets"
sudo ip -n hidunifi -4 route show table 2401 | grep 'blackhole default'
sudo ip -n hidunifi -6 route show table 2401 | grep 'unreachable default'

# Simulate a core crash. The kernel removes the low-metric TUN route when
# that interface disappears. Fail-closed fallback must remain in this table.
# The background PID may belong to sudo/ip-netns-exec wrapper, not the
# actual Hiddify process. Kill all processes living in our owned test
# namespace so the core itself cannot survive the simulated failure.
mapfile -t CORE_NS_PIDS < <(sudo ip netns pids hidunifi)
if (( ${#CORE_NS_PIDS[@]} == 0 )); then
  echo "No live Core process inside the test namespace" >&2
  exit 1
fi
sudo kill -9 "${CORE_NS_PIDS[@]}"
wait "$CORE_PID" 2>/dev/null || true
STOPPED=0
for i in $(seq 1 32); do
  if ! sudo ip -n hidunifi link show dev hidt1 >/dev/null 2>&1; then
    STOPPED=1
    break
  fi
  sleep 0.25
done
if [[ "$STOPPED" != 1 ]]; then
  echo "Hiddify TUN remained after forced termination" >&2
  exit 1
fi
sudo ip -n hidunifi -4 route show table 2401 | grep 'blackhole default'
if sudo ip -n hidunifi -4 route get 203.0.113.99 \
  from 10.254.244.6 iif hidb1; then
  echo "FAIL: WG ingress was not blocked after Hiddify Core crash" >&2
  exit 1
fi
sudo ip -n hidunifi -6 route show table 2401 | grep 'unreachable default'
echo "WG-to-TUN forwarding confirmed; forced Core crash correctly failed closed"
echo "Remote proxy connectivity and DNS are not tested"
