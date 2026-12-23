// 仅交换固定主站的非敏感会话状态；凭据只经原生 OIDC 顶层跳转，不进入消息或地址。
export const MAIN_ORIGIN = 'https://pingxingxian.space';
export const CHAT_ORIGIN = 'https://chat.pingxingxian.space';
export const STATE_TYPE = 'pl:unified-session';
export const UNIFIED_LOCAL_EXPIRY_EVENT = 'pl:unified-local-expiry';
export const UNIFIED_SESSION_PATH = '/api/v1/auths/unified/session';
export const DRAFT_KEY = 'pl:unified-guest-draft.v1';
const MAX_DRAFT = 20000;
const EPOCH_KEY = 'pl:unified:epoch';
const ATTEMPT_KEY = 'pl:unified:oidc-attempt';
let knownEpoch = '';
let generation = 0;

function browserTokenCookie(environment) {
	return /(?:^|;\s*)token=([^;]*)/.exec(environment.document.cookie)?.[1] || null;
}

/** 回跳的新 Cookie 还未被原生回调消费时，即使本地有旧令牌，也由回调先处理。 */
export function hasPendingUnifiedCallback(environment = globalThis) {
	if (environment.location.pathname !== '/auth') return false;
	const cookie = browserTokenCookie(environment);
	return new URLSearchParams(environment.location.search).has('mfa') ||
		Boolean(cookie && cookie !== environment.localStorage.getItem('token'));
}

/** 接受同源站内返回地址；拒绝协议、认证回环及跨站地址。 */
export function safeReturn(value) {
	if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//') || /[\\\x00-\x20]|%2f|%5c|%0[ad]/i.test(value)) return '/';
	const target = new URL(value, CHAT_ORIGIN);
	return target.origin === CHAT_ORIGIN && !target.pathname.startsWith('/oauth/') && !target.pathname.startsWith('/auth')
		? target.pathname + target.search + target.hash : '/';
}

/** 只保留本标签页游客新写的纯文本，不读取旧账号 chat-input/附件或自动发送。 */
export function saveGuestDraft(text, storage = sessionStorage) {
	const value = typeof text === 'string' ? text.slice(0, MAX_DRAFT) : '';
	// 自动接续或用户清空输入时不留空草稿，否则回跳会为恢复草稿等完整模型列表。
	if (value === '') {
		storage.removeItem(DRAFT_KEY);
		return;
	}
	storage.setItem(DRAFT_KEY, JSON.stringify({ version: 1, text: value }));
}

/** 恢复独立游客草稿；坏数据保留原值，不冒充聊天记录或自动发消息。 */
export function readGuestDraft(storage = sessionStorage) {
	try {
		const value = JSON.parse(storage.getItem(DRAFT_KEY) || 'null');
		return value?.version === 1 && typeof value.text === 'string' ? value.text.slice(0, MAX_DRAFT) : '';
	} catch { return ''; }
}

/** 只在空的新对话中显式取回草稿，不提交消息，也不读取旧账号的输入缓存。 */
export function consumeGuestDraft(storage = sessionStorage) {
	const text = readGuestDraft(storage);
	try { storage.removeItem(DRAFT_KEY); } catch { /* 无持久化时由当前页面保留。 */ }
	return text;
}

/** 当前浏览器换号/退出只清理本地私有 UI 缓存；保留语言、主题和无关站点存储。 */
export function clearPrivateState(environment = globalThis) {
	const oldToken = environment.localStorage.getItem('token');
	// 存储访问失败交给调用方显示恢复状态；不能清不掉旧凭据还接续新账号。
	for (const key of Object.keys(environment.localStorage)) {
		if (key.startsWith('chat-input') || ['token', 'settings', 'selectedModels', 'selectedTerminalId', 'redirectPath'].includes(key)) environment.localStorage.removeItem(key);
	}
	// 原生草稿和待接续工具也在 sessionStorage，不能在 B 的新对话中恢复 A 的内容。
	for (const key of Object.keys(environment.sessionStorage)) {
		if (key.startsWith('chat-input') || [DRAFT_KEY, 'selectedModels', 'pl:model-authorization:auto-attempted', 'pendingOAuthToolId', 'oauthRedirectInProgressToolId'].includes(key)) environment.sessionStorage.removeItem(key);
	}
	// 另一个标签页或登录回调可能已写入新 Cookie；浏览器只清本次旧令牌。
	if (oldToken && browserTokenCookie(environment) === oldToken) {
		environment.document.cookie = 'token=; Max-Age=0; path=/';
	}
}

/** 仅在原生回调已向后端核实新令牌后调用；返回 true 时须重新进入页面以丢弃旧内存状态。 */
export function acceptUnifiedCallback(token, environment = globalThis) {
	const previous = environment.localStorage.getItem('token');
	if (token === previous) return false;
	++generation;
	if (previous) clearPrivateState(environment);
	knownEpoch = '';
	environment.localStorage.removeItem(EPOCH_KEY);
	return Boolean(previous);
}

/** 读取自己的 JWT 声明仅用于决定必须清旧 UI，绝不据此前端内容授予登录或权限。 */
function localClaims(token, environment) {
	try {
		const encoded = token.split('.')[1].replaceAll('-', '+').replaceAll('_', '/');
		return JSON.parse(environment.atob(encoded));
	} catch { return {}; }
}

/** 用指定的 fetch 只复核 Chat 会话，不读取用户资料、不续写 Cookie。网络故障返回 null。 */
export async function checkUnifiedSession(token, request) {
	try {
		return await request(UNIFIED_SESSION_PATH, {
			credentials: 'same-origin', redirect: 'error', cache: 'no-store',
			headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(4000)
		});
	} catch {
		return null;
	}
}

/** 接续主站身份；首页首次回信可复用同一令牌的在途检查，后续聚焦与过期通知必须重新核实。 */
export async function syncUnifiedSession(state, environment = globalThis, initial = null) {
	if (!state.available) return { available: false };
	// 原生回调仍负责消费 Cookie/MFA；状态 frame 不能在其完成前发起第二次 OIDC。
	if (hasPendingUnifiedCallback(environment)) {
		++generation;
		return { callback: true };
	}
	const current = ++generation;
	const token = environment.localStorage.getItem('token');
	// 跨标签登录可能恰好发生在状态帧加载期间；旧回信不得拿来清理新会话。
	if (initial && initial.token !== token) return { cancelled: true };
	const isCurrent = () => {
		if (current !== generation || token !== environment.localStorage.getItem('token') || hasPendingUnifiedCallback(environment)) return false;
		// 预检不跟随应用内导航，也不覆盖另一标签刚收到、尚未转为 HttpOnly 的回跳凭据。
		if (!initial) return true;
		const cookie = browserTokenCookie(environment);
		return environment.location.pathname === '/' && !environment.location.search && !environment.location.hash && (!cookie || cookie === token);
	};
	if (initial && !isCurrent()) return { cancelled: true };
	const local = token ? localClaims(token, environment) : {};
	// 恢复标记仅用于请求后端再核白名单/直连；前端自称恢复不能授予任何权限。
	if (token && local.pl_unified_recovery === true) {
		const response = await checkUnifiedSession(token, environment.fetch.bind(environment));
		if (!isCurrent()) return { cancelled: true };
		if (!response || (!response.ok && response.status !== 401)) return { available: false };
		if (response.ok) {
			const value = await response.json();
			if (!isCurrent()) return { cancelled: true };
			if (value.recovery === true) return { recovery: true };
		}
	}
	const previous = knownEpoch || environment.localStorage.getItem(EPOCH_KEY);
	const changed = token && (!state.authenticated || local.pl_unified?.subject !== state.subject || (previous && previous !== state.auth_epoch));
	if (changed) {
		environment.dispatchEvent?.(new Event('pl:unified-private-reset'));
		// 清理请求不要求旧 Main 仍有效；即使网络故障也先撤旧私有 UI，不能串到新账号。
		try { await environment.fetch('/api/v1/auths/unified/local-signout', { method: 'POST', credentials: 'omit', headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(4000) }); } catch { /* Main 已明确身份变化；旧凭据服务端仍受绑定复核。 */ }
		if (!isCurrent()) return { cancelled: true };
		try { clearPrivateState(environment); } catch { return { storage_unavailable: true }; }
	}
	if (!state.authenticated) {
		knownEpoch = '';
		environment.localStorage.removeItem(EPOCH_KEY);
		environment.sessionStorage.removeItem(ATTEMPT_KEY);
		if (changed) environment.location.replace('/');
		return { authenticated: false };
	}
	if (token && !changed) {
		const response = await (initial?.response ?? checkUnifiedSession(token, environment.fetch.bind(environment)));
		if (!isCurrent()) return { cancelled: true };
		// 仅明确的 401 证明会话失效；限流、网关故障和不完整响应都不能触发自动退出。
		if (!response || (!response.ok && response.status !== 401)) return { available: false };
		if (response.ok) {
			const value = await response.json();
			if (!isCurrent()) return { cancelled: true };
			if (value.recovery === true) return { recovery: true };
			if (value.subject === state.subject && value.unified === true) {
				knownEpoch = state.auth_epoch; environment.localStorage.setItem(EPOCH_KEY, knownEpoch);
				environment.sessionStorage.removeItem(ATTEMPT_KEY); return { authenticated: true };
			}
			if (value.unified !== true || !value.subject) return { available: false };
		}
		environment.dispatchEvent?.(new Event('pl:unified-private-reset'));
		try { clearPrivateState(environment); } catch { return { storage_unavailable: true }; }
	}
	if (environment.sessionStorage.getItem(ATTEMPT_KEY) === state.auth_epoch) return { needs_action: true };
	environment.sessionStorage.setItem(ATTEMPT_KEY, state.auth_epoch);
	knownEpoch = state.auth_epoch; environment.localStorage.setItem(EPOCH_KEY, knownEpoch);
	loginForFeature(readGuestDraft(environment.sessionStorage), environment);
	return { pending: true };
}

/** 固定 Main 单次退出票据直达，不套用原生 OP 的 post_logout_redirect 参数。 */
export function isMainLogout(value) {
	try { const url = new URL(value); return url.origin === MAIN_ORIGIN && !url.username && !url.password && url.pathname === '/auth/unified/logout' && !url.hash && url.searchParams.getAll('ticket').length === 1 && /^[A-Za-z0-9_-]{32,128}$/.test(url.searchParams.get('ticket') || '') && [...url.searchParams.keys()].every(key => key === 'ticket'); } catch { return false; }
}

/** 主动使用受限功能才进入原生 OIDC；返回地址保留在 Chat 自己的存储中。 */
export function loginForFeature(text = '', environment = globalThis) {
	// 不能保留草稿时先由界面提示复制，用户确认后可使用空草稿继续登录。
	saveGuestDraft(text, environment.sessionStorage);
	environment.localStorage.setItem('redirectPath', safeReturn(environment.location.pathname + environment.location.search + environment.location.hash));
	environment.location.assign('/oauth/oidc/login');
}

/** 有界主站状态 frame；同一 epoch 去重，不把不可用或超时当退出。 */
export function watchUnifiedSession(onState, environment = globalThis) {
	const requestId = environment.crypto.randomUUID().replaceAll('-', '');
	const frame = environment.document.createElement('iframe');
	frame.hidden = true;
	frame.title = '主站登录状态';
	frame.referrerPolicy = 'no-referrer';
	frame.src = `${MAIN_ORIGIN}/auth/unified/state?client=chat&request_id=${requestId}`;
	let pending = false;
	let destroyed = false;
	let timer;
	const notify = (state) => { if (!destroyed) onState(state); };
	const refresh = () => {
		if (destroyed || pending) return;
		pending = true;
		timer = environment.setTimeout(() => { pending = false; notify({ available: false }); }, 7000);
		frame.contentWindow?.postMessage({ type: 'pl:unified-session:refresh', version: 1, request_id: requestId }, MAIN_ORIGIN);
	};
	const message = (event) => {
		const state = event.data;
		if (event.origin !== MAIN_ORIGIN || event.source !== frame.contentWindow || state?.type !== STATE_TYPE ||
			state.version !== 1 || state.request_id !== requestId || typeof state.available !== 'boolean') return;
		environment.clearTimeout(timer); pending = false;
		if (!state.available) { notify({ available: false }); return; }
		if (typeof state.authenticated !== 'boolean' || (state.authenticated ?
			(typeof state.subject !== 'string' || !state.subject || state.subject.length > 128 || typeof state.auth_epoch !== 'string' || !state.auth_epoch || state.auth_epoch.length > 128) :
			(state.subject !== null || state.auth_epoch !== null))) return;
		// 同状态在 focus 后仍需复核本地后端，允许从 authority 暂不可用恢复；OIDC 尝试另按 epoch 去重。
		notify(state);
	};
	environment.window.addEventListener('message', message);
	environment.window.addEventListener('focus', refresh);
	// 本地会话先过期时，不等下次聚焦；沿用既有单次状态读取和跳转去重。
	environment.window.addEventListener(UNIFIED_LOCAL_EXPIRY_EVENT, refresh);
	frame.addEventListener('load', refresh);
	environment.document.body.appendChild(frame);
	refresh();
	return () => {
		destroyed = true; environment.clearTimeout(timer);
		environment.window.removeEventListener('message', message);
		environment.window.removeEventListener('focus', refresh);
		environment.window.removeEventListener(UNIFIED_LOCAL_EXPIRY_EVENT, refresh); frame.remove();
	};
}
