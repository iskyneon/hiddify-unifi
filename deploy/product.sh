#!/usr/bin/env bash
# Dispatch the verified all-in-one package; all binaries are precompiled.
set -Eeuo pipefail
SELF="$(cd -- "$(dirname -- "$0")" && pwd)"
ROOT="$(cd -- "$SELF/.." && pwd)"
MODE="--install-test"
if [[ "$#" -gt 0 ]]; then MODE="$1"; fi
case "$MODE" in
  --install-test)
    bash "$ROOT/deploy/test-client.sh" --install ;;
  --upgrade-test)
    bash "$ROOT/deploy/upgrade-product.sh" ;;
  --status)
    bash "$ROOT/deploy/test-client.sh" --status ;;
  --remove-test)
    bash "$ROOT/deploy/test-client.sh" --remove ;;
  --check)
    bash "$ROOT/deploy/preview.sh" --check ;;
  --help)
    printf 'Hiddify UniFi v0.1.0-alpha.1 (linux/arm64)\n'
    printf 'Options: --install-test --upgrade-test --status --remove-test --check\n' ;;
  *)
    echo "Unsupported Hiddify UniFi operation: $MODE" >&2
    exit 2 ;;
esac
