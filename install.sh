#!/bin/sh
# One-command, SHA256-checked full Hiddify UniFi release. No local compilation.
set -eu
umask 077
VERSION='0.1.0-alpha.5'
BASE="https://github.com/iskyneon/hiddify-unifi/releases/download/v$VERSION"
FILE="hiddify-unifi-v$VERSION.run"
CHECKSUM="hiddify-unifi-v$VERSION.sha256"
MODE='--install-test'
[ "$#" -le 1 ] || { echo "Usage: sh install.sh [--install-test|--upgrade-test|--check|--status|--remove-test]" >&2; exit 2; }
[ "$#" = 0 ] || MODE="$1"
case "$MODE" in
  --install-test|--upgrade-test|--check|--status|--remove-test) ;;
  --upgrade-core) MODE='--upgrade-test' ;;
  -h|--help)
    printf 'Hiddify Client for UniFi · v%s\n' "$VERSION"
    printf 'Usage: sh install.sh [--install-test|--upgrade-test|--check|--status|--remove-test]\n'
    exit 0 ;;
  *) echo "Unsupported Hiddify operation: $MODE" >&2; exit 2 ;;
esac
for cmd in curl sha256sum mktemp; do
  command -v "$cmd" >/dev/null 2>&1 || { echo "Missing required tool: $cmd" >&2; exit 1; }
done
if [ "$MODE" = '--install-test' ] || [ "$MODE" = '--upgrade-test' ] || [ "$MODE" = '--remove-test' ]; then
  [ "$(id -u)" = 0 ] || { echo "Run the installer as root" >&2; exit 1; }
fi
printf '\n  Hiddify Client for UniFi · v%s\n' "$VERSION"
printf '  Distribution: iskyneon/hiddify-unifi\n\n'
WORK="$(mktemp -d /tmp/hiddify-product.XXXXXX)"
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT HUP INT TERM
curl -fsSL --retry 2 --connect-timeout 15 --max-time 240 "$BASE/$FILE" -o "$WORK/$FILE" || {
  echo "  ✕ Downloading package" >&2
  exit 1
}
curl -fsSL --retry 2 --connect-timeout 15 --max-time 60 "$BASE/$CHECKSUM" -o "$WORK/$CHECKSUM" || {
  echo "  ✕ Downloading package checksum" >&2
  exit 1
}
( cd "$WORK" && sha256sum -c "$CHECKSUM" >/dev/null ) || {
  echo "  ✕ Package checksum verification failed" >&2
  exit 1
}
printf '  ✓ Downloading package\n'
HID_INSTALL_BANNER=1
export HID_INSTALL_BANNER
sh "$WORK/$FILE" "$MODE"

