"""Plan an independent native Hiddify tab from the active UniFi UI structure.

No vendor file is written here. Existing Hiddify patches require exact owned
backups; foreign native compositors are never overwritten. Only React, Button
and Input are imported from UniFi, and only the Hiddify route/card is added.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

BASE = "/usr/lib/unifi/webapps/ROOT/app-unifi"
PORTAL = "/usr/share/unifi-core/app/node_modules/@ubnt/unifi-portal/dist/local/index.html"
MARKER = "/* HIDDIFY-NATIVE-ADAPTER */"
CACHE_SCRIPT = '<script src="/proxy/network/hiddify-native/cache-loader.js" data-hiddify-native="cache"></script>'
MODULE_ID = 790004
IDENT = r"[A-Za-z_$][\w$]*"
BINDINGS10 = {602086: (602086, (), ()), 997872: (997872, ("A",), ()),
              206725: (206725, ("A",), ())}
BINDINGS11 = {602086: (602086, (), ("exports=",)),
              997872: (276328, ("A",), ("stateIcon", "variant")),
              206725: (648461, ("A",), ("arrowSize", "onChange", "placeholder"))}
BINDINGS11_1 = {602086: (902503, (), ("exports=",)),
                997872: (664439, ("A",), ("stateIcon", "variant")),
                206725: (60483, ("A",), ("arrowSize", "onChange", "placeholder"))}
BINDINGS11_1_61 = {602086: (902503, (), ("exports=",)),
                   997872: (896348, ("A",), ("stateIcon", "variant")),
                   206725: (215216, ("A",), ("arrowSize", "onChange", "placeholder"))}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Required native interface file is missing or symlinked: " + path.name)
    return path.read_bytes()


def once(text: str, before: str, after: str) -> str:
    if text.count(before) != 1:
        raise ValueError("Native interface structure changed: " + before[:90])
    return text.replace(before, after, 1)


def unique(pattern: str, text: str):
    matches = list(re.finditer(pattern, text))
    if len(matches) != 1:
        raise ValueError("Could not identify a unique native interface component")
    return matches[0]


def ui_context(manifest: list, filesystem: Path = Path("/")) -> dict:
    base = filesystem / BASE.lstrip("/")
    metadata = json.loads(read(base / "manifest.json"))
    entry = metadata.get("uiIndex", "")
    if not re.fullmatch(r"react/js/swai\.[A-Za-z0-9]+\.js", entry):
        raise ValueError("Unsupported Network interface entry point")
    prefetch = metadata.get("prefetch", [])
    for item in manifest:
        if item["source"].endswith(".js") and "react/js/" + Path(item["target"]).name not in prefetch:
            raise ValueError("Native asset is not part of the active Network build: " + item["source"])
    return {"entry": entry, "sha256": sha(read(base / entry))}


def active_bundle_files(base: Path, metadata: dict) -> dict:
    entry = metadata.get("uiIndex", "")
    if not re.fullmatch(r"react/js/swai\.[A-Za-z0-9]+\.js", entry):
        raise ValueError("Unsupported Network interface entry point")
    text = read(base / entry).decode()
    hashes = set(re.findall(r'"([a-fA-F0-9]{16,64})"', text))
    named = set(metadata.get("prefetch", [])) | {entry}
    files = {}
    for path in (base / "react/js").glob("*.js"):
        match = re.fullmatch(r".+\.([A-Za-z0-9]+)\.js", path.name)
        if "react/js/" + path.name in named or (match and match[1] in hashes):
            files[path.name] = text if "react/js/" + path.name == entry else read(path).decode()
    return files


def module_index(files: dict) -> dict:
    pattern = re.compile(r"(?<=[{,])(\d+)\((" + IDENT + "(?:," + IDENT + r"){0,2})\)\{")
    result = {}
    for filename, text in files.items():
        matches = list(pattern.finditer(text))
        for pos, match in enumerate(matches):
            end = matches[pos + 1].start() if pos + 1 < len(matches) else len(text)
            args = match[2].split(",")
            number = int(match[1])
            result[number] = (text[match.end():end], filename, args[-1] if len(args) == 3 else "")
    return result


def has_export(body: str, name: str) -> bool:
    name = re.escape(name)
    return bool(re.search(r"\b" + name + r':\s*\(\)\s*=>|"' + name + r'",[01],', body))


def bindings_for(index: dict, modern: bool) -> dict:
    profiles = (BINDINGS11_1_61, BINDINGS11_1, BINDINGS11) if modern else (BINDINGS10,)
    matched = []
    for profile in profiles:
        if all(number in index and all(has_export(index[number][0], name) for name in exports)
               and all(marker in index[number][0] for marker in markers)
               for number, exports, markers in profile.values()):
            matched.append(profile)
    if len(matched) != 1:
        raise ValueError("Native React, Button or Input contract is unsupported or ambiguous")
    return matched[0]


def dependency_chunks(index: dict, files: dict, roots: list) -> list:
    pending, visited, chunks = list(roots), set(), set()
    while pending:
        number = pending.pop()
        if number in visited:
            continue
        visited.add(number)
        if number not in index:
            raise ValueError("Native component dependency is absent: " + str(number))
        body, filename, loader = index[number]
        match = re.search(r"\.push\(\[\[([\d,]+)\],\{", files[filename])
        if match:
            chunks.update(int(value) for value in match[1].split(","))
        elif not filename.startswith("swai."):
            raise ValueError("Native component chunk could not be identified")
        if loader:
            pending.extend(int(value) for value in re.findall(r"\b" + re.escape(loader) + r"\((\d+)\)", body))
    return sorted(chunks)


def inject(text: str, module: str) -> str:
    if re.search(r"\b790004\(", text):
        raise ValueError("Hiddify native module identifier is already in use")
    anchor = unique(r"\.push\(\[\[[\d,]+\],\{", text).group()
    return MARKER + once(text, anchor, anchor + "790004(e,t,i){" + module + "},")


def patch10(originals: dict, module: str) -> dict:
    text = originals["settings.js"].decode()
    anchor = "{id:l.iB.VPN_CLIENT,path:l.iB.VPN_CLIENT,component:u.A},"
    text = once(text, anchor, anchor + '{id:"hiddify",path:"hiddify",component:i(790004).A},')
    anchor = '(0,s.jsx)(g.A,{title:(0,s.jsx)(p.sA,{id:"COMMON_SITE_TO_SITE_VPN"})'
    card = '(0,s.jsx)(g.A,{title:"Hiddify Client",description:"Hiddify subscriptions and connections.",to:o.replace(/client$/, "hiddify"),isSelected:"hiddify"===t,connector:"hiddify"===t?(0,s.jsx)(M.A,{}):null}),'
    return {"settings.js": inject(once(text, anchor, card + anchor), module).encode()}


def patch11(originals: dict, module: str, index: dict, files: dict, bindings: dict) -> dict:
    router = originals["settings.js"].decode()
    route = unique(r'\{id:"\[site\]/settings/vpn/client",routerPath:":site/settings/vpn/client",bracketPath:"\[site\]/settings/vpn/client",page:(' + IDENT + r'),layouts:\[[^\]]+\],ancestorConfigs:\[[^\]]+\]\}', router)
    lazy = unique(re.escape(route[1]) + r'=\(0,(' + IDENT + r')\.lazy\)\(\(\)=>((?:Promise\.all\(\[[^\]]+\]\)|' + IDENT + r'\.e\(\d+\))\.then\((?:' + IDENT + r'\.bind\(' + IDENT + r',\d+\)|\(\)=>' + IDENT + r'\(\d+\))\))\)', router)
    require = unique(r'(\w+)\.r\(\w+\),\w+\.d\(\w+,\{default:', router)[1]
    chunks = dependency_chunks(index, files, [value[0] for value in bindings.values()])
    load = "Promise.all([" + lazy[2] + ",..." + json.dumps(chunks) + ".map(x=>" + require + ".e(x))])"
    additional = route[0].replace("/vpn/client", "/vpn/hiddify").replace(
        "page:" + route[1] + ",", "page:(0," + lazy[1] + ".lazy)(()=>" + load
        + ".then(()=>({default:" + require + "(790004).A}))),")
    router = once(router, route[0], route[0] + "," + additional)
    layout = originals["vpn-layout.js"].decode()
    card = unique(r'\(0,(' + IDENT + r')\.jsx\)\((' + IDENT + r')\.A,\{title:\(0,\1\.jsx\)\(' + IDENT + r'\.sA,\{id:"COMMON_SITE_TO_SITE_VPN"\}\)', layout)
    newcard = '(0,' + card[1] + '.jsx)(' + card[2] + '.A,{title:"Hiddify Client",description:"Hiddify subscriptions and connections.",to:"[site]/settings/vpn/hiddify"}),'
    layout = once(layout, card[0], newcard + card[0])
    layout = once(layout, '["server","client","siteToSite"]', '["server","client","siteToSite","hiddify"]')
    layout = once(layout, 'siteToSite:"[site]/settings/vpn/site-to-site"',
                  'siteToSite:"[site]/settings/vpn/site-to-site",hiddify:"[site]/settings/vpn/hiddify"')
    return {"settings.js": inject(router, module).encode(), "vpn-layout.js": (MARKER + layout).encode()}


def discover(root: Path, module: bytes | None, filesystem: Path = Path("/")) -> tuple:
    """Return (manifest, originals, patched, context), changing no files."""
    root, filesystem = Path(root), Path(filesystem)
    base = filesystem / BASE.lstrip("/")
    metadata = json.loads(read(base / "manifest.json"))
    prefetch = metadata.get("prefetch", [])
    def asset(name):
        matches = [path for path in prefetch if isinstance(path, str) and re.fullmatch(
            r"react/js/" + re.escape(name) + r"\.[A-Za-z0-9]+\.js", path)]
        if len(matches) != 1:
            raise ValueError("Active native interface asset is missing or ambiguous: " + name)
        return BASE + "/" + matches[0]
    targets = {"settings.js": asset("settings")}
    modern = any(isinstance(path, str) and re.fullmatch(r"react/js/settings-vpn-layout\.[A-Za-z0-9]+\.js", path)
                 for path in prefetch)
    if modern:
        targets["vpn-layout.js"] = asset("settings-vpn-layout")
    targets["portal-index.html"] = PORTAL
    previous = json.loads(read(root / "manifest.json")) if (root / "manifest.json").exists() else []
    if not isinstance(previous, list):
        raise ValueError("Owned native UI manifest is invalid")
    originals = {}
    for source, target in targets.items():
        current = read(filesystem / target.lstrip("/"))
        old = next((item for item in previous if isinstance(item, dict) and item.get("target") == target), None)
        if old and source.endswith(".js") and sha(current) not in old.get("allowed", []):
            raise ValueError("Previously managed native interface asset was modified; no files changed")
        if old and sha(current) in old.get("allowed", []) and sha(current) != old.get("original"):
            if old.get("source") != source:
                raise ValueError("Owned native UI source identity changed")
            if source.endswith(".js"):
                build = json.loads(read(root / "ui-build.json"))
                if build.get("context") != ui_context(previous, filesystem):
                    raise ValueError("Network dependencies changed while native files were patched")
            current = read(root / "backup" / source)
            if sha(current) != old["original"]:
                raise ValueError("Owned native interface original backup is corrupted")
        if (MARKER.encode() in current or CACHE_SCRIPT.encode() in current
                or b"AWG-NATIVE-ADAPTER" in current or b"data-awg-native=" in current
                or (source.endswith(".js") and re.search(rb"\b79000[1-4]\(", current))):
            raise ValueError("Existing native UI patch requires its owning compositor; no files changed")
        originals[source] = current
    context = ui_context([{"source": key, "target": value} for key, value in targets.items()], filesystem)
    if module is None:
        patched = dict(originals)
    else:
        if (not isinstance(module, bytes) or not 1 <= len(module) <= 160000
                or not module.startswith(b'"use strict";\ni.d(t,{A:()=>Panel});')
                or b"const React=i(602086)" not in module):
            raise ValueError("Unsupported Hiddify native module contract")
        text = module.decode("utf-8")
        if not set(int(value) for value in re.findall(r"\bi\((\d+)\)", text)) <= {602086, 997872, 206725}:
            raise ValueError("Hiddify native module imports unsupported components")
        files = active_bundle_files(base, metadata)
        index = module_index(files)
        bindings = bindings_for(index, modern)
        text = re.sub(r"\bi\((\d+)\)", lambda match: "i(" + str(bindings[int(match[1])][0]) + ")", text)
        patched = patch11(originals, text, index, files, bindings) if modern else patch10(originals, text)
        portal = originals["portal-index.html"]
        if b"portal-root" not in portal or b"UNIFI_OS_MANIFEST" not in portal or portal.count(b"<head>") != 1:
            raise ValueError("UniFi OS portal structure is unsupported")
        patched["portal-index.html"] = portal.replace(b"<head>", ("<head>" + CACHE_SCRIPT).encode(), 1)
    manifest = [{"source": source, "target": targets[source], "original": sha(original),
                 "allowed": list(dict.fromkeys([sha(original), sha(patched[source])]))}
                for source, original in originals.items()]
    # Permit the previous verified output only while lifecycle applies the new one.
    for item in manifest:
        old = next((entry for entry in previous if isinstance(entry, dict)
                    and entry.get("target") == item["target"] and entry.get("original") == item["original"]), None)
        current = sha(read(filesystem / item["target"].lstrip("/")))
        if old and current in old.get("allowed", []) and current not in item["allowed"]:
            item["allowed"].append(current)
    return manifest, originals, patched, context


def cache_loader(manifest: list, patched: dict) -> bytes:
    versions = {}
    for item in manifest:
        if item["source"].endswith(".js"):
            target = item["target"]
            if not re.fullmatch(BASE + r"/react/js/[A-Za-z0-9_.-]+\.js", target):
                raise ValueError("Unsupported native cache asset path")
            versions["/app-assets/network/react/js/" + Path(target).name] = sha(patched[item["source"]])[:16]
    return ("/* Hiddify native interface cache versions */\n(()=>{const versions=" + json.dumps(versions)
            + ";const versioned=value=>{try{const url=new URL(value,document.baseURI);"
            "if(url.origin===location.origin&&versions[url.pathname]){url.searchParams.set('hiddify',versions[url.pathname]);return url.href;}}catch(_){}return value;};"
            "const descriptor=Object.getOwnPropertyDescriptor(HTMLScriptElement.prototype,'src');"
            "if(descriptor?.set&&descriptor.configurable){Object.defineProperty(HTMLScriptElement.prototype,'src',{...descriptor,set(value){descriptor.set.call(this,versioned(value));}});}"
            "const setAttribute=HTMLScriptElement.prototype.setAttribute;HTMLScriptElement.prototype.setAttribute=function(name,value){"
            "return setAttribute.call(this,name,String(name).toLowerCase()==='src'?versioned(value):value);};})();\n").encode()
