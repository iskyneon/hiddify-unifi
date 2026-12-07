"""Offline bootstrap boundary tests; no root, real package or gateway writes."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
RELEASES = "https://github.com/iskyneon/hiddify-unifi/releases"
TAG = "v0.3.5"
PACKAGE = b'#!/bin/sh\nprintf "%s\\n" "$1" > "$BOOTSTRAP_EXECUTION_LOG"\n'


class InstallerBootstrapTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="hiddify-bootstrap-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        fake_bin = self.root / "bin"
        fake_bin.mkdir()
        curl = fake_bin / "curl"
        curl.write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
url = next(value for value in args if value.startswith("https://"))
log = pathlib.Path(os.environ["BOOTSTRAP_CURL_LOG"])
previous = log.read_text().splitlines() if log.exists() else []
with log.open("a") as stream:
    stream.write(json.dumps(url) + "\\n")
if url.endswith("/releases/latest"):
    # A second lookup would observe a different release: it must never occur.
    print(os.environ["BOOTSTRAP_LATEST_URL"] if not previous else
          "https://github.com/iskyneon/hiddify-unifi/releases/tag/v9.9.9", end="")
    sys.exit(0)
if not url.startswith("https://github.com/iskyneon/hiddify-unifi/releases/download/v0.3.5/"):
    sys.exit(22)
destination = pathlib.Path(args[args.index("-o") + 1])
source = pathlib.Path(os.environ["BOOTSTRAP_PACKAGE"] if url.endswith(".run") else
                      os.environ["BOOTSTRAP_CHECKSUM"])
destination.write_bytes(source.read_bytes())
''')
        curl.chmod(0o755)
        (self.root / "package").write_bytes(PACKAGE)
        self.manifest = self.root / "checksum"
        self.manifest.write_text(hashlib.sha256(PACKAGE).hexdigest() + "  hiddify-unifi-" + TAG + ".run\n")
        self.executed = self.root / "executed"
        self.log = self.root / "requests"
        self.env = {**os.environ, "PATH": str(fake_bin) + os.pathsep + os.environ.get("PATH", ""),
                    "BOOTSTRAP_CURL_LOG": str(self.log), "BOOTSTRAP_PACKAGE": str(self.root / "package"),
                    "BOOTSTRAP_CHECKSUM": str(self.manifest), "BOOTSTRAP_EXECUTION_LOG": str(self.executed),
                    "BOOTSTRAP_LATEST_URL": RELEASES + "/tag/" + TAG}

    def run_bootstrap(self, *args, env=None):
        return subprocess.run(["/bin/sh", str(REPO / "install.sh"), *args], env=env or self.env,
                              capture_output=True, text=True, timeout=10, check=False)

    def requests(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_latest_is_resolved_once_and_both_downloads_use_the_same_tag(self):
        result = self.run_bootstrap("--status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.executed.read_text(), "--status\n")
        self.assertEqual(self.requests(), [RELEASES + "/latest",
            RELEASES + "/download/" + TAG + "/hiddify-unifi-" + TAG + ".run",
            RELEASES + "/download/" + TAG + "/hiddify-unifi-" + TAG + ".sha256"])
        self.assertIn(TAG, result.stdout)

    def test_help_requires_neither_network_nor_download_tools(self):
        result = self.run_bootstrap("--help", env={**self.env, "PATH": "/nonexistent"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("latest stable", result.stdout)
        self.assertEqual(self.requests(), [])
        self.assertFalse(self.executed.exists())

    def test_foreign_or_malformed_resolved_tag_never_downloads_a_package(self):
        invalid = ["https://example.net/releases/tag/v0.3.5",
                   "https://github.com/other/project/releases/tag/v0.3.5",
                   RELEASES + "/latest", RELEASES + "/tag/v0.3", RELEASES + "/tag/v0..5",
                   RELEASES + "/tag/v0.3.5/extra", RELEASES + "/tag/v0.3.5?redirect=x",
                   RELEASES + "/tag/v0.3.5#fragment", RELEASES + "/tag/v0.3.5;echo-bad"]
        for value in invalid:
            with self.subTest(value=value):
                self.log.unlink(missing_ok=True)
                result = self.run_bootstrap("--status", env={**self.env, "BOOTSTRAP_LATEST_URL": value})
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.requests(), [RELEASES + "/latest"])
                self.assertFalse(self.executed.exists())

    def test_wrong_digest_or_manifest_filename_never_executes_package(self):
        digest = hashlib.sha256(PACKAGE).hexdigest()
        invalid = ["0" * 64 + "  hiddify-unifi-" + TAG + ".run\n",
                   digest + "  hiddify-unifi-v9.9.9.run\n",
                   digest + "  hiddify-unifi-" + TAG + ".run unexpected\n"]
        for manifest in invalid:
            with self.subTest(manifest=manifest):
                self.log.unlink(missing_ok=True)
                self.manifest.write_text(manifest)
                result = self.run_bootstrap("--status")
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.executed.exists())


if __name__ == "__main__":
    unittest.main()
