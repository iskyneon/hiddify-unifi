"""Stage Hiddify's native UniFi module in its private product storage.

Native UI synchronization then embeds it using Hiddify's own adapter, or an
already installed shared UI owner when another product manages those assets.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

from .subscriptions import atomic_write

HOME = Path("/data/hiddify-native")
MAX_BYTES = 160000
REQUIRED_HEADER = b'"use strict";\ni.d(t,{A:()=>Panel});'


class NativeUIError(ValueError):
    pass


def source_payload(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise NativeUIError("Native UniFi module source is unavailable")
    raw = path.read_bytes()
    if not raw.startswith(REQUIRED_HEADER) or not 1 <= len(raw) <= MAX_BYTES:
        raise NativeUIError("Native UniFi module has an unexpected format")
    try:
        raw.decode("utf-8")
    except UnicodeError as exc:
        raise NativeUIError("Native UniFi module encoding is invalid") from exc
    if b"const React=i(602086)" not in raw:
        raise NativeUIError("Native UniFi React module contract is unsupported")
    return raw


def stage(root: Path, source: Path) -> dict:
    raw = source_payload(source)
    dest = root / "ui"
    if root.is_symlink() or dest.is_symlink():
        raise NativeUIError("Unknown native UI ownership")
    dest.mkdir(parents=True, mode=0o700, exist_ok=True)
    dest.chmod(0o700)
    target = dest / "native-panel.js"
    manifest = dest / "native-panel.json"
    if target.is_symlink() or manifest.is_symlink():
        raise NativeUIError("Unrecognized native UI files")
    digest = hashlib.sha256(raw).hexdigest()
    atomic_write(target, raw)
    meta = {"schema": 1, "name": "iskyneon/hiddify-unifi", "sha256": digest}
    atomic_write(manifest, (json.dumps(meta, sort_keys=True) + "\n").encode())
    return {"staged": True, "module_sha256": digest,
            "integration": "Native UI synchronization required"}


def unstage(root: Path) -> bool:
    dest = root / "ui"
    panel = dest / "native-panel.js"
    manifest = dest / "native-panel.json"
    if not panel.exists() and not manifest.exists():
        return False
    if panel.is_symlink() or manifest.is_symlink() or not panel.is_file() or not manifest.is_file():
        raise NativeUIError("Unrecognized native integration files")
    raw = source_payload(panel)
    try:
        meta = json.loads(manifest.read_text())
    except (ValueError, UnicodeError) as exc:
        raise NativeUIError("Native UI marker is unreadable") from exc
    if (meta != {"schema": 1, "name": "iskyneon/hiddify-unifi",
                  "sha256": hashlib.sha256(raw).hexdigest()}):
        raise NativeUIError("Native integration was modified; refusing removal")
    manifest.unlink()
    panel.unlink()
    try:
        dest.rmdir()
    except OSError:
        pass
    return True


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("--stage", "--unstage"):
        raise SystemExit("Usage: python -m hiddify_unifi.native_ui --stage FILE | --unstage ROOT")
    try:
        if sys.argv[1] == "--stage":
            result = stage(HOME, Path(sys.argv[2]))
            print("Validated Hiddify native UniFi module staged.")
        else:
            unstage(Path(sys.argv[2]))
            print("Hiddify native UI registration removed.")
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc))


if __name__ == "__main__":
    main()

