#!/bin/sh
# One-command, SHA256-checked full Hiddify UniFi release. No local compilation.
set -eu
umask 077
VERSION='0.1.0-alpha.6-dev.1'
BASE="https://github.com/iskyneon/hiddify-unifi/releases/download/v$VERSION"
FILE="hiddify-unifi-v$VERSION.run"
CHECKSUM="hiddify-unifi-v$VERSION.sha256"
MODE='--auto'
[ "$#" -le 1 ] || { echo "Usage: sh install.sh [--install|--upgrade|--check|--status|--remove]" >&2; exit 2; }
[ "$#" = 0 ] || MODE="$1"
case "$MODE" in
  --auto|--install|--upgrade|--check|--status|--remove) ;;
  --install-test) MODE='--install' ;;
  --upgrade-test|--upgrade-core) MODE='--upgrade' ;;
  --remove-test) MODE='--remove' ;;
  -h|--help)
    printf 'Hiddify Client for UniFi · v%s\n' "$VERSION"
    printf 'Usage: sh install.sh [--install|--upgrade|--check|--status|--remove]\n'
    printf 'With no option, install or upgrade the existing Hiddify application automatically.\n'
    exit 0 ;;
  *) echo "Unsupported Hiddify operation: $MODE" >&2; exit 2 ;;
esac
if [ "$MODE" = '--auto' ]; then
  FOUND=0
  for path in /opt/hiddify-unifi /usr/share/hiddify-unifi-panel \
      /data/hiddify-native/bin/hiddify-core /data/hiddify-native/bin/.hiddify-unifi-core.json \
      /etc/systemd/system/hiddify-unifi-client.service \
      /etc/systemd/system/hiddify-unifi-panel.service \
      /etc/systemd/system/hiddify-unifi-connections.service \
      /etc/systemd/system/hiddify-unifi-connection@.service; do
    if [ -e "$path" ] || [ -L "$path" ]; then FOUND=1; fi
  done
  MODE='--install'
  if [ "$FOUND" = 1 ]; then
    for path in /data/hiddify-native /data/hiddify-native/bin \
        /opt/hiddify-unifi /opt/hiddify-unifi/lib/hiddify_unifi \
        /opt/hiddify-unifi/deploy /usr/share/hiddify-unifi-panel; do
      [ -d "$path" ] && [ ! -L "$path" ] || {
        echo "Existing Hiddify installation is incomplete or symlinked; automatic upgrade refused" >&2
        exit 1
      }
    done
    for path in /data/hiddify-native/bin/hiddify-core \
        /data/hiddify-native/bin/.hiddify-unifi-core.json \
        /etc/systemd/system/hiddify-unifi-client.service \
        /etc/systemd/system/hiddify-unifi-panel.service \
        /opt/hiddify-unifi/lib/hiddify_unifi/__init__.py; do
      [ -f "$path" ] && [ ! -L "$path" ] || {
        echo "Existing Hiddify installation is incomplete or symlinked; automatic upgrade refused" >&2
        exit 1
      }
    done
    MODE='--upgrade'
  fi
fi
for cmd in curl sha256sum mktemp; do
  command -v "$cmd" >/dev/null 2>&1 || { echo "Missing required tool: $cmd" >&2; exit 1; }
done
if [ "$MODE" = '--install' ] || [ "$MODE" = '--upgrade' ] || [ "$MODE" = '--remove' ]; then
  [ "$(id -u)" = 0 ] || { echo "Run the installer as root" >&2; exit 1; }
fi
printf '\n  Hiddify Client for UniFi · v%s\n' "$VERSION"
printf '  Distribution: iskyneon/hiddify-unifi\n\n'
printf '  Operation: %s\n\n' "${MODE#--}"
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
EXPECTED_HASH=''
EXPECTED_FILE=''
EXTRA=''
read -r EXPECTED_HASH EXPECTED_FILE EXTRA < "$WORK/$CHECKSUM" || {
  echo "Invalid package checksum manifest" >&2; exit 1;
}
if [ "${#EXPECTED_HASH}" != 64 ] || [ "$EXPECTED_FILE" != "$FILE" ] || [ -n "$EXTRA" ]; then
  echo "Unexpected package checksum manifest" >&2; exit 1
fi
case "$EXPECTED_HASH" in *[!0-9a-f]*) echo "Invalid package checksum" >&2; exit 1 ;; esac
( cd "$WORK" && printf '%s  %s\n' "$EXPECTED_HASH" "$FILE" | sha256sum -c - >/dev/null ) || {
  echo "  ✕ Package checksum verification failed" >&2
  exit 1
}
printf '  ✓ Downloading package\n'
HID_INSTALL_BANNER=1
export HID_INSTALL_BANNER
sh "$WORK/$FILE" "$MODE"

