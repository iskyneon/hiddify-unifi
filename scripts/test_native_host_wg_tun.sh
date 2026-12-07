#!/usr/bin/env bash
# CI-ONLY experiment: native WireGuard -> host Hiddify TUN -> actual remote.
# The production UDM Pro installer NEVER runs this script.
set -Eeuo pipefail
umask 077
[[ "$GITHUB_ACTIONS" == "true" && "$(id -u)" != 0 && -n "$RUNNER_TEMP" ]] || exit 2
[[ -n "$HIDDIFY_SUBSCRIPTION_URL" && -x "$HIDDIFY_CORE_BIN" ]] || exit 2
TMP="$(mktemp -d "$RUNNER_TEMP/hidhost.XXXXXX")"
BEFORE="$(ip -4 route show default)"
OLD_FORWARD="$(sysctl -n net.ipv4.ip_forward)"
CREATED_BRIDGE=0; CREATED_NS=0; RULE4=0; RULE6=0; ROUTE4=0; ROUTE6=0; INPUT_DROP=0; FWD1=0; FWD2=0
cleanup() {
  set +e
  if [[ -s "$TMP/core.pid" ]]; then
    PID="$(cat "$TMP/core.pid")"
    if [[ "$PID" =~ ^[0-9]+$ ]] && sudo test "/proc/$PID/exe" -ef "$HIDDIFY_CORE_BIN"; then
      sudo kill -KILL "$PID" 2>/dev/null
    fi
  fi
  [[ "$RULE4" == 1 ]] && sudo ip -4 rule del pref 5401 iif hidb1 lookup 2401
  [[ "$RULE6" == 1 ]] && sudo ip -6 rule del pref 5401 iif hidb1 lookup 2401
  [[ "$ROUTE4" == 1 ]] && sudo ip -4 route flush table 2401
  [[ "$ROUTE6" == 1 ]] && sudo ip -6 route flush table 2401
  [[ "$FWD1" == 1 ]] && sudo iptables -D FORWARD -i hidb1 -o hidt1 -j ACCEPT
  [[ "$FWD2" == 1 ]] && sudo iptables -D FORWARD -i hidt1 -o hidb1 -j ACCEPT
  [[ "$INPUT_DROP" == 1 ]] && sudo iptables -D INPUT ! -i lo -p udp --dport 53001 -j DROP
  [[ "$CREATED_BRIDGE" == 1 ]] && sudo ip link del hidb1
  if [[ "$CREATED_NS" == 1 ]]; then
    sudo ip netns pids hidnative | xargs -r sudo kill -9
    sudo ip netns del hidnative
  fi
  sudo sysctl -qw "net.ipv4.ip_forward=$OLD_FORWARD"
  rm -rf "$TMP"
  true
}
trap cleanup EXIT
for iface in hidb1 hidt1 unici1; do
  if ip link show "$iface" >/dev/null 2>&1; then echo "Reserved interface occupied"; exit 1; fi
done
if ip netns list | grep -q '^hidnative' || ip -4 rule | grep -q '^5401:' ||
   ip -6 rule | grep -q '^5401:' ||
   [[ -n "$(ip -4 route show table 2401)" ]]; then
  echo "Reserved namespace or host policy routing is already in use"; exit 1
fi

PYTHONPATH="$GITHUB_WORKSPACE/src" python3 -m hiddify_unifi.live_dataplane \
    "$HIDDIFY_CORE_BIN" "$TMP/live-tun.json"
TARGET_IP="$(getent ahostsv4 cp.cloudflare.com | awk '$2=="STREAM" {print $1; exit}')"
[[ "$TARGET_IP" =~ ^[0-9.]+$ ]] || exit 1
wg genkey > "$TMP/client.key"; wg pubkey < "$TMP/client.key" > "$TMP/client.pub"
wg genkey > "$TMP/bridge.key"; wg pubkey < "$TMP/bridge.key" > "$TMP/bridge.pub"

# Every ingress packet is blocked BEFORE bringing WireGuard up.
sudo ip -4 route replace blackhole default metric 8192 table 2401; ROUTE4=1
sudo ip -6 route replace unreachable default metric 8192 table 2401; ROUTE6=1
sudo ip -4 rule add pref 5401 iif hidb1 lookup 2401; RULE4=1
sudo ip -6 rule add pref 5401 iif hidb1 lookup 2401; RULE6=1
sudo iptables -I INPUT 1 ! -i lo -p udp --dport 53001 -j DROP; INPUT_DROP=1
sudo iptables -I FORWARD 1 -i hidb1 -o hidt1 -j ACCEPT; FWD1=1
sudo iptables -I FORWARD 1 -i hidt1 -o hidb1 -j ACCEPT; FWD2=1
sudo sysctl -qw net.ipv4.ip_forward=1

# Native WG peer socket is created in the host, then moved into test ns.
sudo ip netns add hidnative; CREATED_NS=1
sudo ip -n hidnative link set lo up
sudo ip link add hidb1 type wireguard; CREATED_BRIDGE=1
sudo wg set hidb1 private-key "$TMP/bridge.key" listen-port 53001 \
   peer "$(cat "$TMP/client.pub")" allowed-ips 10.254.244.6/32
sudo ip addr add 10.254.244.5/30 dev hidb1
sudo ip link set hidb1 mtu 1280 up
sudo sysctl -qw net.ipv4.conf.hidb1.rp_filter=0
sudo ip link add unici1 type wireguard
sudo wg set unici1 private-key "$TMP/client.key" \
  peer "$(cat "$TMP/bridge.pub")" endpoint 127.0.0.1:53001 \
  allowed-ips 0.0.0.0/0 persistent-keepalive 2
sudo ip link set unici1 netns hidnative
sudo ip -n hidnative addr add 10.254.244.6/32 dev unici1
sudo ip -n hidnative link set unici1 mtu 1280 up
sudo ip -n hidnative route replace default dev unici1
sudo ip netns exec hidnative ping -c 1 -W 2 10.254.244.5 >/dev/null
HANDSHAKE="$(sudo wg show hidb1 latest-handshakes | awk '{print $2}')"
[[ "$HANDSHAKE" =~ ^[1-9][0-9]*$ ]] || exit 1
if sudo ip -4 route get "$TARGET_IP" from 10.254.244.6 iif hidb1 >/dev/null 2>&1; then
  echo "FAIL: bridge ingress escaped before TUN was ready"; exit 1
fi
echo "PASS: local native WG handshake with blackholed ingress"

# Core uses host WAN for its own outbound; ONLY iif=hidb1 selects TUN table.
sudo bash -c 'printf "%s\n" "$$" > "$1"; exec "$2" srun -c "$3"' \
  _ "$TMP/core.pid" "$HIDDIFY_CORE_BIN" "$TMP/live-tun.json" \
  >"$TMP/private-core.log" 2>&1 &
CORE_WRAPPER=$!
READY=0
for n in $(seq 1 50); do
  if ip link show hidt1 >/dev/null 2>&1; then READY=1; break; fi
  sleep 0.2
done
[[ "$READY" == 1 ]] || { echo "Core failed to create host TUN"; exit 1; }
sudo ip -4 route replace default dev hidt1 metric 10 table 2401
sudo ip -4 route get "$TARGET_IP" from 10.254.244.6 iif hidb1 | grep -q hidt1
[[ "$(ip -4 route show default)" == "$BEFORE" ]] || exit 1
CODE="$(timeout 35 sudo ip netns exec hidnative curl \
  --noproxy '*' --proxy '' -4 -s -o /dev/null \
  --connect-timeout 12 --max-time 25 -w '%{http_code}' \
  --resolve "cp.cloudflare.com:443:$TARGET_IP" \
  https://cp.cloudflare.com/generate_204 2>/dev/null || true)"
[[ "$CODE" == "204" ]] || { echo "FAIL: real HTTPS through host WG/TUN"; exit 1; }
echo "PASS: real HTTPS 204 via simulated UniFi native WG -> host Core TUN"
DNS="$(timeout 18 sudo ip netns exec hidnative dig +time=10 +tries=1 \
  +short @1.1.1.1 cloudflare.com A 2>/dev/null || true)"
[[ "$DNS" =~ [0-9]+\.[0-9]+\.[0-9]+\.[0-9]+ ]] || {
  echo "FAIL: native WG UDP DNS over Core TUN"; exit 1;
}
echo "PASS: UDP DNS via Core TUN"
PID="$(cat "$TMP/core.pid")"
sudo test "/proc/$PID/exe" -ef "$HIDDIFY_CORE_BIN" || exit 1
sudo kill -KILL "$PID"
wait "$CORE_WRAPPER" 2>/dev/null || true
for n in $(seq 1 40); do
  if ! ip link show hidt1 >/dev/null 2>&1; then break; fi
  sleep 0.2
done
sudo ip -4 route show table 2401 | grep -q 'blackhole default'
if sudo ip -4 route get "$TARGET_IP" from 10.254.244.6 iif hidb1 >/dev/null 2>&1; then
  echo "FAIL: native ingress leaked after Core crash"; exit 1
fi
[[ "$(ip -4 route show default)" == "$BEFORE" ]] || exit 1
echo "PASS: SIGKILL Core leaves native WG ingress blackholed; WAN unchanged"

