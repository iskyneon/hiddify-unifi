#!/usr/bin/env bash
# Full functional lab CLIENT + web panel: local SOCKS5/HTTP test only.
# Never changes existing UniFi VPN/PBR objects, host routes, or AWG tunnels.
# Hiddify manages its native UI and cooperates with an existing shared owner.
set -Eeuo pipefail
umask 077

SELF="$(cd -- "$(dirname -- "$0")" && pwd)"
SOURCE="$(cd -- "$SELF/.." && pwd)"
STATE="/data/hiddify-native"
BIN="$STATE/bin/hiddify-core"
SERVICE="hiddify-unifi-client.service"
UNIT="/etc/systemd/system/$SERVICE"
NATIVE_UNIT="/etc/systemd/system/hiddify-unifi-tun@.service"
VERSION="v6.0.0"
PRODUCT_VERSION="0.1.0-alpha.5"
SOURCE_SHA="e2975bc3daf6a7571623637deebd9beb54fcfaba"
BUNDLED_BIN="$SOURCE/src/bin/hiddify-core"
BUNDLED_MANIFEST="$SOURCE/src/bin/versions.json"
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
  if [[ -f /opt/hiddify-unifi/lib/hiddify_unifi/__init__.py ]]; then
    PYTHONPATH=/opt/hiddify-unifi/lib python3 -c 'from hiddify_unifi import __version__; print("Installed Hiddify version:", __version__)'
    PYTHONPATH="$SOURCE/src" python3 -m hiddify_unifi.native_ui_sync --status
  fi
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
command -v flock >/dev/null || { echo "Required tool missing: flock" >&2; exit 1; }
exec 8>/run/hiddify-native-lifecycle.lock
flock -w 60 8 || { echo "Hiddify maintenance is busy; retry this operation" >&2; exit 1; }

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
  # Complete every service ownership/activity check before removing its UI.
  if [[ -e "$NATIVE_UNIT" || -L "$NATIVE_UNIT" ]]; then
    [[ -f "$NATIVE_UNIT" && ! -L "$NATIVE_UNIT" ]] || {
      echo "Unexpected native TUN service type" >&2; exit 1;
    }
    grep -Fq 'ExecStart=/data/hiddify-native/bin/hiddify-core srun' "$NATIVE_UNIT" || {
      echo "Unknown native TUN service; refusing removal" >&2; exit 1;
    }
    if systemctl is-active --quiet 'hiddify-unifi-tun@1.service'; then
      echo "Stop native pilot and disable UniFi VPN/PBR before uninstalling" >&2; exit 1;
    fi
  fi
  for component in hiddify-unifi-panel.service hiddify-unifi-panel-maintain.service \
                   hiddify-unifi-panel-maintain.timer; do
    cmp -s "/opt/hiddify-unifi/deploy/$component" "/etc/systemd/system/$component" || {
      echo "Panel service ownership changed; refusing partial removal" >&2; exit 1;
    }
  done
  # Detach the native UI using the compositor that owns its current assets.
  # Preserve its source if composition fails, so a failed removal is retryable.
  UI_BACKUP="$(mktemp -d /tmp/hiddify-ui-remove.XXXXXX)"
  if [[ -d "$STATE/ui" ]]; then cp -a "$STATE/ui" "$UI_BACKUP/ui"; fi
  systemctl stop hiddify-unifi-panel-maintain.timer hiddify-unifi-panel-maintain.service
  if ! PYTHONPATH="$SOURCE/src" python3 -m hiddify_unifi.native_ui --unstage "$STATE" ||
     ! PYTHONPATH="$SOURCE/src" python3 -m hiddify_unifi.native_ui_sync --sync; then
    if [[ -d "$UI_BACKUP/ui" ]]; then
      mkdir -p "$STATE/ui"
      cp -a "$UI_BACKUP/ui/." "$STATE/ui/"
    fi
    rm -rf "$UI_BACKUP"
    systemctl start hiddify-unifi-panel-maintain.timer || true
    echo "Native UI removal failed; staged module restored" >&2
    exit 1
  fi
  rm -rf "$UI_BACKUP"
  systemctl disable --now "$SERVICE" 2>/dev/null || true
  # The preview must be successfully removed first so its own nginx block is
  # restored before deleting the client and static files.
  bash "$SOURCE/deploy/preview.sh" --remove-readonly
  rm -f "$NATIVE_UNIT"
  rm -f "$UNIT" "$BIN" "$MARKER"
  # No cronet library is bundled in this first pure-Go build.
  systemctl daemon-reload
  echo "Hiddify test client + UI removed. Subscription data preserved."
  exit 0
fi

# Installation preconditions.
[[ "$(uname -m)" == "aarch64" ]] || { echo "ARM64 UniFi gateway required" >&2; exit 1; }
for tool in sha256sum install systemctl python3; do
  command -v "$tool" >/dev/null || { echo "Required tool missing: $tool" >&2; exit 1; }
done
[[ -f "$SOURCE/deploy/$SERVICE" ]] || { echo "Missing owned client unit" >&2; exit 1; }
if [[ -e "$BIN" || -e "$MARKER" || -e "$UNIT" ||
      -e "$STATE/bin/libcronet.so" ||
      -e /opt/hiddify-unifi/deploy/preview.sh ]]; then
  echo "Existing Hiddify test or preview installation detected; refusing overwrite" >&2
  exit 1
fi
if [[ -e "$NATIVE_UNIT" || -L "$NATIVE_UNIT" ]]; then
  echo "Unknown native Hiddify TUN systemd unit; refusing to overwrite" >&2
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
echo "Verifying bundled, GitHub-compiled Hiddify Core $VERSION"
python3 - "$BUNDLED_BIN" "$BUNDLED_MANIFEST" "$SOURCE_SHA" <<'PY'
import hashlib, json, os, sys
from pathlib import Path
binary, manifest = map(Path, sys.argv[1:3])
source = sys.argv[3]
if not binary.is_file() or binary.is_symlink() or not os.access(binary, os.X_OK):
    raise SystemExit("Precompiled Core is missing from this application package")
info = json.loads(manifest.read_text())
component = info["components"]["hiddify-core"]
if (info.get("schema") != 1
        or component.get("built_in") != "iskyneon/hiddify-unifi GitHub Actions"
        or component.get("source_commit") != source
        or component.get("binary_sha256") != hashlib.sha256(binary.read_bytes()).hexdigest()):
    raise SystemExit("Bundled Hiddify Core identity or SHA-256 verification failed")
print("Bundled ARM64 Core SHA-256 and source revision verified")
PY
# Restore partial installs if the panel or client failed to initialize.
PANEL_INSTALLED=0
CORE_INSTALLED=0
rollback() {
  local error="$1"
  if [[ "$error" != 0 ]]; then
    echo "Installation failed; rolling back owned Hiddify files" >&2
    if [[ "$PANEL_INSTALLED" == 1 ]]; then
      bash "$SOURCE/deploy/preview.sh" --remove-readonly || true
    fi
    if [[ "$CORE_INSTALLED" == 1 ]]; then
      systemctl disable --now "$SERVICE" 2>/dev/null || true
      PYTHONPATH="$SOURCE/src" python3 -m hiddify_unifi.native_ui --unstage "$STATE" || true
      rm -f "$UNIT" "$NATIVE_UNIT" "$BIN" "$MARKER"
      systemctl daemon-reload || true
    fi
  fi
}
trap 'rollback "$?"' EXIT
# Only own /data/hiddify-native path. No UniFi or AWG routing changes.
install -d -m 0700 "$STATE" "$STATE/bin" "$STATE/runtime"
CORE_INSTALLED=1
install -m 0755 "$BUNDLED_BIN" "$BIN"
"$BIN" version >/dev/null || { echo "Hiddify Core cannot run on this gateway" >&2; exit 1; }
PYTHONPATH="$SOURCE/src" python3 -m hiddify_unifi.native_ui --stage "$SOURCE/web/native-panel.js"
python3 - "$BIN" "$MARKER" <<'PY'
from pathlib import Path
import hashlib,json,sys
binary,marker=map(Path,sys.argv[1:])
payload={"schema":1,"owner":"hiddify-unifi-test",
         "sha256":hashlib.sha256(binary.read_bytes()).hexdigest(),
         "distribution":"iskyneon/hiddify-unifi",
         "release":"v0.1.0-alpha.5",
         "source_sha":"e2975bc3daf6a7571623637deebd9beb54fcfaba"}
marker.write_text(json.dumps(payload)+"\n")
marker.chmod(0o600)
PY

install -m 0644 "$SOURCE/deploy/$SERVICE" "$UNIT"
install -m 0644 "$SOURCE/deploy/hiddify-unifi-tun@.service" "$NATIVE_UNIT"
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
systemctl start hiddify-unifi-panel-maintain.timer
PYTHONPATH="$SOURCE/src" python3 -m hiddify_unifi.native_ui_sync --sync
echo
echo "Hiddify UniFi v$PRODUCT_VERSION TEST CLIENT + WEB PANEL installed."
echo "Core: installed, stopped until you press Connect."
echo "Web UI: https://YOUR-UNIFI-GATEWAY/proxy/network/hiddify-native/ui"
echo "Use: UniFi Integration -> Stage server -> Preview changes -> Create disabled VPN Client + PBR."
echo "Local proxy test -> Start local proxy -> Test HTTPS checks a separate loopback listener."
echo "Native VPN Client/PBR and LAN routing are NOT enabled by this test."

