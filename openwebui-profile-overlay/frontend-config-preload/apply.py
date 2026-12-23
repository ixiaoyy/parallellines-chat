"""首页提前读取配置和统一会话，失效令牌可在完整 Chat 初始化前接续。"""
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).parent
APP = "src/app.html"
API = "src/lib/apis/index.ts"
LAYOUT = "src/routes/+layout.svelte"
AUTH = "src/routes/auth/+page.svelte"
ANCHOR = b'\t\t<meta name="robots" content="noindex,nofollow" />\n'
# 静态 preload 会先于脚本发送，并可能被带 Authorization 的回跳请求复用；回跳只由脚本发起。
PRELOAD = br"""		<script id="pl-config-preload">
			if (location.href !== 'https://chat.pingxingxian.space/auth' || window.top !== window ||
				!/(?:^|;\s*)token=[^;]+/.test(document.cookie)) {
				const link = document.createElement('link');
				link.rel = 'preload';
				link.href = '/api/config';
				link.as = 'fetch';
				link.crossOrigin = 'use-credentials';
				document.head.append(link);
			}
			if (location.href === 'https://chat.pingxingxian.space/' && window.top === window) {
				const main = document.createElement('link');
				main.rel = 'preconnect';
				main.href = 'https://pingxingxian.space';
				document.head.append(main);
			}
		</script>
"""
GUEST_STYLE = b'''\t\t<style>
\t\t\t.pl-guest-login { position: absolute; inset-block-start: 14px; inset-inline-end: 24px;
\t\t\t\tdisplay: inline-grid; place-items: center; min-inline-size: 64px; min-block-size: 44px;
\t\t\t\tpadding-inline: 12px; border: 1px solid currentColor; border-radius: 10px;
\t\t\t\tbackground: Canvas; color: CanvasText; font: 600 14px system-ui, sans-serif; text-decoration: none; }
\t\t\t.pl-guest-login:focus-visible { outline: 2px solid currentColor; outline-offset: 3px; }
\t\t</style>
'''
CONFIG_BEFORE = b"""export const getBackendConfig = async (signal?: AbortSignal) => {
\tlet error = null;

\tconst res = await fetch(`${WEBUI_BASE_URL}/api/config`, {"""
CONFIG_AFTER = """export const getBackendConfig = async (signal?: AbortSignal) => {
\tlet error = null;
\tconst url = `${WEBUI_BASE_URL}/api/config`;
\tconst browser = typeof window === 'undefined' ? null : window as Window & { __plChatInitialConfig?: Promise<Response> };
\tlet initial: Promise<Response> | undefined;
\t// 只接手同源首次请求一次；重试、登录后读取和运行时其它 API 仍走原来的 fetch。
\tif (browser?.__plChatInitialConfig && new URL(url, browser.location.href).href === `${browser.location.origin}/api/config`) {
\t\tinitial = browser.__plChatInitialConfig;
\t\tdelete browser.__plChatInitialConfig;
\t}
\tconst res = await (initial ?? fetch(url, {""".encode()
CONFIG_CLOSE = b"\n\t})\n\t\t.then(async (res) => {"


def once(source, before, after):
    if source.count(before) != 1:
        raise ValueError("config_preload_source_drift")
    return source.replace(before, after, 1)


def callback_layout(source):
    """只在明确的统一登录回跳上并行准备用户与首页代码。回调页一次性接手验证结果。"""
    source = once(source, b"import { goto } from '$app/navigation';",
                  b"import { goto, preloadCode } from '$app/navigation';")
    source = once(source, b"const bootstrapRequests = createBootstrapRequests();", """
	const bootstrapRequests = createBootstrapRequests();
	// 仅在本次 Svelte 组件树内传递，不能把用户资料或登录令牌放在全局对象上。
	let homeCallback = null;
	setContext('pl:home-callback', () => {
		const pending = homeCallback;
		homeCallback = null;
		return pending;
	});""".strip().encode())
    source = once(source, b"value?.features?.main_unified_login && !stopState",
                  b"value?.features?.main_unified_login && !homeCallback && !stopState")
    source = once(source, b"if (localStorage.token && !($config.features?.main_unified_login",
                  b"if (!homeCallback && localStorage.token && !($config.features?.main_unified_login")
    return once(source, b"\t\t// Initialize i18n even if we didn't get a backend config,", r"""
		// 先确认配置带身份且与新 Cookie 绑定，再与语言包并行复核会话。换号、错误和 MFA 沿用原页面。
		const matches = window.__plChatCallbackMatches;
		delete window.__plChatCallbackMatches;
		if (matches && backendConfig?.features?.main_unified_login === true &&
			typeof backendConfig.features.enable_api_keys === 'boolean' && location.pathname === '/auth' &&
			!location.search && !location.hash && localStorage.getItem('token') === null &&
			localStorage.getItem('redirectPath') === '/') {
			const token = /(?:^|;\s*)token=([^;]+)/.exec(document.cookie)?.[1];
			if (token && matches(token)) {
				// 只预热静态代码；失败由原生 goto 加载和报错，不提前请求会话历史或模型。
				void preloadCode('/').catch(() => {});
				const result = getSessionUserForBootstrap(token, bootstrapRequests.signal)
					.then(value => ({ value }), error => ({ value: null, unavailable: error?.status !== 401 }));
				homeCallback = { token, result };
			}
		}
		// Initialize i18n even if we didn't get a backend config,""".encode())


def callback_page(source):
    """在原生登录页核实同账号和回跳地址，只对匹配的首页接续省去重复配置。"""
    source = once(source, b"const setSessionUser = async (sessionUser, redirectPath: string | null = null) => {",
                  b"""const takeHomeCallback = getContext<() => {
		token: string;
		result: Promise<{ value: Awaited<ReturnType<typeof getSessionUser>>; unavailable?: boolean }>;
	} | null>('pl:home-callback');
	const setSessionUser = async (sessionUser, redirectPath: string | null = null, reuseConfig = false) => {""")
    source = once(source, b"await config.set(await getBackendConfig());",
                  """// 重发同一已验证配置以启动状态监听；密码、MFA 和非首页回跳仍重新读取。
			await config.set(reuseConfig ? $config : await getBackendConfig());""".encode())
    source = once(source, b"const token = getCookie('token');",
                  """// 用户接口可将新 Cookie 转成 HttpOnly，仍由原回调核验预取时的身份。
		const pending = takeHomeCallback();
		const token = pending?.token ?? getCookie('token');""".encode())
    source = once(source, b"const localTokenAtRequest = localStorage.getItem('token');",
                  b"const localTokenAtRequest = pending ? null : localStorage.getItem('token');")
    source = once(source, b"const sessionUser = await getSessionUser(token).catch((error) => {",
                  b"""const checked = await pending?.result;
		const sessionUser = checked ? checked.value : await getSessionUser(token).catch((error) => {""")
    source = once(source, b"if (!sessionUser) {", """if (pending && (!sessionUser || localStorage.getItem('token') !== null ||
			localStorage.getItem('redirectPath') !== '/' || location.pathname !== '/auth' || location.search || location.hash)) {
			// 跨标签换号或验证失败不沿用旧配置，留在原生登录页供手动重试。
			toast.error($i18n.t(checked?.unavailable ? 'Session verification is temporarily unavailable.' : 'Session expired. Please sign in again.'));
			return;
		}
		if (!sessionUser) {""".encode())
    return once(source, b"await setSessionUser(sessionUser, redirectPath || null);",
                b"await setSessionUser(sessionUser, redirectPath || null, !!pending);")


def transform(relative, source, browser=None):
    """首屏与应用使用同版统一登录协议，首查只交给当前页面的首次状态回信。"""
    if relative == APP:
        result = once(source, ANCHOR, ANCHOR + PRELOAD + GUEST_STYLE)
        script = (HERE / "guest-entry.js").read_bytes().replace(b"\r\n", b"\n").rstrip()
        # 原模块无导入依赖，内联进闭包，避免为提前登录增加一次脚本往返或维护两份身份校验。
        if not browser or b"</script" in browser.lower() or b"\nimport " in browser:
            raise ValueError("invalid_inline_unified_browser")
        script = once(script, b"/* unified-browser */", browser.replace(b"\nexport ", b"\n"))
        return once(result, b"\t</body>", b"\t\t<script>\n" + script + b"\n\t\t</script>\n\t</body>")
    if relative == AUTH:
        return callback_page(source)
    if relative == LAYOUT:
        source = callback_layout(source)
        result = once(source, b"stopState = watchUnifiedSession((state) => {",
                      b"stopState = (window.__plTakeHomeSession ?? watchUnifiedSession)((state, initial) => {")
        result = once(result, b"void syncUnifiedSession(state).then(",
                      b"void syncUnifiedSession(state, window, initial).then(")
        # 仅当前令牌直读原生会话得到 401 时省去同接口复查；业务请求的 401 仍按原规则二次确认。
        return once(result, b"(await isCurrentSessionUnauthorized(originalFetch)) &&",
                    b"""((requestToken && !response.redirected && init?.method === 'GET' &&
                    response.url === new URL(`${WEBUI_API_BASE_URL}/auths/`, location.href).href &&
                    resolveFetchHeaders(input, init).get('authorization') === `Bearer ${requestToken}`) ||
                    await isCurrentSessionUnauthorized(originalFetch)) &&""")
    prefix, match, body = source.partition(CONFIG_BEFORE)
    if not match or body.count(CONFIG_BEFORE):
        raise ValueError("config_preload_source_drift")
    options, match, rest = body.partition(CONFIG_CLOSE)
    if not match:
        raise ValueError("config_preload_source_drift")
    return (prefix + CONFIG_AFTER + options + b"\n\t}))\n\t\t.then(async (res) => {"
            b"\n\t\t\tif (signal?.aborted) throw signal.reason;" + rest)


def apply(root, check=False):
    """核对同批次 HTML 与 API 接线；不跨页面或跨账号缓存配置。"""
    root = Path(root).resolve(strict=True)
    expected = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))["files"]
    pending = {}
    browser = (root / "src/lib/apis/main-unified-browser.mjs").read_bytes()
    for relative in (APP, API, LAYOUT, AUTH):
        target = root / relative
        if target.is_symlink() or not target.resolve().is_relative_to(root):
            raise ValueError("config_preload_invalid_app_path")
        source = target.read_bytes()
        if hashlib.sha256(source).hexdigest() != expected[relative]["before_sha256"]:
            raise ValueError(f"config_preload_source_drift:{relative}")
        result = transform(relative, source, browser)
        if hashlib.sha256(result).hexdigest() != expected[relative]["after_sha256"]:
            raise ValueError(f"config_preload_result_drift:{relative}")
        pending[target] = result
    if not check:
        for target, result in pending.items():
            target.write_bytes(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    apply(args.root, args.check)
