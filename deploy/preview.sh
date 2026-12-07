#!/usr/bin/env bash
# Experimental read-only companion panel only. NO VPN/PBR activation, NO vendor JS patch.
# Run from a checked-out hiddify-unifi repository, on a disposable test gateway.
set -Eeuo pipefail
umask 022

SELF="$(cd -- "$(dirname -- "$0")" && pwd)"
SOURCE="$(cd -- "$SELF/.." && pwd)"
PACKAGE="/opt/hiddify-unifi"
PUBLIC="/usr/share/hiddify-unifi-panel"
SYSTEMD="/etc/systemd/system"
ROOT_FILES="/data/unifi-core/config/http/shared-runnable-network.conf"
NGINX_AUTH="/usr/share/unifi-core/http/auth.conf"
UNIT="hiddify-unifi-panel.service"
TIMER="hiddify-unifi-panel-maintain.timer"
MAINTAIN="hiddify-unifi-panel-maintain.service"

usage() {
  printf 'Usage: bash deploy/preview.sh --check | --install-readonly | --status | --remove-readonly\n'
  printf 'Read-only web companion. No native Settings > VPN menu patch is installed.\n'
}
if [[ "$#" != 1 ]]; then usage; exit 2; fi
MODE="$1"
if [[ "$MODE" != "--check" && "$MODE" != "--install-readonly" && "$MODE" != "--status" && "$MODE" != "--remove-readonly" ]]; then usage; exit 2; fi

require_root() { [[ "$(id -u)" == 0 ]] || { echo "Root required for gateway changes" >&2; exit 1; }; }
require_unifi() {
  [[ "$(uname -m)" == "aarch64" ]] || { echo "Expected ARM64 UniFi gateway" >&2; exit 1; }
  [[ -f "$ROOT_FILES" && -f "$NGINX_AUTH" ]] || { echo "UniFi nginx files not available" >&2; exit 1; }
  getent group nginx >/dev/null || { echo "nginx group not found" >&2; exit 1; }
  for tool in python3 nginx systemctl; do
    command -v "$tool" >/dev/null || { echo "Missing required command: $tool" >&2; exit 1; }
  done
  [[ -d /usr/lib/unifi/webapps/ROOT/app-unifi ]] || { echo "UniFi Network not installed" >&2; exit 1; }
}

if [[ "$MODE" == "--check" ]]; then
  echo "Read-only preflight (no system changes)"
  PYTHONPATH="$SOURCE/src" python3 - "$SOURCE" <<'PY'
from pathlib import Path
import sys
from hiddify_unifi.panel_routes import compose, NGINX
root = Path(sys.argv[1])
template = (root / "deploy/hiddify-unifi-nginx.conf").read_text()
if NGINX.exists():
    compose(NGINX.read_text(), template)
    print("UniFi nginx route composition: compatible")
else:
    compose("# UniFi nginx shared location include\n# AWG-NATIVE-BEGIN\n# AWG-NATIVE-END\n", template)
    print("UniFi nginx config not mounted: static composition verified only")
PY
  PYTHONPATH="$SOURCE/src" python3 -m unittest discover -s "$SOURCE/tests" -q
  if command -v node >/dev/null; then node --check "$SOURCE/web/app.js"; fi
  echo "Read-only preflight complete. No installation performed."
  exit 0
fi

if [[ "$MODE" == "--status" ]]; then
  echo "Hiddify UniFi - read-only preview diagnostics"
  if [[ ! -f "$SYSTEMD/$UNIT" || ! -f "$PUBLIC/index.html" ]]; then
    echo "Panel: not installed"
    exit 1
  fi
  echo "Panel: installed"
  if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet "$UNIT"; then
    echo "Service: running"
  else
    echo "Service: not running"
  fi
  if [[ -S /run/hiddify-unifi-panel/admin.sock ]]; then
    echo "Admin UNIX socket: present"
  else
    echo "Admin UNIX socket: missing"
  fi
  if [[ -f "$ROOT_FILES" ]] && grep -q '^# HIDDIFY-NATIVE-BEGIN
  if [[ ! -f "$PACKAGE/deploy/hiddify-unifi-nginx.conf" ||
        ! -f "$SYSTEMD/$UNIT" ]]; then
    echo "Owned Hiddify preview not found; nothing removed" >&2
    exit 1
  fi
  for component in "$UNIT" "$MAINTAIN" "$TIMER"; do
    cmp -s "$PACKAGE/deploy/$component" "$SYSTEMD/$component" || {
      echo "Systemd configuration changed; refusing to remove unfamiliar unit" >&2
      exit 1
    }
  done
  systemctl disable --now "$TIMER" "$MAINTAIN" "$UNIT" 2>/dev/null || true
  PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --remove
  rm -f "$SYSTEMD/$UNIT" "$SYSTEMD/$MAINTAIN" "$SYSTEMD/$TIMER"
  systemctl daemon-reload
  # Only these independently owned paths are removed. Persistent subscriptions
  # /data/hiddify-native and all AmneziaWG files are ALWAYS left intact.
  rm -rf "$PACKAGE" "$PUBLIC"
  echo "Read-only Hiddify preview removed. Persistent Hiddify data preserved."
  exit 0
fi

if [[ -e "$SYSTEMD/$UNIT" || -e "$PACKAGE" || -e "$PUBLIC" ||
      -e "$SYSTEMD/$MAINTAIN" || -e "$SYSTEMD/$TIMER" ]]; then
  echo "A Hiddify preview is already present; refusing to overwrite its files" >&2
  exit 1
fi

echo "Installing Hiddify READ-ONLY companion panel (no VPN/PBR, no vendor UI patch)"
PYTHONPATH="$SOURCE/src" python3 - "$SOURCE" "$ROOT_FILES" <<'PY'
from pathlib import Path
import sys
from hiddify_unifi.panel_routes import compose
root, nginx = map(Path, sys.argv[1:])
compose(nginx.read_text(), (root / "deploy/hiddify-unifi-nginx.conf").read_text())
print("Independent nginx route composition validated")
PY
nginx -t >/dev/null

INSTALLED=0
rollback() {
  local status="$1"
  if [[ "$status" != "0" && "$INSTALLED" == 1 ]]; then
    echo "Panel installation failed; reverting independently owned files/routes" >&2
    systemctl disable --now "$TIMER" "$MAINTAIN" "$UNIT" 2>/dev/null || true
    if [[ -f "$PACKAGE/deploy/hiddify-unifi-nginx.conf" ]]; then
      PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --remove 2>/dev/null || true
    fi
    rm -f "$SYSTEMD/$UNIT" "$SYSTEMD/$MAINTAIN" "$SYSTEMD/$TIMER"
    systemctl daemon-reload 2>/dev/null || true
    rm -rf "$PACKAGE" "$PUBLIC"
  fi
}
trap 'rollback "$?"' EXIT
INSTALLED=1

install -d -m 0755 "$PACKAGE/lib/hiddify_unifi" "$PACKAGE/deploy" "$PUBLIC"
for source in "$SOURCE"/src/hiddify_unifi/*.py; do
  install -m 0644 "$source" "$PACKAGE/lib/hiddify_unifi/"
done
for name in index.html styles.css app.js; do
  install -m 0644 "$SOURCE/web/$name" "$PUBLIC/$name"
done
install -m 0644 "$SOURCE/deploy/hiddify-unifi-nginx.conf" "$PACKAGE/deploy/"
install -m 0755 "$SOURCE/deploy/preview.sh" "$PACKAGE/deploy/preview.sh"
for component in "$UNIT" "$MAINTAIN" "$TIMER"; do
  install -m 0644 "$SOURCE/deploy/$component" "$PACKAGE/deploy/$component"
done
install -m 0644 "$SOURCE/deploy/$UNIT" "$SYSTEMD/$UNIT"
install -m 0644 "$SOURCE/deploy/$MAINTAIN" "$SYSTEMD/$MAINTAIN"
install -m 0644 "$SOURCE/deploy/$TIMER" "$SYSTEMD/$TIMER"
PYTHONPATH="$PACKAGE/lib" python3 -m compileall -q "$PACKAGE/lib/hiddify_unifi"
systemctl daemon-reload
systemctl enable --now "$UNIT"
systemctl is-active --quiet "$UNIT"
PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --sync
systemctl enable --now "$TIMER"
INSTALLED=0
echo "Read-only Hiddify companion panel installed."
echo "Open https://<YOUR-UNIFI-GATEWAY>/proxy/network/hiddify-native/ui"
echo "The native Settings > VPN menu is NOT modified in this preview."
 "$ROOT_FILES"; then
    echo "Own nginx routes: installed"
  else
    echo "Own nginx routes: missing"
  fi
  if [[ -f "$ROOT_FILES" ]] && grep -q '^# AWG-NATIVE-BEGIN
  if [[ ! -f "$PACKAGE/deploy/hiddify-unifi-nginx.conf" ||
        ! -f "$SYSTEMD/$UNIT" ]]; then
    echo "Owned Hiddify preview not found; nothing removed" >&2
    exit 1
  fi
  for component in "$UNIT" "$MAINTAIN" "$TIMER"; do
    cmp -s "$PACKAGE/deploy/$component" "$SYSTEMD/$component" || {
      echo "Systemd configuration changed; refusing to remove unfamiliar unit" >&2
      exit 1
    }
  done
  systemctl disable --now "$TIMER" "$MAINTAIN" "$UNIT" 2>/dev/null || true
  PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --remove
  rm -f "$SYSTEMD/$UNIT" "$SYSTEMD/$MAINTAIN" "$SYSTEMD/$TIMER"
  systemctl daemon-reload
  # Only these independently owned paths are removed. Persistent subscriptions
  # /data/hiddify-native and all AmneziaWG files are ALWAYS left intact.
  rm -rf "$PACKAGE" "$PUBLIC"
  echo "Read-only Hiddify preview removed. Persistent Hiddify data preserved."
  exit 0
fi

if [[ -e "$SYSTEMD/$UNIT" || -e "$PACKAGE" || -e "$PUBLIC" ||
      -e "$SYSTEMD/$MAINTAIN" || -e "$SYSTEMD/$TIMER" ]]; then
  echo "A Hiddify preview is already present; refusing to overwrite its files" >&2
  exit 1
fi

echo "Installing Hiddify READ-ONLY companion panel (no VPN/PBR, no vendor UI patch)"
PYTHONPATH="$SOURCE/src" python3 - "$SOURCE" "$ROOT_FILES" <<'PY'
from pathlib import Path
import sys
from hiddify_unifi.panel_routes import compose
root, nginx = map(Path, sys.argv[1:])
compose(nginx.read_text(), (root / "deploy/hiddify-unifi-nginx.conf").read_text())
print("Independent nginx route composition validated")
PY
nginx -t >/dev/null

INSTALLED=0
rollback() {
  local status="$1"
  if [[ "$status" != "0" && "$INSTALLED" == 1 ]]; then
    echo "Panel installation failed; reverting independently owned files/routes" >&2
    systemctl disable --now "$TIMER" "$MAINTAIN" "$UNIT" 2>/dev/null || true
    if [[ -f "$PACKAGE/deploy/hiddify-unifi-nginx.conf" ]]; then
      PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --remove 2>/dev/null || true
    fi
    rm -f "$SYSTEMD/$UNIT" "$SYSTEMD/$MAINTAIN" "$SYSTEMD/$TIMER"
    systemctl daemon-reload 2>/dev/null || true
    rm -rf "$PACKAGE" "$PUBLIC"
  fi
}
trap 'rollback "$?"' EXIT
INSTALLED=1

install -d -m 0755 "$PACKAGE/lib/hiddify_unifi" "$PACKAGE/deploy" "$PUBLIC"
for source in "$SOURCE"/src/hiddify_unifi/*.py; do
  install -m 0644 "$source" "$PACKAGE/lib/hiddify_unifi/"
done
for name in index.html styles.css app.js; do
  install -m 0644 "$SOURCE/web/$name" "$PUBLIC/$name"
done
install -m 0644 "$SOURCE/deploy/hiddify-unifi-nginx.conf" "$PACKAGE/deploy/"
for component in "$UNIT" "$MAINTAIN" "$TIMER"; do
  install -m 0644 "$SOURCE/deploy/$component" "$PACKAGE/deploy/$component"
done
install -m 0644 "$SOURCE/deploy/$UNIT" "$SYSTEMD/$UNIT"
install -m 0644 "$SOURCE/deploy/$MAINTAIN" "$SYSTEMD/$MAINTAIN"
install -m 0644 "$SOURCE/deploy/$TIMER" "$SYSTEMD/$TIMER"
PYTHONPATH="$PACKAGE/lib" python3 -m compileall -q "$PACKAGE/lib/hiddify_unifi"
systemctl daemon-reload
systemctl enable --now "$UNIT"
systemctl is-active --quiet "$UNIT"
PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --sync
systemctl enable --now "$TIMER"
INSTALLED=0
echo "Read-only Hiddify companion panel installed."
echo "Open https://<YOUR-UNIFI-GATEWAY>/proxy/network/hiddify-native/ui"
echo "The native Settings > VPN menu is NOT modified in this preview."
 "$ROOT_FILES"; then
    echo "AmneziaWG route block: present and left unchanged"
  else
    echo "AmneziaWG route block: not detected"
  fi
  if command -v nginx >/dev/null && nginx -t >/dev/null 2>&1; then
    echo "Nginx: config test passed"
  else
    echo "Nginx: config test unavailable or failed"
  fi
  echo "Open: https://YOUR-UNIFI-GATEWAY/proxy/network/hiddify-native/ui"
  echo "VPN activation: not supported by this preview"
  exit 0
fi

require_root
require_unifi
if [[ "$MODE" == "--remove-readonly" ]]; then
  if [[ ! -f "$PACKAGE/deploy/hiddify-unifi-nginx.conf" ||
        ! -f "$SYSTEMD/$UNIT" ]]; then
    echo "Owned Hiddify preview not found; nothing removed" >&2
    exit 1
  fi
  for component in "$UNIT" "$MAINTAIN" "$TIMER"; do
    cmp -s "$PACKAGE/deploy/$component" "$SYSTEMD/$component" || {
      echo "Systemd configuration changed; refusing to remove unfamiliar unit" >&2
      exit 1
    }
  done
  systemctl disable --now "$TIMER" "$MAINTAIN" "$UNIT" 2>/dev/null || true
  PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --remove
  rm -f "$SYSTEMD/$UNIT" "$SYSTEMD/$MAINTAIN" "$SYSTEMD/$TIMER"
  systemctl daemon-reload
  # Only these independently owned paths are removed. Persistent subscriptions
  # /data/hiddify-native and all AmneziaWG files are ALWAYS left intact.
  rm -rf "$PACKAGE" "$PUBLIC"
  echo "Read-only Hiddify preview removed. Persistent Hiddify data preserved."
  exit 0
fi

if [[ -e "$SYSTEMD/$UNIT" || -e "$PACKAGE" || -e "$PUBLIC" ||
      -e "$SYSTEMD/$MAINTAIN" || -e "$SYSTEMD/$TIMER" ]]; then
  echo "A Hiddify preview is already present; refusing to overwrite its files" >&2
  exit 1
fi

echo "Installing Hiddify READ-ONLY companion panel (no VPN/PBR, no vendor UI patch)"
PYTHONPATH="$SOURCE/src" python3 - "$SOURCE" "$ROOT_FILES" <<'PY'
from pathlib import Path
import sys
from hiddify_unifi.panel_routes import compose
root, nginx = map(Path, sys.argv[1:])
compose(nginx.read_text(), (root / "deploy/hiddify-unifi-nginx.conf").read_text())
print("Independent nginx route composition validated")
PY
nginx -t >/dev/null

INSTALLED=0
rollback() {
  local status="$1"
  if [[ "$status" != "0" && "$INSTALLED" == 1 ]]; then
    echo "Panel installation failed; reverting independently owned files/routes" >&2
    systemctl disable --now "$TIMER" "$MAINTAIN" "$UNIT" 2>/dev/null || true
    if [[ -f "$PACKAGE/deploy/hiddify-unifi-nginx.conf" ]]; then
      PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --remove 2>/dev/null || true
    fi
    rm -f "$SYSTEMD/$UNIT" "$SYSTEMD/$MAINTAIN" "$SYSTEMD/$TIMER"
    systemctl daemon-reload 2>/dev/null || true
    rm -rf "$PACKAGE" "$PUBLIC"
  fi
}
trap 'rollback "$?"' EXIT
INSTALLED=1

install -d -m 0755 "$PACKAGE/lib/hiddify_unifi" "$PACKAGE/deploy" "$PUBLIC"
for source in "$SOURCE"/src/hiddify_unifi/*.py; do
  install -m 0644 "$source" "$PACKAGE/lib/hiddify_unifi/"
done
for name in index.html styles.css app.js; do
  install -m 0644 "$SOURCE/web/$name" "$PUBLIC/$name"
done
install -m 0644 "$SOURCE/deploy/hiddify-unifi-nginx.conf" "$PACKAGE/deploy/"
for component in "$UNIT" "$MAINTAIN" "$TIMER"; do
  install -m 0644 "$SOURCE/deploy/$component" "$PACKAGE/deploy/$component"
done
install -m 0644 "$SOURCE/deploy/$UNIT" "$SYSTEMD/$UNIT"
install -m 0644 "$SOURCE/deploy/$MAINTAIN" "$SYSTEMD/$MAINTAIN"
install -m 0644 "$SOURCE/deploy/$TIMER" "$SYSTEMD/$TIMER"
PYTHONPATH="$PACKAGE/lib" python3 -m compileall -q "$PACKAGE/lib/hiddify_unifi"
systemctl daemon-reload
systemctl enable --now "$UNIT"
systemctl is-active --quiet "$UNIT"
PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --sync
systemctl enable --now "$TIMER"
INSTALLED=0
echo "Read-only Hiddify companion panel installed."
echo "Open https://<YOUR-UNIFI-GATEWAY>/proxy/network/hiddify-native/ui"
echo "The native Settings > VPN menu is NOT modified in this preview."
