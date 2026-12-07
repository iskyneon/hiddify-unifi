#!/usr/bin/env bash
# Upgrade only the owned, STOPPED Hiddify Core binary to the pinned
# iskyneon/hiddify-unifi GitHub Actions source build. Never compile on UniFi.
set -Eeuo pipefail
umask 077

SELF="$(cd -- "$(dirname -- "$0")" && pwd)"
ROOT="$(cd -- "$SELF/.." && pwd)"
STATE="/data/hiddify-native"
BIN="$STATE/bin/hiddify-core"
MARKER="$STATE/bin/.hiddify-unifi-core.json"
SERVICE="hiddify-unifi-client.service"
UNIT="/etc/systemd/system/$SERVICE"
RELEASE="core-v6.0.0-arm64-b1"
ARCHIVE="hiddify-unifi-core-v6.0.0-linux-arm64.tar.gz"
SOURCE_SHA="e2975bc3daf6a7571623637deebd9beb54fcfaba"
ARCHIVE_SHA="ec9ee7e7e480f7f07a2a3899f8893527d481aceba996f232b151b4f8653da200"
URL="https://github.com/iskyneon/hiddify-unifi/releases/download/$RELEASE"

[[ $# == 0 ]] || { echo "Usage: bash deploy/upgrade-core.sh" >&2; exit 2; }
[[ "$(id -u)" == 0 ]] || { echo "Run the Core upgrade as root" >&2; exit 1; }
[[ "$(uname -m)" == "aarch64" ]] || { echo "This upgrade requires linux/arm64" >&2; exit 1; }
for tool in curl sha256sum tar install flock python3 systemctl; do
  command -v "$tool" >/dev/null || { echo "Required tool missing: $tool" >&2; exit 1; }
done
[[ -f "$BIN" && ! -L "$BIN" && -f "$MARKER" && ! -L "$MARKER" ]] || {
  echo "An owned Hiddify test client must be installed first" >&2; exit 1;
}
[[ -f "$UNIT" ]] && cmp -s "$ROOT/deploy/$SERVICE" "$UNIT" || {
  echo "Hiddify Core service has unrecognized ownership; refusing upgrade" >&2; exit 1;
}

# Exactly the same lock as client_runtime.TestClient: prevent web-initiated
# Connect / Disconnect from racing binary replacement.
exec 9>"$STATE/.client-control.lock"
chmod 0600 "$STATE/.client-control.lock"
flock -n 9 || { echo "Hiddify client is busy; retry when stopped" >&2; exit 1; }
if systemctl is-active --quiet "$SERVICE"; then
  echo "Disconnect in the web interface before upgrading Hiddify Core" >&2
  exit 1
fi
if systemctl is-enabled --quiet "$SERVICE"; then
  echo "Disable Core autostart before an experimental binary upgrade" >&2
  exit 1
fi

# Prove current executable ownership and integrity without exposing any key.
python3 - "$MARKER" "$BIN" "$ROOT/src/bin/versions.json" <<'PY'
import hashlib, json, sys
from pathlib import Path
marker, binary, versions = map(Path, sys.argv[1:])
old = json.loads(marker.read_text())
current = hashlib.sha256(binary.read_bytes()).hexdigest()
info = json.loads(versions.read_text())
release = info["components"]["hiddify-core"]
if (old.get("owner") != "hiddify-unifi-test"
        or old.get("schema") != 1
        or old.get("sha256") != current
        or info.get("schema") != 1
        or release.get("release_tag") != "core-v6.0.0-arm64-b1"
        or release.get("sha256") != "ec9ee7e7e480f7f07a2a3899f8893527d481aceba996f232b151b4f8653da200"
        or release.get("source_commit") != "e2975bc3daf6a7571623637deebd9beb54fcfaba"):
    raise SystemExit("Current Core ownership or release metadata failed validation")
PY

TEMP="$(mktemp -d /tmp/hiddify-core-upgrade.XXXXXX)"
CHANGED=0
cleanup() {
  local rc="$1"
  if [[ "$rc" != 0 && "$CHANGED" == 1 ]]; then
    echo "Restoring previous Hiddify Core after failed upgrade" >&2
    if [[ -f "$TEMP/previous-core" && -f "$TEMP/previous-marker" ]]; then
      install -m 0755 "$TEMP/previous-core" "$BIN"
      install -m 0600 "$TEMP/previous-marker" "$MARKER"
    fi
  fi
  rm -f "$STATE/bin/hiddify-core.new.$" "$STATE/bin/.hiddify-unifi-core.json.new.$"
  rm -rf "$TEMP"
}
trap 'cleanup "$?"' EXIT

mkdir -p "$TEMP/dist" "$TEMP/unpacked"
echo "Downloading previously compiled ARM64 Core from our repository Release"
curl --fail --location --silent --show-error --retry 3 --connect-timeout 12 \
  --max-time 180 --output "$TEMP/dist/$ARCHIVE" "$URL/$ARCHIVE"
curl --fail --location --silent --show-error --retry 3 --connect-timeout 12 \
  --max-time 60 --output "$TEMP/dist/SHA256SUMS" "$URL/SHA256SUMS"
printf '%s  %s\n' "$ARCHIVE_SHA" "$TEMP/dist/$ARCHIVE" | sha256sum -c --status || {
  echo "Own-release archive SHA-256 verification failed" >&2; exit 1;
}
( cd "$TEMP/dist" && sha256sum -c SHA256SUMS ) >/dev/null || {
  echo "Release manifest checksum mismatch" >&2; exit 1;
}
tar -xzf "$TEMP/dist/$ARCHIVE" -C "$TEMP/unpacked"
( cd "$TEMP/unpacked" && sha256sum -c SHA256SUMS ) >/dev/null || {
  echo "Compiled Core internal SHA-256 verification failed" >&2; exit 1;
}
grep -Fq "Source SHA: $SOURCE_SHA" "$TEMP/unpacked/BUILD-INFO.txt" || {
  echo "Unexpected upstream source revision in compiled Core" >&2; exit 1;
}
NEW="$TEMP/unpacked/bin/hiddify-core"
[[ -f "$NEW" && ! -L "$NEW" && -x "$NEW" ]] || {
  echo "Compiled Core executable missing" >&2; exit 1;
}
"$NEW" version >/dev/null || {
  echo "Compiled Core cannot run on this UniFi gateway" >&2; exit 1;
}

NEW_SHA="$(sha256sum "$NEW" | awk '{print $1}')"
OLD_SHA="$(sha256sum "$BIN" | awk '{print $1}')"
if [[ "$NEW_SHA" == "$OLD_SHA" ]]; then
  echo "The installed Hiddify Core binary is already identical to our compiled release."
  exit 0
fi

cp -p "$BIN" "$TEMP/previous-core"
cp -p "$MARKER" "$TEMP/previous-marker"
install -m 0755 "$NEW" "$STATE/bin/hiddify-core.new.$$"
CHANGED=1
mv -f "$STATE/bin/hiddify-core.new.$$" "$BIN"
python3 - "$BIN" "$STATE/bin/.hiddify-unifi-core.json.new.$$" <<'PY'
import hashlib, json, os, sys
from pathlib import Path
binary, marker = map(Path, sys.argv[1:])
payload = {
    "schema": 1, "owner": "hiddify-unifi-test",
    "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
    "distribution": "iskyneon/hiddify-unifi",
    "release": "core-v6.0.0-arm64-b1",
    "source_sha": "e2975bc3daf6a7571623637deebd9beb54fcfaba",
}
marker.write_text(json.dumps(payload, sort_keys=True) + "\n")
marker.chmod(0o600)
PY
mv -f "$STATE/bin/.hiddify-unifi-core.json.new.$$" "$MARKER"
"$BIN" version >/dev/null || { echo "Installed Core failed runtime check" >&2; exit 1; }
CHANGED=0
echo "Hiddify Core upgraded to our verified ARM64 source build."
echo "Web panel, private subscriptions, native UniFi profiles and AmneziaWG unchanged."
echo "The client remains stopped until you press Connect."

