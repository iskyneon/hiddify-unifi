"""Independent Hiddify composition on stock Network 10/11 contract fixtures."""
import json
from pathlib import Path
import tempfile
import unittest

from hiddify_unifi import native_ui_adapter as adapter

MODULE = (b'"use strict";\ni.d(t,{A:()=>Panel});\n'
          b'const React=i(602086),Button=i(997872).A,Input=i(206725).A;'
          b'function Panel(){return "HIDDIFY-FIRST";}')


class StandaloneAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.fs = Path(self.temp.name)
        self.root = self.fs / "data/hiddify-native/native-ui"
        self.base = self.fs / adapter.BASE.lstrip("/")
        self.root.mkdir(parents=True)
        self.originals = {}

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def fixture(self, bindings, modern=True):
        metadata = {"uiIndex": "react/js/swai.fixture.js", "prefetch": ["react/js/settings.fixture.js"]}
        definitions = []
        for number, exports, markers in bindings.values():
            definitions.append(str(number) + "(e,t,i){i.d(t,{" + ",".join(name + ":()=>null" for name in exports)
                               + "});/* " + " ".join(markers) + " */}")
        self.write(self.base / metadata["uiIndex"], "self.chunks.push([[1],{" + ",".join(definitions) + "}]);")
        if modern:
            metadata["prefetch"].append("react/js/settings-vpn-layout.fixture.js")
            settings = (
                '{id:"[site]/settings/vpn/client",routerPath:":site/settings/vpn/client",'
                'bracketPath:"[site]/settings/vpn/client",page:abc,layouts:[lay],ancestorConfigs:[ac]}'
                'abc=(0,bb.lazy)(()=>cc.e(1).then(cc.bind(cc,8)));'
                'rr.r(tt),rr.d(tt,{default:ee});.push([[713],{2(a,b,c){}}])'
            )
            layout = (
                '(0,x.jsx)(y.A,{title:(0,x.jsx)(p.sA,{id:"COMMON_SITE_TO_SITE_VPN"})'
                '["server","client","siteToSite"]'
                'siteToSite:"[site]/settings/vpn/site-to-site"'
            )
            self.write(self.base / "react/js/settings-vpn-layout.fixture.js", layout)
        else:
            settings = (
                '{id:l.iB.VPN_CLIENT,path:l.iB.VPN_CLIENT,component:u.A},'
                '(0,s.jsx)(g.A,{title:(0,s.jsx)(p.sA,{id:"COMMON_SITE_TO_SITE_VPN"})'
                '.push([[713],{2(a,b,c){}}])'
            )
        self.write(self.base / "react/js/settings.fixture.js", settings)
        self.write(self.base / "manifest.json", json.dumps(metadata))
        self.write(self.fs / adapter.PORTAL.lstrip("/"),
                   '<html><head><script>window.UNIFI_OS_MANIFEST = {}</script></head><body id="portal-root"></body></html>')

    def plan(self, module=MODULE):
        return adapter.discover(self.root, module, self.fs)

    def publish(self, plan):
        manifest, originals, patched, context = plan
        for item in manifest:
            source = item["source"]
            backup = self.root / "backup" / source
            backup.parent.mkdir(exist_ok=True)
            backup.write_bytes(originals[source])
            (self.fs / item["target"].lstrip("/")).write_bytes(patched[source])
        (self.root / "manifest.json").write_text(json.dumps(manifest))
        (self.root / "ui-build.json").write_text(json.dumps({"context": context}))

    def test_stock_network10_adds_only_hiddify(self):
        self.fixture(adapter.BINDINGS10, modern=False)
        manifest, originals, patched, _ = self.plan()
        text = patched["settings.js"].decode()
        self.assertIn('id:"hiddify"', text)
        self.assertIn('title:"Hiddify Client"', text)
        self.assertIn("790004(e,t,i){", text)
        self.assertNotIn("Amnezia", text)
        self.assertNotIn("790001", text)
        self.assertEqual(set(patched), {"settings.js", "portal-index.html"})
        for item in manifest:
            self.assertEqual((self.fs / item["target"].lstrip("/")).read_bytes(), originals[item["source"]])
        self.assertFalse((self.fs / "data/awg-native").exists())

    def test_stock_network11_profiles_remap_only_required_components(self):
        for profile in (adapter.BINDINGS11, adapter.BINDINGS11_1, adapter.BINDINGS11_1_61):
            with self.subTest(profile=profile):
                self.fixture(profile)
                manifest, _, patched, _ = self.plan()
                self.assertEqual(len(manifest), 3)
                self.assertIn(b"/settings/vpn/hiddify", patched["settings.js"])
                self.assertIn(b"Hiddify Client", patched["vpn-layout.js"])
                self.assertNotIn(b"Amnezia", b"".join(patched.values()))
                self.assertIn(("React=i(" + str(profile[602086][0]) + ")").encode(), patched["settings.js"])
                self.assertIn(("Button=i(" + str(profile[997872][0]) + ")").encode(), patched["settings.js"])
                self.assertIn(("Input=i(" + str(profile[206725][0]) + ")").encode(), patched["settings.js"])
                self.assertIn(adapter.CACHE_SCRIPT.encode(), patched["portal-index.html"])

    def test_owned_upgrade_does_not_duplicate_route_and_keeps_stock_original(self):
        self.fixture(adapter.BINDINGS11_1_61)
        first = self.plan()
        self.publish(first)
        second = self.plan(MODULE.replace(b"FIRST", b"SECOND"))
        self.assertEqual(first[1], second[1])
        self.assertEqual(second[2]["settings.js"].count(b"790004(e,t,i){"), 1)
        self.assertIn(b"HIDDIFY-SECOND", second[2]["settings.js"])
        self.assertNotIn(b"HIDDIFY-FIRST", second[2]["settings.js"])
        self.assertEqual(second[2]["portal-index.html"].count(adapter.CACHE_SCRIPT.encode()), 1)
        self.publish(second)
        same = self.plan(MODULE.replace(b"FIRST", b"SECOND"))
        self.assertEqual(second[2], same[2])
        removed = self.plan(None)
        self.assertEqual(removed[1], removed[2])
        self.assertEqual(removed[2], first[1])

    def test_cache_version_changes_with_generated_module(self):
        self.fixture(adapter.BINDINGS11_1_61)
        first, _, patched1, _ = self.plan()
        second, _, patched2, _ = self.plan(MODULE.replace(b"FIRST", b"SECOND"))
        a = adapter.cache_loader(first, patched1)
        b = adapter.cache_loader(second, patched2)
        self.assertNotEqual(a, b)
        self.assertIn(b"/app-assets/network/react/js/settings.fixture.js", a)
        self.assertIn(b"searchParams.set('hiddify'", a)
        self.assertNotIn(b"awg", a.lower())

    def test_corrupt_backup_and_foreign_patch_fail_before_writes(self):
        self.fixture(adapter.BINDINGS11_1_61)
        plan = self.plan()
        self.publish(plan)
        target = self.fs / plan[0][0]["target"].lstrip("/")
        expected = target.read_bytes()
        (self.root / "backup/settings.js").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "corrupted"):
            self.plan()
        self.assertEqual(target.read_bytes(), expected)
        target.write_bytes(expected + b"/* foreign change */")
        with self.assertRaisesRegex(ValueError, "modified"):
            self.plan()

    def test_awg_composition_is_detected_without_reading_awg_files(self):
        self.fixture(adapter.BINDINGS11_1_61)
        target = self.base / "react/js/settings.fixture.js"
        current = target.read_bytes()
        target.write_bytes(b"/* AWG-NATIVE-ADAPTER */" + current)
        with self.assertRaisesRegex(ValueError, "owning compositor"):
            self.plan()
        self.assertFalse((self.fs / "data/awg-native").exists())

    def test_unknown_module_contract_and_missing_route_do_not_write(self):
        self.fixture(adapter.BINDINGS11_1_61)
        entry = self.base / "react/js/swai.fixture.js"
        original = entry.read_bytes()
        entry.write_bytes(original.replace(b"stateIcon", b"unknown"))
        with self.assertRaisesRegex(ValueError, "contract"):
            self.plan()
        entry.write_bytes(original)
        target = self.base / "react/js/settings.fixture.js"
        current = target.read_bytes().replace(b"routerPath", b"unknownPath")
        target.write_bytes(current)
        with self.assertRaisesRegex(ValueError, "unique"):
            self.plan()
        self.assertEqual(target.read_bytes(), current)
        self.assertFalse((self.root / "manifest.json").exists())

    def test_changed_active_runtime_refuses_old_js_originals(self):
        self.fixture(adapter.BINDINGS11_1_61)
        self.publish(self.plan())
        entry = self.base / "react/js/swai.fixture.js"
        entry.write_bytes(entry.read_bytes() + b"/* new runtime */")
        with self.assertRaisesRegex(ValueError, "dependencies changed"):
            self.plan()

    def test_context_rejects_replaced_layout_even_when_entry_is_unchanged(self):
        self.fixture(adapter.BINDINGS11_1_61)
        plan = self.plan()
        metadata_path = self.base / "manifest.json"
        metadata = json.loads(metadata_path.read_text())
        metadata["prefetch"][-1] = "react/js/settings-vpn-layout.new.js"
        metadata_path.write_text(json.dumps(metadata))
        with self.assertRaisesRegex(ValueError, "active Network build: vpn-layout.js"):
            adapter.ui_context(plan[0], self.fs)

    def test_unknown_hiddify_dependency_is_rejected(self):
        self.fixture(adapter.BINDINGS11_1_61)
        with self.assertRaisesRegex(ValueError, "unsupported components"):
            self.plan(MODULE + b";i(123456);")


if __name__ == "__main__":
    unittest.main()
