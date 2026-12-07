#!/usr/bin/env bash
# In-place upgrade of Hiddify UniFi, including saved native connections.
# Preserves stored subscriptions, AWG, UniFi routing, profiles and policies.
# No source compilation or upstream binary downloads on the gateway.
set -Eeuo pipefail
umask 077

SELF="$(cd -- "$(dirname -- "$0")" && pwd)"
SOURCE="$(cd -- "$SELF/.." && pwd)"
STATE="/data/hiddify-native"
BIN="$STATE/bin/hiddify-core"
MARKER="$STATE/bin/.hiddify-unifi-core.json"
PACKAGE="/opt/hiddify-unifi"
PUBLIC="/usr/share/hiddify-unifi-panel"
SYSTEMD="/etc/systemd/system"
CORE_UNIT="$SYSTEMD/hiddify-unifi-client.service"
PANEL_UNIT="$SYSTEMD/hiddify-unifi-panel.service"
TUN_UNIT="$SYSTEMD/hiddify-unifi-tun@.service"
SERVICE="hiddify-unifi-client.service"
PANEL="hiddify-unifi-panel.service"
MAINTAIN="hiddify-unifi-panel-maintain.service"
TIMER="hiddify-unifi-panel-maintain.timer"
MANAGER="hiddify-unifi-connections.service"
CONNECTION_UNIT="hiddify-unifi-connection@.service"

[[ "$#" == 0 ]] || { echo "Usage: deploy/upgrade-product.sh" >&2; exit 2; }
if [[ -f "$TUN_UNIT" ]]; then
  grep -Fq 'ExecStart=/data/hiddify-native/bin/hiddify-core srun' "$TUN_UNIT" || {
    echo "Unknown native TUN service owner" >&2; exit 1;
  }
elif [[ -e "$TUN_UNIT" || -L "$TUN_UNIT" ]]; then
  echo "Unrecognized native service at reserved path" >&2; exit 1;
fi
[[ "$(id -u)" == 0 && "$(uname -m)" == "aarch64" ]] || {
  echo "Upgrade requires a root shell on ARM64 UniFi" >&2; exit 1;
}
for program in python3 systemctl sha256sum install flock wg curl; do
  command -v "$program" >/dev/null || { echo "Missing required program: $program" >&2; exit 1; }
done
# Serialize package replacement with Hiddify's periodic UI maintenance.
exec 8>/run/hiddify-native-lifecycle.lock
flock -w 60 8 || { echo "Hiddify maintenance is busy; retry the upgrade" >&2; exit 1; }
for path in "$BIN" "$MARKER" "$CORE_UNIT" "$PANEL_UNIT" \
            "$PACKAGE/lib/hiddify_unifi" "$PACKAGE/deploy"; do
  if [[ ! -e "$path" || -L "$path" ]]; then
    echo "Expected existing owned Hiddify component is missing or symlinked" >&2
    exit 1
  fi
done
if [[ -e "$PUBLIC" || -L "$PUBLIC" ]]; then
  [[ -d "$PUBLIC" && ! -L "$PUBLIC" ]] || {
    echo "Legacy Hiddify UI directory is not a regular path; upgrade refused" >&2; exit 1;
  }
fi
grep -Fq 'ExecStart=/data/hiddify-native/bin/hiddify-core srun' "$CORE_UNIT" || {
  echo "Unknown Hiddify Core service; refusing to overwrite" >&2; exit 1;
}
grep -Eq 'hiddify_unifi\.web_panel --serve(-readonly)?$' "$PANEL_UNIT" || {
  echo "Unknown Hiddify web panel service; refusing to overwrite" >&2; exit 1;
}
for component in "$MANAGER" "$CONNECTION_UNIT"; do
  if [[ -e "$SYSTEMD/$component" || -L "$SYSTEMD/$component" ]]; then
    [[ ! -L "$SYSTEMD/$component" ]] && cmp -s "$PACKAGE/deploy/$component" "$SYSTEMD/$component" || {
      echo "Managed connection service ownership changed; upgrade refused" >&2; exit 1;
    }
  fi
done
[[ -f "$SOURCE/src/bin/hiddify-core" && ! -L "$SOURCE/src/bin/hiddify-core" ]] || {
  echo "Product release has no precompiled ARM64 Core" >&2; exit 1;
}

# Use exactly the lock of the HTTP client controller; never replace the
# executable during a web-triggered start/stop.
exec 9>"$STATE/.client-control.lock"
chmod 0600 "$STATE/.client-control.lock"
flock -w 10 9 || { echo "Hiddify control operation in progress" >&2; exit 1; }
LOCAL_PROXY_ACTIVE=0
if systemctl is-active --quiet "$SERVICE"; then LOCAL_PROXY_ACTIVE=1; fi
if [[ -f "$TUN_UNIT" ]] && systemctl is-active --quiet 'hiddify-unifi-tun@1.service'; then
  echo "Stop the native pilot before upgrading components" >&2
  exit 1
fi

# Verify both the preexisting owned executable and the bundled new one.
python3 - "$BIN" "$MARKER" "$SOURCE/src/bin/hiddify-core" "$SOURCE/src/bin/versions.json" <<'PY'
import hashlib, json, os, sys
from pathlib import Path
existing, marker, new, info = map(Path, sys.argv[1:])
old = json.loads(marker.read_text())
meta = json.loads(info.read_text())
core = meta["components"]["hiddify-core"]
if (old.get("schema") != 1 or old.get("owner") != "hiddify-unifi-test"
        or old.get("sha256") != hashlib.sha256(existing.read_bytes()).hexdigest()):
    raise SystemExit("Current Core ownership/digest mismatch; upgrade refused")
if (meta.get("schema") != 1
        or core.get("source_commit") != "e2975bc3daf6a7571623637deebd9beb54fcfaba"
        or core.get("built_in") != "iskyneon/hiddify-unifi GitHub Actions"
        or core.get("binary_sha256") != hashlib.sha256(new.read_bytes()).hexdigest()
        or not os.access(new, os.X_OK)):
    raise SystemExit("New bundled ARM64 Core identity/digest mismatch")
PY

# Older releases installed a separate HTML page. Verify its three owned nginx
# aliases before touching anything; unrelated files in PUBLIC are preserved.
PYTHONPATH="$SOURCE/src" python3 - "$PUBLIC" "$PACKAGE/deploy/hiddify-unifi-nginx.conf" <<'PY'
from pathlib import Path
import sys
from hiddify_unifi.panel_routes import legacy_ui_assets
legacy_ui_assets(*map(Path, sys.argv[1:]))
PY

bash "$SOURCE/deploy/preview.sh" --check
"$SOURCE/src/bin/hiddify-core" version >/dev/null || {
  echo "New compiled Core failed on-device executable check" >&2; exit 1;
}

TEMP="$(mktemp -d /tmp/hiddify-product-upgrade.XXXXXX)"
CHANGED=0
QUIESCED=0
restore() {
  local error="$1"
  if [[ "$error" != 0 && "$CHANGED" == 1 ]]; then
    echo "Hiddify upgrade failed: restoring owned Core and panel files" >&2
    systemctl stop "$PANEL" "$MANAGER" 2>/dev/null || true
    for slot in 1 2 3 4; do
      systemctl stop "hiddify-unifi-connection@$slot.service" 2>/dev/null || true
    done
    install -m 0755 "$TEMP/core" "$BIN"
    install -m 0600 "$TEMP/marker" "$MARKER"
    rm -rf "$PACKAGE/lib/hiddify_unifi" "$PACKAGE/deploy"
    cp -a "$TEMP/lib" "$PACKAGE/lib/hiddify_unifi"
    cp -a "$TEMP/deploy" "$PACKAGE/deploy"
    if [[ -d "$TEMP/public" ]]; then
      install -d -m 0755 "$PUBLIC"
      for asset in index.html app.js styles.css; do
        if [[ -f "$TEMP/public/$asset" && ! -e "$PUBLIC/$asset" && ! -L "$PUBLIC/$asset" ]]; then
          cp -a "$TEMP/public/$asset" "$PUBLIC/$asset"
        fi
      done
    fi
    if [[ -f "$TEMP/tun-unit" ]]; then
      install -m 0644 "$TEMP/tun-unit" "$TUN_UNIT"
    else
      rm -f "$TUN_UNIT"
    fi
    rm -rf "$STATE/ui"
    if [[ -d "$TEMP/native-ui" ]]; then cp -a "$TEMP/native-ui" "$STATE/ui"; fi
    for unit in hiddify-unifi-client.service hiddify-unifi-panel.service \
                hiddify-unifi-panel-maintain.service hiddify-unifi-panel-maintain.timer; do
      install -m 0644 "$TEMP/units/$unit" "$SYSTEMD/$unit"
    done
    for unit in "$MANAGER" "$CONNECTION_UNIT"; do
      if [[ -f "$TEMP/units/$unit" ]]; then
        install -m 0644 "$TEMP/units/$unit" "$SYSTEMD/$unit"
      else
        systemctl disable "$unit" 2>/dev/null || true
        rm -f "$SYSTEMD/$unit"
      fi
    done
    systemctl daemon-reload || true
    PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --sync || true
    systemctl start "$PANEL" || true
    systemctl start "$TIMER" || true
  fi
  if [[ "$QUIESCED" == 1 ]]; then
    systemctl start "$PANEL" || true
    if [[ -f "$SYSTEMD/$MANAGER" ]]; then systemctl start "$MANAGER" || true; fi
    if [[ "$LOCAL_PROXY_ACTIVE" == 1 ]]; then systemctl start "$SERVICE" || true; fi
  fi
  rm -f "$STATE/bin/hiddify-core.new.$$" "$STATE/bin/.hiddify-unifi-core.json.stage"
  rm -rf "$TEMP"
}
trap 'restore "$?"' EXIT

mkdir -p "$TEMP/units"
cp -a "$BIN" "$TEMP/core"
cp -a "$MARKER" "$TEMP/marker"
cp -a "$PACKAGE/lib/hiddify_unifi" "$TEMP/lib"
cp -a "$PACKAGE/deploy" "$TEMP/deploy"
PYTHONPATH="$SOURCE/src" python3 - "$PUBLIC" "$PACKAGE/deploy/hiddify-unifi-nginx.conf" "$TEMP/public" <<'PY'
from pathlib import Path
import shutil
import sys
from hiddify_unifi.panel_routes import legacy_ui_assets
public, template, backup = map(Path, sys.argv[1:])
files = legacy_ui_assets(public, template)
if files:
    backup.mkdir(mode=0o700)
    for path in files:
        shutil.copy2(path, backup / path.name)
PY
if [[ -f "$TUN_UNIT" ]]; then cp -a "$TUN_UNIT" "$TEMP/tun-unit"; fi
if [[ -d "$STATE/ui" ]]; then cp -a "$STATE/ui" "$TEMP/native-ui"; fi
for unit in hiddify-unifi-client.service hiddify-unifi-panel.service \
            hiddify-unifi-panel-maintain.service hiddify-unifi-panel-maintain.timer; do
  [[ -f "$SYSTEMD/$unit" ]] || { echo "Expected Hiddify systemd unit missing" >&2; exit 1; }
  cp -a "$SYSTEMD/$unit" "$TEMP/units/$unit"
done
for unit in "$MANAGER" "$CONNECTION_UNIT"; do
  if [[ -f "$SYSTEMD/$unit" ]]; then cp -a "$SYSTEMD/$unit" "$TEMP/units/$unit"; fi
done

# Pause our controllers while replacing their executable and source. Native
# VPN IDs and policies remain intact; the manager resumes actual enabled
# profiles after the upgrade, including profiles toggled directly in UniFi.
QUIESCED=1
systemctl stop "$PANEL"
if [[ "$LOCAL_PROXY_ACTIVE" == 1 ]]; then systemctl stop "$SERVICE"; fi
if [[ -f "$SYSTEMD/$MANAGER" ]]; then systemctl stop "$MANAGER"; fi
exec 7>"$STATE/.connections.lock"
chmod 0600 "$STATE/.connections.lock"
flock -w 30 7 || { echo "Connection operation is still in progress" >&2; exit 1; }
if [[ -f "$SYSTEMD/$CONNECTION_UNIT" ]]; then
  for slot in 1 2 3 4; do systemctl stop "hiddify-unifi-connection@$slot.service"; done
fi

# No need to stop or restart native Network, AWG, or any UniFi VPN/PBR objects.
CHANGED=1
systemctl stop "$TIMER" "$MAINTAIN"
systemctl stop "$PANEL"
install -m 0755 "$SOURCE/src/bin/hiddify-core" "$STATE/bin/hiddify-core.new.$$"
mv -f "$STATE/bin/hiddify-core.new.$$" "$BIN"
python3 - "$BIN" "$STATE/bin/.hiddify-unifi-core.json.stage" <<'PY'
import hashlib, json, sys
from pathlib import Path
binary, target = map(Path, sys.argv[1:])
info = {"schema": 1, "owner": "hiddify-unifi-test",
        "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "distribution": "iskyneon/hiddify-unifi",
        "release": "v0.3.5",
        "source_sha": "e2975bc3daf6a7571623637deebd9beb54fcfaba"}
target.write_text(json.dumps(info, sort_keys=True) + "\n")
target.chmod(0o600)
PY
mv -f "$STATE/bin/.hiddify-unifi-core.json.stage" "$MARKER"
PYTHONPATH="$SOURCE/src" python3 -m hiddify_unifi.native_ui --stage "$SOURCE/web/native-panel.js"

# Check against the private rollback copies before deleting only the legacy
# files. The old route template is retained in TEMP after deploy is replaced.
PYTHONPATH="$SOURCE/src" python3 - "$PUBLIC" "$TEMP/deploy/hiddify-unifi-nginx.conf" "$TEMP/public" <<'PY'
from pathlib import Path
import sys
from hiddify_unifi.panel_routes import remove_legacy_ui
remove_legacy_ui(*map(Path, sys.argv[1:]))
PY
rm -rf "$PACKAGE/lib/hiddify_unifi" "$PACKAGE/deploy"
cp -a "$SOURCE/src/hiddify_unifi" "$PACKAGE/lib/hiddify_unifi"
cp -a "$SOURCE/deploy" "$PACKAGE/deploy"
for unit in hiddify-unifi-client.service hiddify-unifi-panel.service \
            hiddify-unifi-panel-maintain.service hiddify-unifi-panel-maintain.timer; do
  install -m 0644 "$SOURCE/deploy/$unit" "$SYSTEMD/$unit"
done
install -m 0644 "$SOURCE/deploy/hiddify-unifi-tun@.service" "$TUN_UNIT"
for unit in "$MANAGER" "$CONNECTION_UNIT"; do
  install -m 0644 "$SOURCE/deploy/$unit" "$SYSTEMD/$unit"
done
install -d -m 0700 "$STATE/managed"
PYTHONPATH="$PACKAGE/lib" python3 -m compileall -q "$PACKAGE/lib/hiddify_unifi"
# Controllers and slot engines are stopped, and fd 7 still holds their shared
# metadata lock. Upgrade only verified saved configurations; preserve their
# native identity and use the existing journal for interrupted-write recovery.
PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.connection_migration \
  --root "$STATE" --lock-fd 7
systemctl daemon-reload
systemctl enable --now "$MANAGER"
systemctl is-active --quiet "$MANAGER"
systemctl start "$PANEL"
systemctl is-active --quiet "$PANEL"
PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --sync
systemctl start "$TIMER"
PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.native_ui_sync --sync
CHANGED=0
QUIESCED=0
echo "Hiddify UniFi v0.3.5 product upgraded successfully."
echo "Core, native UniFi panel and control API updated together."
echo "Existing UniFi VPN/PBR objects, WAN routes and AmneziaWG tunnels preserved."
echo "Saved enabled connections resume automatically. Reload the UniFi page."

