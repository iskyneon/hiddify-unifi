#!/bin/sh
# Version-pinned 0.3.2b source bundle with the existing precompiled ARM64 Core.
# Same runtime bytes as the standalone package; no compilation on the gateway.
set -eu
umask 077
VERSION='0.3.2b'
SOURCE_SHA='3623946fe8c7f2ca35fbd53784c24d2082b50f95'
ARCHIVE_SHA256='259407a8416bb7f6b0c651bf1b4a19e70c467c61a50f131534b5949b5e2d8de0'
CORE_SHA256='99e0e9b1be0e2be95f62fe221d2c57802ffc79f2fb4eb393ac43deebf12a828f'
ARCHIVE_URL="https://github.com/iskyneon/hiddify-unifi/archive/$SOURCE_SHA.tar.gz"
MODE='--auto'
[ "$#" -le 1 ] || { echo "Usage: sh install-0.3.2b.sh [--install|--upgrade|--check|--status|--remove]" >&2; exit 2; }
[ "$#" = 0 ] || MODE="$1"
case "$MODE" in
  --auto|--install|--upgrade|--check|--status|--remove) ;;
  --install-test) MODE='--install' ;;
  --upgrade-test|--upgrade-core) MODE='--upgrade' ;;
  --remove-test) MODE='--remove' ;;
  -h|--help)
    printf 'Hiddify Client for UniFi · v%s\n' "$VERSION"
    printf 'Usage: sh install-0.3.2b.sh [--install|--upgrade|--check|--status|--remove]\n'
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
for cmd in curl sha256sum mktemp python3 bash; do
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
curl -fsSL --proto '=https' --proto-redir '=https' --retry 2 \
  --connect-timeout 15 --max-time 240 "$ARCHIVE_URL" -o "$WORK/source.tar.gz" || {
  echo "  ✕ Downloading package" >&2
  exit 1
}
printf '%s  %s\n' "$ARCHIVE_SHA256" "$WORK/source.tar.gz" | sha256sum -c --status || {
  echo "  ✕ Package checksum verification failed" >&2
  exit 1
}
python3 - "$WORK/source.tar.gz" "$WORK/package" "hiddify-unifi-$SOURCE_SHA" "$VERSION" "$CORE_SHA256" <<'PY'
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import sys
import tarfile

archive_path, destination, top, version, core_digest = sys.argv[1:]
root = Path(destination)
root.mkdir(mode=0o755)
root.chmod(0o755)
seen = set()
count = 0
total = 0
with tarfile.open(archive_path, mode='r|gz') as archive:
    for member in archive:
        path = PurePosixPath(member.name)
        parts = path.parts
        count += 1
        total += member.size
        if (not parts or path.is_absolute() or '..' in parts or parts[0] != top
                or str(path) in seen or count > 1000 or total > 256 * 1024 * 1024
                or member.mode & 0o7000 or not (member.isdir() or member.isfile())):
            raise SystemExit('Unsafe or unexpected package archive')
        seen.add(str(path))
        relative = parts[1:]
        runtime = (relative and relative[0] in ('deploy', 'web')) or (
            len(relative) >= 2 and relative[:2] in (('src', 'bin'), ('src', 'hiddify_unifi')))
        if not runtime:
            continue
        target = root.joinpath(*relative)
        # The outer temporary directory stays 0700. Runtime modes must remain
        # readable after upgrade-product copies web assets with cp -a.
        for parent in reversed(target.parents):
            if parent == root or root in parent.parents:
                parent.mkdir(mode=0o755, exist_ok=True)
                parent.chmod(0o755)
        if member.isdir():
            target.mkdir(mode=0o755, exist_ok=True)
            target.chmod(0o755)
            continue
        payload = archive.extractfile(member)
        if payload is None:
            raise SystemExit('Missing package member contents')
        with payload, target.open('xb') as output:
            shutil.copyfileobj(payload, output, length=1024 * 1024)
        target.chmod(member.mode & 0o755)

required = ('src/bin/hiddify-core', 'src/bin/versions.json',
            'src/hiddify_unifi/__init__.py', 'src/hiddify_unifi/connection_jobs.py',
            'deploy/product.sh', 'deploy/upgrade-product.sh', 'web/native-panel.js', 'web/app.js')
if not all((root / name).is_file() for name in required):
    raise SystemExit('Incomplete Hiddify package')
if f'__version__ = "{version}"' not in (root / 'src/hiddify_unifi/__init__.py').read_text():
    raise SystemExit('Unexpected Hiddify package version')
core = root / 'src/bin/hiddify-core'
digest = hashlib.sha256()
with core.open('rb') as binary:
    for chunk in iter(lambda: binary.read(1024 * 1024), b''):
        digest.update(chunk)
metadata = json.loads((root / 'src/bin/versions.json').read_text())
if (digest.hexdigest() != core_digest or
        metadata['components']['hiddify-core']['binary_sha256'] != core_digest):
    raise SystemExit('Unexpected Hiddify Core checksum')
core.chmod(0o755)
PY
printf '  ✓ Downloading package\n'
HID_INSTALL_BANNER=1
export HID_INSTALL_BANNER
bash "$WORK/package/deploy/product.sh" "$MODE"
