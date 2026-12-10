// 用已构建的页面、Chromium 虚拟设备和 Gemini 协议夹具验收；禁止访问外部模型。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const [buildArg, evidenceArg] = process.argv.slice(2);
if (!buildArg || !evidenceArg) throw new Error('Usage: browser-smoke.mjs FRONTEND_BUILD EVIDENCE');
const build = path.resolve(buildArg);
const evidence = path.resolve(evidenceArg);
fs.mkdirSync(evidence, { recursive: true });
const require = createRequire(process.env.PLAYWRIGHT_PACKAGE_JSON ??
  path.resolve(import.meta.dirname, '../../../ParallelLines/apps/web/package.json'));
const { chromium, expect } = require('@playwright/test');
const fakeToken = `eyJhbGciOiJub25lIn0.${Buffer.from(JSON.stringify({ exp: Math.floor(Date.now() / 1000) + 3600 })).toString('base64url')}.fixture`;
const tokenPath = '/api/v1/audio/gemini-live/token';
const keyPath = '/api/v1/audio/gemini-live/key';
const model = { id: 'fixture-model', name: 'Fixture', owned_by: 'openai', info: { id: 'fixture-model', meta: { capabilities: {} } } };
const config = { status: true, name: 'Open WebUI', version: '0.12.5', default_locale: 'zh-CN', default_models: model.id,
  features: { auth: true, main_unified_login: true, enable_websocket: false, enable_direct_connections: false },
  permissions: {}, oauth: { providers: {} } };
const types = { '.html': 'text/html; charset=utf-8', '.js': 'application/javascript', '.css': 'text/css',
  '.woff2': 'font/woff2', '.svg': 'image/svg+xml', '.png': 'image/png', '.json': 'application/json' };
const browser = await chromium.launch({ headless: true, args: [
  '--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'
] });

async function fixture(options, exercise) {
  const requests = [];
  const sent = [];
  const errors = [];
  let socket;
  let closed = false;
  let keySource = options.noSavedKey ? null : 'saved';
  const origin = 'http://127.0.0.1:7831';
  const context = await browser.newContext({
    locale: 'zh-CN', viewport: options.mobile ? { width: 390, height: 844 } : { width: 1366, height: 960 },
    permissions: ['camera', 'microphone'], serviceWorkers: 'block'
  });
  try {
    // 构建文件由浏览器拦截器直接读取；包括回环地址在内都不需要 HTTP 服务或真实网络。
    await context.route('**/*', route => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== origin) return route.abort();
      const pathname = url.pathname;
      const json = (data, status = 200) => route.fulfill({ status, json: data });
      if (pathname.startsWith('/api/')) {
        if (pathname === keyPath) {
          if (req.method() === 'PUT') {
            assert.deepEqual(req.postDataJSON(), { key: 'fixture-saved-key' });
            keySource = 'saved';
          } else if (req.method() === 'DELETE') {
            keySource = null;
          }
          return json({ source: keySource });
        }
        if (pathname === tokenPath) {
          requests.push({ method: req.method(), authorization: req.headers().authorization });
          return options.rateLimit ? json({ detail: 'gemini_live_rate_limit' }, 429) :
            json({ token: 'auth_tokens/fixture', expiresAt: Date.now() + (options.expiresMs ?? 120_000) });
        }
        if (pathname === '/api/config') return json(config);
        if (pathname === '/api/v1/auths/') return json({ id: 'fixture-user', name: 'Fixture', email: 'fixture@example.invalid',
          role: options.role ?? 'admin', profile_image_url: '/static/favicon.png', permissions: { chat: { temporary: true }, workspace: {}, features: {} } });
        if (pathname === '/api/v1/users/user/settings') return json({ ui: { showChangelog: false }, keybindings: {} });
        if (pathname === '/api/models') return json({ data: [model] });
        if (pathname === '/api/version') return json({ version: '0.12.5', deployment_id: 'fixture' });
        if (pathname === '/api/v1/users/user/info') return json({});
        if (pathname.endsWith('/profile/image')) return route.fulfill({ contentType: 'image/svg+xml',
          body: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="16" fill="#e5e7eb"/><circle cx="16" cy="12" r="4" fill="#6b7280"/><path d="M8 25a8 8 0 0 1 16 0" fill="#6b7280"/></svg>' });
        if (/\/completions|\/responses|\/chats\/new/.test(pathname)) {
          errors.push('Unexpected model or chat write');
          return route.abort();
        }
        return json([]);
      }
      let file = path.resolve(build, '.' + decodeURIComponent(pathname));
      if (file !== build && !file.startsWith(build + path.sep)) return route.fulfill({ status: 403 });
      if (!fs.existsSync(file) || !fs.statSync(file).isFile()) {
        if (path.extname(pathname)) return route.fulfill({ status: 404 });
        file = path.join(build, 'index.html');
      }
      return route.fulfill({ path: file, contentType: types[path.extname(file)] ?? 'application/octet-stream' });
    });
    await context.addInitScript(({ origin, fakeToken, denyMedia }) => {
      if (location.origin !== origin) return;
      localStorage.setItem('token', fakeToken);
      localStorage.setItem('locale', 'zh-CN');
      localStorage.setItem('theme', 'light');
      window.trial = { tracks: [], playback: false, clears: 0 };
      navigator.mediaDevices.getUserMedia = async (constraints) => {
        if (denyMedia) throw new DOMException('Fixture permission denied', 'NotAllowedError');
        if (!constraints.audio || !constraints.video) throw new Error('Both devices must be requested');
        // Windows 无头浏览器未提供摄像头；由画布和 Web Audio 生成实际 MediaStreamTrack。
        const canvas = document.createElement('canvas');
        canvas.width = 640;
        canvas.height = 480;
        const camera = canvas.captureStream(0).getVideoTracks()[0];
        window.trial.paint = (color = '#34665e') => {
          const ctx = canvas.getContext('2d');
          ctx.fillStyle = '#e5e9e7';
          ctx.fillRect(0, 0, 640, 480);
          ctx.fillStyle = color;
          ctx.fillRect(204, 129, 232, 176);
          ctx.fillStyle = '#314741';
          ctx.font = '22px sans-serif';
          ctx.textAlign = 'center';
          ctx.fillText('模拟摄像头', 320, 367);
          camera.requestFrame();
        };
        const audio = new AudioContext();
        const output = audio.createMediaStreamDestination();
        const input = audio.createOscillator();
        input.frequency.value = 300;
        input.connect(output);
        input.start();
        await audio.resume();
        const mic = output.stream.getAudioTracks()[0];
        const stopMic = mic.stop.bind(mic);
        mic.stop = () => {
          stopMic();
          if (audio.state !== 'closed') {
            input.stop();
            void audio.close();
          }
        };
        const stream = new MediaStream([camera, mic]);
        window.trial.tracks.push(camera, mic);
        setTimeout(() => window.trial.paint(), 30);
        return stream;
      };
      window.AudioWorkletNode = new Proxy(window.AudioWorkletNode, {
        construct(target, args) {
          const node = new target(...args);
          node.port.addEventListener('message', ({ data }) => {
            if (data.type === 'playback' && data.playbackActive) window.trial.playback = true;
            if (data.type === 'cleared') window.trial.clears++;
          });
          return node;
        }
      });
    }, { origin, fakeToken, denyMedia: options.denyMedia });
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(error.message));
    await page.routeWebSocket(/^wss:\/\/generativelanguage\.googleapis\.com\//, ws => {
      assert.match(ws.url(), /v1beta\.GenerativeService\.BidiGenerateContentConstrained\?access_token=auth_tokens%2Ffixture/);
      socket = ws;
      ws.onMessage(data => sent.push(JSON.parse(data.toString())));
      ws.onClose(() => { closed = true; });
    });
    await page.goto(`${origin}/gemini-live`);
    await expect(page.getByRole('heading', { name: 'Gemini 视频通话' })).toBeVisible();
    try {
      await exercise({ page, origin, requests, sent, socket: () => socket, closed: () => closed });
    } catch (error) {
      console.error(JSON.stringify({ alerts: await page.getByRole('alert').allTextContents(), requests: requests.length,
        frames: sent.length, errors }));
      throw error;
    }
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

const pressStart = page => page.getByRole('button', { name: '开始通话' }).click();
const activeTracks = page => page.evaluate(() => window.trial.tracks.filter(track => track.readyState === 'live').length);
const shot = (page, name) => page.screenshot({ path: path.join(evidence, `${name}.png`), animations: 'disabled' });

try {
  await fixture({}, async ({ page, origin, requests, sent, socket, closed }) => {
    await expect(page.getByRole('link', { name: 'Gemini 视频通话' })).toBeVisible();
    const region = await page.getByRole('region', { name: 'Gemini 视频通话' }).boundingBox();
    const center = (region.x + region.width / 2) / page.viewportSize().width;
    assert.ok(center > 0.38 && center < 0.65, 'Trial card should be centered in the desktop content area');
    await shot(page, 'desktop-ready');
    assert.equal(await activeTracks(page), 0);
    await pressStart(page);
    await expect.poll(() => sent.length).toBe(1);
    assert.deepEqual(requests, [{ method: 'POST', authorization: `Bearer ${fakeToken}` }]);
    assert.deepEqual(sent[0], { setup: { model: 'models/gemini-4-live', generationConfig: { responseModalities: ['AUDIO'] } } });
    await expect(page.getByText('正在连接', { exact: true })).toBeVisible();
    socket().send(JSON.stringify({ setupComplete: {} }));
    await expect(page.getByText('通话中', { exact: true })).toBeVisible();
    await expect.poll(() => sent.some(event => event.realtimeInput?.audio?.mimeType === 'audio/pcm;rate=16000')).toBe(true);
    await expect.poll(() => sent.some(event => event.realtimeInput?.video?.mimeType === 'image/jpeg')).toBe(true);
    assert.equal(Buffer.from(sent.find(event => event.realtimeInput?.audio).realtimeInput.audio.data, 'base64').length, 1280);
    const frame = sent.find(event => event.realtimeInput?.video).realtimeInput.video.data;
    assert.equal(Buffer.from(frame, 'base64').readUInt16BE(), 0xffd8);
    assert.equal(await activeTracks(page), 2);
    await shot(page, 'desktop-call');
    await page.evaluate(() => window.trial.paint('#52649d'));
    await expect.poll(() => sent.some(event => event.realtimeInput?.video && event.realtimeInput.video.data !== frame)).toBe(true);
    const tone = Buffer.alloc(4800 * 2);
    for (let i = 0; i < 4800; i++) tone.writeInt16LE(Math.round(Math.sin(i * 440 * 2 * Math.PI / 24000) * 1200), i * 2);
    socket().send(Buffer.from(JSON.stringify({ serverContent: { modelTurn: { parts: [{ inlineData: {
      mimeType: 'audio/pcm;rate=24000', data: tone.toString('base64')
    } }] }, turnComplete: true } })));
    await expect.poll(() => page.evaluate(() => window.trial.playback)).toBe(true);
    socket().send(JSON.stringify({ serverContent: { interrupted: true } }));
    await expect.poll(() => page.evaluate(() => window.trial.clears)).toBe(1);
    await page.getByRole('button', { name: '挂断' }).click();
    await expect(page.getByText('未连接', { exact: true })).toBeVisible();
    await expect.poll(() => activeTracks(page)).toBe(0);
    await expect.poll(closed).toBe(true);
    await page.goto(origin);
    await expect(page.locator('#chat-input[contenteditable="true"]')).toBeVisible();
    assert.equal(requests.length, 1);
  });
  await fixture({ mobile: true }, async ({ page, sent, socket, requests }) => {
    await pressStart(page);
    await expect.poll(() => sent.length).toBe(1);
    socket().send(JSON.stringify({ setupComplete: {} }));
    await expect(page.getByText('通话中', { exact: true })).toBeVisible();
    await expect(page.locator('video')).toBeVisible();
    await shot(page, 'mobile-call');
    socket().close({ code: 1011 });
    await expect(page.getByRole('alert')).toContainText('连接已断开');
    await expect.poll(() => activeTracks(page)).toBe(0);
    assert.equal(requests.length, 1);
  });
  await fixture({ denyMedia: true }, async ({ page, requests }) => {
    await pressStart(page);
    await expect(page.getByRole('alert')).toContainText('未授权摄像头或麦克风');
    assert.equal(requests.length, 0);
  });
  await fixture({ rateLimit: true }, async ({ page, sent }) => {
    await pressStart(page);
    await expect(page.getByRole('alert')).toContainText('已限流');
    await expect.poll(() => activeTracks(page)).toBe(0);
    assert.equal(sent.length, 0);
  });
  await fixture({ expiresMs: 3500 }, async ({ page, sent, socket, requests }) => {
    await pressStart(page);
    await expect.poll(() => sent.length).toBe(1);
    socket().send(JSON.stringify({ setupComplete: {} }));
    await expect(page.getByText('通话中', { exact: true })).toBeVisible();
    await expect(page.getByText('已到单次试用时限，可以重新拨打。')).toBeVisible({ timeout: 6000 });
    assert.equal(await activeTracks(page), 0);
    assert.equal(requests.length, 1);
  });
  await fixture({ role: 'user' }, async ({ page, requests }) => {
    await expect(page.getByText('此试用页仅供 Chat 管理员使用。')).toBeVisible();
    await expect(page.getByRole('button', { name: '开始通话' })).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'Gemini 视频通话' })).toHaveCount(0);
    assert.equal(requests.length, 0);
  });
  await fixture({ noSavedKey: true }, async ({ page, requests }) => {
    await expect(page.getByText('未配置 Gemini Key')).toBeVisible();
    await expect(page.getByRole('button', { name: '开始通话' })).toBeDisabled();
    await page.getByRole('button', { name: '配置 Gemini Key' }).click();
    await page.getByLabel('Gemini API Key', { exact: true }).fill('fixture-saved-key');
    await page.getByRole('button', { name: '保存 Key' }).click();
    await expect(page.getByText('Key 已加密保存。')).toBeVisible();
    await expect(page.getByRole('button', { name: '开始通话' })).toBeEnabled();
    await page.getByRole('button', { name: '配置 Gemini Key' }).click();
    await expect(page.getByLabel('Gemini API Key', { exact: true })).toHaveValue('');
    await page.getByRole('button', { name: '清除已保存的 Key' }).click();
    await expect(page.getByText('已清除保存的 Key。')).toBeVisible();
    await expect(page.getByRole('button', { name: '开始通话' })).toBeDisabled();
    assert.equal(requests.length, 0);
  });
  console.log('Gemini Live browser fixture: desktop, mobile, native chat, audio/video, interruption, hangup, disconnect, permission, rate limit, expiry and admin gate passed');
} finally {
  await browser.close();
}
