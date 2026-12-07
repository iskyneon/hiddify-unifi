#!/usr/bin/env bash
# Package the pinned official upstream ARM64 build; NO installation on a gateway.
set -Eeuo pipefail

VERSION="v6.0.0"
ARCHIVE="hiddify-core-linux-arm64.tar.gz"
EXPECTED_SHA256="fa16d615468e15fff7b2e1da12b6c1d29864a0149e9ffd30a36bd08fdcc35cb5"
URL="https://github.com/hiddify/hiddify-core/releases/download/$VERSION/$ARCHIVE"
OUTPUT="$1"
mkdir -p "$OUTPUT"
OUTPUT="$(cd "$OUTPUT" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

curl --fail --location --silent --show-error --retry 3 \
    --output "$TMP/$ARCHIVE" "$URL"
printf '%s  %s\n' "$EXPECTED_SHA256" "$TMP/$ARCHIVE" | sha256sum --check --status
echo "Upstream release SHA-256 verified: $VERSION / linux-arm64"

mkdir -p "$TMP/unpacked" "$TMP/bundle/bin/lib"
tar -xzf "$TMP/$ARCHIVE" -C "$TMP/unpacked"

CORE_BIN="$(find "$TMP/unpacked" -type f -name hiddify-core -print -quit)"
if [[ -z "$CORE_BIN" ]]; then
    echo "Expected standalone hiddify-core was not found in upstream archive" >&2
    tar -tzf "$TMP/$ARCHIVE" | sed -n '1,30p'
    exit 1
fi

if ! readelf -h "$CORE_BIN" | grep -Eq 'Machine:.*AArch64'; then
    echo "Downloaded binary is not ARM64 / AArch64" >&2
    exit 1
fi

install -m 0755 "$CORE_BIN" "$TMP/bundle/bin/hiddify-core"
COMPANION="$(dirname "$CORE_BIN")/libcronet.so"
if [[ -f "$COMPANION" ]]; then
    install -m 0644 "$COMPANION" "$TMP/bundle/bin/libcronet.so"
fi
curl --fail --location --silent --show-error --retry 3 \
    --output "$TMP/bundle/LICENSE-HIDDIFY-CORE.md" \
    "https://raw.githubusercontent.com/hiddify/hiddify-core/v6.0.0/LICENSE.md"
grep -q "GNU GENERAL PUBLIC LICENSE" "$TMP/bundle/LICENSE-HIDDIFY-CORE.md"
cat > "$TMP/bundle/NOT-INSTALLABLE.txt" <<'NOTICE'
Experimental Hiddify UniFi test artifact.
Upstream version v6.0.0 verified against release SHA-256.
Do not install on production gateways. This bundle has not passed
UniFi dataplane, fail-closed routing, OS compatibility or PBR tests.
NOTICE
(
  cd "$TMP/bundle"
  find bin -type f -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
)
tar -C "$TMP/bundle" -czf "$OUTPUT/hiddify-unifi-core-$VERSION-linux-arm64.tar.gz" .
echo "Created: $OUTPUT/hiddify-unifi-core-$VERSION-linux-arm64.tar.gz"

