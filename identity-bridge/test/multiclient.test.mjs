import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { mkdtemp, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { randomBytes } from 'node:crypto';
import { generateKeyPair, exportJWK, createLocalJWKSet, jwtVerify } from 'jose';
import * as oidc from 'openid-client';
import { createSqliteStore } from '../sqlite-adapter.mjs';
import { createIdentityProvider } from '../identity-provider.mjs';
import { mainSessionCookie } from '../main-bridge.mjs';

// Real OP, SQLite adapter and relying-party library; only the Main authority is
// synthetic. This suite does not establish real Main/browser SSO acceptance.
const MAIN_CLIENT_ID = 'parallellines-chat';
const secret = () => randomBytes(32).toString('base64url');
const reply = (res, value, status = 200) => {
  res.writeHead(status, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(value));
};
const serve = async callback => {
  const server = http.createServer((req, res) => Promise.resolve(callback(req, res)).catch(() => {
    if (!res.headersSent) res.writeHead(500);
    res.end();
  }));
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  return server;
};
const close = server => {
  server.closeAllConnections();
  return new Promise(resolve => server.close(resolve));
};

class Browser {
  cookies = new Map();
  async request(url, options = {}) {
    const target = new URL(url);
    const cookie = [...this.cookies.values()]
      .filter(item => item.hostname === target.hostname && target.pathname.startsWith(item.path))
      .map(item => item.value).join('; ');
    const response = await fetch(target, {
      ...options, redirect: 'manual',
      headers: { ...(options.headers || {}), ...(cookie ? { Cookie: cookie } : {}) },
    });
    for (const header of response.headers.getSetCookie()) {
      const name = header.slice(0, header.indexOf('='));
      const cookiePath = header.match(/;\s*path=([^;]+)/i)?.[1] || '/';
      const key = `${target.hostname}:${cookiePath}:${name}`;
      if (/;\s*max-age=0\b/i.test(header)) this.cookies.delete(key);
      else this.cookies.set(key, { hostname: target.hostname, path: cookiePath, value: header.split(';')[0] });
    }
    return response;
  }
}

test('three clients: real OIDC protocol and persisted Main binding isolation', async t => {
  const directory = await mkdtemp(path.join(os.tmpdir(), 'pl-multiclient-test-'));
  const bridgeSecret = secret();
  const approvals = new Map();
  const states = new Map();
  const authorityCalls = [];
  const centralCookie = `pl-unified-local=${secret()}.${secret()}`;
  let autoApprovals = 0;
  let approveStatus = 200;
  let handler;
  let store;
  let provider;
  let opServer;
  const mainServer = await serve(async (req, res) => {
    let raw = '';
    for await (const chunk of req) raw += chunk;
    const input = JSON.parse(raw || '{}');
    // 本地模拟主站只接收已筛出的中央 Cookie，服务端兑换只允许原有桥凭据。
    if (req.url === '/api/v1/auth/unified/chat-approve') {
      autoApprovals++;
      assert.equal(req.headers.authorization, undefined);
      assert.equal(req.headers.cookie, centralCookie);
      assert.equal(req.headers.origin, 'http://' + req.headers.host);
      assert.deepEqual(Object.keys(input), ['interaction_id']);
      if (approveStatus !== 200) return reply(res, { error: { code: 'unified_login_required' } }, approveStatus);
      const code = secret();
      const identity = { active: true, sub: 'browser-user', name: 'Browser User', binding_id: secret(),
        auth_expires_at: Math.floor(Date.now() / 1000) + 600, unified_browser: true };
      approvals.set(code, { interaction: input.interaction_id, identity });
      states.set(identity.binding_id, identity);
      return reply(res, { data: { ...input, approval_code: code,
        finish_url: 'http://' + req.headers.host + '/auth/oidc/interaction/finish' } });
    }
    assert.equal(req.headers.cookie, undefined);
    assert.equal(req.headers.authorization, `Bearer ${bridgeSecret}`);
    // Main's service identity is deliberately distinct from the external RP ID.
    assert.equal(input.client_id, MAIN_CLIENT_ID);
    authorityCalls.push({ path: req.url, interaction: input.interaction_id, binding: input.binding_id });
    if (req.url === '/api/v1/auth/chat-sso/exchange') {
      const approval = approvals.get(input.approval_code);
      if (!approval || approval.interaction !== input.interaction_id) return reply(res, { error: 'denied' }, 403);
      approvals.delete(input.approval_code);
      return reply(res, { data: approval.identity });
    }
    if (req.url === '/api/v1/auth/chat-sso/session-state') {
      return reply(res, { data: states.get(input.binding_id) || { active: false } });
    }
    return reply(res, { error: 'not_found' }, 404);
  });
  try {
    const mainOrigin = `http://127.0.0.1:${mainServer.address().port}`;
    opServer = await serve((req, res) => handler(req, res));
    const issuer = `http://127.0.0.1:${opServer.address().port}/auth/oidc`;
    const clients = [
      { clientId: 'parallellines-openwebui', clientSecret: secret(), callbackUri: `${mainOrigin}/oauth/oidc/login/callback`, refreshEnabled: true },
      { clientId: 'parallellines-newapi', clientSecret: secret(), callbackUri: `${mainOrigin}/oauth/pingxingxian`, refreshEnabled: false },
      { clientId: 'parallellines-tavern', clientSecret: secret(), callbackUri: `${mainOrigin}/_synapse/client/oidc/callback`, refreshEnabled: false, profileSyncEnabled: false },
    ];
    const [chatClient, apiClient, tavernClient] = clients;
    const { privateKey, publicKey } = await generateKeyPair('RS256', { extractable: true });
    const signing = { ...await exportJWK(privateKey), kid: 'synthetic-multiclient-key', use: 'sig', alg: 'RS256' };
    const publicKeys = createLocalJWKSet({ keys: [{ ...await exportJWK(publicKey), kid: signing.kid, use: 'sig', alg: 'RS256' }] });
    const config = {
      issuer, mainOrigin, apiRoot: `${mainOrigin}/api/v1`, clients,
      bridgeSecret, cookieKeys: [secret()], jwks: { keys: [signing] }, secureCookies: false,
    };
    function restart() {
      store?.close();
      store = createSqliteStore({ directory, clientIds: clients.map(client => client.clientId) });
      ({ provider, handler } = createIdentityProvider({ config, store }));
    }
    restart();
    assert.throws(() => createIdentityProvider({ config: { ...config,
      clients: [{ ...chatClient, clientId: 'untrusted-client', profileSyncEnabled: true }] }, store }), /invalid_registered_clients/);
    const rps = new Map();
    for (const client of clients) {
      rps.set(client.clientId, await oidc.discovery(new URL(issuer), client.clientId,
        { client_secret: client.clientSecret }, oidc.ClientSecretBasic(client.clientSecret),
        { execute: [oidc.allowInsecureRequests] }));
    }
    const endpoint = rps.get(chatClient.clientId).serverMetadata().token_endpoint;
    const userinfoEndpoint = rps.get(chatClient.clientId).serverMetadata().userinfo_endpoint;
    assert.equal(userinfoEndpoint, `${issuer}/me`);

    async function begin(client, { browser = new Browser(), headers, pkce = 'S256', redirectUri = client.callbackUri,
      scope = client.clientId === 'parallellines-openwebui' ? 'openid profile offline_access' : 'openid profile',
      prompt = client.clientId === 'parallellines-openwebui' ? 'consent' : undefined, omitNonce = false } = {}) {
      const verifier = oidc.randomPKCECodeVerifier();
      const state = oidc.randomState(), nonce = omitNonce ? undefined : oidc.randomNonce();
      const parameters = { redirect_uri: redirectUri, scope, state, ...(nonce ? { nonce } : {}), ...(prompt ? { prompt } : {}) };
      if (pkce !== 'missing') {
        parameters.code_challenge = pkce === 'plain' ? verifier : await oidc.calculatePKCECodeChallenge(verifier);
        parameters.code_challenge_method = pkce;
      }
      const response = await browser.request(oidc.buildAuthorizationUrl(rps.get(client.clientId), parameters), { headers });
      const location = response.headers.get('location');
      return { client, browser, verifier, state, nonce, response,
        interaction: location && new URL(location, issuer).searchParams.get('interaction_id') };
    }
    function assertMainRedirect(flow) {
      assert.equal(flow.response.status, 303);
      const location = new URL(flow.response.headers.get('location'));
      assert.equal(location.origin, mainOrigin);
      assert.equal(location.pathname, '/auth/chat');
      assert.ok(flow.interaction);
      assert.deepEqual([...location.searchParams.keys()], ['interaction_id']);
    }
    function approve(flow, sub, profile = {}) {
      const identity = { active: true, sub, binding_id: secret(), auth_expires_at: Math.floor(Date.now() / 1000) + 900, name: `Synthetic ${sub}`, ...profile };
      const code = secret();
      approvals.set(code, { interaction: flow.interaction, identity });
      states.set(identity.binding_id, identity);
      return { code, identity };
    }
    function finish(flow, approvalCode, { interaction = flow.interaction, origin = mainOrigin, extra = {} } = {}) {
      return flow.browser.request(`${issuer}/interaction/finish`, {
        method: 'POST', headers: { Origin: origin, 'Content-Type': 'application/json' },
        body: JSON.stringify({ interaction_id: interaction, approval_code: approvalCode, ...extra }),
      });
    }
    async function callbackAfterFinish(flow, response) {
      for (let step = 0; step < 6; step++) {
        if (response.status === 303) {
          const location = new URL(response.headers.get('location'), issuer);
          if (`${location.origin}${location.pathname}` === flow.client.callbackUri) return location;
          assert.equal(location.origin, new URL(issuer).origin);
          assert.ok(location.pathname.startsWith('/auth/oidc/'));
          response = await flow.browser.request(location);
        } else if (response.status === 200) {
          // oidc-provider's own CSRF-protected account-switch confirmation.
          const html = await response.text();
          const action = html.match(/<form method="post" action="([^"]+)"/)?.[1];
          assert.equal(action, `${issuer}/session/end/confirm`);
          const fields = new URLSearchParams([...html.matchAll(/<input type="hidden" name="([^"]+)" value="([^"]*)"/g)].map(match => [match[1], match[2]]));
          response = await flow.browser.request(action, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fields });
        } else {
          assert.fail(`Unexpected authorization response status ${response.status}`);
        }
      }
      assert.fail('Authorization did not reach the registered callback');
    }
    async function authorization(client, sub, options) {
      const flow = await begin(client, options);
      assertMainRedirect(flow);
      const approval = approve(flow, sub);
      const response = await finish(flow, approval.code);
      assert.equal(response.status, 303);
      const callback = await callbackAfterFinish(flow, response);
      assert.equal(callback.searchParams.get('state'), flow.state);
      assert.ok(callback.searchParams.get('code'));
      return { ...flow, callback, identity: approval.identity };
    }
    const exchange = (flow, checks = {}) => oidc.authorizationCodeGrant(rps.get(flow.client.clientId), flow.callback,
      { pkceCodeVerifier: flow.verifier, expectedState: flow.state, expectedNonce: flow.nonce, ...checks });
    async function rawExchange(flow, client = flow.client, overrides = {}) {
      const parameters = { grant_type: 'authorization_code', code: flow.callback.searchParams.get('code'), redirect_uri: flow.client.callbackUri, code_verifier: flow.verifier, ...overrides };
      for (const key of Object.keys(parameters)) if (parameters[key] === undefined) delete parameters[key];
      return fetch(endpoint, {
        method: 'POST', headers: { Authorization: `Basic ${Buffer.from(`${client.clientId}:${client.clientSecret}`).toString('base64')}`, 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams(parameters), redirect: 'error',
      });
    }
    async function assertTokenRejected(response) {
      assert.ok(response.status === 400 || response.status === 401, `Expected token rejection, got ${response.status}`);
      const value = await response.json();
      assert.equal(typeof value.error, 'string');
      assert.equal(value.access_token, undefined);
      assert.equal(value.id_token, undefined);
    }
    async function assertClaims(tokens, flow) {
      const { payload } = await jwtVerify(tokens.id_token, publicKeys, { issuer, audience: flow.client.clientId });
      assert.equal(payload.sub, flow.identity.sub);
      assert.equal(payload.pl_binding, flow.identity.binding_id);
      assert.equal(payload.name, flow.identity.name);
      assert.equal(payload.pl_auth_exp, flow.identity.auth_expires_at);
      assert.equal(payload.nonce, flow.nonce);
      assert.ok(payload.exp <= flow.identity.auth_expires_at);
      assert.equal(payload.email, undefined);
      assert.equal(payload.role, undefined);
      assert.equal(payload.roles, undefined);
      assert.equal(payload.pl_role, undefined);
      const response = await fetch(userinfoEndpoint, { headers: { Authorization: `Bearer ${tokens.access_token}` }, redirect: 'error' });
      assert.equal(response.status, 200);
      const user = await response.json();
      assert.equal(user.sub, flow.identity.sub);
      assert.equal(user.pl_binding, flow.identity.binding_id);
      assert.equal(user.iss, issuer);
      assert.equal(user.aud, flow.client.clientId);
      assert.equal(user.pl_auth_exp, flow.identity.auth_expires_at);
      assert.equal(user.role, undefined);
      assert.equal(user.pl_role, undefined);
      return payload;
    }
    function assertAuthorizationRejected(flow) {
      assert.equal(flow.interaction, null, 'Rejected authorization must not reach Main');
      const location = flow.response.headers.get('location');
      if (location) {
        const target = new URL(location, issuer);
        assert.equal(`${target.origin}${target.pathname}`, flow.client.callbackUri);
        assert.ok(target.searchParams.has('error'));
      } else {
        assert.equal(flow.response.status, 400);
      }
    }

    await t.test('retired LibreChat RP is rejected before creating a Main approval interaction', async () => {
      const callsBefore = authorityCalls.length;
      const url = new URL(rps.get(chatClient.clientId).serverMetadata().authorization_endpoint);
      url.search = new URLSearchParams({
        client_id: 'parallellines-chat', response_type: 'code', scope: 'openid profile',
        redirect_uri: `${mainOrigin}/chat/oauth/openid/callback`,
        code_challenge: await oidc.calculatePKCECodeChallenge(oidc.randomPKCECodeVerifier()),
        code_challenge_method: 'S256',
      });
      const response = await new Browser().request(url);
      assert.ok(response.status === 400 || response.status === 401);
      assert.equal(response.headers.get('location'), null);
      assert.equal(authorityCalls.length, callsBefore);
    });

    await t.test('each client receives its own UserInfo audience; only consented Chat receives refresh', async () => {
      assert.deepEqual(rps.get(chatClient.clientId).serverMetadata().code_challenge_methods_supported, ['S256']);
      for (const [index, client] of clients.entries()) {
        const flow = await authorization(client, `success-user-${index}`);
        const tokens = await exchange(flow);
        await assertClaims(tokens, flow);
        assert.equal(typeof tokens.refresh_token, client.refreshEnabled ? 'string' : 'undefined');
        assert.equal(tokens.scope.split(' ').includes('offline_access'), client.clientId === 'parallellines-openwebui');
      }
    });

    await t.test('Chat requires offline consent; NewAPI and Tavern cannot obtain refresh even with offline consent', async () => {
      for (const [client, options] of [
        [chatClient, { scope: 'openid profile' }],
        [chatClient, { prompt: '' }],
        [apiClient, { scope: 'openid profile offline_access', prompt: 'consent' }],
        [tavernClient, { scope: 'openid profile offline_access', prompt: 'consent' }],
      ]) {
        const flow = await authorization(client, `no-offline-${secret()}`, options);
        const tokens = await exchange(flow);
        await assertClaims(tokens, flow);
        assert.equal(tokens.refresh_token, undefined);
        assert.equal(tokens.scope.split(' ').includes('offline_access'), false);
      }
    });

    await t.test('Tavern signs in without verified email or profile-sync role, and keeps its Main subject', async () => {
      chatClient.profileSyncEnabled = true;
      apiClient.profileSyncEnabled = true;
      try {
        const flow = await authorization(tavernClient, 'tavern-unverified-main-user');
        const tokens = await exchange(flow);
        const claims = await assertClaims(tokens, flow);
        assert.equal(claims.preferred_username, 'pl-tavern-unverified-main-user');
        assert.equal(tokens.refresh_token, undefined);
        assert.equal(tokens.scope.split(' ').includes('email'), false);
        assert.equal(tokens.scope.split(' ').includes('offline_access'), false);
      } finally {
        chatClient.profileSyncEnabled = false;
        apiClient.profileSyncEnabled = false;
      }
    });

    await t.test('a phone-only subject works in all clients and loses access when Main revokes the binding', async () => {
      chatClient.profileSyncEnabled = true;
      apiClient.profileSyncEnabled = true;
      try {
        const sub = '703';
        for (const client of clients) {
          const scope = client === chatClient ? 'openid profile email offline_access'
            : client === apiClient ? 'openid profile email' : 'openid profile';
          const flow = await begin(client, { scope });
          assertMainRedirect(flow);
          const approval = approve(flow, sub, { username: 'phone-fixture', phone_verified: true, email_verified: false, role: 'user' });
          const callback = await callbackAfterFinish(flow, await finish(flow, approval.code));
          const tokens = await exchange({ ...flow, callback });
          const getProfile = () => fetch(userinfoEndpoint, { headers: { Authorization: `Bearer ${tokens.access_token}` } });
          const response = await getProfile();
          assert.equal(response.status, 200);
          const profile = await response.json();
          assert.equal(profile.sub, sub);
          assert.equal(profile.aud, client.clientId);
          if (client === chatClient) assert.match(profile.email, /^[a-f0-9]{40}@phone-account\.invalid$/);
          else assert.equal(profile.email, undefined);
          assert.notEqual(profile.email_verified, true);
          if (client === apiClient) assert.equal(profile.pl_phone_verified, true);
          assert.equal(profile.phone, undefined);
          states.delete(approval.identity.binding_id);
          assert.equal((await getProfile()).status, 401);
        }
      } finally {
        chatClient.profileSyncEnabled = false;
        apiClient.profileSyncEnabled = false;
      }
    });

    await t.test('UserInfo issuer/audience cannot be replaced by caller headers, query claims, another client or an ID token', async () => {
      for (const client of clients) {
        const otherClient = client === chatClient ? apiClient : chatClient;
        const flow = await authorization(client, `userinfo-${client.clientId}`);
        const tokens = await exchange(flow);
        const url = new URL(userinfoEndpoint);
        url.searchParams.set('client_id', otherClient.clientId);
        url.searchParams.set('aud', otherClient.clientId);
        url.searchParams.set('iss', 'https://untrusted.invalid');
        const response = await fetch(url, { redirect: 'error', headers: {
          Authorization: `Bearer ${tokens.access_token}`, 'X-Forwarded-Host': 'untrusted.invalid',
          'X-Client-Id': otherClient.clientId, 'X-OpenWebUI-User-Id': 'another-user',
        } });
        assert.equal(response.status, 200);
        const user = await response.json();
        assert.equal(user.iss, issuer);
        assert.equal(user.aud, client.clientId);
        assert.equal(user.sub, flow.identity.sub);
        const wrongKind = await fetch(userinfoEndpoint, { redirect: 'error', headers: { Authorization: `Bearer ${tokens.id_token}` } });
        assert.equal(wrongKind.status, 401);
        assert.equal((await wrongKind.json()).sub, undefined);
      }
    });

    await t.test('Chat refresh rotates, survives restart, retains its client and cannot extend the original Main expiry', async () => {
      const flow = await authorization(chatClient, 'chat-refresh-user');
      const tokens = await exchange(flow);
      const initialRefresh = await provider.RefreshToken.find(tokens.refresh_token);
      assert.equal(initialRefresh.clientId, chatClient.clientId);
      assert.ok(initialRefresh.exp <= flow.identity.auth_expires_at);
      for (const client of [apiClient, tavernClient]) {
        await assertTokenRejected(await fetch(endpoint, {
          method: 'POST', redirect: 'error',
          headers: { Authorization: `Basic ${Buffer.from(`${client.clientId}:${client.clientSecret}`).toString('base64')}`, 'Content-Type': 'application/x-www-form-urlencoded' },
          body: new URLSearchParams({ grant_type: 'refresh_token', refresh_token: tokens.refresh_token }),
        }));
      }
      restart();
      states.set(flow.identity.binding_id, { ...flow.identity, auth_expires_at: flow.identity.auth_expires_at + 86400 });
      const refreshed = await oidc.refreshTokenGrant(rps.get(chatClient.clientId), tokens.refresh_token);
      await assertClaims(refreshed, flow);
      assert.notEqual(refreshed.refresh_token, tokens.refresh_token);
      assert.ok((await provider.RefreshToken.find(refreshed.refresh_token)).exp <= flow.identity.auth_expires_at);
      assert.ok((await provider.AccessToken.find(refreshed.access_token)).exp <= flow.identity.auth_expires_at);
      await assert.rejects(oidc.refreshTokenGrant(rps.get(chatClient.clientId), tokens.refresh_token));
      // A replay revokes the whole grant, including its replacement refresh token.
      await assert.rejects(oidc.refreshTokenGrant(rps.get(chatClient.clientId), refreshed.refresh_token));
    });

    await t.test('Chat refresh observes shortened Main expiry, revocation and subject/binding changes without crossing users', async () => {
      const control = await authorization(chatClient, 'chat-unaffected');
      const controlTokens = await exchange(control);
      const shortened = await authorization(chatClient, 'chat-shortened');
      const shortTokens = await exchange(shortened);
      const shorterExpiry = Math.floor(Date.now() / 1000) + 45;
      states.set(shortened.identity.binding_id, { ...shortened.identity, auth_expires_at: shorterExpiry });
      const refreshed = await oidc.refreshTokenGrant(rps.get(chatClient.clientId), shortTokens.refresh_token);
      assert.equal(refreshed.claims().pl_auth_exp, shorterExpiry);
      assert.ok(refreshed.claims().exp <= shorterExpiry);
      assert.ok((await provider.RefreshToken.find(refreshed.refresh_token)).exp <= shorterExpiry);
      assert.ok((await provider.AccessToken.find(refreshed.access_token)).exp <= shorterExpiry);
      for (const [index, mutate] of [
        () => ({ active: false }),
        identity => ({ ...identity, auth_expires_at: Math.floor(Date.now() / 1000) - 1 }),
        identity => ({ ...identity, sub: 'another-main-user' }),
        identity => ({ ...identity, binding_id: secret() }),
      ].entries()) {
        const flow = await authorization(chatClient, `chat-revoked-${index}`);
        const tokens = await exchange(flow);
        states.set(flow.identity.binding_id, mutate(flow.identity));
        await assert.rejects(oidc.refreshTokenGrant(rps.get(chatClient.clientId), tokens.refresh_token));
        const response = await fetch(userinfoEndpoint, { redirect: 'error', headers: { Authorization: `Bearer ${tokens.access_token}` } });
        assert.equal(response.status, 401);
        assert.equal((await response.json()).sub, undefined);
      }
      await assertClaims(await oidc.refreshTokenGrant(rps.get(chatClient.clientId), controlTokens.refresh_token), control);
    });

    await t.test('each client rejects absent and plain PKCE, and another client callback before Main approval', async () => {
      for (const client of clients) {
        for (const pkce of ['missing', 'plain']) assertAuthorizationRejected(await begin(client, { pkce }));
        for (const redirectUri of [...clients.filter(other => other !== client).map(other => other.callbackUri), `${client.callbackUri}/`, `${client.callbackUri}?extra=1`, 'https://untrusted.invalid/callback']) {
          assertAuthorizationRejected(await begin(client, { redirectUri }));
        }
      }
    });

    await t.test('each token endpoint rejects missing/wrong verifier, another client, wrong redirect and replay', async () => {
      for (const [index, client] of clients.entries()) {
        for (const code_verifier of [undefined, secret()]) {
          const flow = await authorization(client, `pkce-user-${index}`);
          await assertTokenRejected(await rawExchange(flow, client, { code_verifier }));
        }
        for (const other of clients.filter(candidate => candidate !== client)) {
          const crossed = await authorization(client, `crossed-user-${index}-${other.clientId}`);
          await assertTokenRejected(await rawExchange(crossed, other));
        }
        const redirect = await authorization(client, `redirect-user-${index}`);
        await assertTokenRejected(await rawExchange(redirect, client, { redirect_uri: clients[(index + 1) % clients.length].callbackUri }));
        const replay = await authorization(client, `replay-user-${index}`);
        await assertClaims(await exchange(replay), replay);
        await assertTokenRejected(await rawExchange(replay));
      }
    });

    await t.test('RP validates state and nonce instead of trusting any callback carrying a code', async () => {
      for (const client of clients) {
        const stateFlow = await authorization(client, `state-${client.clientId}`);
        await assert.rejects(exchange(stateFlow, { expectedState: oidc.randomState() }));
        const missingState = new URL(stateFlow.callback);
        missingState.searchParams.delete('state');
        await assert.rejects(exchange({ ...stateFlow, callback: missingState }));
        await assertClaims(await exchange(stateFlow), stateFlow);
        const nonceFlow = await authorization(client, `nonce-${client.clientId}`);
        await assert.rejects(exchange(nonceFlow, { expectedNonce: oidc.randomNonce() }));
      }
    });

    await t.test('parallel client interactions cannot swap approval codes, browser cookies, or supplied identities', async () => {
      const left = await begin(chatClient);
      const right = await begin(apiClient);
      assertMainRedirect(left); assertMainRedirect(right);
      const a = approve(left, 'parallel-user-a'), b = approve(right, 'parallel-user-b');
      const callsBefore = authorityCalls.length;
      assert.equal((await finish(right, b.code, { interaction: left.interaction })).status, 403);
      assert.equal((await finish(left, a.code, { origin: 'https://untrusted.invalid' })).status, 403);
      assert.equal((await finish(left, a.code, { extra: { client_id: apiClient.clientId, sub: b.identity.sub } })).status, 403);
      assert.equal(authorityCalls.length, callsBefore, 'Malformed browser requests must not reach Main exchange');
      assert.equal((await finish(right, a.code)).status, 403, 'Main approval is bound to its interaction');
      for (const [flow, approval] of [[left, a], [right, b]]) {
        const callback = await callbackAfterFinish(flow, await finish(flow, approval.code));
        const completed = { ...flow, callback, identity: approval.identity };
        await assertClaims(await exchange(completed), completed);
        assert.equal((await finish(flow, approval.code)).status, 403, 'Consumed interaction/approval cannot be reused');
      }
    });

    await t.test('existing OP session cannot silently select another Main user or client', async () => {
      const browser = new Browser();
      const first = await authorization(apiClient, 'browser-user-a', { browser });
      await assertClaims(await exchange(first), first);
      const second = await authorization(chatClient, 'browser-user-b', { browser });
      await assertClaims(await exchange(second), second);
      assert.notEqual(first.identity.binding_id, second.identity.binding_id);
    });

    await t.test('changed Main subject, changed binding and inactive binding fail closed for only their grant', async () => {
      const unaffected = await authorization(apiClient, 'unaffected-newapi');
      const controlTokens = await exchange(unaffected);
      for (const [index, mutation] of [
        identity => ({ ...identity, sub: 'wrong-main-user' }),
        identity => ({ ...identity, binding_id: secret() }),
        () => ({ active: false }),
        identity => ({ ...identity, auth_expires_at: Math.floor(Date.now() / 1000) - 1 }),
      ].entries()) {
        const flow = await authorization(clients[index % clients.length], `tampered-user-${index}`);
        const tokens = await exchange(flow);
        states.set(flow.identity.binding_id, mutation(flow.identity));
        const response = await fetch(userinfoEndpoint, { headers: { Authorization: `Bearer ${tokens.access_token}` }, redirect: 'error' });
        assert.ok(response.status === 400 || response.status === 401);
        assert.equal((await response.json()).sub, undefined);
      }
      await assertClaims(controlTokens, unaffected);
    });

    await t.test('opted-in clients receive current verified profile without changing identity or audience', async () => {
      chatClient.profileSyncEnabled = true;
      apiClient.profileSyncEnabled = true;
      try {
        for (const client of [chatClient, apiClient]) {
          const flow = await begin(client, { scope: 'openid profile email' });
          const approval = approve(flow, 'profile-sub');
          Object.assign(approval.identity, { username: 'original-user', name: 'Original',
            email: 'original@example.invalid', email_verified: true });
          const callback = await callbackAfterFinish(flow, await finish(flow, approval.code));
          const tokens = await exchange({ ...flow, callback });
          assert.equal(tokens.claims().preferred_username, 'original-user');
          assert.equal(tokens.claims().email, 'original@example.invalid');
          states.set(approval.identity.binding_id, { ...approval.identity, username: 'current-user',
            name: 'Current', email: 'current@example.invalid' });
          const current = await fetch(userinfoEndpoint, { headers: { Authorization: `Bearer ${tokens.access_token}` } });
          const value = await current.json();
          assert.equal(value.sub, 'profile-sub');
          assert.equal(value.preferred_username, 'current-user');
          assert.equal(value.name, 'Current');
          assert.equal(value.email, 'current@example.invalid');
          assert.equal(value.email_verified, true);
          assert.equal(value.role, undefined);
          assert.equal(value.pl_role, undefined, 'Old Main responses do not invent a role');
          states.set(approval.identity.binding_id, { ...approval.identity, email_verified: false });
          const rejected = await fetch(userinfoEndpoint, { headers: { Authorization: `Bearer ${tokens.access_token}` } });
          assert.equal(rejected.status, 401);
          assert.equal((await rejected.json()).email, undefined);
        }
      } finally {
        chatClient.profileSyncEnabled = false;
        apiClient.profileSyncEnabled = false;
      }
    });

    await t.test('current Main role is UserInfo-only, profile-scoped and requires profile opt-in', async () => {
      try {
        for (const client of [chatClient, apiClient]) {
          for (const role of ['user', 'moderator', 'admin']) {
            client.profileSyncEnabled = true;
            const flow = await begin(client, { scope: 'openid profile email' });
            const approval = approve(flow, `role-${client.clientId}-${role}`);
            Object.assign(approval.identity, { username: 'role-user', name: 'Role user',
              email: 'role@example.invalid', email_verified: true, role });
            const callback = await callbackAfterFinish(flow, await finish(flow, approval.code));
            const tokens = await exchange({ ...flow, callback });
            assert.equal(tokens.claims().pl_role, undefined, 'No role is added to ID tokens');
            const read = async () => {
              const response = await fetch(userinfoEndpoint, { headers: { Authorization: `Bearer ${tokens.access_token}` } });
              assert.equal(response.status, 200);
              return response.json();
            };
            assert.equal((await read()).pl_role, role);
            states.set(approval.identity.binding_id, { ...approval.identity, role: 'user' });
            assert.equal((await read()).pl_role, 'user', 'Current session-state overrides the original role');
            client.profileSyncEnabled = false;
            assert.equal((await read()).pl_role, undefined, 'Disabled profile sync exposes no role');
          }
          client.profileSyncEnabled = true;
          const flow = await begin(client, { scope: 'openid email' });
          const approval = approve(flow, 'no-profile-scope');
          Object.assign(approval.identity, { username: 'role-user', name: 'Role user',
            email: 'role@example.invalid', email_verified: true, role: 'admin' });
          const callback = await callbackAfterFinish(flow, await finish(flow, approval.code));
          const tokens = await exchange({ ...flow, callback });
          const response = await fetch(userinfoEndpoint, { headers: { Authorization: `Bearer ${tokens.access_token}` } });
          assert.equal(response.status, 200);
          assert.equal((await response.json()).pl_role, undefined, 'OpenID/email scopes do not grant profile role');
          client.profileSyncEnabled = false;
        }
      } finally {
        chatClient.profileSyncEnabled = false;
        apiClient.profileSyncEnabled = false;
      }
    });

    await t.test('invalid Main role fails authorization and current UserInfo closed', async () => {
      chatClient.profileSyncEnabled = true;
      try {
        const flow = await begin(chatClient, { scope: 'openid profile email' });
        const approval = approve(flow, 'invalid-role');
        Object.assign(approval.identity, { username: 'role-user', name: 'Role user',
          email: 'role@example.invalid', email_verified: true, role: 'root' });
        assert.equal((await finish(flow, approval.code)).status, 403);
        const valid = await begin(chatClient, { scope: 'openid profile email' });
        const accepted = approve(valid, 'role-revoked');
        Object.assign(accepted.identity, { username: 'role-user', name: 'Role user',
          email: 'role@example.invalid', email_verified: true, role: 'admin' });
        const callback = await callbackAfterFinish(valid, await finish(valid, accepted.code));
        const tokens = await exchange({ ...valid, callback });
        states.set(accepted.identity.binding_id, { ...accepted.identity, role: 'root' });
        const response = await fetch(userinfoEndpoint, { headers: { Authorization: `Bearer ${tokens.access_token}` } });
        assert.equal(response.status, 401);
        assert.equal((await response.json()).pl_role, undefined);
      } finally { chatClient.profileSyncEnabled = false; }
    });


    await t.test('unified mode publishes explicit trusted UserInfo boolean without changing any RP audience', async () => {
      config.unifiedAuthEnabled = true;
      restart();
      for (const client of clients) {
        for (const unified_browser of [false, true]) {
          const flow = await begin(client);
          const approval = approve(flow, `unified-${client.clientId}-${unified_browser}`);
          approval.identity.unified_browser = unified_browser;
          const callback = await callbackAfterFinish(flow, await finish(flow, approval.code));
          const tokens = await exchange({ ...flow, callback });
          const response = await fetch(userinfoEndpoint, { headers: { Authorization: `Bearer ${tokens.access_token}` } });
          assert.equal(response.status, 200);
          const value = await response.json();
          assert.equal(value.pl_unified_browser, unified_browser);
          assert.equal(value.sub, approval.identity.sub);
          assert.equal(value.aud, client.clientId);
          assert.equal(value.pl_binding, approval.identity.binding_id);
          assert.equal(value.pl_auth_exp, approval.identity.auth_expires_at);
          assert.equal(store.getClientBinding(approval.identity.binding_id, client.clientId).sub, approval.identity.sub);
          assert.equal(store.getClientBinding(approval.identity.binding_id, clients.find(value => value !== client).clientId), undefined);
        }
      }
    });
    await t.test('三个客户端直接提交：只节省网页往返，保留交互、审批、一次兑换和完整回调', async () => {
      config.unifiedAuthEnabled = true;
      restart();
      const headers = { Accept: 'text/html', 'Sec-Fetch-Dest': 'document', Cookie: centralCookie };
      const secure = centralCookie.replace('pl-unified-local', '__Host-pl-unified');
      assert.equal(mainSessionCookie('other=x; ' + secure, true), secure);
      assert.equal(mainSessionCookie(secure + '; ' + secure, true), null);
      assert.equal(mainSessionCookie(centralCookie, true), null);
      for (const client of [apiClient, tavernClient]) {
        assertMainRedirect(await begin(client, { headers, prompt: 'consent' }));
        assertMainRedirect(await begin(client, { headers, scope: 'openid profile offline_access' }));
      }
      assertMainRedirect(await begin(chatClient, { headers: { ...headers, Cookie: '' } }));
      assertMainRedirect(await begin(chatClient, { headers: { ...headers, 'Sec-Fetch-Dest': 'iframe' } }));
      assertMainRedirect(await begin(chatClient, { headers, prompt: '' }));
      assertMainRedirect(await begin(tavernClient, { headers, omitNonce: true }));
      const start = async (client = chatClient) => {
        // New API 实际使用无 nonce 的授权码请求；Synapse 和 Chat 仍校验 nonce。
        const flow = await begin(client, { headers, omitNonce: client === apiClient });
        assert.equal(flow.response.status, 200);
        assert.equal(flow.response.headers.get('location'), null);
        assert.match(flow.response.headers.get('cache-control'), /no-store/);
        const html = await flow.response.text();
        assert.ok(!html.includes(centralCookie) && !html.includes('approval_code'));
        flow.interaction = html.match(/name="interaction_id" value="([\w-]+)"/)?.[1];
        assert.ok(flow.interaction);
        flow.browser.cookies.set('main', { hostname: '127.0.0.1', path: '/', value: centralCookie });
        return flow;
      };
      const submit = (flow, extra = {}, fields = {}, route = 'chat') => flow.browser.request(issuer + '/interaction/' + route, {
        method: 'POST', headers: { Origin: mainOrigin, 'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Dest': 'document', ...extra },
        body: new URLSearchParams({ interaction_id: flow.interaction, ...fields }),
      });
      const flow = await start();
      assert.equal((await submit(flow, { Origin: 'https://untrusted.invalid' })).status, 403);
      assert.equal((await submit(flow, { 'Sec-Fetch-Site': 'cross-site' })).status, 403);
      assert.equal((await submit(flow, {}, { interaction_id: secret() })).status, 403);
      assert.equal((await submit(flow, {}, { approval_code: secret() })).status, 403);
      assert.equal((await submit(await begin(apiClient, { headers }))).status, 403);
      assert.equal(autoApprovals, 0);
      const outcomes = await Promise.all([submit(flow), submit(flow)]);
      assert.deepEqual(outcomes.map(r => r.status).sort(), [303, 403]);
      assert.equal((await submit(flow)).status, 403);
      assert.equal(autoApprovals, 1);
      const callback = await callbackAfterFinish(flow, outcomes.find(r => r.status === 303));
      const tokens = await exchange({ ...flow, callback });
      assert.equal(tokens.claims().sub, 'browser-user');
      assert.ok(tokens.refresh_token);
      const info = await fetch(userinfoEndpoint, { headers: { Authorization: 'Bearer ' + tokens.access_token } });
      assert.equal((await info.json()).pl_unified_browser, true);
      // 两个非 Chat 客户端只能消费各自的交互，不获得刷新令牌。
      for (const [client, route] of [[apiClient, 'newapi'], [tavernClient, 'tavern']]) {
        const other = await start(client);
        assert.equal((await submit(other)).status, 403);
        const response = await submit(other, {}, {}, route);
        const back = await callbackAfterFinish(other, response);
        const issued = await exchange({ ...other, callback: back });
        assert.equal(issued.claims().aud, client.clientId);
        assert.equal(issued.refresh_token, undefined);
      }
      approveStatus = 401;
      const expired = await start();
      const redirect = await submit(expired);
      assert.equal(redirect.status, 303);
      const login = new URL(redirect.headers.get('location'));
      assert.equal(login.origin + login.pathname, mainOrigin + '/auth');
      assert.equal(login.searchParams.get('redirect'), '/auth/chat?interaction_id=' + expired.interaction);
      approveStatus = 503;
      assert.equal((await submit(await start())).status, 403);
      assert.equal(autoApprovals, 5);
    });
  } finally {
    if (opServer) await close(opServer);
    await close(mainServer);
    store?.close();
    const resolved = path.resolve(directory);
    assert.equal(path.dirname(resolved), path.resolve(os.tmpdir()));
    assert.ok(path.basename(resolved).startsWith('pl-multiclient-test-'));
    await rm(resolved, { recursive: true, force: true });
  }
});
