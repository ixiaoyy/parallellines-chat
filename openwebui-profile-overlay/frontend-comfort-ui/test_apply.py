"""Tests for the frontend-comfort-ui overlay."""
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from apply import ADDED_FILES, PATCHERS, apply

HERE = Path(__file__).parent
CACHED_SOURCE = (
    HERE.parent.parent
    / ".build"
    / "chat-home-startup-20261210"
    / "open-webui-f7ac7ee10962ddec0017f5c29b6740d9b9c5faca"
)


class ComfortUiOverlayTest(unittest.TestCase):
    def test_manifest_and_css_guardrails(self):
        manifest = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["upstream_version"], "0.12.5")
        self.assertEqual(manifest["feature_order"][-1], "frontend-comfort-ui")
        self.assertEqual(
            set(manifest["files"].keys()),
            set(PATCHERS.keys()) | set(ADDED_FILES.keys()),
        )
        css = (HERE / "comfort-ui.css").read_text(encoding="utf-8")
        self.assertIn("html.pl-comfort-ui:not(.her)", css)
        self.assertIn("#sidebar-chat-item.selected", css)
        self.assertIn("#message-input-container", css)
        self.assertLess(len(css.splitlines()), 500)

    def test_apply_check_and_write_on_isolated_copy(self):
        if not CACHED_SOURCE.exists():
            self.skipTest("Cached Open WebUI source not present locally")
        manifest = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="pl-comfort-ui-") as tmp:
            root = Path(tmp)
            for rel in PATCHERS:
                dst = root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(CACHED_SOURCE / rel, dst)

            apply(root, check=True)
            self.assertFalse((root / "src/lib/styles/comfort-ui.css").exists())

            apply(root, check=False)
            for rel, meta in manifest["files"].items():
                actual = hashlib.sha256((root / rel).read_bytes()).hexdigest()
                self.assertEqual(actual, meta["after_sha256"], rel)

            # Re-applying to an already-patched tree must fail baseline hash check.
            with self.assertRaises(ValueError):
                apply(root, check=True)


if __name__ == "__main__":
    unittest.main()
