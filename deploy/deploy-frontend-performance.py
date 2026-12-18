"""仅发布已验证的 Chat 前端；保留 live 基线后端，不合并网络、身份或模型配置。"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import sys

spec = importlib.util.spec_from_file_location('frontend_profile_release', Path(__file__).with_name('deploy-profile-sync.py'))
base = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = base
spec.loader.exec_module(base)


class FrontendOnlyRelease(base.Release):
    """沿用已有 CAS、私有备份、就绪检查与恢复，仅替换目标 Chat 的 image/build。"""

    def verify_recipe(self, manifest):
        """旧性能包仍按旧摘要校验；统一构建包绑定全部叠加层及现行流量脚本。"""
        features = manifest.get('feature_order')
        gemini = self.s.get('gemini_live') is True
        if features is None:
            base.check(not gemini, 'gemini_release_chain_required')
            patch = self.source / 'openwebui-profile-overlay/frontend-performance/frontend-performance.patch'
            base.check(manifest.get('performance_patch_sha256') == base.digest(patch.read_bytes()), 'frontend_patch_mismatch')
            return
        recipe = json.loads((self.source / 'deploy/frontend-release-recipe.json').read_bytes())
        expected = recipe.get('feature_order')
        base.check(recipe.get('schema') == 1 and recipe.get('upstream_commit') == manifest['upstream_commit'] and
                   isinstance(expected, list) and 0 < len(expected) <= 64 and
                   all(isinstance(name, str) and re.fullmatch(r'[a-z0-9-]+', name) for name in expected) and
                   len(set(expected)) == len(expected) and 'gemini-live-preview' not in expected and
                   features == (expected + ['gemini-live-preview'] if gemini else expected) and
                   recipe.get('preserved_runtime') == manifest.get('preserved_runtime') == ['pyodide/'],
                   'frontend_release_chain_changed')
        digests = {}
        backend = []
        for index, name in enumerate(features):
            raw = (self.source / 'openwebui-profile-overlay' / name / 'manifest.json').read_bytes()
            layer = json.loads(raw)
            base.check(layer.get('upstream_commit') == recipe['upstream_commit'] and
                       layer.get('feature_order', features[:index + 1]) == features[:index + 1],
                       'frontend_layer_contract_changed')
            digests[name] = base.digest(raw)
            paths = {p: v for p, v in layer.get('files', {}).items() if p.startswith('backend/')}
            paths.update({'backend/open_webui/' + p: v for p, v in layer.get('backend', {}).items()})
            if name != 'gemini-live-preview':
                backend.extend([name, p, pair['before_sha256'], pair['after_sha256']]
                               for p, pair in sorted(paths.items()))
            else:
                base.check(set(paths) == {
                    'backend/open_webui/routers/audio/__init__.py',
                    'backend/open_webui/routers/audio/gemini_live.py',
                    'backend/open_webui/utils/audit.py',
                }, 'gemini_backend_scope_changed')
                for p, pair in paths.items():
                    if pair['before_sha256'] is not None:
                        base.check(self.s['expected_source'].get(p) == pair['before_sha256'], 'gemini_backend_before_changed')
                self.gemini_after = {p: v['after_sha256'] for p, v in paths.items()}
        base.check(manifest.get('feature_manifests') == digests, 'frontend_release_manifests_changed')
        base.check(recipe.get('backend_contract_sha256') ==
                   base.digest(json.dumps(backend, separators=(',', ':'), ensure_ascii=False).encode()),
                   'frontend_release_backend_contract_changed')
        # 候选只允许原生空槽或当前提交的 Umami 入口；旧镜像的脚本不能作为新包的来源。
        loader = base.digest(b'')
        if manifest.get('umami_enabled') is True:
            loader = base.digest((self.source / 'openwebui-profile-overlay/umami/loader.js').read_bytes())
            base.check(manifest.get('umami_loader_sha256') == loader, 'frontend_umami_loader_changed')
        base.check(manifest['files'].get('static/loader.js') == loader, 'frontend_umami_loader_changed')

    def build(self):
        """使用已打包的公开目录叠加当前镜像 ID；拒绝调试目录、任意 Dockerfile 和不完整清单。"""
        base.check(self.phase == 'chat' and self.s['source_root'] == '/app' and self.s['interpreter'] == 'python',
                   'frontend_chat_scope_required')
        context = base.safe_path(self.s['frontend_context'])
        gemini = self.s.get('gemini_live') is True
        inventory = {'frontend-build', 'frontend-build-manifest.json', '.dockerignore', 'Dockerfile.performance'}
        if gemini:
            inventory.add('gemini-live-preview')
        base.check({p.name for p in context.iterdir()} == inventory, 'public_frontend_context_only')
        for name in ('frontend-build-manifest.json', '.dockerignore', 'Dockerfile.performance'):
            base.check((context / name).is_file() and not (context / name).is_symlink(), 'invalid_frontend_context_file')
        assets = context / 'frontend-build'
        base.check(assets.is_dir() and not assets.is_symlink(), 'invalid_frontend_assets')
        dockerfile = self.source / 'openwebui-profile-overlay/Dockerfile.performance'
        docker_bytes = dockerfile.read_bytes()
        if gemini:
            overlay = self.source / 'openwebui-profile-overlay/gemini-live-preview'
            runtime = context / 'gemini-live-preview'
            names = {'apply.py', 'gemini_live.py', 'manifest.json'}
            base.check(runtime.is_dir() and not runtime.is_symlink() and
                       {p.name for p in runtime.iterdir()} == names, 'gemini_runtime_inventory_changed')
            for name in names:
                actual = runtime / name
                base.check(actual.is_file() and not actual.is_symlink() and
                           actual.read_bytes() == (overlay / name).read_bytes(), 'gemini_runtime_input_changed')
            docker_bytes += b'\n' + (overlay / 'Dockerfile.append').read_bytes()
        base.check((context / 'Dockerfile.performance').read_bytes() == docker_bytes, 'frontend_dockerfile_changed')
        manifest_bytes = (context / 'frontend-build-manifest.json').read_bytes()
        base.check(base.digest(manifest_bytes) == self.s['frontend_manifest_sha256'], 'frontend_manifest_changed')
        manifest = json.loads(manifest_bytes)
        base.check(manifest.get('upstream_commit') == 'f7ac7ee10962ddec0017f5c29b6740d9b9c5faca', 'frontend_upstream_changed')
        self.verify_recipe(manifest)
        expected = manifest.get('files', {})
        base.check(expected and 'index.html' in expected and all(
            not name.endswith('.map') and not name.startswith('pyodide/') for name in expected), 'public_frontend_manifest_required')
        actual = {}
        for path in assets.rglob('*'):
            base.check(not path.is_symlink(), 'frontend_symlink_rejected')
            if path.is_file():
                actual[path.relative_to(assets).as_posix()] = base.digest(path.read_bytes())
        base.check(actual == expected, 'frontend_artifact_changed')
        self.manifest_sha = self.s['frontend_manifest_sha256']
        base_tag = self.s['new_image'] + '-base'
        for tag in (self.s['new_image'], base_tag):
            base.check(not self.run(['docker', 'image', 'ls', '--quiet', tag]), 'image_tag_exists')
        self.run(['docker', 'image', 'tag', self.s['expected_image_id'], base_tag])
        self.run(['docker', 'build', '--pull=false', '--network=none', '--build-arg', 'CHAT_BASE_IMAGE=' + base_tag,
                  '-f', context / 'Dockerfile.performance', '-t', self.s['new_image'], context], timeout=300)
        base.check(self.run(['docker', 'image', 'inspect', '--format', '{{.Id}}', base_tag]) == self.s['expected_image_id'],
                   'base_image_changed')
        # 继承已核对的后端/Pyodide 源文件基线；仅将前端首页预期值替换为本次发布结果。
        self.s['desired_source'] = {**self.s['expected_source'], 'build/index.html': expected['index.html']}
        if gemini:
            self.s['desired_source'].update(self.gemini_after)
        return context, self.run(['docker', 'image', 'inspect', '--format', '{{.Id}}', self.s['new_image']])

    def update(self, service, context):
        """只改 image/build；环境、env_file、挂载、extra_hosts、网络和免费模型开关均原样保留。"""
        base.check(service.get('image') == self.s['expected_compose_image'], 'compose_image_changed')
        service['image'] = self.s['new_image']
        service['build'] = {'context': str(context), 'dockerfile': 'Dockerfile.performance',
                            'args': {'CHAT_BASE_IMAGE': self.s['new_image'] + '-base'}}

    def healthy(self):
        """沿用容器就绪；激活后读回完整公开清单并确认编译映射已移除，不访问模型。"""
        state = super().healthy()
        if self.stage == 'health':
            code = (
                'import hashlib,json;from pathlib import Path\n'
                'root=Path("/app/build");p=Path("/app/frontend-performance-manifest.json")\n'
                'assert hashlib.sha256(p.read_bytes()).hexdigest()==' + repr(self.manifest_sha) + '\n'
                'manifest=json.loads(p.read_text())\n'
                'for name,expected in manifest["files"].items():\n'
                ' target=root/name\n'
                ' assert target.resolve().is_relative_to(root), "invalid_asset_path"\n'
                ' assert hashlib.sha256(target.read_bytes()).hexdigest()==expected, "asset_changed"\n'
                'assert not any((root/"_app").rglob("*.map")), "compiled_source_maps_present"\n'
                'print(json.dumps({"files_verified":len(manifest["files"]),"compiled_maps":0}))\n'
            )
            self.delivery = json.loads(self.run(['docker', 'exec', self.s['container'], 'python', '-c', code], timeout=90))
        return state

    def deploy(self):
        """正常激活/恢复完成后补充前端回执，不执行其他阶段或原生配置写入。"""
        super().deploy()
        receipt = self.run_dir / 'receipt.json'
        result = json.loads(receipt.read_text())
        result.update({'frontend_delivery': self.delivery, 'frontend_manifest_sha256': self.manifest_sha,
                       'environment_changed': False, 'network_changed': False, 'native_model_configuration_changed': False})
        receipt.write_text(json.dumps(result, indent=2))
        print(json.dumps(result), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scope', help='已审核的服务器非敏感 scope；沿用现有项目/服务/路径，不含凭证值')
    args = parser.parse_args()
    os.umask(0o077)
    release = FrontendOnlyRelease(json.loads(Path(args.scope).read_text()), 'chat')
    try:
        release.deploy()
    except Exception as error:
        print(json.dumps({'success': False, 'phase': 'chat', 'stage': release.stage,
                          'failure_type': type(error).__name__, 'receipt_dir': str(release.run_dir) if release.run_dir else None}), flush=True)
        raise SystemExit(1) from None
