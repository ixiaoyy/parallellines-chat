"""将 Gemini Live 管理员入口、凭据配置及令牌接口追加到锁定的 Chat 版本。"""

import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
AUDIO_ROUTER = 'backend/open_webui/routers/audio/__init__.py'
AUDIT = 'backend/open_webui/utils/audit.py'
SIDEBAR = 'src/lib/components/layout/Sidebar.svelte'
FILES = {
    'backend/open_webui/routers/audio/gemini_live.py': 'gemini_live.py',
    'src/lib/utils/gemini-live.ts': 'gemini-live.ts',
    'src/routes/(app)/gemini-live/+page.svelte': 'GeminiLive.svelte',
    'src/lib/components/layout/Sidebar/GeminiLiveLink.svelte': 'GeminiLiveLink.svelte',
}


def replace_anchors(source, changes, label):
    """只替换确认唯一的上游锚点；漂移时不写构建源。"""
    for before, after in changes:
        if source.count(before) != 1:
            raise ValueError(f'gemini_live_{label}_anchor_changed')
        source = source.replace(before, after, 1)
    return source.encode()


def prepare(root, backend_only=False, frontend_only=False):
    """保留原生 Realtime 和其他审计规则，仅增加试用路由和管理员入口。"""
    result = {}
    if not frontend_only:
        audio = replace_anchors((root / AUDIO_ROUTER).read_text(encoding='utf-8'), (
            ('from open_webui.routers.audio import realtime\n',
             'from open_webui.routers.audio import gemini_live, realtime\n'),
            ('router.include_router(realtime.router)\n',
             'router.include_router(realtime.router)\nrouter.include_router(gemini_live.router)\n'),
        ), 'audio_router')
        # 保存请求携带长期 Key，令牌响应也有凭据；只保留这两个路径的审计元数据。
        audit = replace_anchors((root / AUDIT).read_text(encoding='utf-8'), (
            ('            or personal_settings_path\n        )\n',
             "            or personal_settings_path\n"
             "            or request.url.path.rstrip('/') in ('/api/v1/audio/gemini-live/key', '/api/v1/audio/gemini-live/token')\n"
             '        )\n'),
        ), 'audit')
        result.update({AUDIO_ROUTER: audio, AUDIT: audit})
    if not backend_only:
        sidebar = replace_anchors((root / SIDEBAR).read_text(encoding='utf-8'), (
            ("import ChatRoomsLink from './Sidebar/ChatRoomsLink.svelte';\n",
             "import ChatRoomsLink from './Sidebar/ChatRoomsLink.svelte';\n\timport GeminiLiveLink from './Sidebar/GeminiLiveLink.svelte';\n"),
            ('<ChatRoomsLink compact />\n', "<ChatRoomsLink compact />\n\t\t\t\t\t{#if $user?.role === 'admin'}<GeminiLiveLink compact />{/if}\n"),
            ('<ChatRoomsLink />\n', "<ChatRoomsLink />\n\t\t\t\t\t\t{#if $user?.role === 'admin'}<GeminiLiveLink />{/if}\n"),
        ), 'sidebar')
        result[SIDEBAR] = sidebar
    result.update({name: (HERE / file).read_text(encoding='utf-8').encode()
                   for name, file in FILES.items() if selected(name, backend_only, frontend_only)})
    return result


def selected(path, backend_only, frontend_only):
    """前端制品不接触后端；生产镜像中的后端应用不读取浏览器源码。"""
    backend = path.startswith('backend/')
    return not ((backend_only and not backend) or (frontend_only and backend))


def apply(root, check=False, backend_only=False, frontend_only=False):
    """先校验完整前后像，仅在全套文件匹配时写入构建源。"""
    root = Path(root).resolve(strict=True)
    manifest = json.loads((HERE / 'manifest.json').read_text(encoding='utf-8'))['files']
    manifest = {name: hashes for name, hashes in manifest.items()
                if selected(name, backend_only, frontend_only)}
    for name, hashes in manifest.items():
        target = root / name
        if target.is_symlink() or not target.resolve().is_relative_to(root):
            raise ValueError(f'gemini_live_source_path_invalid:{name}')
        before = hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
        if before != hashes['before_sha256']:
            raise ValueError(f'gemini_live_source_baseline_changed:{name}')
    result = prepare(root, backend_only, frontend_only)
    if result.keys() != manifest.keys():
        raise ValueError('gemini_live_source_inventory_changed')
    for name, content in result.items():
        if hashlib.sha256(content).hexdigest() != manifest[name]['after_sha256']:
            raise ValueError(f'gemini_live_source_result_changed:{name}')
    if not check:
        for name, content in result.items():
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root')
    parser.add_argument('--check', action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--backend-only', action='store_true')
    mode.add_argument('--frontend-only', action='store_true')
    args = parser.parse_args()
    apply(args.root, args.check, args.backend_only, args.frontend_only)
