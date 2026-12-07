#!/usr/bin/env bash
# Disposable GitHub-hosted ARM64 test only. NOT a UniFi installation script.
# The real subscription exists only as a GitHub Actions Secret.
set -Eeuo pipefail

[[ "$GITHUB_ACTIONS" == "true" ]] || { echo "GitHub Actions only" >&2; exit 2; }
[[ "$(id -u)" != 0 ]] || { echo "Invoke as unprivileged CI user" >&2; exit 2; }
[[ -n "$RUNNER_TEMP" && -n "$GITHUB_WORKSPACE" && -f "$HIDDIFY_CORE_BIN" ]] || exit 2

CORE="$HIDDIFY_CORE_BIN"
HOME_DIR="$RUNNER_TEMP/live-wg-tun"
TMP="$(mktemp -d)"
umask 077
WAN_IF="$(ip -4 route show default | awk '$1=="default" {for (i=1;i<=NF;i++) if ($i=="dev") {print $(i+1);exit}}')"
[[ "$WAN_IF" =~ ^[[:alnum:]_.-]+$ ]] || { echo "Cannot identify test runner WAN" >&2; exit 2; }
HOST_DEFAULT_BEFORE="$(ip -4 route show default)"
FORWARD_ORIG="$(sysctl -n net.ipv4.ip_forward)"
NAT_ADDED=0
FORWARD_OUT_ADDED=0
FORWARD_IN_ADDED=0

cleanup() {
  set +e
  sudo ip netns pids hidunifi 2>/dev/null | xargs -r sudo kill -9 2>/dev/null
  sudo ip netns pids hidclient 2>/dev/null | xargs -r sudo kill -9 2>/dev/null
  sudo ip netns del hidclient 2>/dev/null
  sudo ip netns del hidunifi 2>/dev/null
  sudo ip link del hguwan0 2>/dev/null
  if [[ "$NAT_ADDED" == 1 ]]; then
    sudo iptables -t nat -D POSTROUTING -s 10.254.243.2/32 -o "$WAN_IF" -j MASQUERADE 2>/dev/null
  fi
  if [[ "$FORWARD_OUT_ADDED" == 1 ]]; then
    sudo iptables -D FORWARD -i hguwan0 -o "$WAN_IF" -s 10.254.243.2/32 -j ACCEPT 2>/dev/null
  fi
  if [[ "$FORWARD_IN_ADDED" == 1 ]]; then
    sudo iptables -D FORWARD -i "$WAN_IF" -o hguwan0 -d 10.254.243.2/32 \
      -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT 2>/dev/null
  fi
  sudo sysctl -qw "net.ipv4.ip_forward=$FORWARD_ORIG" 2>/dev/null
  sudo rm -f /etc/netns/hidclient/resolv.conf /etc/netns/hidunifi/resolv.conf 2>/dev/null
  sudo rmdir /etc/netns/hidclient /etc/netns/hidunifi 2>/dev/null
  rm -rf "$TMP"
}
trap cleanup EXIT

# Download and parse the REAL subscription; confidential values are never logged.
PYTHONPATH="$GITHUB_WORKSPACE/src" python3 -m hiddify_unifi.live_dataplane \
    "$CORE" "$TMP/live-tun.json"
[[ -s "$TMP/live-tun.json" ]] || { echo "Private config was not generated" >&2; exit 1; }

# Resolve the test target outside the client namespace for a DNS-independent
# first proof of transparent TCP tunneling. DNS is exercised separately.
TARGET_IP="$(getent ahostsv4 cp.cloudflare.com | awk '$2=="STREAM" {print $1; exit}')"
[[ "$TARGET_IP" =~ ^[0-9.]+$ ]] || { echo "Public HTTPS target DNS failed on runner" >&2; exit 1; }

wg genkey > "$TMP/client.key"
wg pubkey < "$TMP/client.key" > "$TMP/client.pub"
wg genkey > "$TMP/bridge.key"
wg pubkey < "$TMP/bridge.key" > "$TMP/bridge.pub"

# Namespace starts with all defaults blocked. Guard is armed before any egress.
sudo env PYTHONPATH="$GITHUB_WORKSPACE/src" python3 -m hiddify_unifi.cli \
  --home "$HOME_DIR" namespace prepare --confirm-experimental >/dev/null
sudo env PYTHONPATH="$GITHUB_WORKSPACE/src" python3 -m hiddify_unifi.cli \
  --home "$HOME_DIR" guard arm 1 --confirm-experimental >/dev/null
sudo ip netns add hidclient
sudo ip -n hidclient link set lo up
sudo ip netns exec hidunifi sysctl -qw net.ipv4.ip_forward=1
sudo ip netns exec hidunifi sysctl -qw net.ipv4.conf.all.rp_filter=0

# Egress: a dedicated /30 veth and only its source address masqueraded at
# the disposable runner WAN. No host default route changes.
sudo ip link add hguwan0 type veth peer name hguwan1
sudo ip link set hguwan1 netns hidunifi
sudo ip addr add 10.254.243.1/30 dev hguwan0
sudo ip link set hguwan0 up
sudo ip -n hidunifi addr add 10.254.243.2/30 dev hguwan1
sudo ip -n hidunifi link set hguwan1 up
sudo sysctl -qw net.ipv4.ip_forward=1
sudo iptables -I FORWARD 1 -i hguwan0 -o "$WAN_IF" -s 10.254.243.2/32 -j ACCEPT
FORWARD_OUT_ADDED=1
sudo iptables -I FORWARD 1 -i "$WAN_IF" -o hguwan0 -d 10.254.243.2/32 \
  -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
FORWARD_IN_ADDED=1
sudo iptables -t nat -I POSTROUTING 1 -s 10.254.243.2/32 -o "$WAN_IF" -j MASQUERADE
NAT_ADDED=1

# Only Core sockets can choose namespace main egress. Packets arriving on
# hidb1 always use protected table 2401 and fail closed without a TUN.
sudo ip -n hidunifi -4 route replace default via 10.254.243.1 dev hguwan1
sudo ip -n hidunifi -4 route show table 2401 | grep -q 'blackhole default'
sudo ip -n hidunifi -6 route show table 2401 | grep -q 'unreachable default'
[[ "$(ip -4 route show default)" == "$HOST_DEFAULT_BEFORE" ]] || {
  echo "Host default route unexpectedly changed" >&2; exit 1;
}

sudo mkdir -p /etc/netns/hidunifi /etc/netns/hidclient
printf 'nameserver 1.1.1.1\n' | sudo tee /etc/netns/hidunifi/resolv.conf >/dev/null
printf 'nameserver 1.1.1.1\n' | sudo tee /etc/netns/hidclient/resolv.conf >/dev/null

# The kernel UDP WG socket is born on host before moving the interface,
# so both peers use localhost:53001 and no public WAN VPN port.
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
sudo ip link set unici1 netns hidclient
sudo ip -n hidclient addr add 10.254.244.6/32 dev unici1
sudo ip -n hidclient link set unici1 mtu 1280 up
sudo ip -n hidclient -4 route add default dev unici1

sudo ip netns exec hidclient ping -c 1 -W 2 10.254.244.5 >/dev/null
echo "PASS: kernel WireGuard handshake between simulated UniFi and hidunifi"

# Keep Core logs private; do not attach as artifact or print them.
sudo ip netns exec hidunifi "$CORE" srun -c "$TMP/live-tun.json" \
  >"$TMP/core-private.log" 2>&1 &
CORE_PID=$!
READY=0
for i in $(seq 1 50); do
  if sudo ip -n hidunifi link show hidt1 >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 0.2
done
[[ "$READY" == 1 ]] || { echo "Core failed to create isolated TUN" >&2; exit 1; }
sudo ip -n hidunifi -4 route replace default dev hidt1 metric 10 table 2401
sudo ip -n hidunifi -4 route get "$TARGET_IP" from 10.254.244.6 iif hidb1 \
  | grep -q 'hidt1'
echo "PASS: WG ingress is routed only to Hiddify TUN"

TUN_BEFORE="$(sudo ip netns exec hidunifi cat /sys/class/net/hidt1/statistics/tx_packets)"
RESULT=""
if RESULT="$(timeout 35 sudo ip netns exec hidclient curl \
    -4 --noproxy '*' --proxy '' --silent --output /dev/null \
    --connect-timeout 12 --max-time 25 --write-out '%{http_code}' \
    --resolve "cp.cloudflare.com:443:$TARGET_IP" \
    'https://cp.cloudflare.com/generate_204' 2>/dev/null)"; then
  :
fi
TUN_AFTER="$(sudo ip netns exec hidunifi cat /sys/class/net/hidt1/statistics/tx_packets)"
[[ "$RESULT" == 204 ]] || { echo "FAIL: HTTPS through real WG->TUN->VLESS proxy did not return 204" >&2; exit 1; }
(( TUN_AFTER > TUN_BEFORE )) || {
  echo "FAIL: HTTPS did not increment Hiddify TUN packet counter" >&2; exit 1;
}
echo "PASS: real VLESS transport carried HTTPS through WG -> TUN -> proxy"
echo "PASS: TUN packet counters confirmed actual forwarded traffic"

# Test a real UDP DNS query from the client namespace over WG/TUN path.
if timeout 17 sudo ip netns exec hidclient dig +time=10 +tries=1 \
    +short @1.1.1.1 cloudflare.com A 2>/dev/null | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$'; then
  echo "PASS: DNS over UDP via WG -> TUN -> real proxy"
else
  echo "FAIL: UDP DNS query was not verified through real proxy" >&2
  exit 1
fi

# Core crash must remove TUN route and leave ingress blackholed despite WAN.
PIDS="$(sudo ip netns pids hidunifi)"
[[ -n "$PIDS" ]] || { echo "No Core PID inside namespace" >&2; exit 1; }
sudo kill -9 $PIDS
wait "$CORE_PID" 2>/dev/null || true
for i in $(seq 1 40); do
  if ! sudo ip -n hidunifi link show hidt1 >/dev/null 2>&1; then break; fi
  sleep 0.2
done
sudo ip -n hidunifi -4 route show table 2401 | grep -q 'blackhole default'
if sudo ip -n hidunifi -4 route get "$TARGET_IP" \
    from 10.254.244.6 iif hidb1 >/dev/null 2>&1; then
  echo "FAIL: Core crash allowed WG traffic to select WAN egress" >&2; exit 1;
fi
[[ "$(ip -4 route show default)" == "$HOST_DEFAULT_BEFORE" ]] || {
  echo "Host default route unexpectedly changed" >&2; exit 1;
}
echo "PASS: forced Core crash blocked ingress despite working namespace WAN"
echo "RESULT: live remote HTTPS + UDP DNS + fail-closed checked; no UniFi gateway touched"
