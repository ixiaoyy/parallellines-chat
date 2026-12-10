"""用隔离 Git 夹具验证正式打包命令；不上传或连接任何服务器。"""

import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("package_chat_release", Path(__file__).with_name("package-chat-frontend-release.py"))
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


class PackageTests(unittest.TestCase):
    def fetch_fixture(self, root):
        checkout = root / "reviewed-source"
        checkout.mkdir()
        recipe = json.loads((ROOT / "deploy/frontend-release-recipe.json").read_bytes())
        loader = "openwebui-profile-overlay/traffic-analytics/loader.js"
        manifests = {layer: f"openwebui-profile-overlay/{layer}/manifest.json" for layer in recipe["feature_order"]}
        for file in (
            "deploy/frontend-release-recipe.json",
            "deploy/build-chat-frontend.mjs",
            "deploy/frontend-build-artifacts.mjs",
            "openwebui-profile-overlay/Dockerfile.performance",
            ".gitattributes",
            loader,
            *manifests.values(),
        ):
            target = checkout / file
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / file, target)
        def git(*argv):
            return subprocess.check_output(["git", *argv], cwd=checkout, text=True, stderr=subprocess.PIPE).strip()
        git("init")
        git("add", ".")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "fixture")
        revision = git("rev-parse", "HEAD")
        build = root / "build"
        public = build / "frontend-build"
        files = {"index.html": b"<title>Fixture</title>", "static/loader.js": (checkout / loader).read_bytes()}
        for name, value in files.items():
            target = public / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(value)
        private = build / "frontend-debug"
        private.mkdir()
        (private / "private.map").write_bytes(b"private fixture")
        manifest = {key: value for key, value in recipe.items() if key not in {"schema", "backend_contract_sha256"}}
        manifest.update(
            feature_manifests={layer: module.sha256(checkout / name) for layer, name in manifests.items()},
            traffic_analytics_enabled=True,
            traffic_loader_sha256=module.sha256(checkout / loader),
            files={name: hashlib.sha256(value).hexdigest() for name, value in files.items()},
        )
        (build / "frontend-build-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        output = root / "deployment-artifact"
        output.mkdir()
        return (checkout, build, output, revision)

    def test_pack_binds_the_reviewed_commit_and_excludes_private_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            checkout, build, output, revision = self.fetch_fixture(Path(directory))
            result = module.package(checkout, build, output, revision)
            archive = output / result["archive"]
            self.assertEqual(result["archive_sha256"], module.sha256(archive))
            self.assertEqual(result["frontend_manifest_sha256"], module.sha256(build / "frontend-build-manifest.json"))
            with tarfile.open(archive) as tar:
                names = set(tar.getnames())
                record = json.load(tar.extractfile("release-input-manifest.json"))
                self.assertEqual(record["chat_revision"], revision)
                self.assertIn("source/deploy/frontend-release-recipe.json", names)
                self.assertIn("context/frontend-build/index.html", names)
                self.assertEqual(tar.extractfile("context/frontend-build/static/loader.js").read(),
                                 (build / "frontend-build/static/loader.js").read_bytes())
                self.assertFalse(any(".map" in name or "frontend-debug" in name or "/.git/" in name for name in names))
            self.assertEqual(json.loads((output / "release-receipt.json").read_bytes()), result)
            with self.assertRaisesRegex(ValueError, "output_exists"):
                module.package(checkout, build, output, revision)

    def test_pack_rejects_asset_drift_or_uncommitted_recipe_before_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            checkout, build, output, revision = self.fetch_fixture(Path(directory))
            (build / "frontend-build/index.html").write_text("changed", encoding="utf-8")
            with self.assertRaises(subprocess.CalledProcessError):
                module.package(checkout, build, output, revision)
            self.assertEqual(list(output.iterdir()), [])
            (checkout / "deploy/frontend-release-recipe.json").write_text("changed", encoding="utf-8")
            with self.assertRaises(subprocess.CalledProcessError):
                module.package(checkout, build, output, revision)
            self.assertEqual(list(output.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
