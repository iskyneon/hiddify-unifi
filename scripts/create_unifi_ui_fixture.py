#!/usr/bin/env python3
"""Synthetic Network 11.1.61 UI for disposable installer CI, never distribution.

These short, original JavaScript fixtures model the structural contracts used by
the native adapter. They contain no copied UniFi assets. Verification reads the
actual served files, not only the staged Hiddify module or installer exit code.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


BASE = "usr/lib/unifi/webapps/ROOT/app-unifi"
PORTAL = "usr/share/unifi-core/app/node_modules/@ubnt/unifi-portal/dist/local/index.html"
NGINX = "data/unifi-core/config/http/shared-runnable-network.conf"
SETTINGS = BASE + "/react/js/settings.fixture.js"
LAYOUT = BASE + "/react/js/settings-vpn-layout.fixture.js"
CACHE_URL = "/proxy/network/hiddify-native/cache-loader.js"
OWNER = "hiddify-unifi-synthetic-installer-fixture"
VERSION = "0.3.5"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def contents() -> dict[str, bytes]:
    metadata = {"uiIndex": "react/js/swai.fixture.js", "prefetch": [
        "react/js/settings.fixture.js", "react/js/settings-vpn-layout.fixture.js",
        "react/js/settings-vpn-client.fixture.js"]}
    entry = '''// Original synthetic Network 11.1.61 component contracts.
(self.webpackChunkunifi=self.webpackChunkunifi||[]).push([[1],{902503(e,t,i){e.exports={};},896348(e,t,i){i.d(t,{A:()=>function Button(){}});/* stateIcon variant */},215216(e,t,i){i.d(t,{A:()=>function Input(){}});/* arrowSize onChange placeholder */}}]);
'''
    settings = '''// Original synthetic native VPN route registration.
(self.webpackChunkunifi=self.webpackChunkunifi||[]).push([[713],{800001(e,t,i){
const bb={lazy:loader=>loader},cc=i,lay=()=>null,ac={};
let abc;abc=(0,bb.lazy)(()=>cc.e(1).then(cc.bind(cc,8)));
const routes=[{id:"[site]/settings/vpn/client",routerPath:":site/settings/vpn/client",bracketPath:"[site]/settings/vpn/client",page:abc,layouts:[lay],ancestorConfigs:[ac]}];
const rr=i,tt=t,ee=()=>routes;rr.r(tt),rr.d(tt,{default:ee});
}}]);
'''
    layout = '''// Original synthetic native VPN navigation cards.
(self.webpackChunkunifi=self.webpackChunkunifi||[]).push([[714],{800002(e,t,i){
const x={jsx:(component,props)=>({component,props})},y={A:"card"},p={sA:"translation"};
const cards=[(0,x.jsx)(y.A,{title:(0,x.jsx)(p.sA,{id:"COMMON_SITE_TO_SITE_VPN"})})];
const tabs=["server","client","siteToSite"];
const paths={siteToSite:"[site]/settings/vpn/site-to-site"};
i.d(t,{default:()=>({cards,tabs,paths})});
}}]);
'''
    client = '''// An unrelated stock VPN client chunk must remain unchanged.
(self.webpackChunkunifi=self.webpackChunkunifi||[]).push([[715],{800003(e,t,i){
i.d(t,{default:()=>function Client(){return null;}});
}}]);
'''
    portal = '''<!doctype html><html><head><title>Synthetic UniFi OS fixture</title>
<script>window.UNIFI_OS_MANIFEST = {"model":{"id":"fixture","shortName":"UDM Pro","longName":"Synthetic UDM Pro"},"images":[{"size":128,"url":"/assets/images/1.png?fixture"}]}</script>
</head><body id="portal-root"></body></html>
'''
    files = {
        BASE + "/manifest.json": json.dumps(metadata, indent=2) + "\n",
        BASE + "/react/js/swai.fixture.js": entry,
        SETTINGS: settings,
        LAYOUT: layout,
        BASE + "/react/js/settings-vpn-client.fixture.js": client,
        PORTAL: portal,
        NGINX: "# Original synthetic UniFi shared locations\nlocation /fixture-existing/ { return 204; }\n",
    }
    for name in ("auth", "security", "proxy", "cors"):
        files["usr/share/unifi-core/http/" + name + ".conf"] = "# Synthetic UniFi " + name + " include\n"
    return {path: value.encode() for path, value in files.items()}


def no_amnezia(root: Path) -> None:
    path = root / "data/awg-native"
    require(not path.exists() and not path.is_symlink(), "This test requires /data/awg-native to be absent")


def create(root: Path, snapshot: Path) -> None:
    no_amnezia(root)
    require(not snapshot.exists(), "Fixture snapshot already exists")
    files = contents()
    for name in files:
        path = root / name
        require(not path.exists() and not path.is_symlink(), "Refusing to overwrite an existing fixture target: " + name)
    snapshot.mkdir(parents=True)
    entries = {}
    for name, value in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(value)
        target.chmod(0o644)
        backup = snapshot / "originals" / name
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, backup)
        entries[name] = {"sha256": digest(value), "mode": 0o644}
    (snapshot / "fixture.json").write_text(json.dumps({
        "schema": 1, "owner": OWNER, "network_contract": "11.1.61", "files": entries,
    }, indent=2) + "\n")
    print("PASS: synthetic stock Network 11.1.61 fixture created without Amnezia")


def original_files(snapshot: Path) -> dict:
    record = json.loads((snapshot / "fixture.json").read_text())
    require(record.get("schema") == 1 and record.get("owner") == OWNER, "Unrecognized fixture snapshot")
    require(set(record["files"]) == set(contents()), "Unexpected fixture snapshot targets")
    for name, entry in record["files"].items():
        require(digest((snapshot / "originals" / name).read_bytes()) == entry["sha256"], "Fixture original was modified")
    return record["files"]


def installed_package(root: Path):
    package = root / "opt/hiddify-unifi/lib"
    require((package / "hiddify_unifi/__init__.py").is_file(), "Installed Hiddify backend is missing")
    sys.path.insert(0, str(package))
    import hiddify_unifi
    require(Path(hiddify_unifi.__file__).resolve().is_relative_to(package.resolve()), "Verification loaded a different backend")
    return hiddify_unifi


def installed(root: Path, snapshot: Path, version: str, *, ui_version: str | None = None) -> None:
    no_amnezia(root)
    originals = original_files(snapshot)
    package = installed_package(root)
    require(package.__version__ == version, "Installed backend version differs from the release")
    from hiddify_unifi.native_ui_standalone import status
    hid = root / "data/hiddify-native"
    result = status(hid, filesystem=root)
    require(result.get("compositor") == "hiddify", "The native interface is not independently owned by Hiddify")
    require(result.get("state") == "current" and result.get("staged") is True
            and result.get("embedded_current") is True and result.get("served_current") is True,
            "Installed native interface is not current: " + json.dumps(result))
    module = (hid / "ui/native-panel.js").read_text()
    expected_ui = ui_version or version
    require('const UI_VERSION="' + expected_ui + '";' in module, "Staged frontend version differs from the expected build")
    mapping = {602086: 902503, 997872: 896348, 206725: 215216}
    adapted = re.sub(r"\bi\((\d+)\)", lambda match: "i(" + str(mapping[int(match[1])]) + ")", module)
    settings = (root / SETTINGS).read_text()
    require(adapted in settings, "The exact current panel module is not embedded in served settings")
    require('id:"[site]/settings/vpn/hiddify"' in settings
            and 'routerPath:":site/settings/vpn/hiddify"' in settings,
            "The served native router has no Hiddify route")
    layout = (root / LAYOUT).read_text()
    require('title:"Hiddify Client"' in layout and 'to:"[site]/settings/vpn/hiddify"' in layout,
            "The served VPN layout has no Hiddify navigation card")
    require("AmneziaWG Client" not in settings + layout, "The standalone fixture unexpectedly contains an Amnezia tab")
    require('src="' + CACHE_URL + '"' in (root / PORTAL).read_text(), "The served portal is not loading the native cache helper")
    loader = (root / "usr/share/hiddify-unifi-panel/cache-loader.js").read_text()
    nginx = (root / NGINX).read_text()
    require("# HIDDIFY-UI-BEGIN" in nginx and CACHE_URL in nginx, "Native UI nginx route is missing")
    require("# HIDDIFY-NATIVE-BEGIN" in nginx, "The Hiddify control API route is missing")
    if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) and tuple(int(part) for part in version.split(".")) >= (0, 3, 5):
        for name in ("index.html", "app.js", "styles.css"):
            require(not (root / "usr/share/hiddify-unifi-panel" / name).exists(),
                    "Removed standalone page asset remains installed: " + name)
    manifest = json.loads((hid / "native-ui/manifest.json").read_text())
    require({item["target"].lstrip("/") for item in manifest} == {SETTINGS, LAYOUT, PORTAL}, "Unexpected native interface patch targets")
    for item in manifest:
        target = item["target"].lstrip("/")
        require(item["original"] == originals[target]["sha256"], "Native backup does not identify the stock original")
        require((hid / "native-ui" / item["source"]).read_bytes() == (root / target).read_bytes(), "Generated and served native assets differ")
        if item["source"].endswith(".js"):
            url = "/app-assets/network/react/js/" + Path(target).name
            require("location = " + url + " {" in nginx and "alias " + item["target"] + ";" in nginx,
                    "Nginx does not serve the patched native asset at its active URL")
            require(url in loader and digest((root / target).read_bytes())[:16] in loader,
                    "Portal cache helper does not identify the current native asset")
    for name, entry in originals.items():
        if name not in {SETTINGS, LAYOUT, PORTAL, NGINX}:
            require(digest((root / name).read_bytes()) == entry["sha256"], "Unrelated stock asset changed: " + name)
    for name in (SETTINGS, LAYOUT):
        subprocess.run(["node", "--check", str(root / name)], check=True)
    print("PASS: independent native Hiddify route, card and exact UI v" + expected_ui + " are embedded and served; backend v" + version)


def legacy_ui(root: Path, snapshot: Path, version: str) -> None:
    """Make upgrade exercise a changed embedded module, not an idempotent install."""
    installed(root, snapshot, version)
    from hiddify_unifi.native_ui import stage
    from hiddify_unifi.native_ui_standalone import sync
    hid = root / "data/hiddify-native"
    source = (hid / "ui/native-panel.js").read_text()
    old_version = "0.1.0-alpha.4"
    marker = 'const UI_VERSION="' + version + '";'
    require(source.count(marker) == 1, "Unable to identify one current frontend version")
    with tempfile.TemporaryDirectory(prefix="hiddify-fixture-previous-ui-") as temporary:
        previous = Path(temporary) / "native-panel.js"
        previous.write_text(source.replace(marker, 'const UI_VERSION="' + old_version + '";', 1))
        stage(hid, previous)
        sync(hid, filesystem=root, lock_root=root / "run")
    installed(root, snapshot, version, ui_version=old_version)
    print("PASS: simulated older native UI is actually served before the product upgrade")


def restored(root: Path, snapshot: Path) -> None:
    no_amnezia(root)
    for name, entry in original_files(snapshot).items():
        target = root / name
        require(target.is_file() and not target.is_symlink(), "Original target is missing or symlinked: " + name)
        require(target.read_bytes() == (snapshot / "originals" / name).read_bytes(), "Original bytes were not restored: " + name)
        require(target.stat().st_mode & 0o777 == entry["mode"], "Original permissions were not restored: " + name)
    for name in ("data/hiddify-native/native-ui", "data/hiddify-native/ui/native-panel.js",
                 "usr/share/hiddify-unifi-panel", "opt/hiddify-unifi"):
        path = root / name
        require(not path.exists() and not path.is_symlink(), "Owned installation artifact remains: " + name)
    print("PASS: uninstall exactly restored stock JavaScript, portal, nginx and permissions without Amnezia")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("create", "installed", "legacy-ui", "restored"))
    parser.add_argument("--root", required=True, type=Path, help="Disposable test filesystem; / only on an isolated CI runner")
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--version", default=VERSION)
    args = parser.parse_args()
    root = args.root.resolve()
    try:
        if args.action == "create":
            create(root, args.snapshot)
        elif args.action == "installed":
            installed(root, args.snapshot, args.version)
        elif args.action == "legacy-ui":
            legacy_ui(root, args.snapshot, args.version)
        else:
            restored(root, args.snapshot)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        raise SystemExit("Synthetic installer fixture failed: " + str(error)) from error


if __name__ == "__main__":
    main()
