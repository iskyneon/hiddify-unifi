#!/usr/bin/env bash
# Full functional lab CLIENT + web panel: local SOCKS5/HTTP test only.
# NEVER changes existing UniFi VPN/PBR objects, host routes, or AWG assets.
set -Eeuo pipefail
umask 077

SELF="$(cd -- "$(dirname -- "$0")" && pwd)"
SOURCE="$(cd -- "$SELF/.." && pwd)"
STATE="/data/hiddify-native"
BIN="$STATE/bin/hiddify-core"
SERVICE="hiddify-unifi-client.service"
UNIT="/etc/systemd/system/$SERVICE"
VERSION="v6.0.0"
ARCHIVE="hiddify-core-linux-arm64.tar.gz"
EXPECTED_SHA256="fa16d615468e15fff7b2e1da12b6c1d29864a0149e9ffd30a36bd08fdcc35cb5"
URL="https://github.com/hiddify/hiddify-core/releases/download/$VERSION/$ARCHIVE"
MARKER="$STATE/bin/.hiddify-unifi-core.json"

usage() {
  printf 'Usage: deploy/test-client.sh --install | --remove | --status\n'
  printf 'Functional local proxy test; native UniFi PBR is NOT enabled.\n'
}
[[ $# == 1 ]] || { usage >&2; exit 2; }
MODE="$1"
case "$MODE" in --install|--remove|--status) ;; *) usage >&2; exit 2 ;; esac

if [[ "$MODE" == --status ]]; then
  bash "$SOURCE/deploy/preview.sh" --status || true
  if [[ -f "$UNIT" ]] && command -v systemctl >/dev/null; then
    printf 'Core service: '
    systemctl is-active "$SERVICE" || true
    if [[ -f "$MARKER" ]]; then echo "Core installation marker: present"; fi
  else
    echo "Core service: not installed"
  fi
  echo "Local SOCKS5/HTTP port: 127.0.0.1:53180 (only while connected)"
  exit 0
fi

if [[ "$(id -u)" != 0 ]]; then
  echo "Root required on UniFi gateway" >&2
  exit 1
fi

if [[ "$MODE" == --remove ]]; then
  # Only remove a service and binary whose marker proves this installer owns
  # them. Never remove subscriptions, runtime state, other VPN or PBR.
  if [[ ! -f "$MARKER" || ! -f "$UNIT" ]]; then
    echo "Hiddify Core installation is not owned by this test installer" >&2
    exit 1
  fi
  if ! cmp -s "$SOURCE/deploy/$SERVICE" "$UNIT"; then
    echo "Client service was modified; refusing to remove unfamiliar unit" >&2
    exit 1
  fi
  python3 - "$MARKER" "$BIN" <<'PY'
from pathlib import Path
import hashlib, json, sys
marker, binary = map(Path, sys.argv[1:])
value = json.loads(marker.read_text())
if (value.get("owner") != "hiddify-unifi-test"
        or not binary.is_file() or binary.is_symlink()
        or hashlib.sha256(binary.read_bytes()).hexdigest() != value.get("sha256")):
    raise SystemExit("Installed core identity changed; refusing removal")
PY
  systemctl disable --now "$SERVICE" 2>/dev/null || true
  # The preview must be successfully removed first so its own nginx block is
  # restored before deleting the client and static files.
  bash "$SOURCE/deploy/preview.sh" --remove-readonly
  rm -f "$UNIT" "$BIN" "$MARKER"
  rm -f "$STATE/bin/libcronet.so"
  systemctl daemon-reload
  echo "Hiddify test client + UI removed. Subscription data preserved."
  exit 0
fi

# Installation preconditions.
[[ "$(uname -m)" == "aarch64" ]] || { echo "ARM64 UniFi gateway required" >&2; exit 1; }
for tool in curl sha256sum tar find install systemctl python3; do
  command -v "$tool" >/dev/null || { echo "Required tool missing: $tool" >&2; exit 1; }
done
[[ -f "$SOURCE/deploy/$SERVICE" ]] || { echo "Missing owned client unit" >&2; exit 1; }
if [[ -e "$BIN" || -e "$MARKER" || -e "$UNIT" ||
      -e "$STATE/bin/libcronet.so" ||
      -e /opt/hiddify-unifi/deploy/preview.sh ]]; then
  echo "Existing Hiddify test or preview installation detected; refusing overwrite" >&2
  exit 1
fi
# Do not install on an unexpected existing listener.
python3 - <<'PY'
import socket
with socket.socket() as test:
    try:
        test.bind(("127.0.0.1", 53180))
    except OSError:
        raise SystemExit("Local port 53180 is occupied; refusing install")
PY

# Verify all Python and frontend artifacts before any installation.
bash "$SOURCE/deploy/preview.sh" --check
echo "Fetching pinned official Hiddify Core $VERSION / linux-arm64"
TMP="$(mktemp -d /tmp/hiddify-core-install.XXXXXX)"
PANEL_INSTALLED=0
CORE_INSTALLED=0
cleanup() {
  local exitcode="$1"
  if [[ "$exitcode" != 0 ]]; then
    echo "Installation failed; rolling back owned Hiddify test files" >&2
    systemctl disable --now "$SERVICE" 2>/dev/null || true
    if [[ "$PANEL_INSTALLED" == 1 ]]; then
      bash "$SOURCE/deploy/preview.sh" --remove-readonly 2>/dev/null || true
    fi
    if [[ "$CORE_INSTALLED" == 1 ]]; then
      rm -f "$UNIT" "$BIN" "$MARKER" "$STATE/bin/libcronet.so"
      systemctl daemon-reload 2>/dev/null || true
    fi
  fi
  rm -rf "$TMP"
}
trap 'cleanup "$?"' EXIT

curl --fail --location --silent --show-error --retry 3 --connect-timeout 12 \
  --max-time 180 --output "$TMP/core.tar.gz" "$URL"
printf '%s  %s\n' "$EXPECTED_SHA256" "$TMP/core.tar.gz" | sha256sum --check --status || {
  echo "Official Hiddify Core SHA-256 verification failed" >&2; exit 1;
}
mkdir -p "$TMP/unpacked"
tar -xzf "$TMP/core.tar.gz" -C "$TMP/unpacked"
CORE_SOURCE="$(find "$TMP/unpacked" -type f -name hiddify-core -print -quit)"
[[ -n "$CORE_SOURCE" ]] || { echo "No upstream Hiddify Core executable in archive" >&2; exit 1; }

# Only own /data/hiddify-native path. No UniFi or AWG routing changes.
install -d -m 0700 "$STATE" "$STATE/bin" "$STATE/runtime"
CORE_INSTALLED=1
install -m 0755 "$CORE_SOURCE" "$BIN"
COMPANION="$(dirname "$CORE_SOURCE")/libcronet.so"
if [[ -f "$COMPANION" ]]; then
  install -m 0644 "$COMPANION" "$STATE/bin/libcronet.so"
fi
"$BIN" version >/dev/null || { echo "Hiddify Core cannot run on this gateway" >&2; exit 1; }
python3 - "$BIN" "$MARKER" <<'PY'
from pathlib import Path
import hashlib,json,sys
binary,marker=map(Path,sys.argv[1:])
payload={"schema":1,"owner":"hiddify-unifi-test",
         "sha256":hashlib.sha256(binary.read_bytes()).hexdigest()}
marker.write_text(json.dumps(payload)+"\n")
marker.chmod(0o600)
PY

install -m 0644 "$SOURCE/deploy/$SERVICE" "$UNIT"
systemctl daemon-reload
# The Core remains STOPPED until the administrator presses Connect in the UI.
if systemctl is-enabled "$SERVICE" >/dev/null 2>&1; then
  echo "Unexpected enabled Core service detected" >&2
  exit 1
fi

bash "$SOURCE/deploy/preview.sh" --install-readonly
PANEL_INSTALLED=1
# Keep the client service stopped/disabled on first installation.
systemctl disable "$SERVICE" >/dev/null 2>&1 || true
echo
echo "Hiddify TEST CLIENT + WEB PANEL installed."
echo "Core: installed, stopped until you press Connect."
echo "Web UI: https://YOUR-UNIFI-GATEWAY/proxy/network/hiddify-native/ui"
echo "Use: Subscriptions -> Add subscription -> VPN Client -> Connect -> Test HTTPS."
echo "Native VPN Client/PBR and LAN routing are NOT enabled by this test."
