#!/usr/bin/env bash
# One complete Hiddify product package, following the AWG console workflow.
set -Eeuo pipefail
SELF="$(cd -- "$(dirname -- "$0")" && pwd)"
ROOT="$(cd -- "$SELF/.." && pwd)"
. "$ROOT/deploy/console.sh"
hid_init "0.1.0-alpha.6-dev.2"
MODE="--install"
if [[ "$#" -gt 0 ]]; then MODE="$1"; fi
[[ "$#" -le 1 ]] || { echo "One operation at a time" >&2; exit 2; }

check_profiles() {
  PYTHONPATH="$ROOT/src" python3 - <<'PY'
from hiddify_unifi.native import query_native_clients
data=query_native_clients()
if not data.get("read_only") or not isinstance(data.get("awg_range_occupied"),list):
    raise SystemExit("UniFi native VPN inventory is unavailable")
print("VPN profile inventory read; no profiles modified")
PY
}
panel_ready() { systemctl is-active --quiet hiddify-unifi-panel.service; }
native_visible() {
  PYTHONPATH="$ROOT/src" python3 - <<'PY'
from hiddify_unifi.native_ui_sync import status
state = status()
raise SystemExit(0 if state.get("staged") and state.get("embedded_current")
                 and state.get("served_current") else 1)
PY
}
report_location() {
  if native_visible; then
    hid_note "UniFi Network → Settings → VPN → Hiddify Client"
  else
    hid_note "Hiddify page: /proxy/network/hiddify-native/ui"
    hid_note "Native VPN tab is not verified; inspect the native UI status reported by --status."
    hid_note "Use Connections → Add connection to create a native VPN Client."
  fi
}
case "$MODE" in
  --install|--install-test)
    hid_run "Checking compatibility" bash "$ROOT/deploy/preview.sh" --check
    hid_run "Checking existing VPN profiles" check_profiles
    hid_run "Installing components" bash "$ROOT/deploy/test-client.sh" --install
    hid_run "Starting panel" panel_ready
    hid_success "Panel installed"
    report_location
    ;;
  --upgrade|--upgrade-test)
    hid_run "Checking compatibility" bash "$ROOT/deploy/preview.sh" --check
    hid_run "Checking existing VPN profiles" check_profiles
    hid_run "Updating components" bash "$ROOT/deploy/upgrade-product.sh"
    hid_run "Starting panel" panel_ready
    hid_success "Panel updated"
    report_location
    ;;
  --check)
    hid_run "Checking compatibility" bash "$ROOT/deploy/preview.sh" --check
    hid_run "Checking existing VPN profiles" check_profiles
    hid_success "Preflight passed"
    ;;
  --status)
    bash "$ROOT/deploy/test-client.sh" --status
    ;;
  --remove|--remove-test)
    hid_run "Removing Hiddify components" bash "$ROOT/deploy/test-client.sh" --remove
    hid_success "Hiddify components removed"
    ;;
  --help)
    hid_note "Hiddify Client for UniFi · v0.1.0-alpha.6-dev.2"
    hid_note "Options: --install --upgrade --status --remove --check"
    ;;
  *)
    echo "Unsupported Hiddify UniFi operation: $MODE" >&2
    exit 2
    ;;
esac

