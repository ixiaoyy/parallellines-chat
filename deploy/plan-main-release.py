"""Compute component scope without building, publishing or reading runtime data."""
import re
import subprocess
import sys


def classify(paths):
    """已知纯浏览器叠加层可独立构建；混合层和发布配方改动按需等待后端。"""
    frontend = backend = False
    for path in paths:
        name = path.rsplit('/', 1)[-1]
        if (path.startswith('docs/') or name.endswith(('.md', '.test.mjs')) or
                name.startswith('test_') or name == 'browser-smoke.mjs'):
            continue
        if re.fullmatch(r'openwebui-profile-overlay/frontend-(performance|bootstrap|auth-recovery|i18n|chat-rooms|'
                        r'chat-error-guidance|model-capabilities|config-preload|home-startup|comfort-ui|browser-icons)/.+', path):
            frontend = True
        elif path.startswith('openwebui-profile-overlay/frontend-silent-recovery/') and not path.endswith('/apply_backend.py'):
            frontend = True
        elif path in {'deploy/frontend-release-recipe.json', 'deploy/build-chat-frontend.mjs',
                      'deploy/frontend-build-artifacts.mjs', 'deploy/package-chat-frontend-release.py'}:
            frontend = True
        elif path.startswith(('openwebui-profile-overlay/unified-login/',
                              'openwebui-profile-overlay/personal-connections/')):
            # 两个混合层的清单同时约束前后端；纯界面资源不触发镜像构建。
            frontend |= not path.endswith(('.py', '.sh')) or path.endswith(('/apply.py', '/frontend.py'))
            backend |= (path.endswith(('.py', '.sh', '/manifest.json')) and not path.endswith('/frontend.py'))
        elif path.startswith('openwebui-profile-overlay/gemini-live-preview/'):
            if not path.endswith(('.py', '/manifest.json')):
                raise ValueError('Gemini Live browser changes require the existing explicit Gemini release')
            backend = True
        elif path in {'deploy/Dockerfile.backend', 'openwebui-profile-overlay/apply.py',
                      'openwebui-profile-overlay/apply_memory_optimization.py',
                      'openwebui-profile-overlay/apply_responses.py', 'openwebui-profile-overlay/apply_model_auth.py',
                      'openwebui-profile-overlay/apply_openrouter_free.py', 'openwebui-profile-overlay/main_model_auth.py',
                      'openwebui-profile-overlay/main_model_silent_recovery.py', 'openwebui-profile-overlay/main_profile_sync.py',
                      'openwebui-profile-overlay/frontend-silent-recovery/apply_backend.py'}:
            backend = True
        elif path.startswith(('openwebui-profile-overlay/umami/', 'openwebui-profile-overlay/traffic-analytics/')):
            frontend = True
        elif path.startswith('identity-bridge/'):
            # 签发服务由 component-main.yml 独立处理，混合提交不阻断 Chat。
            continue
        elif path.startswith('openwebui-profile-overlay/') or path == 'upstream.lock.json':
            raise ValueError('Unclassified runtime change: review the Chat release recipe')
    return frontend, backend


def main(base, revision):
    """以 GitHub push 的两个精确提交计算范围；重命名按移除与新增分别核对。"""
    if any(not re.fullmatch(r'[0-9a-f]{40}', sha) for sha in (base, revision)):
        raise ValueError('full push revisions required')
    if subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True, timeout=10).strip() != revision:
        raise ValueError('checkout does not match the push')
    raw = subprocess.check_output(['git', 'diff', '--name-only', '--no-renames', '-z', base, revision, '--'], timeout=20)
    frontend, backend = classify(raw.decode('utf-8').split('\0')[:-1])
    print(f'frontend={str(frontend).lower()}\nbackend={str(backend).lower()}')


if __name__ == '__main__':
    main(*sys.argv[1:])
