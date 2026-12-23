(() => {
	const fastKey = '__plChatInitialConfig';
	/* unified-browser */
	// 普通游客首页才显示提前登录；回跳、草稿、已有会话和嵌入页仍由 Chat 处理。
	function isFreshHome() {
		return window.top === window && location.href === 'https://chat.pingxingxian.space/' &&
			!document.cookie.split(';').some((item) => item.trimStart().startsWith('token=')) &&
			localStorage.getItem('token') === null && localStorage.getItem('redirectPath') === null &&
			sessionStorage.getItem(DRAFT_KEY) === null;
	}
	// 首次进入且主应用尚未接手时，先启动同一条主站状态监听。回跳和换号只由原应用处理。
	function startHomeLogin() {
		let receive = (state) => {
			// 另一标签刚写入凭据时丢弃旧结果，让主应用按新身份重建监听。
			if (!isFreshHome()) {
				stop();
				delete window.__plTakeHomeSession;
				return;
			}
			void syncUnifiedSession(state).catch(() => console.warn('main_unified_state_unavailable'));
		};
		const stop = watchUnifiedSession((state) => receive(state));
		// 应用就绪后沿用当前帧和在途请求，不再查询一次，也不缓存上次的身份结果。
		window.__plTakeHomeSession = (onState) => {
			delete window.__plTakeHomeSession;
			receive = onState;
			return stop;
		};
	}
	try {
		if (!isFreshHome() || typeof AbortSignal.timeout !== 'function') return;
		// 复用 HTML 的预取结果，原启动流程单次接手同一 Response，后续刷新仍重新请求。
		const request = fetch('/api/config', {
			method: 'GET', credentials: 'include', signal: AbortSignal.timeout(12000),
			headers: { 'Content-Type': 'application/json' }
		});
		window[fastKey] = request.then((response) => response.clone());
		void window[fastKey].catch(() => {}); // 主应用接手时仍会收到同一个失败结果。
		void request.then(async (response) => {
			if (!response.ok || response.redirected) return;
			const config = await response.json();
			if (config?.status !== true || config.features?.main_unified_login !== true || !isFreshHome()) return;
			if (window[fastKey]) startHomeLogin();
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
					if (!event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey && isFreshHome()) {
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
