"""Refresh the native Hiddify interface, with optional shared UI ownership.

Hiddify owns its native UI when installed alone. If AmneziaWG already owns the
vendor assets, update its optional Hiddify module through that installed
compositor. Neither path requires a tunnel restart.
"""
from __future__ import annotations

from contextlib import contextmanager
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from .native_ui import source_payload
from .subscriptions import atomic_write

HIDDIFY_ROOT = Path("/data/hiddify-native")
AWG_ROOT = Path("/data/awg-native")
NGINX = Path("/data/unifi-core/config/http/shared-runnable-network.conf")
PORTAL = "/usr/share/unifi-core/app/node_modules/@ubnt/unifi-portal/dist/local/index.html"
OWNER = "hiddify-unifi-native-ui-sync"
REQUIRED = ("ui_adapter.py", "prepare_install.py", "maintain.py", "recovery.py",
            "compatibility.py", "portal_compatibility.py", "manifest.json")
SOURCES = frozenset({"settings.js", "vpn-layout.js", "vpn-client.js",
                     "frontend.js", "portal-index.html"})
UI_FILES = tuple(sorted(SOURCES)) + ("manifest.json", "ui-build.json", "route.conf",
                                    "cache-loader.js", "asset-revision",
                                    "backup", "ui-history", "recovery")


class SyncError(ValueError):
    pass


def _digest(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise SyncError("A native UI asset is missing or symlinked")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json(path: Path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 262144:
        raise SyncError("Native UI metadata is missing or invalid")
    return json.loads(path.read_text(encoding="utf-8"))


def _staged(root: Path) -> str | None:
    panel, manifest = root / "ui/native-panel.js", root / "ui/native-panel.json"
    if not any(p.exists() or p.is_symlink() for p in (panel, manifest)):
        return None
    raw = source_payload(panel)
    digest = hashlib.sha256(raw).hexdigest()
    if _json(manifest) != {"schema": 1, "name": "iskyneon/hiddify-unifi", "sha256": digest}:
        raise SyncError("Staged Hiddify native module integrity check failed")
    return digest


def _assets(manifest, root: Path, filesystem: Path) -> list[tuple[str, Path, Path]]:
    if not isinstance(manifest, list) or not manifest:
        raise SyncError("Installed AWG UI manifest is invalid")
    result, seen = [], set()
    for item in manifest:
        if not isinstance(item, dict):
            raise SyncError("Installed AWG UI manifest is invalid")
        source, target = item.get("source"), item.get("target")
        if source not in SOURCES or source in seen or not isinstance(target, str):
            raise SyncError("Installed AWG compositor has an unsupported asset contract")
        valid = target == PORTAL if source == "portal-index.html" else bool(re.fullmatch(
            r"/usr/lib/unifi/webapps/ROOT/app-unifi/react/js/[A-Za-z0-9_.-]+\.js", target))
        if not valid:
            raise SyncError("Installed AWG compositor has an unsupported asset path")
        seen.add(source)
        result.append((source, root / source, filesystem / target.lstrip("/")))
    if "settings.js" not in seen:
        raise SyncError("Installed AWG UI manifest does not contain settings.js")
    return result


def status(hiddify_root: Path = HIDDIFY_ROOT, awg_root: Path = AWG_ROOT,
           *, filesystem: Path = Path("/")) -> dict:
    """Read-only proof of current staged, embedded and served module versions."""
    root, awg, filesystem = Path(hiddify_root), Path(awg_root), Path(filesystem)
    if not awg.exists() and not awg.is_symlink():
        from .native_ui_standalone import status as independent_status
        return independent_status(root, filesystem=filesystem)
    result = {"state": "unverified", "staged": False,
              "embedded_current": False, "served_current": False,
              "compositor": "shared-awg"}
    try:
        desired = _staged(root)
        result["staged"] = desired is not None
        if awg.is_symlink() or not awg.is_dir() or any(
                not (awg / name).is_file() or (awg / name).is_symlink() for name in REQUIRED):
            raise SyncError("Installed AmneziaWG native compositor is incomplete")
        assets = _assets(_json(awg / "manifest.json"), awg, filesystem)
        marker = root / "ui/native-sync.json"
        if not marker.exists() and not marker.is_symlink():
            return {**result, "message": "The staged module has not been verified in the served UniFi interface."}
        proof = _json(marker)
        if not isinstance(proof, dict) or proof.get("schema") != 1 or proof.get("owner") != OWNER:
            raise SyncError("Hiddify native UI synchronization marker is invalid")
        if proof.get("module_sha256") != desired or proof.get("manifest_sha256") != _digest(awg / "manifest.json"):
            return {**result, "state": "stale", "message": "The native interface needs to be recomposed."}
        expected = proof.get("assets")
        if not isinstance(expected, dict) or set(expected) != {name for name, _, _ in assets}:
            raise SyncError("Hiddify native UI synchronization marker is incomplete")
        result["embedded_current"] = all(_digest(local) == expected[name] for name, local, _ in assets)
        result["served_current"] = all(_digest(target) == expected[name] for name, _, target in assets)
        ready = result["embedded_current"] and result["served_current"]
        return {**result, "state": ("current" if desired else "detached") if ready else "stale",
                "message": ("Native Hiddify interface is current." if desired else "Native Hiddify interface is removed.")
                if ready else "Generated and served UniFi interface files differ."}
    except (OSError, ValueError, KeyError, TypeError):
        return {**result, "state": "incomplete", "message": "Native UI files or ownership metadata require review."}


@contextmanager
def _locks(root: Path, timeout: float):
    descriptors = []
    deadline = time.monotonic() + timeout
    try:
        for name in ("awg-native-recovery.lock", "awg-native-ui.lock"):
            descriptor = os.open(root / name, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
            descriptors.append(descriptor)
            while True:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise SyncError("AmneziaWG UI update is busy; retry after its current operation completes")
                    time.sleep(0.05)
        yield
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


_COMPOSITOR = r'''
import contextlib, io, json, pathlib, sys
root = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(root))
try:
    import ui_adapter, prepare_install, maintain, recovery
    if not callable(getattr(ui_adapter, "hiddify_module", None)):
        raise ValueError("Installed AmneziaWG compositor does not support the Hiddify extension")
    with contextlib.redirect_stdout(io.StringIO()):
        if sys.argv[2] == "check":
            manifest = prepare_install.prepare(root, root, check_only=True)
        else:
            manifest = prepare_install.prepare(root, root)
            maintain.maintain(root)
            recovery.register()
    print(json.dumps({"ok": True, "manifest": manifest}))
except Exception as error:
    print(json.dumps({"ok": False, "error": str(error)[:300]}))
    raise SystemExit(1)
'''


def _compositor(operation: str, root: Path) -> list:
    try:
        process = subprocess.Popen([sys.executable, "-I", "-B", "-c", _COMPOSITOR, str(root), operation],
                                   cwd="/", stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, start_new_session=True)
        try:
            output, _ = process.communicate(timeout=45)
        except subprocess.TimeoutExpired:
            # A timed-out nginx/helper child must not continue writing after
            # the parent restores files and releases the shared locks.
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise
        response = json.loads(output)
        if not isinstance(response, dict):
            raise ValueError("Invalid compositor result")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise SyncError("Installed AmneziaWG compositor " + operation + " did not complete") from exc
    if process.returncode or response.get("ok") is not True:
        detail = response.get("error", "unknown compositor failure")
        raise SyncError("Installed AmneziaWG compositor " + operation + " failed: " + str(detail)[:300])
    return response["manifest"]


def _reload_nginx():
    subprocess.run(["nginx", "-t"], capture_output=True, check=True, timeout=15)
    subprocess.run(["systemctl", "reload", "nginx"], capture_output=True, check=True, timeout=15)


class _Snapshot:
    def __init__(self, paths: list[Path], folder: Path):
        self.entries = []
        for index, path in enumerate(dict.fromkeys(paths)):
            if path.is_symlink():
                raise SyncError("Cannot snapshot a symlinked native UI asset")
            backup = folder / str(index)
            kind = "directory" if path.is_dir() else "file" if path.is_file() else "absent"
            if kind == "directory":
                shutil.copytree(path, backup, symlinks=True)
            elif kind == "file":
                shutil.copy2(path, backup)
            elif path.exists():
                raise SyncError("Cannot snapshot an unexpected native UI asset type")
            self.entries.append((path, backup, kind))

    def restore(self):
        for path, backup, kind in self.entries:
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)
            if kind == "directory":
                shutil.copytree(backup, path, symlinks=True)
            elif kind == "file":
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup, path)


def sync(hiddify_root: Path = HIDDIFY_ROOT, awg_root: Path = AWG_ROOT, *,
         filesystem: Path = Path("/"), lock_root: Path = Path("/run"),
         lock_timeout: float = 10, compositor=None, reload_nginx=None) -> dict:
    """Compose staged addition/update/removal transactionally using AWG's code."""
    root, awg, filesystem = Path(hiddify_root), Path(awg_root), Path(filesystem)
    if os.geteuid() != 0:
        raise SyncError("Native UI synchronization requires root on the UniFi gateway")
    if not awg.exists() and not awg.is_symlink():
        from .native_ui_standalone import sync as independent_sync
        return independent_sync(root, filesystem=filesystem, lock_root=lock_root,
                                lock_timeout=lock_timeout, reload_nginx=reload_nginx)
    compositor, reload_nginx = compositor or _compositor, reload_nginx or _reload_nginx
    with _locks(Path(lock_root), lock_timeout):
        before = status(root, awg, filesystem=filesystem)
        if before["state"] in ("current", "detached"):
            return {**before, "changed": False}
        if awg.is_symlink() or not awg.is_dir() or any(
                not (awg / name).is_file() or (awg / name).is_symlink() for name in REQUIRED):
            raise SyncError("Installed AmneziaWG compositor is incomplete; restore its installation before updating the native UI")
        desired = _staged(root)
        previous = _assets(_json(awg / "manifest.json"), awg, filesystem)
        planned = _assets(compositor("check", awg), awg, filesystem)
        nginx = filesystem / str(NGINX).lstrip("/")
        nginx_before = nginx.read_bytes()
        marker = root / "ui/native-sync.json"
        paths = [awg / name for name in UI_FILES] + [target for _, _, target in previous + planned] + [nginx, marker]
        temporary = Path(tempfile.mkdtemp(prefix="hiddify-native-ui-"))
        keep_backup = False
        try:
            snapshot = _Snapshot(paths, temporary)
            try:
                compositor("sync", awg)
                if _staged(root) != desired:
                    raise SyncError("Staged Hiddify module changed during native UI synchronization")
                assets = _assets(_json(awg / "manifest.json"), awg, filesystem)
                hashes = {name: _digest(local) for name, local, _ in assets}
                if any(_digest(target) != hashes[name] for name, _, target in assets):
                    raise SyncError("AWG compositor did not publish the generated interface")
                proof = {"schema": 1, "owner": OWNER, "module_sha256": desired,
                         "manifest_sha256": _digest(awg / "manifest.json"), "assets": hashes}
                marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                atomic_write(marker, (json.dumps(proof, sort_keys=True) + "\n").encode())
                verified = status(root, awg, filesystem=filesystem)
                if verified["state"] != ("current" if desired else "detached"):
                    raise SyncError("Native UI verification failed after synchronization")
            except Exception as error:
                try:
                    nginx_changed = not nginx.is_file() or nginx.read_bytes() != nginx_before
                    snapshot.restore()
                    if nginx_changed:
                        reload_nginx()
                except Exception as restore_error:
                    keep_backup = True
                    raise SyncError("Native UI refresh and restoration did not finish; private backup retained at " + str(temporary)) from restore_error
                raise SyncError(str(error) + "; previous native UI and recovery files restored") from error
        finally:
            if not keep_backup:
                shutil.rmtree(temporary)
        return {**verified, "changed": True}


def main():
    parser = argparse.ArgumentParser(description="Synchronize Hiddify's native UniFi interface")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--status", action="store_true", help="Read-only verification of the served interface")
    action.add_argument("--sync", action="store_true", help="Refresh native UI after module staging/removal")
    args = parser.parse_args()
    try:
        result = status() if args.status else sync()
        print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError) as error:
        raise SystemExit(str(error))


if __name__ == "__main__":
    main()
