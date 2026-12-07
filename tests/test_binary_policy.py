"""Guardrail: never compile native binaries on a UniFi gateway."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM_SHA = "e2975bc3daf6a7571623637deebd9beb54fcfaba"


class BinaryBuildPolicyTests(unittest.TestCase):
    def test_gateway_scripts_have_no_native_build_commands(self):
        for relative in (
            "install.sh",
            "deploy/preview.sh",
            "deploy/test-client.sh",
            "deploy/upgrade-core.sh",
            "deploy/upgrade-product.sh",
            "deploy/product.sh",
        ):
            with self.subTest(script=relative):
                contents = (ROOT / relative).read_text()
                # Comments may document forbidden commands, but executable
                # script lines must not invoke a compiler or build tool.
                for raw in contents.splitlines():
                    statement = raw.strip()
                    if not statement or statement.startswith("#"):
                        continue
                    self.assertIsNone(
                        re.match(
                            r"(?:exec\s+|sudo\s+)?(?:go\s+(?:build|install|run)|"
                            r"make(?:\s|$)|gcc(?:\s|$)|clang(?:\s|$)|"
                            r"cargo\s+build|cmake(?:\s|$)|pip\s+wheel)",
                            statement,
                        ),
                        f"Gateway script contains a source build: {relative}",
                    )

    def test_installer_requires_precompiled_binary_inside_own_product(self):
        script = (ROOT / "deploy/test-client.sh").read_text()
        self.assertIn("src/bin/hiddify-core", script)
        self.assertIn("src/bin/versions.json", script)
        self.assertIn("binary_sha256", script)
        self.assertNotIn("github.com/hiddify/hiddify-core/releases/download", script)
        self.assertNotIn("github.com/iskyneon/hiddify-unifi/releases/download", script)
        self.assertIn("Bundled ARM64 Core SHA-256", script)
        pkg = (ROOT / "src/build.py").read_text()
        self.assertIn('ROOT / "src/bin"', pkg)
        self.assertIn('ROOT / "web"', pkg)
        self.assertIn('ROOT / "deploy"', pkg)

    def test_github_actions_compiles_pinned_arm64_source(self):
        workflow = (ROOT / ".github/workflows/build-core-arm64.yml").read_text()
        self.assertIn(UPSTREAM_SHA, workflow)
        self.assertIn("ubuntu-24.04-arm", workflow)
        self.assertIn("CGO_ENABLED:", workflow)
        self.assertIn("go build", workflow)
        self.assertIn("go-version-file: upstream/go.mod", workflow)
        self.assertNotIn("gh release create", workflow)
        self.assertIn("sha256sum", workflow)
        product = (ROOT / ".github/workflows/release.yml").read_text()
        self.assertIn("src/bin/hiddify-core", product)
        self.assertIn("src/build.py", product)
        self.assertIn("contents: read", product)
        self.assertNotIn("git push", product)
        self.assertNotIn("gh release create", product)
        publisher = (ROOT / ".github/workflows/publish-managed-installer.yml").read_text()
        self.assertIn("gh release create", publisher)
        self.assertIn("ARTIFACT_SHA256", publisher)
        self.assertIn('git diff --exit-code "$SOURCE_SHA" "$GITHUB_SHA"', publisher)


if __name__ == "__main__":
    unittest.main()
