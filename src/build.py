"""Build the all-in-one Hiddify UniFi .run release, like amnezia-unifi.

No compilation is performed by this script: it packages the ARM64 executable
already compiled and committed in src/bin by GitHub Actions. No network use.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile

VERSION = "0.1.0-alpha.6-dev.3"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist"
BINARY = ROOT / "src/bin/hiddify-core"
METADATA = ROOT / "src/bin/versions.json"
LOADER = ROOT / "scripts/product_loader.sh.in"
BUNDLE = f"hiddify-unifi-v{VERSION}.run"


def verify_binary():
    meta = json.loads(METADATA.read_text())
    core = meta["components"]["hiddify-core"]
    assert meta.get("schema") == 1
    assert core.get("binary_sha256") == hashlib.sha256(BINARY.read_bytes()).hexdigest()
    assert core.get("source_commit") == "e2975bc3daf6a7571623637deebd9beb54fcfaba"
    assert core.get("built_in") == "iskyneon/hiddify-unifi GitHub Actions"
    assert BINARY.stat().st_mode & 0o111, "ARM64 executable must be mode 0755"


def tar_payload() -> bytes:
    output = io.BytesIO()
    # Only runtime app components: never ship the unit-test suite,
    # build tools or GitHub Actions files onto the customer's gateway.
    paths = [
        ROOT / "src/hiddify_unifi", ROOT / "src/bin",
        ROOT / "deploy", ROOT / "web",
    ]
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for path in paths:
            archive.add(
                path, arcname=str(Path("package") / path.relative_to(ROOT)),
                filter=lambda item: None if "__pycache__" in Path(item.name).parts
                or item.name.endswith(".pyc") else item,
            )
    return output.getvalue()


def build():
    subprocess.run([sys.executable, str(ROOT / "scripts/sync_policy_core.py"), "--check"], check=True)
    verify_binary()
    OUT.mkdir(exist_ok=True)
    data = tar_payload()
    template = LOADER.read_text()
    digest = hashlib.sha256(data).hexdigest()
    header = template.replace("@@PAYLOAD_SHA256@@", digest)
    # First payload byte begins on the next line, after the last header newline.
    start = header.count("\n") + 1
    header = header.replace("@@PAYLOAD_START@@", str(start))
    assert header.endswith("\n")
    release = OUT / BUNDLE
    release.write_bytes(header.encode() + data)
    release.chmod(0o755)
    (OUT / f"hiddify-unifi-v{VERSION}.sha256").write_text(
        f"{hashlib.sha256(release.read_bytes()).hexdigest()}  {release.name}\n"
    )
    print(f"Built {release.name} ({release.stat().st_size} bytes)")


if __name__ == "__main__":
    build()

