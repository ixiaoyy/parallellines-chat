"""让首次配置请求与 Svelte 模块下载重叠，保留原请求与登录后的重新读取。"""
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).parent
APP = "src/app.html"
ANCHOR = b'\t\t<meta name="robots" content="noindex,nofollow" />\n'
PRELOAD = (
    b'\t\t<link rel="preload" href="/api/config" as="fetch" '
    b'crossorigin="use-credentials">\n'
)


def apply(root, check=False):
    """只在锁定的同源 Chat HTML 中添加浏览器预取提示；不缓存响应。"""
    root = Path(root).resolve(strict=True)
    target = root / APP
    if target.is_symlink() or not target.resolve().is_relative_to(root):
        raise ValueError("config_preload_invalid_app_path")
    expected = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))["files"][APP]
    source = target.read_bytes()
    if hashlib.sha256(source).hexdigest() != expected["before_sha256"] or source.count(ANCHOR) != 1:
        raise ValueError("config_preload_source_drift")
    result = source.replace(ANCHOR, ANCHOR + PRELOAD, 1)
    if hashlib.sha256(result).hexdigest() != expected["after_sha256"]:
        raise ValueError("config_preload_result_drift")
    if not check:
        target.write_bytes(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    apply(args.root, args.check)
