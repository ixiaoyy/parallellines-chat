const CLIENT = 'parallellines-chat';
const opaque = value => typeof value === 'string' && /^[A-Za-z0-9_-]{32,128}$/.test(value);
export class MainAuthorityError extends Error {
  constructor(code = 'main_authority_unavailable') { super(code); this.code = code; }
}

/** Only the trusted Main API can supply an identity, binding, or absolute expiry. */
export function validateIdentity(value, { bindingId, subject, requireName = false, now = Date.now() } = {}) {
  if (!value || typeof value !== 'object' || value.active !== true ||
      typeof value.sub !== 'string' || !value.sub || value.sub.length > 128 ||
      !opaque(value.binding_id) || !Number.isSafeInteger(value.auth_expires_at) ||
      value.auth_expires_at <= Math.floor(now / 1000) ||
      (bindingId !== undefined && value.binding_id !== bindingId) ||
      (subject !== undefined && value.sub !== subject) ||
      (requireName && (typeof value.name !== 'string' || value.name.length > 256))) {
    throw new MainAuthorityError('main_binding_inactive');
  }
  // 兼容旧主站不含角色的响应；字段一旦存在，必须通过主站角色白名单。
  if (Object.hasOwn(value, 'role') && !['user', 'moderator', 'admin'].includes(value.role)) {
    throw new MainAuthorityError('main_role_invalid');
  }
  if (Object.hasOwn(value, 'unified_browser') && typeof value.unified_browser !== 'boolean') {
    throw new MainAuthorityError('main_unified_context_invalid');
  }
  return {
    sub: value.sub, binding_id: value.binding_id, auth_expires_at: value.auth_expires_at,
    ...(typeof value.name === 'string' ? { name: value.name } : {}),
    ...(typeof value.username === 'string' ? { username: value.username } : {}),
    email_verified: value.email_verified === true,
    ...(value.phone_verified === true ? { phone_verified: true } : {}),
    ...(value.email_verified === true && typeof value.email === 'string' ? { email: value.email } : {}),
    ...(Object.hasOwn(value, 'role') ? { role: value.role } : {}),
    ...(Object.hasOwn(value, 'unified_browser') ? { unified_browser: value.unified_browser } : {}),
  };
}

/** 主站审批只转发唯一、形状合法的中央 Cookie，不携带其他 Cookie 或主站访问令牌。 */
export function mainSessionCookie(header, secure) {
  const name = secure ? '__Host-pl-unified=' : 'pl-unified-local=';
  const entries = (header || '').split(';').map(part => part.trim()).filter(part => part.startsWith(name));
  if (entries.length !== 1) return null;
  const parts = entries[0].slice(name.length).split('.');
  return parts.length === 2 && parts.every(opaque) ? entries[0] : null;
}

/** Backend-only bridge. No primary JWT, browser identity, or positive liveness cache is accepted. */
export function createMainBridge({ apiRoot, bridgeSecret, timeoutMs = 1000, fetchImpl = globalThis.fetch }) {
  const root = new URL(apiRoot);
  if (root.username || root.password || root.search || root.hash || /[\r\n]/.test(bridgeSecret || '') ||
      typeof bridgeSecret !== 'string' || bridgeSecret.length < 32) throw new MainAuthorityError('invalid_bridge_configuration');
  root.pathname = root.pathname.replace(/\/$/, '');
  // 两类请求共用响应上限与总超时，浏览器审批和受信兑换各自组装凭据，不能混用。
  async function request(path, headers, payload) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetchImpl(root.href.replace(/\/$/, '') + path, {
        method: 'POST', redirect: 'error', cache: 'no-store', signal: controller.signal,
        headers: { ...headers, 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(payload),
      });
      const loginRequired = path === '/auth/unified/chat-approve' && response.status === 401;
      if (!response.ok && !loginRequired) { await response.body?.cancel(); throw new MainAuthorityError('main_binding_rejected'); }
      const reader = response.body?.getReader();
      if (!reader) throw new MainAuthorityError();
      const chunks = []; let size = 0;
      try {
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          size += value.byteLength;
          if (size > 16384) { await reader.cancel(); throw new MainAuthorityError(); }
          chunks.push(Buffer.from(value));
        }
      } finally { reader.releaseLock(); }
      const envelope = JSON.parse(Buffer.concat(chunks).toString('utf8'));
      // 仅明确的匿名结果可进入主站登录；权限拒绝、上游异常和格式错误不得自动重放审批。
      if (loginRequired) {
        if (envelope?.error?.code === 'unified_login_required') return null;
        throw new MainAuthorityError('main_binding_rejected');
      }
      if (!envelope || !Object.hasOwn(envelope, 'data') || (path === '/auth/unified/chat-approve' && !envelope.data)) throw new MainAuthorityError();
      return envelope.data;
    } catch (error) {
      throw error instanceof MainAuthorityError ? error : new MainAuthorityError();
    } finally { clearTimeout(timer); }
  }
  /** 仅用于原有受信服务协议，服务密钥不参与浏览器 Cookie 审批。 */
  function post(suffix, payload) {
    return request('/auth/chat-sso/' + suffix, { Authorization: `Bearer ${bridgeSecret}` }, { client_id: CLIENT, ...payload });
  }
  return Object.freeze({
    /** 将浏览器的同源审批交给固定主站接口；返回当前交互的一次码，未登录返回 null。 */
    async approveChat(interactionId, origin, cookie) {
      if (origin !== root.origin || !cookie || mainSessionCookie(cookie, root.protocol === 'https:') !== cookie) {
        throw new MainAuthorityError('invalid_browser_context');
      }
      const value = await request('/auth/unified/chat-approve', { Origin: origin, Cookie: cookie }, { interaction_id: interactionId });
      if (value === null) return null;
      if (value?.interaction_id !== interactionId || !opaque(value.approval_code) ||
          value.finish_url !== root.origin + '/auth/oidc/interaction/finish') throw new MainAuthorityError('invalid_approval');
      return value.approval_code;
    },
    async exchange({ interactionId, approvalCode }) {
      return validateIdentity(await post('exchange', { interaction_id: interactionId, approval_code: approvalCode }), { requireName: true });
    },
    async sessionState(identity) {
      return validateIdentity(await post('session-state', { binding_id: identity.binding_id }), {
        bindingId: identity.binding_id, subject: identity.sub,
      });
    },
    /** 新 RP 复核只把明确 active:false 当退出；异常资料、网络和权限故障均不可用。 */
    async bindingState(identity) {
      const data = await post('session-state', { binding_id: identity.binding_id });
      if (data && typeof data === 'object' && data.active === false) return { active: false };
      try {
        return { active: true, ...validateIdentity(data, { bindingId: identity.binding_id, subject: identity.sub }) };
      } catch { throw new MainAuthorityError(); }
    },
    /** 仅为已核主站绑定申请一次短期退出票据，不将主站服务密钥交给 RP。 */
    async logoutTicket(identity, returnUri) {
      const data = await post('unified-logout-ticket', { binding_id: identity.binding_id, return_uri: returnUri });
      const expected = new URL(root.origin + '/auth/unified/logout');
      let target;
      try { target = new URL(data?.logout_url); } catch { throw new MainAuthorityError(); }
      if (target.origin !== expected.origin || target.pathname !== expected.pathname || target.hash ||
          target.username || target.password || data?.expires_in !== 60 ||
          target.searchParams.getAll('ticket').length !== 1 || [...target.searchParams.keys()].some(key => key !== 'ticket') || !opaque(target.searchParams.get('ticket'))) throw new MainAuthorityError();
      return { logout_url: target.href, expires_in: 60 };
    },
  });
}
