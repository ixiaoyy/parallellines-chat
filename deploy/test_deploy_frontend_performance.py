"""仅验证新前端发布器的局部更新/公开输入合同；不运行 Docker、网络或业务测试。"""
import copy
from contextlib import nullcontext
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location('frontend_only_release', Path(__file__).with_name('deploy-frontend-performance.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class FrontendOnlyTests(unittest.TestCase):
    def candidate(self, root):
        release = object.__new__(module.FrontendOnlyRelease)
        release.phase = 'chat'
        release.source = root / 'source'
        context = root / 'context'
        (release.source / 'openwebui-profile-overlay/frontend-performance').mkdir(parents=True)
        (context / 'frontend-build').mkdir(parents=True)
        dockerfile = b'ARG CHAT_BASE_IMAGE\nFROM ${CHAT_BASE_IMAGE}\nCOPY frontend-build/ /app/build/\n'
        (release.source / 'openwebui-profile-overlay/Dockerfile.performance').write_bytes(dockerfile)
        (context / 'Dockerfile.performance').write_bytes(dockerfile)
        patch = b'fixed performance patch'
        (release.source / 'openwebui-profile-overlay/frontend-performance/frontend-performance.patch').write_bytes(patch)
        (context / '.dockerignore').write_text('frontend-debug/\n')
        (context / 'frontend-build/index.html').write_bytes(b'frontend')
        manifest = {'upstream_commit': 'f7ac7ee10962ddec0017f5c29b6740d9b9c5faca',
                    'performance_patch_sha256': module.base.digest(patch), 'files': {'index.html': module.base.digest(b'frontend')}}
        data = json.dumps(manifest).encode()
        (context / 'frontend-build-manifest.json').write_bytes(data)
        release.s = {'frontend_context': str(context), 'source_root': '/app', 'interpreter': 'python',
                     'frontend_manifest_sha256': module.base.digest(data), 'new_image': 'chat:frontend-new',
                     'expected_compose_image': 'chat:live', 'expected_image_id': 'sha256:' + '1' * 64,
                     'expected_source': {'build/index.html': 'old-index', 'backend/open_webui/main.py': 'backend-unchanged'}}
        release.commands = []
        def run(args, **kwargs):
            release.commands.append(args)
            if args[1:3] == ['image', 'ls']: return ''
            if args[1:3] == ['image', 'inspect']:
                return release.s['expected_image_id'] if args[-1].endswith('-base') else 'sha256:' + '2' * 64
            return ''
        release.run = run
        return release, context

    def test_update_changes_only_image_and_build_and_rejects_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            release, context = self.candidate(Path(directory))
            service = {'image': 'chat:live', 'environment': {'CHAT_OPENROUTER_FREE_ENABLED': 'true', 'CUSTOM': 'preserved'},
                       'env_file': ['/data/private.env'], 'volumes': ['existing:/app/backend/data'],
                       'extra_hosts': ['pingxingxian.space:host-gateway'], 'networks': ['existing'], 'cpus': 1.0}
            before = copy.deepcopy(service)
            release.update(service, context)
            self.assertEqual({k: v for k, v in service.items() if k not in ('image', 'build')},
                             {k: v for k, v in before.items() if k not in ('image', 'build')})
            self.assertEqual(service['build']['dockerfile'], 'Dockerfile.performance')
            drift = copy.deepcopy(before); drift['image'] = 'another:live'
            frozen = copy.deepcopy(drift)
            with self.assertRaises(RuntimeError): release.update(drift, context)
            self.assertEqual(drift, frozen)

    def test_build_uses_live_image_offline_and_preserves_backend_expectations(self):
        with tempfile.TemporaryDirectory() as directory:
            release, context = self.candidate(Path(directory))
            actual_context, image = release.build()
            self.assertEqual(actual_context, context)
            self.assertEqual(image, 'sha256:' + '2' * 64)
            command = next(args for args in release.commands if args[1] == 'build')
            self.assertIn('--network=none', command)
            self.assertIn('--pull=false', command)
            self.assertIn('CHAT_BASE_IMAGE=chat:frontend-new-base', command)
            self.assertEqual(release.s['desired_source']['backend/open_webui/main.py'], 'backend-unchanged')
            self.assertEqual(release.s['desired_source']['build/index.html'], module.base.digest(b'frontend'))

    def test_private_context_or_changed_dockerfile_stops_before_docker(self):
        for damage in ('private-directory', 'changed-dockerfile'):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory() as directory:
                release, context = self.candidate(Path(directory))
                if damage == 'private-directory': (context / 'frontend-debug').mkdir()
                else: (context / 'Dockerfile.performance').write_text('FROM unapproved\n')
                with self.assertRaises(RuntimeError): release.build()
                self.assertEqual(release.commands, [])

    def test_unified_recipe_accepts_a_new_reviewed_tail_and_verifies_umami(self):
        with tempfile.TemporaryDirectory() as directory:
            release, context = self.candidate(Path(directory))
            version = 'f7ac7ee10962ddec0017f5c29b6740d9b9c5faca'
            names = ['frontend-home-startup', 'frontend-next']
            recipe = release.source / 'deploy/frontend-release-recipe.json'
            recipe.parent.mkdir()
            recipe.write_text(json.dumps({'schema': 1, 'upstream_commit': version,
                                          'feature_order': names, 'preserved_runtime': ['pyodide/'],
                                          'backend_contract_sha256': module.base.digest(b'[]')}))
            loader = release.source / 'openwebui-profile-overlay/umami/loader.js'
            loader.parent.mkdir()
            loader.write_bytes(b'unchanged online loader')
            out_loader = context / 'frontend-build/static/loader.js'
            out_loader.parent.mkdir()
            out_loader.write_bytes(loader.read_bytes())
            release.s['expected_source']['build/static/loader.js'] = module.base.digest(loader.read_bytes())
            features = {}
            for index, name in enumerate(names):
                layer = release.source / 'openwebui-profile-overlay' / name / 'manifest.json'
                layer.parent.mkdir()
                layer.write_text(json.dumps({'upstream_commit': version, 'feature_order': names[:index + 1]}))
                features[name] = module.base.digest(layer.read_bytes())
            path = context / 'frontend-build-manifest.json'
            manifest = json.loads(path.read_bytes())
            manifest.pop('performance_patch_sha256')
            umami = module.base.digest(loader.read_bytes())
            manifest['files']['static/loader.js'] = umami
            manifest.update(feature_order=names, feature_manifests=features, preserved_runtime=['pyodide/'],
                            umami_enabled=True, umami_loader_sha256=umami)
            path.write_text(json.dumps(manifest))
            release.s['frontend_manifest_sha256'] = module.base.digest(path.read_bytes())
            release.build()
            release.commands.clear()
            layer = release.source / 'openwebui-profile-overlay/frontend-next/manifest.json'
            changed = json.loads(layer.read_bytes())
            changed['backend'] = {'main.py': {'before_sha256': 'a' * 64, 'after_sha256': 'b' * 64}}
            layer.write_text(json.dumps(changed))
            manifest['feature_manifests']['frontend-next'] = module.base.digest(layer.read_bytes())
            path.write_text(json.dumps(manifest))
            release.s['frontend_manifest_sha256'] = module.base.digest(path.read_bytes())
            with self.assertRaisesRegex(RuntimeError, 'frontend_release_backend_contract_changed'):
                release.build()
            layer.write_text(json.dumps({'upstream_commit': version, 'feature_order': names}))
            manifest['feature_manifests']['frontend-next'] = module.base.digest(layer.read_bytes())
            path.write_text(json.dumps(manifest))
            release.s['frontend_manifest_sha256'] = module.base.digest(path.read_bytes())
            manifest['umami_loader_sha256'] = 'changed'
            path.write_text(json.dumps(manifest))
            release.s['frontend_manifest_sha256'] = module.base.digest(path.read_bytes())
            with self.assertRaisesRegex(RuntimeError, 'frontend_umami_loader_changed'):
                release.build()
            self.assertEqual(release.commands, [])

    def test_activation_can_roll_back_when_the_post_switch_public_gate_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            release, context = self.candidate(root)
            release.s.update(service='openwebui')
            release.compose_file = root / 'compose.yaml'
            original = ("services:\n  openwebui:\n    image: chat:live\n    environment:\n      KEEP: original\n"
                        "  other:\n    image: other:unchanged\n")
            release.compose_file.write_text(original, encoding='utf-8', newline='\n')
            release.receipts = root / 'receipts'
            release.stage = 'preflight'
            new_id = 'sha256:' + '2' * 64
            old_id = release.s['expected_image_id']
            live = [old_id]
            calls = []

            def compose(*argv):
                calls.append(argv)
                if argv[0] == 'up':
                    view = module.base.utils.load_yaml(release.compose_file.read_text())
                    live[0] = new_id if view['services']['openwebui']['image'] == 'chat:frontend-new' else old_id

            def healthy():
                if release.stage == 'health':
                    raise RuntimeError('frontend_public_readiness_failed')
                return {'healthy': True}

            release.image_id = lambda: live[0]
            release.source_hashes = lambda *_: release.s['expected_source']
            release.compose = compose
            release.healthy = healthy
            release.run = lambda *_args, **_kwargs: '/data'
            check = module.base.check
            # Windows 临时目录不实现 POSIX 0700；仅在夹具里替代该断言，生产入口仍检查权限。
            fixture_check = lambda condition, reason: check(condition or
                (os.name == 'nt' and reason == 'unsafe_receipt_directory'), reason)
            with (
                mock.patch.object(release, 'build', return_value=(context, new_id)),
                mock.patch.object(module.base.utils, '_linux_lock', lambda _stream: nullcontext()),
                mock.patch.object(module.base, 'check', side_effect=fixture_check),
            ):
                with self.assertRaisesRegex(RuntimeError, 'activation_failed'):
                    release.deploy()
            restored = release.compose_file.read_text()
            self.assertEqual(module.base.utils.load_yaml(restored), module.base.utils.load_yaml(original))
            self.assertTrue(restored.endswith('  other:\n    image: other:unchanged\n'))
            self.assertEqual(live[0], old_id)
            self.assertEqual([args[-1] for args in calls if args[0] == 'up'], ['openwebui', 'openwebui'])
            receipt = json.loads((release.run_dir / 'receipt.json').read_text())
            self.assertFalse(receipt['success'])
            self.assertTrue(receipt['rollback_healthy'])

if __name__ == '__main__': unittest.main()
