"""Native UniFi module staging is private and separate from UI composition."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from hiddify_unifi.native_ui import NativeUIError, stage, unstage, source_payload


SRC=Path(__file__).resolve().parents[1]/"web/native-panel.js"


class NativePanelTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/"hiddify"
        self.root.mkdir()

    def test_module_must_be_valid_native_react_source(self):
        raw=source_payload(SRC)
        self.assertIn(b"const React=i(602086)",raw)
        self.assertIn(b"native",raw.lower())

    def test_private_stage_and_unstage_roundtrip(self):
        staged=stage(self.root,SRC)
        ui=self.root/"ui"
        self.assertTrue(staged["staged"])
        self.assertEqual((ui/"native-panel.js").read_bytes(),SRC.read_bytes())
        meta=json.loads((ui/"native-panel.json").read_text())
        self.assertEqual(meta,{"schema":1,"name":"iskyneon/hiddify-unifi",
                               "sha256":hashlib.sha256(SRC.read_bytes()).hexdigest()})
        self.assertTrue(unstage(self.root))
        self.assertFalse((ui/"native-panel.js").exists())

    def test_tamper_blocks_removal(self):
        stage(self.root,SRC)
        (self.root/"ui/native-panel.js").write_text('"use strict";\ni.d(t,{A:()=>Panel});\nconst React=i(602086); // changed')
        with self.assertRaises(NativeUIError):
            unstage(self.root)

    def test_symlink_refused_without_following(self):
        ui=self.root/"ui"
        ui.symlink_to("/etc")
        with self.assertRaises(NativeUIError):
            stage(self.root,SRC)


if __name__=="__main__":
    unittest.main()

