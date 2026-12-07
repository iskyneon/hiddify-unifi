# Development and safety

Status: 0.1.0 pre-alpha. The project is **not a functional UniFi VPN client** yet.
No install script is provided because the data path and compatibility are not verified.

## Offline Python tests

On a development machine with Python >= 3.10:

    python3 -m pip install -e .
    python3 -m unittest discover -s tests -v
    hiddify-unifi --home /tmp/hiddify-dev doctor

Use the Hiddify Core CLI binary (v6.0.0 currently) for actual parsing:

    hiddify-unifi --home /tmp/hiddify-dev --core /path/to/hiddify-core subscription add demo --url-file /path/to/secret-url.txt
    hiddify-unifi --home /tmp/hiddify-dev subscription list
    hiddify-unifi --home /tmp/hiddify-dev subscription show demo
    hiddify-unifi --home /tmp/hiddify-dev --core /path/to/HiddifyCli subscription refresh demo

Do not paste credential-bearing subscription URLs in shell commands or logs.
The URL file should have mode 0600. Neither URL nor parsed proxy credentials
are returned by list/show. Raw subscription content remains in private storage.

## Network namespace prototype

Read-only preview:

    hiddify-unifi namespace plan
    hiddify-unifi namespace status

On a disposable Linux test gateway only, root can opt in to an isolated
namespace with no WAN connectivity and blocked IPv4/IPv6 default routes:

    hiddify-unifi namespace prepare --confirm-experimental

To remove the owned namespace when it contains no running processes:

    hiddify-unifi namespace remove --confirm-experimental

Namespace name is fixed to hidunifi and cannot overwrite the awgm namespace
managed by Amnezia UniFi. The implementation refuses to modify an existing
namespace or delete a namespace it cannot prove it owns.

**Do not run upstream Hiddify Router Mode in the host network namespace.**
Its nftables rules would compete with UniFi-managed firewall and routing.
There is no veth, core process or native PBR binding in this prototype.

## ARM64 engine artifact

GitHub Actions > ARM64 Hiddify Core Bundle packages the **official released
binary**, not a locally compiled version. The pinned release is
hiddify/hiddify-core v6.0.0 with SHA-256
fa16d615468e15fff7b2e1da12b6c1d29864a0149e9ffd30a36bd08fdcc35cb5.
The script refuses a checksum mismatch or unexpected architecture. A second
job executes the binary on an actual Linux ARM64 GitHub runner. Bundles are
CI test artifacts, not installation packages. The upstream license is included.

The official linux-arm64 release contains a standalone hiddify-core executable.
Its companion libcronet.so, when present, is preserved beside the executable.
Runtime library requirements still need target hardware verification.

## Next engineering milestones

1. Verify core binary and required libraries on a disposable UDM Pro environment.
2. Build an isolated, explicit LAN-to-TUN dataplane without recursive routing.
3. Prove DNS/UDP/MTU and IPv6 fail-closed behavior with integration tests.
4. Bind an owned native UniFi VPN client profile without changing other VPN slots.
5. Compose UI patches with existing Amnezia UniFi assets instead of overwriting them.
6. Only then add a production installer, rollback and release packaging.
