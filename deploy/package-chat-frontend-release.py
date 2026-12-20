"""从已核构建和确切 Git 提交生成 Chat 生产发布包，不发布或连接生产。"""

import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile

MAX_FILES = 12000
MAX_MEMBER = 128 * 1024 * 1024
MAX_EXPANDED = 512 * 1024 * 1024
MAX_ARCHIVE = 256 * 1024 * 1024


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Members:
    """复用生产接收边界：仅普通公开文件，无路径逃逸、链接、映射或私有配置。"""

    def __init__(self):
        self.names = set()
        self.expanded = 0

    def check(self, name, size):
        parts = PurePosixPath(name)
        if (not name or not parts.parts or parts.is_absolute() or "\\" in name or
                ".." in parts.parts or parts.as_posix() in self.names or
                any(part in {".git", "node_modules", "frontend-debug", "__pycache__"} for part in parts.parts) or
                parts.name in {".env", ".env.local"} or
                parts.name.endswith((".key", ".pem", ".map", ".sqlite", ".db"))):
            raise ValueError("frontend_release_member_invalid")
        self.names.add(parts.as_posix())
        self.expanded += size
        if not 0 <= size <= MAX_MEMBER or self.expanded > MAX_EXPANDED or len(self.names) > MAX_FILES:
            raise ValueError("frontend_release_member_limit")


def package(checkout, build, output, revision, *, gemini_live=False):
    """源代码取自当前已确认提交；发布包仅包括此轮对应源码和公开构建。"""
    checkout, build, output = (Path(path).resolve(strict=True) for path in (checkout, build, output))
    if not re.fullmatch(r"[a-f0-9]{40}", revision) or subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip() != revision:
        raise ValueError("frontend_release_revision_changed")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], cwd=checkout, check=True)
    flavor = "gemini" if gemini_live else "frontend"
    name = f"parallellines-chat-{flavor}-{revision}.tar.gz"
    archive = output / name
    receipt = output / "release-receipt.json"
    if archive.exists() or receipt.exists():
        raise ValueError("frontend_release_output_exists")
    # 发布包与访问统计解耦；开关关闭时仍须验证完整的公开网页。
    verify = ["node", "deploy/build-chat-frontend.mjs", "--verify-public", str(build)]
    metadata = json.loads((build / "frontend-build-manifest.json").read_bytes())
    if metadata.get("umami_enabled") is True:
        verify.append("--umami")
    # 只读前端也需验证视频入口完整来源链；仅显式混合包才附带后端安装材料。
    if gemini_live or metadata.get("feature_order", [])[-1:] == ["gemini-live-preview"]:
        verify.append("--gemini-live")
    subprocess.run(verify, cwd=checkout, check=True)
    public = build / "frontend-build"
    manifest = build / "frontend-build-manifest.json"
    manifest_sha = sha256(manifest)
    files = json.loads(manifest.read_bytes())["files"]
    # 发布前确认 HTML 两个 Svelte 入口都在本批清单内，避免在生产切换后才发现引用残缺。
    entry = re.compile(rb'(_app/immutable/entry/(?:app|start)\.[A-Za-z0-9_-]+\.js)')
    html = (public / 'index.html').read_bytes()
    if b'_app/immutable/entry/' in html:
        names = {item.decode('ascii') for item in entry.findall(html)}
        if len(names) != 2 or not names <= files.keys() or {Path(n).name.split('.')[0] for n in names} != {'app', 'start'}:
            raise ValueError('frontend_release_entry_invalid')
    record = {"schema": 1, "chat_revision": revision, "frontend_manifest_sha256": manifest_sha}
    dockerfile = checkout / "openwebui-profile-overlay/Dockerfile.performance"
    docker_bytes = dockerfile.read_bytes()
    runtime = []
    if gemini_live:
        overlay = checkout / "openwebui-profile-overlay/gemini-live-preview"
        record["gemini_overlay_manifest_sha256"] = sha256(overlay / "manifest.json")
        docker_bytes += b"\n" + (overlay / "Dockerfile.append").read_bytes()
        runtime = [("context/gemini-live-preview/" + name, (overlay / name).read_bytes())
                   for name in ("apply.py", "gemini_live.py", "manifest.json")]
    members = Members()
    with tempfile.TemporaryDirectory(prefix="chat-frontend-pack-", dir=output) as scratch:
        source_tar = Path(scratch) / "source.tar"
        packaged = Path(scratch) / name
        subprocess.run(["git", "archive", "--format=tar", "--prefix=source/", "-o", str(source_tar), revision],
                       cwd=checkout, check=True)
        with tarfile.open(source_tar, "r:") as source, tarfile.open(packaged, "x:gz") as target:
            for item in source:
                if not (item.isfile() or item.isdir()) or not item.name.startswith("source"):
                    raise ValueError("frontend_release_source_entry_invalid")
                members.check(item.name, item.size)
                target.addfile(item, source.extractfile(item) if item.isfile() else None)
            for member, content in (
                ("release-input-manifest.json", (json.dumps(record, sort_keys=True) + "\n").encode()),
                ("context/.dockerignore", b"frontend-debug/\n"),
                ("context/Dockerfile.performance", docker_bytes),
                ("context/frontend-build-manifest.json", manifest.read_bytes()),
                *runtime,
            ):
                members.check(member, len(content))
                info = tarfile.TarInfo(member)
                info.size = len(content)
                info.mode = 0o644
                target.addfile(info, io.BytesIO(content))
            for relative, expected in files.items():
                file = public / relative
                content = file.read_bytes()
                if hashlib.sha256(content).hexdigest() != expected:
                    raise ValueError("frontend_release_asset_changed_after_verification")
                member = "context/frontend-build/" + relative
                members.check(member, len(content))
                info = tarfile.TarInfo(member)
                info.size = len(content)
                info.mode = 0o644
                target.addfile(info, io.BytesIO(content))
        if not 0 < packaged.stat().st_size <= MAX_ARCHIVE:
            raise ValueError("frontend_release_archive_limit")
        result = {**record, "archive": name, "archive_sha256": sha256(packaged), "files": len(files)}
        with archive.open("xb") as destination, packaged.open("rb") as stream:
            shutil.copyfileobj(stream, destination)
    with receipt.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build")
    parser.add_argument("output", help="existing empty staging directory")
    parser.add_argument("revision", help="reviewed full Chat commit SHA")
    parser.add_argument("--gemini-live", action="store_true")
    args = parser.parse_args()
    print(json.dumps(package(Path(__file__).resolve().parents[1], args.build, args.output, args.revision, gemini_live=args.gemini_live)))
