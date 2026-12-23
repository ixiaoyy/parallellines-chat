"""Tests for the frontend-comfort-ui overlay."""
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from apply import ADDED_FILES, PATCHERS, apply

HERE = Path(__file__).parent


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
        # 本层前像包含当前登录脚本和根布局，不把旧版构建缓存当成当前发布输入。
        source = os.environ.get("OPENWEBUI_HOME_STARTUP_BASELINE")
        if not source:
            self.skipTest("Set OPENWEBUI_HOME_STARTUP_BASELINE to the source after frontend-home-startup")
        manifest = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="pl-comfort-ui-") as tmp:
            root = Path(tmp)
            for rel in PATCHERS:
                dst = root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(Path(source) / rel, dst)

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
