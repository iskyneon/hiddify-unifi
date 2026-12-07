#!/usr/bin/env bash
# Disposable ARM64 GitHub runner only. Run the real managed packet proof with
# no main-table default in Core's namespace. No router or UniFi API is touched.
set +x
set -Eeuo pipefail
umask 077

[[ "$(id -u)" == 0 && "${GITHUB_ACTIONS:-}" == true && "${HIDDIFY_DISPOSABLE_CI:-}" == 1 && "$(uname -m)" == aarch64 ]] || {
  echo "This proof requires root on a disposable GitHub ARM64 runner" >&2
  exit 2
}
[[ -n "${GITHUB_WORKSPACE:-}" && -n "${HIDDIFY_SUBSCRIPTION_URL:-}" && "${HIDDIFY_TRANSPORT:-}" =~ ^(ws|xhttp)$ ]] || {
  echo "The managed proof workspace, private subscription and WS/XHTTP matrix selection are required" >&2
  exit 2
}
for program in ip iptables sysctl python3 setsid wg curl dig; do
  command -v "$program" >/dev/null || { echo "Missing policy proof dependency: $program" >&2; exit 2; }
done

PROOF_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
ORIGINAL_FORWARD="$(sysctl -n net.ipv4.ip_forward)"
WAN_INTERFACE="$(ip -4 -j route get 1.1.1.1 | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["dev"])')"
[[ "$WAN_INTERFACE" =~ ^[a-zA-Z0-9_.:-]{1,15}$ ]] || { echo "Runner WAN interface could not be identified" >&2; exit 2; }
PROOF_TMP="$(mktemp -d /tmp/hiddify-policy-dataplane.XXXXXX)"
POLICY_NS="hgp$PROOF_TOKEN"
HOST_LINK="hgv$PROOF_TOKEN"
PROOF_PREFIX="hgt$PROOF_TOKEN"
NAT_CHAIN="HGP_N_$PROOF_TOKEN"
FORWARD_CHAIN="HGP_F_$PROOF_TOKEN"
PROOF_PID=""
NS_CREATED=0
LINK_CREATED=0
RESOLV_CREATED=0
NAT_CREATED=0
FORWARD_CREATED=0
NAT_JUMP=0
OUT_JUMP=0
IN_JUMP=0
FORWARD_CHANGED=0
SETUP_STAGE=preflight

snapshot_host() {
  ip -4 -j route show default > "$PROOF_TMP/$1-default4"
  ip -6 -j route show default > "$PROOF_TMP/$1-default6"
  ip -4 -j rule show > "$PROOF_TMP/$1-rules4"
  ip -6 -j rule show > "$PROOF_TMP/$1-rules6"
}

cleanup() {
  local status="$1" failed=0 owned_ns pid
  trap - EXIT INT TERM ERR
  set +e
  if [[ -n "$PROOF_PID" ]]; then
    # This process group was created by our setsid invocation, never borrowed.
    kill -TERM -- "-$PROOF_PID" 2>/dev/null
    for _ in {1..20}; do
      kill -0 "$PROOF_PID" 2>/dev/null || break
      sleep .25
    done
    kill -KILL -- "-$PROOF_PID" 2>/dev/null
    wait "$PROOF_PID" 2>/dev/null
  fi
  # The inner proof cleans these in finally. Reclaim only its exact reserved
  # names if interrupted before that cleanup, never arbitrary namespaces.
  for owned_ns in "${PROOF_PREFIX}bad" "${PROOF_PREFIX}native" "${PROOF_PREFIX}lan" "$POLICY_NS"; do
    if [[ -e "/run/netns/$owned_ns" ]]; then
      while read -r pid; do
        [[ "$pid" =~ ^[0-9]+$ ]] && kill -TERM "$pid" 2>/dev/null
      done < <(ip netns pids "$owned_ns" 2>/dev/null)
    fi
  done
  if [[ "$OUT_JUMP" == 1 ]]; then iptables -w 5 -D FORWARD -i "$HOST_LINK" -j "$FORWARD_CHAIN" || failed=1; fi
  if [[ "$IN_JUMP" == 1 ]]; then iptables -w 5 -D FORWARD -o "$HOST_LINK" -j "$FORWARD_CHAIN" || failed=1; fi
  if [[ "$NAT_JUMP" == 1 ]]; then iptables -w 5 -t nat -D POSTROUTING -s "$NAMESPACE_IP/32" -o "$WAN_INTERFACE" -j "$NAT_CHAIN" || failed=1; fi
  if [[ "$FORWARD_CREATED" == 1 ]]; then iptables -w 5 -F "$FORWARD_CHAIN" && iptables -w 5 -X "$FORWARD_CHAIN" || failed=1; fi
  if [[ "$NAT_CREATED" == 1 ]]; then iptables -w 5 -t nat -F "$NAT_CHAIN" && iptables -w 5 -t nat -X "$NAT_CHAIN" || failed=1; fi
  for owned_ns in "${PROOF_PREFIX}bad" "${PROOF_PREFIX}native" "${PROOF_PREFIX}lan"; do
    if [[ -e "/run/netns/$owned_ns" ]]; then ip netns del "$owned_ns" || failed=1; fi
  done
  # Remove the veth while the named namespace still holds its peer. Deleting
  # the namespace first lets kernel cleanup race the link show/delete pair.
  if [[ "$LINK_CREATED" == 1 ]] && ip link show "$HOST_LINK" >/dev/null 2>&1; then ip link del "$HOST_LINK" || failed=1; fi
  if [[ "$NS_CREATED" == 1 ]]; then ip netns del "$POLICY_NS" || failed=1; fi
  if [[ "$RESOLV_CREATED" == 1 ]]; then
    rm -f "/etc/netns/$POLICY_NS/resolv.conf" || failed=1
    rmdir "/etc/netns/$POLICY_NS" || failed=1
  fi
  if [[ "$FORWARD_CHANGED" == 1 ]]; then sysctl -qw "net.ipv4.ip_forward=$ORIGINAL_FORWARD" || failed=1; fi
  if [[ -f "$PROOF_TMP/before-default4" ]]; then
    snapshot_host after || failed=1
    for owned_ns in default4 default6 rules4 rules6; do
      cmp -s "$PROOF_TMP/before-$owned_ns" "$PROOF_TMP/after-$owned_ns" || failed=1
    done
  fi
  rm -rf "$PROOF_TMP"
  if [[ "$failed" != 0 ]]; then
    echo "FAIL: policy proof cleanup or host default/rule restoration could not be verified" >&2
    exit 1
  fi
  if [[ "$status" == 0 ]]; then
    echo "PASS: owned namespace, resolver file, veth and firewall chains removed; host defaults/rules preserved"
  fi
  exit "$status"
}
trap 'cleanup "$?"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'echo "FAIL: policy proof setup stage=$SETUP_STAGE" >&2' ERR

snapshot_host before
SETUP_STAGE=reserve-addresses
ip -4 -j route show table all > "$PROOF_TMP/host-routes.json"
read -r HOST_IP NAMESPACE_IP < <(python3 - "$PROOF_TMP/host-routes.json" <<'PY'
import ipaddress, json, secrets, sys
networks = []
for row in json.load(open(sys.argv[1])):
    value = row.get("dst")
    if value and value != "default":
        networks.append(ipaddress.ip_network(value, strict=False))
start = secrets.randbelow(512)
for index in range(512):
    value = (start + index) % 512
    network = ipaddress.ip_network(f"198.{18 + value // 256}.{value % 256}.0/30")
    if all(not network.overlaps(other) for other in networks):
        print(network.network_address + 1, network.network_address + 2)
        break
else:
    raise SystemExit("No unused synthetic egress subnet")
PY
)
[[ "$HOST_IP" =~ ^198\.(18|19)\.[0-9]+\.1$ && "$NAMESPACE_IP" =~ ^198\.(18|19)\.[0-9]+\.2$ ]]
for owned_ns in "$POLICY_NS" "${PROOF_PREFIX}bad" "${PROOF_PREFIX}native" "${PROOF_PREFIX}lan"; do
  [[ ! -e "/run/netns/$owned_ns" && ! -e "/etc/netns/$owned_ns" ]]
done
SETUP_STAGE=create-namespace
ip netns add "$POLICY_NS"
NS_CREATED=1
mkdir -p /etc/netns
mkdir "/etc/netns/$POLICY_NS"
RESOLV_CREATED=1
printf 'nameserver 1.1.1.1\n' > "/etc/netns/$POLICY_NS/resolv.conf"
ip -n "$POLICY_NS" link set lo up
ip link add "$HOST_LINK" type veth peer name wan0 netns "$POLICY_NS"
LINK_CREATED=1
ip addr add "$HOST_IP/30" dev "$HOST_LINK"
ip link set "$HOST_LINK" up
ip -n "$POLICY_NS" addr add "$NAMESPACE_IP/30" dev wan0
ip -n "$POLICY_NS" link set wan0 up
ip -n "$POLICY_NS" route add table 100 default via "$HOST_IP" dev wan0 onlink
# Main retains connected/local-test routes but has no default. Only otherwise
# unresolved destinations fall through to the custom WAN table.
ip -n "$POLICY_NS" rule add priority 40000 lookup 100

SETUP_STAGE=scoped-egress
iptables -w 5 -t nat -N "$NAT_CHAIN"
NAT_CREATED=1
iptables -w 5 -t nat -A "$NAT_CHAIN" -s "$NAMESPACE_IP/32" -o "$WAN_INTERFACE" -j MASQUERADE
iptables -w 5 -N "$FORWARD_CHAIN"
FORWARD_CREATED=1
iptables -w 5 -A "$FORWARD_CHAIN" -i "$HOST_LINK" -o "$WAN_INTERFACE" -s "$NAMESPACE_IP/32" -j ACCEPT
iptables -w 5 -A "$FORWARD_CHAIN" -i "$WAN_INTERFACE" -o "$HOST_LINK" -d "$NAMESPACE_IP/32" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
iptables -w 5 -t nat -I POSTROUTING 1 -s "$NAMESPACE_IP/32" -o "$WAN_INTERFACE" -j "$NAT_CHAIN"
NAT_JUMP=1
iptables -w 5 -I FORWARD 1 -i "$HOST_LINK" -j "$FORWARD_CHAIN"
OUT_JUMP=1
iptables -w 5 -I FORWARD 1 -o "$HOST_LINK" -j "$FORWARD_CHAIN"
IN_JUMP=1
if [[ "$ORIGINAL_FORWARD" != 1 ]]; then
  sysctl -qw net.ipv4.ip_forward=1
  FORWARD_CHANGED=1
fi

SETUP_STAGE=managed-packet-proof
export HIDDIFY_POLICY_ROUTING=1 HIDDIFY_PROOF_PREFIX="$PROOF_PREFIX"
echo "CHECK: real managed packet proof uses policy-only WAN and a scoped nonloopback resolver"
setsid --wait ip netns exec "$POLICY_NS" env PYTHONPATH="$GITHUB_WORKSPACE/src" \
  python3 "$GITHUB_WORKSPACE/scripts/test_managed_wireguard.py" &
PROOF_PID=$!
if wait "$PROOF_PID"; then RESULT=0; else RESULT=$?; fi
PROOF_PID=""
exit "$RESULT"
