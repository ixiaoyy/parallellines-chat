import Provider, { interactionPolicy, errors } from 'oidc-provider';
import { randomBytes } from 'node:crypto';
import { createMainBridge, mainSessionCookie, MainAuthorityError } from './main-bridge.mjs';
import { renderLoginFailure, loginFailureLanguage, loginFailureTarget } from './error-page.mjs';
import { profileEmailForClient, requireMainProfile } from './main-profile.mjs';
import { createRelyingPartySessions } from './rp-session.mjs';

const now = () => Math.floor(Date.now() / 1000);
const interactionIdPattern = /^[A-Za-z0-9_-]{8,128}$/;
const approvalPattern = /^[A-Za-z0-9_-]{32,128}$/;

function grantIdFor(ctx, token) {
  const entities = ctx.oidc.entities;
  return token?.grantId || entities.RefreshToken?.grantId || entities.AuthorizationCode?.grantId ||
    entities.AccessToken?.grantId || entities.Grant?.jti || ctx.oidc.result?.consent?.grantId;
}
function reply(res, status, code) {
  res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer' });
  res.end(JSON.stringify({ error: code }));
}
function replyFinishFailure(req, res, code, retryUrl = '/') {
  const form = (req.headers['content-type'] || '').split(';')[0].trim() === 'application/x-www-form-urlencoded';
  const html = String(req.headers.accept || '').split(',').some(part => {
    const [mime, ...params] = part.trim().toLowerCase().split(';').map(value => value.trim());
    const q = params.find(value => value.startsWith('q='));
    const quality = q === undefined ? 1 : Number(q.slice(2));
    return mime === 'text/html' && Number.isFinite(quality) && quality > 0 && quality <= 1;
  });
  if (!form || !html) return reply(res, 403, code);
  const page = renderLoginFailure(retryUrl, loginFailureLanguage(req.headers));
  res.writeHead(403, {
    'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store',
    'Referrer-Policy': 'no-referrer', 'X-Content-Type-Options': 'nosniff',
    'Content-Security-Policy': page.csp,
  });
  res.end(page.html);
}
// 表单路径按已登记客户端分离；提交时还需与签名交互中保存的客户端逐一比对。
const handoffs = new Map([
  ['parallellines-openwebui', 'chat'],
  ['parallellines-newapi', 'newapi'],
  ['parallellines-tavern', 'tavern'],
]);

/** 只对已核实的各客户端普通顶层登录提速。额外挑战、其他范围和静默恢复保留原交互。 */
function isDirectLogin(interaction, client) {
  const params = interaction?.params;
  if (!client || !params || params.client_id !== client.clientId || params.redirect_uri !== client.callbackUri ||
      params.response_type !== 'code' || params.code_challenge_method !== 'S256' || !params.state ||
      interaction.prompt?.name !== 'login' || interaction.result || interaction.lastSubmission ||
      !interactionIdPattern.test(interaction.uid)) return false;
  const scopes = new Set((params.scope || '').split(' '));
  if (!scopes.has('openid')) return false;
  if (client.clientId === 'parallellines-openwebui') return params.prompt === 'consent' && !!params.nonce;
  // New API 使用 OAuth + UserInfo，不新增 nonce 假设；Synapse 要求 OIDC nonce，二者均无离线刷新权限。
  if (params.prompt || params.max_age !== undefined || !scopes.has('profile')) return false;
  if (client.clientId === 'parallellines-tavern') return !!params.nonce && scopes.size === 2;
  return client.clientId === 'parallellines-newapi' && [...scopes].every(s => ['openid', 'profile', 'email'].includes(s));
}

/** 在发行方生成交互及签名 Cookie 后直接展示同源提交页，GET 本身绝不签发主站审批码。 */
function installLoginHandoff(provider, config, clientsById) {
  provider.use(async (ctx, next) => {
    await next();
    if (ctx.method !== 'GET' || ctx.status !== 303 || ctx.oidc?.route !== 'authorization' ||
        ctx.get('host') !== new URL(config.issuer).host ||
        ctx.get('sec-fetch-dest') !== 'document' || !ctx.get('accept').includes('text/html') ||
        !mainSessionCookie(ctx.get('cookie'), config.secureCookies)) return;
    const interaction = ctx.oidc.entities.Interaction;
    const client = clientsById.get(interaction?.params?.client_id);
    // 发行方会剔除未获同意的 offline_access；非 Chat 的额外范围仍由原登录页处理。
    if (client && !client.refreshEnabled && ctx.query.scope !== interaction.params.scope) return;
    if (!isDirectLogin(interaction, client) ||
        ctx.response.get('location') !== config.mainOrigin + '/auth/chat?interaction_id=' + interaction.uid) return;
    const nonce = randomBytes(18).toString('base64');
    const target = handoffs.get(client.clientId);
    // Synapse 完成回调后还需回到 Element，不能放宽到任意来源。
    const callbackOrigin = new URL(client.callbackUri).origin +
      (target === 'tavern' ? ' https://tavern.pingxingxian.space' : '');
    // 只允许当前脚本与固定的表单回程；浏览器只发 Origin，不能将授权参数随 Referer 传出。
    ctx.remove('Location');
    ctx.status = 200;
    ctx.type = 'html';
    ctx.set('Cache-Control', 'no-store');
    ctx.set('Referrer-Policy', 'origin');
    ctx.set('X-Content-Type-Options', 'nosniff');
    ctx.set('Content-Security-Policy', `default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self' ${callbackOrigin}; script-src 'nonce-${nonce}'; style-src 'nonce-${nonce}'`);
    const zh = loginFailureLanguage(ctx.req.headers) === 'zh-CN';
    const message = target === 'newapi' ? (zh ? '正在登录…' : 'Signing in…') :
      (zh ? '正在进入聊天…' : 'Opening chat…');
    ctx.body = `<!doctype html><html lang="${zh ? 'zh-CN' : 'en'}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>${message}</title>
<style nonce="${nonce}">body{color-scheme:light dark;margin:0;min-height:100svh;display:grid;place-items:center;
font:16px system-ui;color:CanvasText;background:Canvas}form{text-align:center}</style>
<form method="post" action="/auth/oidc/interaction/${target}">
<p role="status">${message}</p>
<input type="hidden" name="interaction_id" value="${interaction.uid}">
<button type="submit">${zh ? '继续登录' : 'Continue'}</button></form>
<script nonce="${nonce}">const button=document.querySelector('button');button.hidden=true;
setTimeout(()=>{button.hidden=false},10000);document.forms[0].submit();</script></html>`;
  });
}

/** 同源完成入口共用有界解析，快速入口只接受交互编号，拒绝浏览器提供的审批码。 */
async function finishBody(req, direct) {
  const mime = (req.headers['content-type'] || '').split(';')[0].trim();
  if (direct && mime !== 'application/x-www-form-urlencoded') throw new Error('invalid_finish_body');
  if (!['application/json', 'application/x-www-form-urlencoded'].includes(mime)) throw new Error('invalid_finish_body');
  const chunks = []; let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > 2048) throw new Error('invalid_finish_body');
    chunks.push(chunk);
  }
  const text = Buffer.concat(chunks).toString('utf8');
  let body;
  if (mime === 'application/json') body = JSON.parse(text);
  else {
    const entries = new URLSearchParams(text);
    if ([...entries.keys()].some(key => entries.getAll(key).length !== 1)) throw new Error('invalid_finish_body');
    body = Object.fromEntries(entries);
  }
  if (!body || typeof body !== 'object' || Array.isArray(body) ||
      typeof body.interaction_id !== 'string' || !interactionIdPattern.test(body.interaction_id)) throw new Error('invalid_finish_body');
  if (direct ? Object.keys(body).length !== 1 :
      (Object.keys(body).length !== 2 || typeof body.approval_code !== 'string' || !approvalPattern.test(body.approval_code))) {
    throw new Error('invalid_finish_body');
  }
  return body;
}

/** Standard OIDC OP, backed exclusively by Main approval/session-state and durable grants. */
export function createIdentityProvider({ config, store, fetchImpl }) {
  const registeredClients = config.clients;
  // Main 服务协议与外部 RP 不是同一实体；这里只接受三个明确登记的外部客户端。
  if (!Array.isArray(registeredClients) || registeredClients.some(client =>
    !['parallellines-openwebui', 'parallellines-newapi', 'parallellines-tavern'].includes(client.clientId))) {
    throw new Error('invalid_registered_clients');
  }
  const clientsById = new Map(registeredClients.map(client => [client.clientId, client]));
  const recoveryUrlFor = clientId => clientId === 'parallellines-openwebui' ? 'https://chat.pingxingxian.space/oauth/oidc/login' :
    clientId === 'parallellines-newapi' ? 'https://api.pingxingxian.space/login' :
    clientId === 'parallellines-tavern' ? 'https://tavern.pingxingxian.space/' : config.mainOrigin + '/';
  if (!registeredClients.length || clientsById.size !== registeredClients.length ||
      new Set(registeredClients.map(client => client.callbackUri)).size !== registeredClients.length ||
      new Set(registeredClients.map(client => client.clientSecret)).size !== registeredClients.length) {
    throw new Error('invalid_registered_clients');
  }
  const bridge = createMainBridge({ apiRoot: config.apiRoot, bridgeSecret: config.bridgeSecret, fetchImpl });
  const relyingPartySessions = createRelyingPartySessions({ config, store, bridge });
  const policy = interactionPolicy.base();
  // The OP session can never silently stand in for the browser's current Main identity.
  policy.get('login').checks.add(new interactionPolicy.Check(
    'main_session_confirmation', 'Confirm the current main-site session', 'login_required',
    ctx => !ctx.oidc.result?.login,
  ));
  const identityFor = (ctx, token) => {
    const grantId = grantIdFor(ctx, token);
    const expectedClientId = token?.clientId || ctx.oidc.client?.clientId;
    const identity = grantId && expectedClientId && store.getGrantBinding(grantId, expectedClientId);
    if (!identity || identity.auth_expires_at <= now()) throw new errors.InvalidGrant('Main session binding expired');
    return identity;
  };
  const ttl = (maximum = Infinity) => (ctx, token) => {
    const identity = identityFor(ctx, token);
    const live = ctx.state.plMainIdentity;
    const expiry = Math.min(identity.auth_expires_at, live?.binding_id === identity.binding_id ? live.auth_expires_at : Infinity);
    const remaining = Math.min(maximum, expiry - now());
    if (remaining < 1) throw new errors.InvalidGrant('Main session binding expired');
    return remaining;
  };
  const provider = new Provider(config.issuer, {
    adapter: store.Adapter,
    clients: registeredClients.map(client => ({
      client_id: client.clientId, client_secret: client.clientSecret,
      redirect_uris: [client.callbackUri], grant_types: client.refreshEnabled ? ['authorization_code', 'refresh_token'] : ['authorization_code'],
      response_types: ['code'], token_endpoint_auth_method: 'client_secret_basic',
      id_token_signed_response_alg: 'RS256',
    })),
    jwks: config.jwks,
    cookies: {
      keys: config.cookieKeys,
      names: { session: 'pl_oidc_session', interaction: 'pl_oidc_interaction', resume: 'pl_oidc_resume' },
      short: { httpOnly: true, sameSite: 'lax', secure: config.secureCookies, path: '/auth' },
      long: { httpOnly: true, sameSite: 'lax', secure: config.secureCookies, path: '/auth' },
    },
    features: { devInteractions: { enabled: false }, userinfo: { enabled: true } },
    // Pinned oidc-provider 9.13.2 accepts only S256; every registered client requires it.
    pkce: { required: () => true },
    scopes: ['openid', 'profile', 'email', 'offline_access'],
    claims: { openid: ['sub', 'pl_binding', 'pl_auth_exp', ...(config.unifiedAuthEnabled ? ['pl_unified_browser'] : []), 'iss', 'aud'], profile: ['name', 'preferred_username', 'pl_role', 'pl_phone_verified'], email: ['email', 'email_verified'] },
    // 保留两个现有客户端的 ID-token 资料声明形状。
    conformIdTokenClaims: false,
    // 新 Chat 仍须原生 offline-access 同意；New API 和 Tavern 的注册不允许刷新。
    issueRefreshToken: (_ctx, client, source) => clientsById.get(client.clientId)?.refreshEnabled === true &&
      client.grantTypeAllowed('refresh_token') && source.scopes.has('openid') &&
      source.scopes.has('offline_access'),
    rotateRefreshToken: true,
    expiresWithSession: () => false,
    ttl: {
      Grant: 86400, Interaction: 120, Session: 300,
      AuthorizationCode: ttl(30), AccessToken: ttl(300), IdToken: ttl(300), RefreshToken: ttl(),
    },
    interactions: {
      policy,
      url: async (_ctx, interaction) => config.mainOrigin + '/auth/chat?interaction_id=' + encodeURIComponent(interaction.uid),
    },
    findAccount: async (ctx, sub, token) => {
      let identity;
      try {
        identity = identityFor(ctx, token);
        if (identity.sub !== sub) return undefined;
        const state = await bridge.sessionState(identity);
        const clientId = token?.clientId || ctx.oidc.client?.clientId;
        const profileSync = clientsById.get(clientId)?.profileSyncEnabled === true;
        const profile = profileSync ? requireMainProfile(state) : {};
        const profileEmail = profileEmailForClient(clientId, sub, profile);
        const effective = { ...identity, ...profile, auth_expires_at: Math.min(identity.auth_expires_at, state.auth_expires_at) };
        if (effective.auth_expires_at <= now()) return undefined;
        ctx.state.plMainIdentity = effective;
        return {
          accountId: sub,
          claims: async use => {
            const claims = { sub, preferred_username: profileSync ? profile.username : 'pl-' + sub,
              name: profileSync ? profile.name : identity.name,
              ...(profileSync ? { email: profileEmail, email_verified: profile.email_verified } : {}),
              ...(profile.phone_verified ? { pl_phone_verified: true } : {}),
              pl_binding: identity.binding_id, pl_auth_exp: effective.auth_expires_at };
            if (use !== 'userinfo') return claims;
            // UserInfo's token is the provider-validated AccessToken, never caller metadata.
            // ID-token iss/aud remain owned by oidc-provider's standard signing path.
            const issuedClientId = token?.clientId;
            if (!clientsById.has(issuedClientId) || issuedClientId !== ctx.oidc.client?.clientId) {
              throw new errors.InvalidToken('Access token client mismatch');
            }
            // 仅向已开启资料同步的受信客户端发布当前主站角色；不改变 Chat 本身权限。
            return { ...claims, iss: config.issuer, aud: issuedClientId,
              // 新统一 Web 只能接受由中央 Cookie 审批产生的绑定；旧绑定不自动升级。
              ...(config.unifiedAuthEnabled ? { pl_unified_browser: state.unified_browser === true } : {}),
              ...(profileSync && state.role !== undefined ? { pl_role: state.role } : {}) };
          },
        };
      } catch (error) {
        if (error instanceof MainAuthorityError && error.code === 'main_binding_inactive') {
          const grantId = grantIdFor(ctx, token);
          if (grantId) store.revokeGrant(grantId);
        }
        return undefined;
      }
    },
    renderError: async (ctx) => {
      ctx.type = 'application/json'; ctx.body = { error: 'oidc_request_rejected' };
    },
  });
  provider.proxy = true;
  if (config.unifiedAuthEnabled) installLoginHandoff(provider, config, clientsById);
  // 发行方单实例运行；同一次交互在主站审批和兑换期间只能有一个提交者。
  const finishing = new Set();
  const callback = provider.callback();
  const publicPrefix = new URL(config.issuer).pathname;
  const handler = async (req, res) => {
    const requested = new URL(req.url, config.issuer);
    if (req.method === 'GET' && requested.pathname === '/health') return reply(res, 200, 'ok');
    if (requested.pathname !== publicPrefix && !requested.pathname.startsWith(publicPrefix + '/')) return reply(res, 404, 'not_found');
    res.setHeader('Cache-Control', 'no-store');
    res.setHeader('Referrer-Policy', 'no-referrer');
    // 语言切换只展示固定恢复入口；不读取审批信息、交换身份或重新执行登录。
    if (req.method === 'GET' && requested.pathname === publicPrefix + '/login-failure') {
      const selected = requested.searchParams.get('lang');
      const language = loginFailureLanguage(req.headers, selected);
      const page = renderLoginFailure(loginFailureTarget(requested.searchParams.get('target')), language);
      if (['zh-CN', 'en-US'].includes(selected)) res.setHeader('Set-Cookie',
        `pl_oidc_locale=${language}; Path=${publicPrefix}; Max-Age=31536000; HttpOnly; SameSite=Lax${config.secureCookies ? '; Secure' : ''}`);
      res.writeHead(403, { 'Content-Type': 'text/html; charset=utf-8', 'X-Content-Type-Options': 'nosniff', 'Content-Security-Policy': page.csp });
      res.end(page.html);
      return;
    }
    // There is one configured external authority; never derive public URLs from caller forwarding headers.
    req.headers['x-forwarded-proto'] = new URL(config.issuer).protocol.slice(0, -1);
    req.headers['x-forwarded-host'] = new URL(config.issuer).host;
    if (await relyingPartySessions(req, res, requested)) return;
    const direct = config.unifiedAuthEnabled && [...handoffs].find(([, route]) =>
      requested.pathname === publicPrefix + '/interaction/' + route)?.[0];
    if (req.method === 'POST' && (direct || requested.pathname === publicPrefix + '/interaction/finish')) {
      if (req.headers.origin !== config.mainOrigin) return reply(res, 403, 'origin_rejected');
      if (direct && (req.headers.host !== new URL(config.issuer).host ||
          requested.search || req.headers['sec-fetch-site'] !== 'same-origin' ||
          req.headers['sec-fetch-dest'] !== 'document')) return reply(res, 403, 'invalid_chat_navigation');
      let pendingId;
      let grantId;
      let retryUrl = config.mainOrigin + '/';
      let recoveryContext;
      let recoveryClient;
      try {
        const input = await finishBody(req, direct);
        // Expired records may select a fixed recovery link only. They never authorize login.
        recoveryContext = store.getInteractionRecoveryContext(input.interaction_id);
        const known = recoveryContext && clientsById.get(recoveryContext.clientId);
        if (known && known.callbackUri === recoveryContext.redirectUri) {
          recoveryClient = known.clientId;
          retryUrl = recoveryUrlFor(recoveryClient);
        }
        const details = await provider.interactionDetails(req, res);
        const registered = clientsById.get(details.params.client_id);
        if (details.uid !== input.interaction_id || !registered || details.params.redirect_uri !== registered.callbackUri) {
          console.warn(JSON.stringify({ event: 'oidc_login_failed', reason: 'interaction_mismatch' }));
          return replyFinishFailure(req, res, 'interaction_mismatch', retryUrl);
        }
        // Only fixed, registered application locations can be used for recovery.
        retryUrl = recoveryUrlFor(registered.clientId);
        if (direct && (direct !== registered.clientId || !isDirectLogin(details, registered))) return replyFinishFailure(req, res, 'interaction_mismatch', retryUrl);
        // 同一交互的轻量提交和原审批页共用防重，防止不同入口同时兑换。
        if (config.unifiedAuthEnabled) {
          if (details.result || finishing.has(details.uid)) return replyFinishFailure(req, res, 'interaction_used', retryUrl);
          pendingId = details.uid;
          finishing.add(pendingId);
        }
        let approvalCode = input.approval_code;
        if (direct) {
          // 只在实际的浏览器同源 POST 上读取中央 Cookie；主站独立核准当前会话和产品权限。
          const cookie = mainSessionCookie(req.headers.cookie, config.secureCookies);
          approvalCode = cookie && await bridge.approveChat(details.uid, req.headers.origin, cookie);
          if (!approvalCode) {
            const login = new URL('/auth', config.mainOrigin);
            login.searchParams.set('redirect', '/auth/chat?interaction_id=' + details.uid);
            res.writeHead(303, { Location: login.href });
            return res.end();
          }
        }
        const identity = await bridge.exchange({ interactionId: details.uid, approvalCode });
        if (direct && identity.unified_browser !== true) throw new MainAuthorityError('missing_unified_binding');
        if (registered.profileSyncEnabled) requireMainProfile(identity);
        const grant = new provider.Grant({ accountId: identity.sub, clientId: registered.clientId });
        const allowedScopes = registered.refreshEnabled ? ['openid', 'profile', 'offline_access'] : ['openid', 'profile'];
        if (registered.profileSyncEnabled) allowedScopes.push('email');
        const requestedScopes = String(details.params.scope || '').split(' ').filter(scope => allowedScopes.includes(scope));
        grant.addOIDCScope(requestedScopes.join(' '));
        grantId = await grant.save(identity.auth_expires_at - now());
        store.setGrantBinding(grantId, identity, registered.clientId);
        await provider.interactionFinished(req, res, {
          login: { accountId: identity.sub, remember: false }, consent: { grantId },
        }, { mergeWithLastSubmission: false });
      } catch {
        console.warn(JSON.stringify({ event: 'oidc_login_failed', reason: recoveryContext?.expired ? 'interaction_expired' : 'interaction_rejected', client: recoveryClient || 'unknown' }));
        if (grantId) store.revokeGrant(grantId);
        if (!res.headersSent) return replyFinishFailure(req, res, 'approval_rejected', retryUrl);
        res.destroy();
      } finally {
        if (pendingId) finishing.delete(pendingId);
      }
      return;
    }
    // Equivalent to mounting the OP at /auth/oidc in Express: oidc-provider owns relative routes.
    req.originalUrl = req.url;
    req.url = (requested.pathname.slice(publicPrefix.length) || '/') + requested.search;
    return callback(req, res);
  };
  return { provider, handler };
}
