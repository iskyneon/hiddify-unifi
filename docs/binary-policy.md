# Binary build and distribution policy

**Non-negotiable:** UniFi gateways never compile source code.

## Source and build

- Binary: `hiddify-core`, Hiddify Core `v6.0.0`
- Canonical upstream source: `hiddify/hiddify-core`
- Pinned source commit:
  `e2975bc3daf6a7571623637deebd9beb54fcfaba`
- Build workflow: `.github/workflows/build-core-arm64.yml`
- Runner: `ubuntu-24.04-arm` (native ARM64, not UDM Pro)
- Go toolchain: from pinned source's `go.mod` (Go 1.27.3+)
- Target: `linux/arm64`
- Binary variant: `CGO_ENABLED=0`, `NAIVE=0`,
  upstream CLI build tags + `with_purego`
- Purpose: VLESS/WebSocket, XHTTP, HTTP test client; Naive (cronet) is
  intentionally disabled for this first source-built variant.

## Binary artifacts

The binary should be published to the **Releases of our own repository**
(never fetched from upstream by the installed client). The release contains:

- `hiddify-unifi-core-v6.0.0-linux-arm64.tar.gz`
- `SHA256SUMS`
- Inside the archive: executable, license, source SHA / build provenance,
  and checksum of the executable.

GitHub Actions also retains the build as a temporary artifact.
Release assets are preferable to committing large binaries directly to Git.
The release workflow refuses to replace an already published build tag.

Build `core-v6.0.0-arm64-b1` was compiled, tested and published:
https://github.com/iskyneon/hiddify-unifi/releases/tag/core-v6.0.0-arm64-b1

The release archive checksum is committed to
`src/bin/versions.json`:
`ec9ee7e7e480f7f07a2a3899f8893527d481aceba996f232b151b4f8653da200`.
The installer verifies the committed SHA-256, release SHA256SUMS,
internal executable SHA256SUMS and exact source commit before installation.

## UniFi device policy

On the gateway an installer may only:

- Download a precompiled release archive from this repository
- Verify its SHA256 and provenance against metadata committed here
- Extract the executable into an owned path
- Install a systemd unit and our separate UI assets
- Start the executable only after explicit user action

No `go build`, `go install`, `make`, `gcc`, Go toolchain bootstrap,
source tree checkout or compilation of a native executable occurs on UniFi.

The Python code is distributed as source scripts without building wheels
or native extensions. A syntax/preflight check may generate transient
Python bytecode but does not build the Core binary.

## Existing gateway installation

Earlier experimental installer revisions downloaded a **verified official
upstream precompiled executable** to the UniFi gateway. That was a binary
download, not compilation. Those installations are not silently upgraded
by this workflow. A versioned, reversible replacement is required for
migration to the source-built release.

Native gateway PBR is still unimplemented in the installed local-proxy
test client; binary provenance alone does not make it production-ready.
