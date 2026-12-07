"""Own the native Hiddify tab when no optional compositor is installed.

Plans come from the structural adapter.  Original files, generated files and
their identities stay in Hiddify's directory; vendor files are changed only
after the complete plan and a rollback snapshot have been prepared.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from . import native_ui_adapter as adapter
from .native_ui import source_payload
from .subscriptions import atomic_write

HIDDIFY_ROOT = Path("/data/hiddify-native")
NGINX = Path("/data/unifi-core/config/http/shared-runnable-network.conf")
PUBLIC_LOADER = Path("/usr/share/hiddify-unifi-panel/cache-loader.js")
OWNER = "hiddify-unifi-native-ui"
BEGIN = "# HIDDIFY-UI-BEGIN"
END = "# HIDDIFY-UI-END"
BLOCK = re.compile(r"(?:\n)?# HIDDIFY-UI-BEGIN\n.*?# HIDDIFY-UI-END\n?", re.S)
SOURCES = frozenset({"settings.js", "vpn-layout.js", "portal-index.html"})
SHA = re.compile(r"[a-f0-9]{64}\Z")


class StandaloneUIError(ValueError):
    """An actionable failure without a successful native installation claim."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise StandaloneUIError("Native UI file is missing or symlinked: " + path.name)
    return path.read_bytes()


def _json(path: Path):
    raw = _read(path)
    if len(raw) > 262144:
        raise StandaloneUIError("Native UI ownership metadata is too large")
    return json.loads(raw)


def _module(root: Path) -> bytes | None:
    panel, marker = root / "ui/native-panel.js", root / "ui/native-panel.json"
    if not any(path.exists() or path.is_symlink() for path in (panel, marker)):
        return None
    raw = source_payload(panel)
    if _json(marker) != {"schema": 1, "name": "iskyneon/hiddify-unifi", "sha256": _sha(raw)}:
        raise StandaloneUIError("Staged Hiddify native module integrity check failed")
    return raw


def _assets(manifest, filesystem: Path) -> list[tuple[dict, Path]]:
    if not isinstance(manifest, list) or not manifest:
        raise StandaloneUIError("Owned native UI manifest is invalid")
    result, sources, targets = [], set(), set()
    for item in manifest:
        if not isinstance(item, dict):
            raise StandaloneUIError("Owned native UI asset is invalid")
        source, target = item.get("source"), item.get("target")
        if not isinstance(source, str) or source not in SOURCES or source in sources:
            raise StandaloneUIError("Owned native UI source is unsupported or duplicated")
        valid = target == adapter.PORTAL if source == "portal-index.html" else (
            isinstance(target, str) and re.fullmatch(
                re.escape(adapter.BASE) + r"/react/js/[A-Za-z0-9_.-]+\.js", target))
        allowed = item.get("allowed")
        if (not valid or target in targets or not isinstance(item.get("original"), str)
                or not SHA.fullmatch(item["original"]) or not isinstance(allowed, list)
                or not allowed or len(allowed) > 4
                or any(not isinstance(value, str) or not SHA.fullmatch(value) for value in allowed)
                or item["original"] not in allowed):
            raise StandaloneUIError("Owned native UI target or checksum is invalid")
        sources.add(source)
        targets.add(target)
        result.append((item, filesystem / target.lstrip("/")))
    if not {"settings.js", "portal-index.html"} <= sources:
        raise StandaloneUIError("Owned native UI manifest is incomplete")
    return result


def _installation(owned: Path, filesystem: Path):
    if owned.is_symlink() or (owned.exists() and not owned.is_dir()):
        raise StandaloneUIError("Native UI ownership directory is invalid")
    if not owned.exists() or not any(owned.iterdir()):
        return None
    manifest_raw = _read(owned / "manifest.json")
    manifest = json.loads(manifest_raw)
    assets = _assets(manifest, filesystem)
    build = _json(owned / "ui-build.json")
    names = {item["source"] for item, _ in assets}
    expected = names | {"manifest.json", "ui-build.json", "route.conf", "cache-loader.js", "backup"}
    backup = owned / "backup"
    if (any(path.name not in expected or path.is_symlink() for path in owned.iterdir())
            or backup.is_symlink() or not backup.is_dir()
            or any(path.name not in names or path.is_symlink() or not path.is_file() for path in backup.iterdir())):
        raise StandaloneUIError("Unrecognized files in the native UI ownership directory")
    if (not isinstance(build, dict) or build.get("schema") != 1 or build.get("owner") != OWNER
            or build.get("manifest_sha256") != _sha(manifest_raw)
            or not isinstance(build.get("module_sha256"), str)
            or not SHA.fullmatch(build["module_sha256"])
            or not isinstance(build.get("context"), dict)
            or not isinstance(build.get("assets"), dict) or set(build["assets"]) != names
            or any(build["assets"][item["source"]] not in item["allowed"] for item, _ in assets)
            or any(not isinstance(build.get(name), str) or not SHA.fullmatch(build[name])
                   for name in ("route_sha256", "loader_sha256"))):
        raise StandaloneUIError("Native UI ownership proof is invalid")
    return manifest, assets, build


def _block(content: str) -> str | None:
    if content.count(BEGIN) != content.count(END) or content.count(BEGIN) > 1:
        raise StandaloneUIError("Hiddify native UI nginx markers are corrupted")
    match = BLOCK.search(content)
    if content.count(BEGIN) and not match:
        raise StandaloneUIError("Hiddify native UI nginx block is incomplete")
    return match.group(0) if match else None


def _compose(content: str, replacement: str | None) -> str:
    current = _block(content)
    if current is None:
        return content if replacement is None else content + replacement
    match = BLOCK.search(content)
    return content[:match.start()] + (replacement or "") + content[match.end():]


def _route(manifest: list) -> str:
    locations = []
    for item in manifest:
        if not item["source"].endswith(".js"):
            continue
        locations.append(("/app-assets/network/react/js/" + Path(item["target"]).name, item["target"]))
    locations.append(("/proxy/network/hiddify-native/cache-loader.js", str(PUBLIC_LOADER)))
    # Always own the separating newline too, so removal preserves the original
    # nginx bytes whether or not its final line had a newline.
    content = "\n" + BEGIN + "\n"
    for url, target in locations:
        content += ("location = " + url + " {\n"
                    "    include /usr/share/unifi-core/http/cors.conf;\n"
                    "    include /usr/share/unifi-core/http/security.conf;\n"
                    "    include /usr/share/unifi-core/http/auth.conf;\n"
                    "    include /usr/share/unifi-core/http/proxy.conf;\n"
                    "    alias " + target + ";\n"
                    "    default_type application/javascript;\n"
                    "    expires off;\n"
                    '    add_header Cache-Control "no-store" always;\n'
                    "}\n")
    return content + END + "\n"


def _result(state: str, staged: bool, message: str, **values) -> dict:
    return {"state": state, "staged": staged, "embedded_current": False,
            "served_current": False, "compositor": "hiddify", "message": message, **values}


def status(hiddify_root: Path = HIDDIFY_ROOT, *, filesystem: Path = Path("/")) -> dict:
    """Check active UI identity, publication and nginx/loader recovery state."""
    root, filesystem = Path(hiddify_root), Path(filesystem)
    staged = False
    try:
        module = _module(root)
        staged = module is not None
        owned = root / "native-ui"
        installation = _installation(owned, filesystem)
        if installation is None:
            return _result("unverified" if staged else "absent", staged,
                           "Native Hiddify interface has not been applied." if staged else
                           "Native Hiddify interface is not installed.")
        manifest, assets, build = installation
        if module is None or build["module_sha256"] != _sha(module):
            return _result("stale", staged, "The native interface needs to be recomposed.")
        if adapter.ui_context(manifest, filesystem) != build["context"]:
            return _result("stale", staged, "The active UniFi interface changed; compatibility must be checked.")
        embedded = all(_sha(_read(owned / item["source"])) == build["assets"][item["source"]]
                       for item, _ in assets)
        published = all(_sha(_read(target)) == build["assets"][item["source"]] for item, target in assets)
        loader = (_sha(_read(owned / "cache-loader.js")) == build["loader_sha256"]
                  and _sha(_read(filesystem / str(PUBLIC_LOADER).lstrip("/"))) == build["loader_sha256"])
        route = _block(_read(filesystem / str(NGINX).lstrip("/")).decode())
        routing = route is not None and _sha(route.encode()) == build["route_sha256"]
        ready = embedded and published and loader and routing
        return _result("current" if ready else "stale", staged,
                       "Independent native Hiddify interface is current." if ready else
                       "Native Hiddify interface files or routes need repair.",
                       embedded_current=embedded, served_current=published and loader and routing,
                       loader_current=loader, routing_current=routing)
    except (OSError, ValueError, KeyError, TypeError, StopIteration) as error:
        return _result("incomplete", staged, "Native UI verification failed: " + str(error)[:200])


def _originals(installation, owned: Path) -> dict[str, bytes]:
    result = {}
    if installation is not None:
        for item, _ in installation[1]:
            data = _read(owned / "backup" / item["source"])
            if _sha(data) != item["original"]:
                raise StandaloneUIError("Owned native UI original backup is corrupted")
            result[item["source"]] = data
    return result


def _owned_route(content: str, installation) -> None:
    current = _block(content)
    if current is not None and (installation is None or _sha(current.encode()) != installation[2]["route_sha256"]):
        raise StandaloneUIError("Existing Hiddify native UI nginx block was modified; refusing overwrite")


def _restore_plan(installation, originals: dict, *, except_targets: set[str] = frozenset()) -> tuple[list, int]:
    restore, preserved = [], 0
    if installation is None:
        return restore, preserved
    for item, target in installation[1]:
        if item["target"] in except_targets or not target.exists():
            continue
        data = _read(target)
        digest = _sha(data)
        if digest == item["original"]:
            continue
        if digest in item["allowed"]:
            restore.append((target, originals[item["source"]]))
        elif adapter.MARKER.encode() in data or adapter.CACHE_SCRIPT.encode() in data:
            raise StandaloneUIError("A native Hiddify asset was modified; refusing removal without ownership proof")
        else:
            # Firmware may have replaced this path. Its unknown bytes are never
            # replaced with a backup from a different Network/OS build.
            preserved += 1
    return restore, preserved


def _write(path: Path, data: bytes, mode: int = 0o600):
    if path.is_symlink():
        raise StandaloneUIError("Refusing a symlinked native UI destination")
    atomic_write(path, data)
    path.chmod(mode)


def sync(hiddify_root: Path = HIDDIFY_ROOT, *, filesystem: Path = Path("/"),
         lock_root: Path = Path("/run"), lock_timeout: float = 10,
         reload_nginx=None) -> dict:
    """Install, update, repair or remove only independently owned native UI."""
    # The locks/snapshot are Hiddify code. Neither requires an AWG installation.
    from .native_ui_sync import _locks, _Snapshot, _reload_nginx

    root, filesystem = Path(hiddify_root), Path(filesystem)
    if os.geteuid() != 0:
        raise StandaloneUIError("Native UI synchronization requires root on the UniFi gateway")
    owned = root / "native-ui"
    if _module(root) is None and _installation(owned, filesystem) is None:
        return {**status(root, filesystem=filesystem), "changed": False}
    reload_nginx = reload_nginx or _reload_nginx
    with _locks(Path(lock_root), lock_timeout):
        before = status(root, filesystem=filesystem)
        if before["state"] == "current":
            return {**before, "changed": False}
        module = _module(root)
        installation = _installation(owned, filesystem)
        originals_before = _originals(installation, owned)
        nginx = filesystem / str(NGINX).lstrip("/")
        nginx_before = _read(nginx)
        _owned_route(nginx_before.decode(), installation)
        loader = filesystem / str(PUBLIC_LOADER).lstrip("/")
        if loader.exists() or loader.is_symlink():
            if installation is None or _sha(_read(loader)) != installation[2]["loader_sha256"]:
                raise StandaloneUIError("Native cache-loader ownership cannot be verified")
        if module is not None:
            manifest, originals, patched, context = adapter.discover(owned, module, filesystem)
            assets = _assets(manifest, filesystem)
            names = {item["source"] for item, _ in assets}
            if set(originals) != names or set(patched) != names:
                raise StandaloneUIError("Native UI adapter returned incomplete output")
            for item, target in assets:
                if (_sha(originals[item["source"]]) != item["original"]
                        or _sha(patched[item["source"]]) not in item["allowed"]
                        or _sha(_read(target)) not in item["allowed"]):
                    raise StandaloneUIError("Native UI assets changed while preparing the update")
                if installation is not None and context == installation[2]["context"]:
                    old = next((entry for entry, _ in installation[1] if entry["target"] == item["target"]), None)
                    if old is not None and _sha(_read(target)) not in old["allowed"]:
                        raise StandaloneUIError("Unknown vendor interface change; refusing to overwrite the active build")
            restore, preserved = _restore_plan(installation, originals_before,
                                               except_targets={item["target"] for item, _ in assets})
            route = _route(manifest)
            nginx_after = _compose(nginx_before.decode(), route).encode()
            loader_data = adapter.cache_loader(manifest, patched)
        else:
            assets = []
            restore, preserved = _restore_plan(installation, originals_before)
            nginx_after = _compose(nginx_before.decode(), None).encode()
        targets = [target for _, target in assets] + [path for path, _ in restore]
        if installation is not None:
            targets += [target for _, target in installation[1]]
        temporary = Path(tempfile.mkdtemp(prefix="hiddify-owned-ui-"))
        keep_backup = False
        try:
            snapshot = _Snapshot([owned, *targets, nginx, loader], temporary)
            try:
                for target, original in restore:
                    _write(target, original, target.stat().st_mode & 0o777)
                if module is not None:
                    if owned.exists():
                        shutil.rmtree(owned)
                    owned.mkdir(mode=0o700, parents=True, exist_ok=True)
                    owned.chmod(0o700)
                    for item, target in assets:
                        source = item["source"]
                        _write(owned / "backup" / source, originals[source])
                        _write(owned / source, patched[source])
                        _write(target, patched[source], target.stat().st_mode & 0o777)
                    _write(owned / "cache-loader.js", loader_data)
                    loader.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
                    _write(loader, loader_data, 0o644)
                    manifest_raw = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
                    build = {"schema": 1, "owner": OWNER, "module_sha256": _sha(module),
                             "manifest_sha256": _sha(manifest_raw), "context": context,
                             "assets": {name: _sha(data) for name, data in patched.items()},
                             "route_sha256": _sha(route.encode()), "loader_sha256": _sha(loader_data)}
                    _write(owned / "manifest.json", manifest_raw)
                    _write(owned / "ui-build.json", (json.dumps(build, sort_keys=True) + "\n").encode())
                    _write(owned / "route.conf", route.encode())
                else:
                    if loader.exists():
                        loader.unlink()
                    if owned.exists():
                        shutil.rmtree(owned)
                if nginx_after != nginx_before:
                    _write(nginx, nginx_after, nginx.stat().st_mode & 0o777)
                    reload_nginx()
                if _module(root) != module:
                    raise StandaloneUIError("Staged Hiddify module changed during native UI synchronization")
                if module is not None:
                    verified = status(root, filesystem=filesystem)
                    if verified["state"] != "current":
                        raise StandaloneUIError("Native UI verification failed after synchronization")
                else:
                    verified = _result("detached", False, "Independent native Hiddify interface is removed.",
                                       preserved_vendor_assets=preserved)
            except Exception as error:
                try:
                    nginx_changed = not nginx.is_file() or nginx.read_bytes() != nginx_before
                    snapshot.restore()
                    if nginx_changed:
                        reload_nginx()
                except Exception as restore_error:
                    keep_backup = True
                    raise StandaloneUIError("Native UI update and restoration did not finish; private backup retained at "
                                            + str(temporary)) from restore_error
                raise StandaloneUIError(str(error) + "; previous native UI and nginx files restored") from error
        finally:
            if not keep_backup:
                shutil.rmtree(temporary)
        return {**verified, "changed": True}
