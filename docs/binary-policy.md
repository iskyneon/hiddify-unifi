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

The ARM64 binary now lives in **`src/bin/hiddify-core` in Git**, and
**one complete application release** is published as
[Hiddify UniFi v0.1.0-alpha.2](https://github.com/iskyneon/hiddify-unifi/releases/tag/v0.1.0-alpha.2).
The product release contains:

- `hiddify-unifi-v0.1.0-alpha.2.run` — the complete self-extracting product
- `hiddify-unifi-v0.1.0-alpha.2.sha256`
- `versions.json`
- Inside the `.run`: Core binary, license, Python backend, frontend and
  systemd units. The Core digest is verified against `src/bin/versions.json`.

GitHub Actions compiles the pinned upstream source, commits its binary and
manifest under `src/bin`, tests the full standalone installer in an ARM64
UniFi mock and publishes a complete product `.run`.
The release workflow refuses to replace an already published version tag.

The v0.1.0-alpha.2 product release is the installable distribution.
The former `core-v6.0.0-arm64-b1` release is historical build evidence,
not a separate runtime download. The installer verifies the product .run
checksum, and embedded Core identity is checked against the Git-committed
`src/bin/versions.json` before installation.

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
