#!/usr/bin/env bash
# Install the native connection manager, Core and authenticated web panel.
# Connections are created explicitly in the UI; installation creates no policy.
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
MANAGER="hiddify-unifi-connections.service"
CONNECTION_UNIT="hiddify-unifi-connection@.service"
VERSION="v6.0.0"
PRODUCT_VERSION="0.1.0-alpha.6-dev.2"
SOURCE_SHA="e2975bc3daf6a7571623637deebd9beb54fcfaba"
BUNDLED_BIN="$SOURCE/src/bin/hiddify-core"
BUNDLED_MANIFEST="$SOURCE/src/bin/versions.json"
MARKER="$STATE/bin/.hiddify-unifi-core.json"

usage() {
  printf 'Usage: deploy/test-client.sh --install | --remove | --status\n'
  printf 'Managed native VPN connections; assign traffic in UniFi policies.\n'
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
  printf 'Connection manager: '
  systemctl is-active "$MANAGER" || true
  if [[ -f /opt/hiddify-unifi/lib/hiddify_unifi/connection_runtime.py ]]; then
    PYTHONPATH=/opt/hiddify-unifi/lib python3 -m hiddify_unifi.connection_runtime --status || true
  fi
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
  # A saved profile may still be selected by a native policy. Uninstallation
  # must never strand it or silently redirect that policy to the WAN.
  exec 7>"$STATE/.connections.lock"
  chmod 0600 "$STATE/.connections.lock"
  flock -w 15 7 || { echo "Connection operation in progress" >&2; exit 1; }
  python3 - "$STATE" <<'PY'
from pathlib import Path
import sys
managed = Path(sys.argv[1]) / "managed"
if managed.is_symlink() or (managed.exists() and any(managed.iterdir())):
    raise SystemExit("Delete saved Hiddify connections in the UI before uninstalling")
if any((Path(sys.argv[1]) / "connections").glob("*/unifi-pilot-journal.json")):
    raise SystemExit("Remove legacy native pilot profiles before uninstalling")
PY
  for component in "$MANAGER" "$CONNECTION_UNIT"; do
    unit="/etc/systemd/system/$component"
    if [[ -e "$unit" || -L "$unit" ]]; then
      [[ ! -L "$unit" ]] && cmp -s "/opt/hiddify-unifi/deploy/$component" "$unit" || {
        echo "Managed connection service ownership changed; removal refused" >&2; exit 1;
      }
    fi
  done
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
  systemctl disable --now "$MANAGER" "$SERVICE" 2>/dev/null || true
  for slot in 1 2 3 4; do
    systemctl stop "hiddify-unifi-connection@$slot.service" 2>/dev/null || true
  done
  # The preview must be successfully removed first so its own nginx block is
  # restored before deleting the client and static files.
  bash "$SOURCE/deploy/preview.sh" --remove-readonly
  rm -f "$NATIVE_UNIT" "/etc/systemd/system/$MANAGER" "/etc/systemd/system/$CONNECTION_UNIT"
  rm -f "$UNIT" "$BIN" "$MARKER"
  # No cronet library is bundled in this first pure-Go build.
  systemctl daemon-reload
  echo "Hiddify components removed. Subscription data preserved."
  exit 0
fi

# Installation preconditions.
[[ "$(uname -m)" == "aarch64" ]] || { echo "ARM64 UniFi gateway required" >&2; exit 1; }
for tool in sha256sum install systemctl python3 wg curl; do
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
for component in "$MANAGER" "$CONNECTION_UNIT"; do
  if [[ -e "/etc/systemd/system/$component" || -L "/etc/systemd/system/$component" ]]; then
    echo "Unknown managed connection service; refusing to overwrite" >&2; exit 1;
  fi
done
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
    if [[ "$CORE_INSTALLED" == 1 ]]; then
      systemctl disable --now "$MANAGER" 2>/dev/null || true
      for slot in 1 2 3 4; do
        systemctl stop "hiddify-unifi-connection@$slot.service" 2>/dev/null || true
      done
    fi
    if [[ "$PANEL_INSTALLED" == 1 ]]; then
      bash "$SOURCE/deploy/preview.sh" --remove-readonly || true
    fi
    if [[ "$CORE_INSTALLED" == 1 ]]; then
      systemctl disable --now "$SERVICE" "$MANAGER" 2>/dev/null || true
      PYTHONPATH="$SOURCE/src" python3 -m hiddify_unifi.native_ui --unstage "$STATE" || true
      rm -f "$UNIT" "$NATIVE_UNIT" "$BIN" "$MARKER" "/etc/systemd/system/$MANAGER" "/etc/systemd/system/$CONNECTION_UNIT"
      systemctl daemon-reload || true
    fi
  fi
}
trap 'rollback "$?"' EXIT
# Only own /data/hiddify-native path. No UniFi or AWG routing changes.
install -d -m 0700 "$STATE" "$STATE/bin" "$STATE/runtime" "$STATE/managed"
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
         "release":"v0.1.0-alpha.6-dev.2",
         "source_sha":"e2975bc3daf6a7571623637deebd9beb54fcfaba"}
marker.write_text(json.dumps(payload)+"\n")
marker.chmod(0o600)
PY

install -m 0644 "$SOURCE/deploy/$SERVICE" "$UNIT"
install -m 0644 "$SOURCE/deploy/hiddify-unifi-tun@.service" "$NATIVE_UNIT"
install -m 0644 "$SOURCE/deploy/$MANAGER" "/etc/systemd/system/$MANAGER"
install -m 0644 "$SOURCE/deploy/$CONNECTION_UNIT" "/etc/systemd/system/$CONNECTION_UNIT"
systemctl daemon-reload
# The Core remains STOPPED until the administrator presses Connect in the UI.
if systemctl is-enabled "$SERVICE" >/dev/null 2>&1; then
  echo "Unexpected enabled Core service detected" >&2
  exit 1
fi

bash "$SOURCE/deploy/preview.sh" --install-readonly
PANEL_INSTALLED=1
for component in "$MANAGER" "$CONNECTION_UNIT"; do
  install -m 0644 "$SOURCE/deploy/$component" "/opt/hiddify-unifi/deploy/$component"
done
# Keep the client service stopped/disabled on first installation.
systemctl disable "$SERVICE" >/dev/null 2>&1 || true
systemctl enable --now "$MANAGER"
systemctl is-active --quiet "$MANAGER"
systemctl start hiddify-unifi-panel-maintain.timer
PYTHONPATH="$SOURCE/src" python3 -m hiddify_unifi.native_ui_sync --sync
echo
echo "Hiddify UniFi v$PRODUCT_VERSION installed."
echo "Connection manager: running; saved enabled connections resume after reboot."
echo "Web UI: https://YOUR-UNIFI-GATEWAY/proxy/network/hiddify-native/ui"
echo "Use: Subscriptions -> Add subscription, then Connections -> Add connection."
echo "The saved connection appears in UniFi VPN Client. Assign traffic with a UniFi policy."

