#!/usr/bin/env bash
# Install Hiddify's authenticated native panel API and its nginx routes.
# This installer step creates no VPN/PBR objects or native UI patches.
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
  printf 'Usage: bash deploy/preview.sh --check | --status | --install-readonly | --remove-readonly\n'
  printf 'Installs native panel API resources; creates no VPN/PBR objects and enables no LAN routing.\n'
}
if [[ "$#" != 1 ]]; then usage >&2; exit 2; fi
MODE="$1"
case "$MODE" in
  --check|--status|--install-readonly|--remove-readonly) ;;
  *) usage >&2; exit 2 ;;
esac

require_root() {
  if [[ "$(id -u)" != 0 ]]; then
    echo "Root required for gateway changes" >&2
    exit 1
  fi
}
require_unifi() {
  [[ "$(uname -m)" == "aarch64" ]] || { echo "Expected ARM64 UniFi gateway" >&2; exit 1; }
  [[ -f "$ROOT_FILES" && -f "$NGINX_AUTH" ]] || { echo "UniFi nginx files not available" >&2; exit 1; }
  getent group nginx >/dev/null || { echo "nginx group not found" >&2; exit 1; }
  for tool in python3 nginx systemctl; do
    command -v "$tool" >/dev/null || { echo "Missing required command: $tool" >&2; exit 1; }
  done
  [[ -d /usr/lib/unifi/webapps/ROOT/app-unifi ]] || { echo "UniFi Network not installed" >&2; exit 1; }
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || {
    echo "Python 3.10 or later required" >&2; exit 1;
  }
}

if [[ "$MODE" == "--check" ]]; then
  echo "Hiddify UniFi: read-only preflight (no system changes)"
  PYTHONPATH="$SOURCE/src" python3 - "$SOURCE" <<'PY'
from pathlib import Path
import sys
from hiddify_unifi.panel_routes import compose, NGINX
root = Path(sys.argv[1])
template = (root / "deploy/hiddify-unifi-nginx.conf").read_text()
if NGINX.exists():
    compose(NGINX.read_text(), template)
    print("Existing UniFi nginx route composition: compatible")
else:
    compose("# Shared UniFi locations\n# AWG-NATIVE-BEGIN\n# AWG-NATIVE-END\n", template)
    print("UniFi nginx not mounted: static route composition only")
PY
  # No test server, socket-bound fixtures, unittest runner, or SDK compilation
  # must run on a production UniFi OS. These belong solely to GitHub Actions.
  # Syntax-check files from the verified release without executing them.
  python3 - "$SOURCE" <<'PY'
import ast
import sys
from pathlib import Path

root = Path(sys.argv[1])
package = root / "src/hiddify_unifi"
if not package.is_dir() or package.is_symlink():
    raise SystemExit("Hiddify application sources are missing")
sources = sorted(package.glob("*.py"))
if not sources:
    raise SystemExit("Hiddify application sources are empty")
for file in sources:
    if file.is_symlink() or not file.is_file():
        raise SystemExit("Unrecognized Python source path")
    ast.parse(file.read_text(encoding="utf-8"), filename=str(file))

for name in ("web/native-panel.js", "deploy/hiddify-unifi-client.service",
             "deploy/hiddify-unifi-panel.service",
             "deploy/hiddify-unifi-connections.service",
             "deploy/hiddify-unifi-connection@.service",
             "src/bin/versions.json", "src/bin/hiddify-core"):
    file = root / name
    if not file.is_file() or file.is_symlink():
        raise SystemExit("Incomplete Hiddify application package: " + name)
print("Application sources and bundled assets: compatible")
PY
  if command -v node >/dev/null; then node --check "$SOURCE/web/native-panel.js"; fi
  echo "Preflight passed; nothing installed or changed."
  exit 0
fi

if [[ "$MODE" == "--status" ]]; then
  echo "Hiddify UniFi: read-only panel diagnostics"
  if [[ ! -f "$SYSTEMD/$UNIT" || ! -f "$PACKAGE/lib/hiddify_unifi/web_panel.py" ]]; then
    echo "Native panel API: not installed"
    exit 1
  fi
  echo "Native panel API: installed"
  if command -v systemctl >/dev/null && systemctl is-active --quiet "$UNIT"; then
    echo "Panel service: running"
  else
    echo "Panel service: not running"
  fi
  if [[ -S /run/hiddify-unifi-panel/admin.sock ]]; then
    echo "Admin UNIX socket: present"
  else
    echo "Admin UNIX socket: missing"
  fi
  if [[ -f "$ROOT_FILES" ]] && grep -q '^# HIDDIFY-NATIVE-BEGIN$' "$ROOT_FILES"; then
    echo "Hiddify nginx routes: installed"
  else
    echo "Hiddify nginx routes: missing"
  fi
  if [[ -f "$ROOT_FILES" ]] && grep -q '^# AWG-NATIVE-BEGIN$' "$ROOT_FILES"; then
    echo "AmneziaWG route block: detected; not modified"
  else
    echo "AmneziaWG route block: not detected"
  fi
  if command -v nginx >/dev/null && nginx -t >/dev/null 2>&1; then
    echo "Nginx syntax: valid"
  else
    echo "Nginx syntax: unavailable or invalid"
  fi
  echo "Open UniFi Network → Settings → VPN → Hiddify Client"
  echo "Saved VPN connections: Hiddify Client → Connections. Assign traffic with UniFi policies."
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
  PYTHONPATH="$SOURCE/src:$PACKAGE/lib" python3 - "$PUBLIC" "$PACKAGE/deploy/hiddify-unifi-nginx.conf" <<'PY'
from pathlib import Path
import sys
from hiddify_unifi.panel_routes import legacy_ui_assets
legacy_ui_assets(*map(Path, sys.argv[1:]))
PY
  systemctl disable --now "$TIMER" "$MAINTAIN" "$UNIT" 2>/dev/null || true
  PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --remove
  PYTHONPATH="$SOURCE/src:$PACKAGE/lib" python3 - "$PUBLIC" "$PACKAGE/deploy/hiddify-unifi-nginx.conf" <<'PY'
from pathlib import Path
import sys
from hiddify_unifi.panel_routes import remove_legacy_ui
remove_legacy_ui(*map(Path, sys.argv[1:]))
PY
  # Native UI removal has already deleted its owned cache-loader.js. Remove
  # the remaining directory only when empty; preserve any unrelated files.
  if [[ -d "$PUBLIC" && ! -L "$PUBLIC" ]]; then
    rmdir -- "$PUBLIC" 2>/dev/null || true
  fi
  rm -f "$SYSTEMD/$UNIT" "$SYSTEMD/$MAINTAIN" "$SYSTEMD/$TIMER"
  systemctl daemon-reload
  # Persisted subscriptions and all AWG files are intentionally preserved.
  rm -rf "$PACKAGE"
  echo "Hiddify panel removed; persistent Hiddify data preserved."
  exit 0
fi

if [[ -e "$SYSTEMD/$UNIT" || -e "$PACKAGE" || -e "$PUBLIC" ||
      -e "$SYSTEMD/$MAINTAIN" || -e "$SYSTEMD/$TIMER" ]]; then
  echo "Existing Hiddify preview files found; refusing overwrite" >&2
  exit 1
fi

echo "Installing Hiddify native panel API (no VPN/PBR objects created)"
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
    rm -rf "$PACKAGE"
  fi
}
trap 'rollback "$?"' EXIT
INSTALLED=1

install -d -m 0700 /data/hiddify-native
install -d -m 0755 "$PACKAGE/lib/hiddify_unifi" "$PACKAGE/deploy"
for source in "$SOURCE"/src/hiddify_unifi/*.py; do
  install -m 0644 "$source" "$PACKAGE/lib/hiddify_unifi/"
done
install -m 0644 "$SOURCE/deploy/hiddify-unifi-nginx.conf" "$PACKAGE/deploy/"
install -m 0755 "$SOURCE/deploy/preview.sh" "$PACKAGE/deploy/preview.sh"
for component in "$UNIT" "$MAINTAIN" "$TIMER"; do
  install -m 0644 "$SOURCE/deploy/$component" "$PACKAGE/deploy/$component"
  install -m 0644 "$SOURCE/deploy/$component" "$SYSTEMD/$component"
done

PYTHONPATH="$PACKAGE/lib" python3 -m compileall -q "$PACKAGE/lib/hiddify_unifi"
systemctl daemon-reload
systemctl enable --now "$UNIT"
systemctl is-active --quiet "$UNIT"
PYTHONPATH="$PACKAGE/lib" python3 -m hiddify_unifi.panel_routes --sync
systemctl enable "$TIMER"
# The complete product starts maintenance after staging and synchronizing its
# native UI. A preview-only install has no native module to maintain.
if [[ ! -f /data/hiddify-native/ui/native-panel.js ]]; then systemctl start "$TIMER"; fi
INSTALLED=0
echo "Hiddify authenticated native panel API installed."
echo "Native Settings > VPN integration is handled by the complete product installer."

