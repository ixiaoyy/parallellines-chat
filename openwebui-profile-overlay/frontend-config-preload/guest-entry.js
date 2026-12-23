(() => {
	const fastKey = '__plChatInitialConfig';
	/* unified-browser */
	// 只处理顶层空白首页；回跳、草稿、管理员恢复和有待处理工具的页面沿用原流程。
	function isPlainHome(token) {
		const cookie = browserTokenCookie(window);
		return window.top === window && location.href === CHAT_ORIGIN + '/' &&
			(!cookie || cookie === token) && localStorage.getItem('token') === token &&
			localStorage.getItem('redirectPath') === null && sessionStorage.getItem(DRAFT_KEY) === null &&
			!sessionStorage.getItem('pendingOAuthToolId') && !window.electronAPI;
	}
	// 主站状态与 Chat 会话并行读取。预检不授予身份，原应用仍须验证用户才能显示私有内容。
	function startHomeLogin(token, originalFetch) {
		// 首查由统一会话流程独立处理，不让后装的全局 401 拦截器再次读取用户资料。
		let first = token ? { token, response: checkUnifiedSession(token, originalFetch) } : null;
		let receive = (state, initial) => {
			if (!isPlainHome(token)) {
				stop();
				delete window.__plTakeHomeSession;
				return;
			}
			void syncUnifiedSession(state, window, initial).catch(() => console.warn('main_unified_state_unavailable'));
		};
		const stop = watchUnifiedSession((state) => {
			// 主应用可能已确认本地过期并清理令牌，此时仅按主站新状态决定是否接续。
			const initial = localStorage.getItem('token') === null ? null : first;
			first = null;
			// 主应用接手后的新通知也要废弃内联模块尚在等待的旧请求。
			++generation;
			receive(state, initial);
		});
		// 应用接手同一帧和首查；后续事件由应用处理，不跨请求缓存登录结果。
		window.__plTakeHomeSession = (onState) => {
			delete window.__plTakeHomeSession;
			receive = onState;
			return () => { ++generation; stop(); };
		};
	}
	try {
		const token = localStorage.getItem('token');
		// 只有从首页发起、无旧账号的标准回跳能复用配置。凭据留在闭包，只允许一次同值核对。
		const callback = browserTokenCookie(window);
		if (callback && token === null && window.top === window && location.href === CHAT_ORIGIN + '/auth' &&
			localStorage.getItem('redirectPath') === '/' && typeof AbortSignal.timeout === 'function') {
			// 原生配置接口优先以明确的 Bearer 确定用户；不复用游客配置或跨站重定向响应。
			window[fastKey] = fetch('/api/config', {
				credentials: 'include', redirect: 'error', cache: 'no-store', signal: AbortSignal.timeout(12000),
				headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${callback}` }
			});
			void window[fastKey].catch(() => {}); // 仍由启动流程展示配置错误。
			window.__plChatCallbackMatches = (candidate) => candidate === callback;
			return;
		}
		if (!isPlainHome(token) || typeof AbortSignal.timeout !== 'function') return;
		if (token && localClaims(token, window).pl_unified_recovery === true) return;
		// 复用 HTML 的预取结果，原启动流程单次接手同一 Response，后续刷新仍重新请求。
		const originalFetch = window.fetch.bind(window);
		const request = originalFetch('/api/config', {
			method: 'GET', credentials: 'include', signal: AbortSignal.timeout(12000),
			headers: { 'Content-Type': 'application/json' }
		});
		window[fastKey] = request.then((response) => response.clone());
		void window[fastKey].catch(() => {}); // 主应用接手时仍会收到同一个失败结果。
		void request.then(async (response) => {
			if (!response.ok || response.redirected) return;
			const config = await response.json();
			if (config?.status !== true || config.features?.main_unified_login !== true || !isPlainHome(token)) return;
			if (window[fastKey]) startHomeLogin(token, originalFetch);
			// 留有令牌时不能提前显示游客登录按钮，以免覆盖正在恢复的会话。
			if (token !== null) return;
			const splash = document.getElementById('splash-screen');
			if (!splash) return;
			const locale = localStorage.locale || config.default_locale || navigator.language;
			if (!/^(zh-(?:CN|Hans)|en)(?:-|$)/i.test(locale || '')) return;
			const link = document.createElement('a');
			link.href = '/oauth/oidc/login';
			link.className = 'pl-guest-login';
			link.textContent = /^zh/i.test(locale) ? '登录' : 'Sign in';
			link.addEventListener('click', (event) => {
				try {
					if (!event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey && isPlainHome(null)) {
						localStorage.setItem('redirectPath', '/');
						return; // 原生 OIDC 请求，不拉起第二套鉴权。
					}
				} catch { /* 由原生页面接手存储不可用的情形。 */ }
				event.preventDefault();
				link.remove();
			});
			// 按钮在原 splash 内，原生页面接管时一起移除，不替换已有品牌。
			splash.append(link);
		}).catch(() => {}); // 配置失败交回原启动重试，不新增错误页。
	} catch { /* 存储或浏览器特性不可用时沿用原流程。 */ }
})();
