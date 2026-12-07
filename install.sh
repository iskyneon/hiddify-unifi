#!/bin/sh
# Hiddify UniFi: one-command installer of one complete product release.
# Same distribution model as iskyneon/amnezia-unifi:
# GitHub compiles ARM64 -> src/bin -> one checked product .run.
# No compilation, Go toolchain or source checkout on the gateway.
set -eu
umask 077
VERSION='0.1.0-alpha.1'
BASE="https://github.com/iskyneon/hiddify-unifi/releases/download/v$VERSION"
FILE="hiddify-unifi-v$VERSION.run"
CHECKSUM="hiddify-unifi-v$VERSION.sha256"
MODE='--install-test'
if [ "$#" -gt 0 ]; then MODE="$1"; fi
if [ "$#" -gt 1 ]; then echo "Usage: sh install.sh [--install-test|--upgrade-test|--check|--status|--remove-test]" >&2; exit 2; fi
case "$MODE" in
  --install-test|--upgrade-test|--check|--status|--remove-test) ;;
  --upgrade-core) MODE='--upgrade-test' ;;
  -h|--help)
    printf 'Hiddify UniFi v%s\n' "$VERSION"
    printf 'Modes: --install-test --upgrade-test --check --status --remove-test\n'
    printf 'This test release does not enable native LAN PBR.\n'
    exit 0 ;;
  *) echo "Unsupported Hiddify UniFi operation: $MODE" >&2; exit 2 ;;
esac
for tool in curl sha256sum mktemp sh; do
  command -v "$tool" >/dev/null 2>&1 || { echo "Missing required tool: $tool" >&2; exit 1; }
done
if [ "$MODE" = '--install-test' ] || [ "$MODE" = '--upgrade-test' ] || [ "$MODE" = '--remove-test' ]; then
  [ "$(id -u)" = 0 ] || { echo "Run the installer as root on the UniFi gateway" >&2; exit 1; }
fi
printf '\n  Hiddify Client for UniFi · v%s\n' "$VERSION"
printf '  Distribution: iskyneon/hiddify-unifi\n'
printf '  Product package: one .run with ARM64 binary and web UI\n\n'
WORK="$(mktemp -d /tmp/hiddify-unifi-download.XXXXXX)"
cleanup() { rm -rf "$WORK"; }
trap cleanup 0
trap 'exit 130' 2
trap 'exit 143' 15
curl -fsSL --retry 2 --connect-timeout 15 --max-time 240 \
  "$BASE/$FILE" -o "$WORK/$FILE"
curl -fsSL --retry 2 --connect-timeout 15 --max-time 60 \
  "$BASE/$CHECKSUM" -o "$WORK/$CHECKSUM"
(
  cd "$WORK"
  sha256sum -c "$CHECKSUM" >/dev/null
) || { echo "Hiddify product SHA-256 verification failed" >&2; exit 1; }
echo "  ✓ Downloaded and verified complete product package"
sh "$WORK/$FILE" "$MODE"
