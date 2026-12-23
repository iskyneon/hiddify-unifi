#!/usr/bin/env bash
# Disposable ARM64 GitHub runner only. Exercise the public stable latest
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
  echo "PRODUCT_TAG must identify the published product version" >&2
  exit 2
}
for program in curl cmp sha256sum python3 sudo wg; do
  command -v "$program" >/dev/null || { echo "Missing public installer proof dependency: $program" >&2; exit 2; }
done

cd "$GITHUB_WORKSPACE"
PRODUCT_VERSION="${PRODUCT_TAG#v}"
BASELINE_TAG="v0.3.5"
BASELINE_VERSION="${BASELINE_TAG#v}"
BOOTSTRAP_URL="https://github.com/iskyneon/hiddify-unifi/releases/latest/download/install.sh"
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

LATEST_URL="$(curl -fsSL --retry 3 --connect-timeout 15 --max-time 60 \
  --output /dev/null --write-out '%{url_effective}' \
  https://github.com/iskyneon/hiddify-unifi/releases/latest)"
[[ "$LATEST_URL" == "https://github.com/iskyneon/hiddify-unifi/releases/tag/$PRODUCT_TAG" ]] || {
  echo "FAIL: the public latest release does not resolve to the expected product tag" >&2
  exit 1
}
echo "PASS: the anonymous latest release resolves to the expected product tag"

download_bootstrap() {
  curl -fsSL --retry 3 --connect-timeout 15 --max-time 60 "$BOOTSTRAP_URL" -o "$1"
  cmp -s install.sh "$1" || {
    echo "FAIL: the public latest bootstrap differs from the checked-out release installer" >&2
    exit 1
  }
}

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
  start|restart)
    for service in "$@"; do
      if [ "$service" = hiddify-unifi-client.service ]; then
        touch "${0%/*}/legacy-client-active"
      fi
      case "$service" in
        hiddify-unifi-connection@*.service) touch "${0%/*}/unexpected-managed-start" ;;
      esac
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
  local expected_tag="${2:-$PRODUCT_TAG}"
  sudo python3 scripts/create_unifi_ui_fixture.py installed --root / \
    --snapshot "$SNAPSHOT" --version "${expected_tag#v}"
  sudo python3 - "$expected_tag" "${1:-empty}" <<'PY'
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
expected_slots = [] if sys.argv[2] == 'empty' else ['1']
assert sys.argv[2] in ('empty', 'fixture')
assert sorted(path.name for path in (root / 'managed').iterdir()) == expected_slots
assert not Path('/data/awg-native').exists()
print('PASS: published version, Core digest, managed service ownership and expected connection state verified')
PY
  sudo test -x /data/hiddify-native/bin/hiddify-core
  sudo test -f /data/hiddify-native/ui/native-panel.js
  if [[ "$expected_tag" == "$PRODUCT_TAG" ]]; then
    for old_asset in index.html app.js styles.css; do
      sudo test ! -e "/usr/share/hiddify-unifi-panel/$old_asset"
    done
  fi
}

# This is the user's download-then-run command, with sudo and a fake
# service/controller PATH supplied solely by this disposable gateway fixture.
# curl receives no GitHub token or authorization header.
download_bootstrap /tmp/hiddify-install.sh
sudo env PATH="$MOCK_PATH" bash /tmp/hiddify-install.sh
verify_installed
echo "PASS: anonymous public latest bootstrap selected a fresh installation without Amnezia"

# Also exercise the actual previously released Beta package before upgrading,
# not only a newer package with a simulated old interface/configuration.
sudo env PATH="$MOCK_PATH" bash /tmp/hiddify-install.sh --remove
sudo python3 scripts/create_unifi_ui_fixture.py restored --root / --snapshot "$SNAPSHOT"
BASELINE_BUNDLE="hiddify-unifi-$BASELINE_TAG.run"
BASELINE_CHECKSUM="hiddify-unifi-$BASELINE_TAG.sha256"
for asset in "$BASELINE_BUNDLE" "$BASELINE_CHECKSUM"; do
  curl -fsSL --retry 3 --connect-timeout 15 --max-time 240 \
    "https://github.com/iskyneon/hiddify-unifi/releases/download/$BASELINE_TAG/$asset" \
    -o "$PROOF_DIR/$asset"
done
(cd "$PROOF_DIR" && sha256sum -c "$BASELINE_CHECKSUM")
sudo env PATH="$MOCK_PATH" sh "$PROOF_DIR/$BASELINE_BUNDLE" --install
verify_installed empty "$BASELINE_TAG"
echo "PASS: actual public $BASELINE_TAG baseline installed before the upgrade"

# Build a disabled dev.1 connection directly from the installed public package.
# No native API is called and fake systemctl never launches a connection. The
# expected file digests and stable identifiers stay outside product storage.
cat > "$PROOF_DIR/managed-fixture.py" <<'PY'
import copy
import hashlib
import json
from pathlib import Path
import sys

CONNECTION_ID = '1234567890abcdef1234567890abcdef'
NETWORK_ID = '12345678-1234-4234-8234-123456789abc'
PENDING_FILE = '.pending-reboot01'
BUNDLE_FILES = {'connection.json', 'identity.json', 'native-client.conf', 'core.json', PENDING_FILE}


def require(condition, code):
    if not condition:
        raise SystemExit('FAIL: managed_fixture_' + code)


def digest(content):
    return hashlib.sha256(content).hexdigest()


def subscription_hashes(root):
    directory = root / 'subscriptions'
    require(directory.is_dir() and not directory.is_symlink(), 'subscription_directory')
    result = {}
    for path in sorted(directory.rglob('*')):
        require(not path.is_symlink(), 'subscription_symlink')
        if path.is_file():
            result[path.relative_to(directory).as_posix()] = digest(path.read_bytes())
    return result


def beta_data_hashes(root):
    result = {}
    for name in ('settings.json', 'telemetry.sqlite3'):
        path = root / name
        require(path.is_file() and not path.is_symlink(), 'missing_beta_data')
        require(path.stat().st_mode & 0o777 == 0o600, 'beta_data_permissions')
        result[name] = digest(path.read_bytes())
    return result


def create(root, snapshot):
    from hiddify_unifi.connections import OWNER, bundle, read_record, write_record
    from hiddify_unifi.endpoint import new_identity, render
    from hiddify_unifi.engine import config_bytes
    from hiddify_unifi.subscriptions import SubscriptionStore, atomic_write, endpoints_from_config
    from hiddify_unifi import settings, telemetry

    require(not snapshot.exists(), 'snapshot_already_exists')
    require(not any((root / 'managed').iterdir()), 'nonempty_managed_before_fixture')
    parsed = {'outbounds': [{
        'type': 'vless', 'tag': 'Public installer fixture server',
        'server': 'proxy.example.invalid', 'server_port': 443,
        'uuid': '11111111-1111-4111-8111-111111111111',
        'transport': {'type': 'ws', 'path': '/public-installer-fixture'},
    }]}
    source = config_bytes(parsed)
    entries = endpoints_from_config(parsed)
    store = SubscriptionStore(root, fetcher=lambda _: source,
                              parser=lambda _: copy.deepcopy(entries))
    store.add('public-smoke', 'https://example.invalid/public-managed-smoke', 'Saved Beta subscription name')
    saved_settings = settings.snapshot(root)
    settings.update(root, {**saved_settings['settings'], 'failure_threshold': 4, 'failover_cooldown': 90}, saved_settings['revision'])
    telemetry.event(root, None, 'diagnostics', 'Public installation fixture created')
    prepared = render(parsed, entries[0]['id'], 1, new_identity(1))
    legacy = json.loads(prepared['config'])
    del legacy['dns']
    del legacy['route']['default_interface']
    del legacy['route']['default_domain_resolver']
    del legacy['outbounds'][0]['inet4_bind_address']
    del legacy['outbounds'][0]['inet6_bind_address']
    payloads = {
        'identity.json': (json.dumps(prepared['identity'], sort_keys=True) + '\n').encode(),
        'native-client.conf': prepared['native_config'].encode(),
        'core.json': config_bytes(legacy),
    }
    record = {
        'schema': 1, 'owner': OWNER, 'slot': 1, 'generation': 7,
        'connection_id': CONNECTION_ID, 'network_id': NETWORK_ID,
        'name': 'Public installer migration fixture', 'alias': 'public-smoke',
        'endpoint_id': entries[0]['id'], 'endpoint_name': entries[0]['name'],
        'protocol': entries[0]['protocol'], 'health_port': prepared['health_port'],
        'enabled': False, 'state': 'disabled', 'message': '', 'transaction': None,
        'created_at': 1, 'updated_at': 1,
        'files': {name: digest(content) for name, content in payloads.items()},
    }
    directory = root / 'managed/1'
    directory.mkdir(mode=0o700)
    for name, content in payloads.items():
        atomic_write(directory / name, content)
    write_record(root, record)
    bundle(root, read_record(root, 1))
    # Reproduce the original post-reboot conflict on the published baseline:
    # an uncommitted metadata write remains after an abrupt shutdown.
    pending = b'{"interrupted":'
    atomic_write(directory / PENDING_FILE, pending)
    from hiddify_unifi.connections import ConnectionError
    try:
        read_record(root, 1)
    except ConnectionError:
        pass
    else:
        raise SystemExit('FAIL: baseline_did_not_reproduce_ownership_conflict')
    expected = {
        'owner': 'hiddify-unifi-public-installer-proof',
        'record': {key: record[key] for key in (
            'connection_id', 'network_id', 'name', 'alias', 'endpoint_id',
            'endpoint_name', 'protocol', 'enabled', 'state', 'health_port')},
        'generation': record['generation'], 'files': record['files'],
        'pending_sha256': digest(pending),
        'new_core_sha256': digest(prepared['config']),
        'subscriptions': subscription_hashes(root),
        'beta_data': beta_data_hashes(root),
    }
    atomic_write(snapshot, (json.dumps(expected, sort_keys=True) + '\n').encode())
    print('PASS: disabled owned dev.1 fixture prepared with real keys and saved subscription; no native profile created')


def load_expected(snapshot):
    require(snapshot.is_file() and not snapshot.is_symlink(), 'snapshot_missing')
    expected = json.loads(snapshot.read_bytes())
    require(expected.get('owner') == 'hiddify-unifi-public-installer-proof', 'snapshot_owner')
    require(expected['record']['connection_id'] == CONNECTION_ID
            and expected['record']['network_id'] == NETWORK_ID, 'snapshot_identity')
    return expected


def verify(root, expected):
    from hiddify_unifi.connections import bundle, read_record

    managed = root / 'managed'
    require(managed.is_dir() and not managed.is_symlink(), 'managed_directory')
    require(sorted(path.name for path in managed.iterdir()) == ['1'], 'unexpected_connections')
    directory = managed / '1'
    require(directory.is_dir() and not directory.is_symlink(), 'slot_directory')
    require({path.name for path in directory.iterdir()} == BUNDLE_FILES, 'unexpected_bundle_files')
    require(directory.stat().st_mode & 0o777 == 0o700, 'slot_permissions')
    record = read_record(root, 1)
    for key, value in expected['record'].items():
        require(record.get(key) == value, 'record_identity_or_selection_changed')
    require(record['enabled'] is False and record['transaction'] is None, 'fixture_not_disabled')
    require(record['generation'] == expected['generation'] + 1, 'migration_generation')
    bundle(root, record)
    for path in directory.iterdir():
        require(path.is_file() and not path.is_symlink(), 'bundle_file_ownership')
        require(path.stat().st_uid == 0 and path.stat().st_mode & 0o777 == 0o600, 'bundle_permissions')
    for name in ('identity.json', 'native-client.conf'):
        require(digest((directory / name).read_bytes()) == expected['files'][name], 'native_identity_changed')
        require(record['files'][name] == expected['files'][name], 'native_identity_record_changed')
    require(digest((directory / PENDING_FILE).read_bytes()) == expected['pending_sha256'],
            'uncommitted_file_changed')
    core_hash = digest((directory / 'core.json').read_bytes())
    require(core_hash == expected['new_core_sha256'], 'core_not_migrated_to_current_renderer')
    require(core_hash != expected['files']['core.json'], 'core_not_changed')
    require(record['files']['core.json'] == core_hash, 'core_record_digest')
    require(subscription_hashes(root) == expected['subscriptions'], 'subscription_changed')
    require(beta_data_hashes(root) == expected['beta_data'], 'beta_data_changed')
    return directory


def main():
    action, state, expected_path = sys.argv[1:]
    root, snapshot = Path(state), Path(expected_path)
    if action == 'create':
        create(root, snapshot)
        return
    expected = load_expected(snapshot)
    if action == 'persistent':
        require(subscription_hashes(root) == expected['subscriptions'], 'removed_subscription_data')
        require(beta_data_hashes(root) == expected['beta_data'], 'removed_beta_data')
        require(not any((root / 'managed').iterdir()), 'remaining_fixture_after_remove')
        print('PASS: removal preserved subscriptions, Beta settings and Events, and left no synthetic connections')
        return
    directory = verify(root, expected)
    record_hash = digest((directory / 'connection.json').read_bytes())
    if action == 'check':
        from hiddify_unifi.subscriptions import atomic_write

        expected['verified_record_sha256'] = record_hash
        atomic_write(snapshot, (json.dumps(expected, sort_keys=True) + '\n').encode())
        print('PASS: public upgrade recovered the reboot conflict, migrated the legacy Core config, retained the interrupted write, and preserved native identity, subscriptions, settings and Events')
    elif action == 'remove-fixture':
        require(record_hash == expected.get('verified_record_sha256'), 'changed_fixture_before_cleanup')
        # Delete exactly the verified synthetic bundle, never an unknown slot.
        for name in sorted(BUNDLE_FILES):
            (directory / name).unlink()
        directory.rmdir()
        require(not any((root / 'managed').iterdir()), 'unexpected_connections_after_cleanup')
        print('PASS: only the verified synthetic disabled connection was removed before testing product uninstall')
    else:
        raise SystemExit('FAIL: managed_fixture_unknown_action')


try:
    main()
except SystemExit:
    raise
except Exception:
    # Never print generated key material, configuration, or arbitrary errors.
    raise SystemExit('FAIL: managed_fixture_unexpected_error') from None
PY
sudo env PATH="$MOCK_PATH" PYTHONPATH=/opt/hiddify-unifi/lib \
  python3 "$PROOF_DIR/managed-fixture.py" create /data/hiddify-native "$PROOF_DIR/managed-expected.json"

sudo env PATH="$MOCK_PATH" python3 scripts/create_unifi_ui_fixture.py legacy-ui --root / \
  --snapshot "$SNAPSHOT" --version "$BASELINE_VERSION"
touch "$PROOF_DIR/fake-bin/legacy-client-active"
download_bootstrap /tmp/hiddify-install.sh
sudo env PATH="$MOCK_PATH" bash /tmp/hiddify-install.sh
test ! -f "$PROOF_DIR/fake-bin/legacy-client-active"
test ! -f "$PROOF_DIR/fake-bin/unexpected-managed-start"
verify_installed fixture
sudo env PYTHONPATH=/opt/hiddify-unifi/lib \
  python3 "$PROOF_DIR/managed-fixture.py" check /data/hiddify-native "$PROOF_DIR/managed-expected.json"
echo "PASS: the same default public command upgraded an owned installation and stopped its diagnostic proxy"

sudo env PYTHONPATH=/opt/hiddify-unifi/lib \
  python3 "$PROOF_DIR/managed-fixture.py" remove-fixture /data/hiddify-native "$PROOF_DIR/managed-expected.json"
download_bootstrap /tmp/hiddify-install.sh
sudo env PATH="$MOCK_PATH" bash /tmp/hiddify-install.sh --remove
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
sudo python3 "$PROOF_DIR/managed-fixture.py" persistent /data/hiddify-native "$PROOF_DIR/managed-expected.json"
echo "PASS: explicit public removal restored exact stock JavaScript, portal and nginx; persistent data directory remains"

# Download separately before the negative check: a failed HTTP request must
# not be mistaken for the bootstrap correctly refusing a partial installation.
download_bootstrap "$PROOF_DIR/partial-bootstrap.sh"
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
