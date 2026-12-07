#!/usr/bin/env bash
# Disposable ARM64 GitHub runner only. Exercise the public tag-pinned
# bootstrap and release downloads against a simulated, Amnezia-free UniFi.
# No GitHub API token, artifact download, or authorization header is used.
set -Eeuo pipefail
umask 077

[[ "${GITHUB_ACTIONS:-}" == true && "$(uname -m)" == aarch64 ]] || {
  echo "This public installer proof requires the disposable GitHub ARM64 runner" >&2
  exit 2
}
[[ "$(id -u)" != 0 && -n "${RUNNER_TEMP:-}" && -n "${GITHUB_WORKSPACE:-}" ]] || {
  echo "Run as the unprivileged GitHub runner account with its normal workspace" >&2
  exit 2
}
[[ "${PRODUCT_TAG:-}" =~ ^v[0-9][0-9A-Za-z._-]*$ ]] || {
  echo "PRODUCT_TAG must identify the published development version" >&2
  exit 2
}
for program in curl sha256sum python3 sudo wg; do
  command -v "$program" >/dev/null || { echo "Missing public installer proof dependency: $program" >&2; exit 2; }
done

cd "$GITHUB_WORKSPACE"
PRODUCT_VERSION="${PRODUCT_TAG#v}"
BOOTSTRAP_URL="https://raw.githubusercontent.com/iskyneon/hiddify-unifi/$PRODUCT_TAG/install.sh"
PROOF_DIR="$(mktemp -d "$RUNNER_TEMP/public-managed-installer.XXXXXX")"
MOCK_PATH="$PROOF_DIR/fake-bin:$PATH"
SNAPSHOT="$PROOF_DIR/unifi-ui-originals"
PARTIAL_CREATED=0

cleanup() {
  # This is the only deliberately foreign installation footprint we create.
  # Never hide a failed install by deleting product files in the EXIT trap.
  if [[ "$PARTIAL_CREATED" == 1 ]]; then
    sudo rm -f /opt/hiddify-unifi/public-smoke-sentinel
    sudo rmdir /opt/hiddify-unifi 2>/dev/null || true
  fi
  sudo rm -rf "$PROOF_DIR"
}
trap cleanup EXIT

test ! -e /data/awg-native
test ! -e /opt/hiddify-unifi
test ! -e /usr/share/hiddify-unifi-panel
sudo groupadd -f nginx
sudo python3 scripts/create_unifi_ui_fixture.py create --root / --snapshot "$SNAPSHOT"
mkdir -p "$PROOF_DIR/fake-bin"
cat > "$PROOF_DIR/fake-bin/systemctl" <<'SH'
#!/bin/sh
action="$1"
shift
case "$action" in
  is-enabled) exit 1 ;;
  is-active)
    [ "${1:-}" != --quiet ] || shift
    case "${1:-}" in
      hiddify-unifi-client.service) test -f "${0%/*}/legacy-client-active"; exit "$?" ;;
      hiddify-unifi-tun@1.service) exit 3 ;;
      *) exit 0 ;;
    esac ;;
  stop|disable)
    for service in "$@"; do
      if [ "$service" = hiddify-unifi-client.service ]; then
        rm -f "${0%/*}/legacy-client-active"
      fi
    done
    exit 0 ;;
  start)
    for service in "$@"; do
      if [ "$service" = hiddify-unifi-client.service ]; then
        touch "${0%/*}/legacy-client-active"
      fi
    done
    exit 0 ;;
  *) exit 0 ;;
esac
SH
cat > "$PROOF_DIR/fake-bin/nginx" <<'SH'
#!/bin/sh
test "$1" = -t
SH
cat > "$PROOF_DIR/fake-bin/ubios-udapi-client" <<'SH'
#!/bin/sh
printf '[]\n'
SH
chmod 755 "$PROOF_DIR/fake-bin/"*

verify_installed() {
  sudo python3 scripts/create_unifi_ui_fixture.py installed --root / \
    --snapshot "$SNAPSHOT" --version "$PRODUCT_VERSION"
  sudo python3 - "$PRODUCT_TAG" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

root = Path('/data/hiddify-native')
binary = root / 'bin/hiddify-core'
marker = json.loads((root / 'bin/.hiddify-unifi-core.json').read_text())
assert marker['owner'] == 'hiddify-unifi-test'
assert marker['release'] == sys.argv[1]
assert marker['sha256'] == hashlib.sha256(binary.read_bytes()).hexdigest()
for name in ('hiddify-unifi-panel.service', 'hiddify-unifi-connections.service',
             'hiddify-unifi-connection@.service'):
    installed = Path('/etc/systemd/system') / name
    owned = Path('/opt/hiddify-unifi/deploy') / name
    assert installed.is_file() and not installed.is_symlink()
    assert owned.read_bytes() == installed.read_bytes()
assert (root / 'managed').is_dir()
assert not any((root / 'managed').iterdir())
assert not Path('/data/awg-native').exists()
print('PASS: published version, Core digest, managed service ownership and empty connection state verified')
PY
  sudo test -x /data/hiddify-native/bin/hiddify-core
  sudo test -f /usr/share/hiddify-unifi-panel/index.html
}

# This is the user's download-then-run command, with sudo and a fake
# service/controller PATH supplied solely by this disposable gateway fixture.
# curl receives no GitHub token or authorization header.
curl -fsSL --retry 3 --connect-timeout 15 --max-time 60 "$BOOTSTRAP_URL" \
  -o /tmp/hiddify-install.sh && sudo env PATH="$MOCK_PATH" bash /tmp/hiddify-install.sh
verify_installed
echo "PASS: anonymous public tag bootstrap selected a fresh installation without Amnezia"

sudo env PATH="$MOCK_PATH" python3 scripts/create_unifi_ui_fixture.py legacy-ui --root / \
  --snapshot "$SNAPSHOT" --version "$PRODUCT_VERSION"
touch "$PROOF_DIR/fake-bin/legacy-client-active"
curl -fsSL --retry 3 --connect-timeout 15 --max-time 60 "$BOOTSTRAP_URL" \
  -o /tmp/hiddify-install.sh && sudo env PATH="$MOCK_PATH" bash /tmp/hiddify-install.sh
test ! -f "$PROOF_DIR/fake-bin/legacy-client-active"
verify_installed
echo "PASS: the same default public command upgraded an owned installation and stopped its diagnostic proxy"

curl -fsSL --retry 3 --connect-timeout 15 --max-time 60 "$BOOTSTRAP_URL" \
  -o /tmp/hiddify-install.sh && sudo env PATH="$MOCK_PATH" bash /tmp/hiddify-install.sh --remove
for unit in hiddify-unifi-client.service hiddify-unifi-panel.service \
            hiddify-unifi-tun@.service hiddify-unifi-connections.service \
            hiddify-unifi-connection@.service; do
  test ! -e "/etc/systemd/system/$unit"
done
test ! -e /opt/hiddify-unifi
test ! -e /usr/share/hiddify-unifi-panel
sudo test ! -e /data/hiddify-native/bin/hiddify-core
sudo test ! -e /data/hiddify-native/bin/.hiddify-unifi-core.json
sudo python3 scripts/create_unifi_ui_fixture.py restored --root / --snapshot "$SNAPSHOT"
test ! -e /data/awg-native
test -d /data/hiddify-native
echo "PASS: explicit public removal restored exact stock JavaScript, portal and nginx; persistent data directory remains"

# Download separately before the negative check: a failed HTTP request must
# not be mistaken for the bootstrap correctly refusing a partial installation.
curl -fsSL --retry 3 --connect-timeout 15 --max-time 60 "$BOOTSTRAP_URL" \
  -o "$PROOF_DIR/partial-bootstrap.sh"
sudo install -d -m 0700 /opt/hiddify-unifi
PARTIAL_CREATED=1
printf 'public installer partial-footprint sentinel\n' \
  | sudo tee /opt/hiddify-unifi/public-smoke-sentinel >/dev/null
BEFORE="$(sudo sha256sum /opt/hiddify-unifi/public-smoke-sentinel)"
if sudo env PATH="$MOCK_PATH" bash "$PROOF_DIR/partial-bootstrap.sh" \
    > "$PROOF_DIR/partial-result.log" 2>&1; then
  echo "FAIL: default bootstrap accepted an unfamiliar partial installation" >&2
  exit 1
fi
grep -Fq 'automatic upgrade refused' "$PROOF_DIR/partial-result.log" || {
  echo "FAIL: partial-footprint check did not reach the explicit ownership refusal" >&2
  exit 1
}
[[ "$(sudo sha256sum /opt/hiddify-unifi/public-smoke-sentinel)" == "$BEFORE" ]]
sudo test ! -e /data/hiddify-native/bin/hiddify-core
test ! -e /etc/systemd/system/hiddify-unifi-connections.service
test ! -e /usr/share/hiddify-unifi-panel
echo "PASS: default bootstrap refused a partial installation without overwriting its existing file"
