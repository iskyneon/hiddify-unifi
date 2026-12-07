#!/usr/bin/env bash
# Hiddify UniFi: one-command READ-ONLY preview installer.
# Never installs a production VPN, changes PBR or modifies vendor JS.
# Public source: https://github.com/iskyneon/hiddify-unifi
set -Eeuo pipefail
umask 077

REPO="iskyneon/hiddify-unifi"
BRANCH="main"
MODE="${1:---install-test}"

usage() {
    cat <<'HELP'
Hiddify UniFi - functional test client and web UI
Usage:
  bash install.sh                        Install functional test client + web UI
  bash install.sh --install-test         Functional Core + web UI, no gateway PBR
  bash install.sh --remove-test          Remove test client + UI, keep subscriptions
  bash install.sh --upgrade-core         Replace only stopped Core with our source-built Release
  bash install.sh --install-readonly     Old read-only preview only
  bash install.sh --check                Run tests without installation
  bash install.sh --status               Inspect installed preview
  bash install.sh --remove-readonly      Remove preview, preserving data

Test client connects through localhost SOCKS5. Native LAN PBR is not enabled.
HELP
}
if [[ "$#" -gt 1 ]]; then
    usage >&2
    exit 2
fi
case "$MODE" in
    --install-test|--remove-test|--upgrade-core|--install-readonly|--check|--status|--remove-readonly) ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
esac
if [[ "$MODE" == --install-readonly || "$MODE" == --remove-readonly ||
      "$MODE" == --install-test || "$MODE" == --remove-test || "$MODE" == --upgrade-core ]]; then
    if [[ "$(id -u)" != 0 ]]; then
        echo "This operation must run as root on the UniFi gateway." >&2
        exit 1
    fi
fi

for bin in curl tar mktemp bash; do
    command -v "$bin" >/dev/null || {
        echo "Required tool missing: $bin" >&2
        exit 1
    }
done

WORK="$(mktemp -d /tmp/hiddify-unifi-bootstrap.XXXXXX)"
cleanup() { rm -rf -- "$WORK"; }
trap cleanup EXIT
mkdir -p "$WORK/source"

# GitHub serves a repository snapshot over TLS. Archive extraction happens
# inside a private temporary directory, never in the current directory.
# A moving 'main' is intentional for the development preview; published
# releases will use a pinned version and checksum.
echo "Hiddify UniFi: fetching public $REPO ($BRANCH)"
curl --fail --silent --show-error --location \
    --retry 2 --connect-timeout 12 --max-time 120 \
    "https://codeload.github.com/$REPO/tar.gz/refs/heads/$BRANCH" \
    --output "$WORK/repo.tar.gz"

tar -tzf "$WORK/repo.tar.gz" >/dev/null || {
    echo "GitHub source archive is corrupt" >&2; exit 1;
}
tar -xzf "$WORK/repo.tar.gz" -C "$WORK/source" --strip-components=1

# Strictly require the expected source tree and locally owned installer.
for path in \
    deploy/preview.sh \
    deploy/test-client.sh \
    deploy/upgrade-core.sh \
    deploy/hiddify-unifi-nginx.conf \
    deploy/hiddify-unifi-panel.service \
    src/hiddify_unifi/web_panel.py \
    src/hiddify_unifi/panel_routes.py \
    web/index.html \
    web/app.js \
    web/styles.css; do
    if [[ ! -f "$WORK/source/$path" || -L "$WORK/source/$path" ]]; then
        echo "Downloaded source has missing or unsafe file: $path" >&2
        exit 1
    fi
done

printf 'Mode: %s\n' "$MODE"
# The source installer validates UniFi host prerequisites before touching
# nginx or systemd, and leaves AmneziaWG and native VPN/PBR objects alone.
if [[ "$MODE" == --install-test ]]; then
    bash "$WORK/source/deploy/test-client.sh" --install
elif [[ "$MODE" == --remove-test ]]; then
    bash "$WORK/source/deploy/test-client.sh" --remove
elif [[ "$MODE" == --upgrade-core ]]; then
    bash "$WORK/source/deploy/upgrade-core.sh"
elif [[ "$MODE" == --status ]]; then
    bash "$WORK/source/deploy/test-client.sh" --status
else
    bash "$WORK/source/deploy/preview.sh" "$MODE"
fi
