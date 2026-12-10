// 同一份本地接口条件下对比基线和候选；没有真实账户或模型请求。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { createRequire } from 'node:module';

const repository = path.resolve(import.meta.dirname, '../..');
const require = createRequire(process.env.PLAYWRIGHT_PACKAGE_JSON ?? path.join(repository, '../ParallelLines/apps/web/package.json'));
const { chromium } = require('@playwright/test');
const [baseline, candidate, evidence] = process.argv.slice(2).map(value => path.resolve(value));
if (!baseline || !candidate || !evidence) throw new Error('Usage: browser-smoke.mjs BASELINE_FRONTEND CANDIDATE_FRONTEND EVIDENCE');
fs.mkdirSync(evidence, { recursive: true });

const model = { id: 'fixture-model', name: 'Fixture model', owned_by: 'openai', info: { id: 'fixture-model', meta: { capabilities: {} } } };
const config = { status: true, name: 'Open WebUI', version: '0.12.5', default_locale: 'zh-CN',
  default_models: model.id,
  features: { auth: true, main_unified_login: true, enable_websocket: false, enable_direct_connections: false },
  permissions: {}, oauth: { providers: {} } };
const fakeToken = `eyJhbGciOiJub25lIn0.${Buffer.from(JSON.stringify({ exp: Math.floor(Date.now() / 1000) + 3600 })).toString('base64url')}.fixture`;
const types = { '.html': 'text/html; charset=utf-8', '.js': 'application/javascript', '.mjs': 'application/javascript',
  '.json': 'application/json', '.css': 'text/css', '.woff2': 'font/woff2', '.svg': 'image/svg+xml', '.png': 'image/png' };
const editor = '#chat-input[contenteditable="true"]';
const send = '#send-message-button';
const text = '启动期间写下的草稿';
const browser = await chromium.launch({
  headless: true,
  args: ['--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']
});
const results = [];

async function withFixture(root, options, run) {
  const calls = [];
  const errors = [];
  let failModel = options.failModel ?? false;
  let holdModel = options.holdModel ?? false;
  let releaseModel;
  const modelGate = new Promise(resolve => { releaseModel = resolve; });
  const server = http.createServer(async (req, res) => {
    const { pathname } = new URL(req.url, 'http://127.0.0.1');
    const json = (value, status = 200) => {
      if (!res.destroyed) res.writeHead(status, { 'Cache-Control': 'no-store', 'Content-Type': 'application/json' }).end(JSON.stringify(value));
    };
    const delay = (ms) => new Promise(resolve => setTimeout(resolve, ms));
    if (pathname.startsWith('/api/')) {
      calls.push({ path: pathname, method: req.method, start: Date.now() });
      if (/\/completions|\/responses|\/chats\/new/.test(pathname)) return json({ detail: 'Generation forbidden in fixture' }, 409);
      if (pathname === '/api/config') {
        await delay(180);
        if (options.failSecondConfig && calls.filter(call => call.path === pathname).length === 2) {
          return json({ detail: 'Config fixture unavailable' }, 503);
        }
        return json(config);
      }
      if (pathname === '/api/v1/auths/') {
        await delay(240);
        if (options.failSession) return json({ detail: 'Session fixture unavailable' }, 503);
        return json({ id: 'fixture-user', name: 'Fixture', email: 'fixture@example.invalid', role: 'user',
          profile_image_url: '/static/favicon.png', permissions: { chat: { temporary: true }, workspace: {}, features: {} } });
      }
      if (pathname === '/api/v1/users/user/settings') {
        await delay(260);
        return json({ ui: { showChangelog: false, ...(options.ui ?? {}) }, keybindings: {} });
      }
      if (pathname === '/api/models') {
        if (failModel) {
          // 用真实取消信号结束停住的接口，不重写应用的超时路径。
          await new Promise(resolve => res.once('close', resolve));
          return;
        }
        if (holdModel) await modelGate;
        else await delay(1100);
        return json({ data: [model] });
      }
      if (pathname === '/api/v1/configs/banners') { await delay(2200); return json(options.invalidBanners ? null : []); }
      if (pathname === '/api/v1/tools/') { await delay(360); return json([]); }
      if (pathname === '/api/version') return json({ version: '0.12.5', deployment_id: 'fixture' });
      if (pathname === '/api/v1/users/user/info') return json({});
      return json([]);
    }
    let file = path.resolve(root, '.' + decodeURIComponent(pathname));
    if (file !== root && !file.startsWith(root + path.sep)) return res.writeHead(403).end();
    if (!fs.existsSync(file) || !fs.statSync(file).isFile()) {
      if (path.extname(pathname)) return res.writeHead(404).end();
      file = path.join(root, 'index.html');
    }
    res.writeHead(200, { 'Content-Type': types[path.extname(file)] ?? 'application/octet-stream',
      'Cache-Control': pathname.startsWith('/_app/immutable/') ? 'public, max-age=31536000, immutable' : 'no-store' });
    fs.createReadStream(file).pipe(res);
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const origin = `http://127.0.0.1:${server.address().port}`;
  const context = await browser.newContext({ viewport: options.mobile ? { width: 390, height: 844 } : { width: 1440, height: 1000 },
    locale: 'zh-CN', serviceWorkers: 'block' });
  try {
    await context.addInitScript(({ token, guest, fasterTimeout, from }) => {
      if (location.origin !== from) return;
      if (!guest) localStorage.setItem('token', token);
      localStorage.setItem('locale', 'zh-CN');
      localStorage.setItem('theme', 'light');
      if (fasterTimeout) {
        const original = window.setTimeout;
        window.setTimeout = (handler, ms, ...args) => original(handler, ms === 12000 ? 2500 : ms, ...args);
      }
      // 时间从浏览器导航开始，不计入浏览器控制/脚本启动。只记录实际可编辑和发送可点击。
      window.fixtureTiming = {};
      const watch = new MutationObserver(() => {
        const edit = document.querySelector('#chat-input[contenteditable="true"]');
        if (edit?.getClientRects().length) window.fixtureTiming.editor ??= performance.now();
        const button = document.querySelector('#send-message-button:not(:disabled)');
        if (button?.getClientRects().length && !button.closest('[inert]')) window.fixtureTiming.send ??= performance.now();
      });
      watch.observe(document, { childList: true, subtree: true, attributes: true });
    }, { token: fakeToken, guest: options.guest, fasterTimeout: options.fasterTimeout, from: origin });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on('pageerror', error => errors.push(error.stack || error.message));
    await run({ page, origin, calls, errors, unblock() { holdModel = false; releaseModel(); }, recover() { failModel = false; } });
    assert.equal(calls.filter(call => /\/completions|\/responses|\/chats\/new/.test(call.path)).length, 0, 'No submission before readiness or during fixture');
    assert.deepEqual(errors, []);
  } finally {
    releaseModel();
    await context.close();
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  }
}

async function capture(page, name) {
  await page.screenshot({ path: path.join(evidence, name + '.png'), animations: 'disabled' });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 2), false, name + ': horizontal overflow');
}

async function timed(root, label) {
  await withFixture(root, {}, async ({ page, origin, calls }) => {
    for (const visit of ['cold', 'reload']) {
      calls.length = 0;
      if (visit === 'cold') await page.goto(origin, { waitUntil: 'commit' });
      else await page.reload({ waitUntil: 'commit' });
      const input = page.locator(editor);
      await input.waitFor({ state: 'visible' });
      await input.fill(text);
      await page.locator(send + ':not(:disabled)').waitFor({ state: 'visible' });
      const timing = await page.evaluate(() => ({
        editorMs: Math.round(window.fixtureTiming.editor), sendMs: Math.round(window.fixtureTiming.send),
        entryTransfers: performance.getEntriesByType('resource').filter(entry => new URL(entry.name).pathname.startsWith('/_app/immutable/'))
          .reduce((sum, entry) => sum + entry.transferSize, 0)
      }));
      assert.ok(timing.editorMs > 0 && timing.sendMs >= timing.editorMs);
      assert.equal(calls.filter(call => call.path === '/api/config').length, 2);
      assert.equal(calls.filter(call => call.path === '/api/models').length, 1);
      await input.press('Control+a');
      await input.press('Backspace');
      // 不清存储：模拟用户清空输入后普通重载，原生空草稿不能阻止提前编辑。
      await page.waitForFunction(() => JSON.parse(sessionStorage.getItem('chat-input') ?? 'null')?.prompt === '');
      const result = { label, visit, ...timing };
      results.push(result);
      console.log(JSON.stringify(result));
    }
  });
}

try {
  await timed(baseline, 'baseline');
  await timed(candidate, 'candidate');
  for (const mobile of [false, true]) {
    await withFixture(candidate, { mobile, holdModel: true, invalidBanners: !mobile }, async ({ page, origin, unblock }) => {
      await page.goto(origin, { waitUntil: 'commit' });
      const invalidBanners = !mobile && page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/configs/banners');
      const input = page.locator(editor);
      await input.waitFor({ state: 'visible' });
      await input.fill(text);
      await input.press('Enter');
      assert.ok(!(await page.locator(send).isEnabled()), 'Keyboard and button cannot submit the early draft');
      assert.match(await input.innerText(), /启动期间写下的草稿/);
      await input.evaluate(element => { window.fixtureEditor = element; });
      await capture(page, mobile ? 'mobile-pending' : 'desktop-pending');
      const pendingY = (await input.boundingBox()).y;
      unblock();
      await page.locator(send + ':not(:disabled)').waitFor({ state: 'visible' });
      assert.equal(await input.evaluate(element => element === window.fixtureEditor), true, 'Same native editor after startup');
      assert.match(await input.innerText(), /启动期间写下的草稿/);
      assert.equal(await input.evaluate(element => element === document.activeElement), true, 'Keep focus while startup finishes');
      assert.match(await page.locator('#model-selector-model-button').innerText(), /Fixture model/);
      if (invalidBanners) {
        await invalidBanners;
        assert.equal(await input.isEditable(), true, 'An invalid late banner cannot crash the editor');
      }
      await capture(page, mobile ? 'mobile-ready' : 'desktop-ready');
      results.push({ label: mobile ? 'mobile pending' : 'desktop pending', draftPreserved: true,
        editorRemounted: false, editorShiftPx: Math.round(Math.abs((await input.boundingBox()).y - pendingY)) });
    });
  }
  await withFixture(candidate, { failModel: true, fasterTimeout: true }, async ({ page, origin, recover }) => {
    await page.goto(origin, { waitUntil: 'commit' });
    const input = page.locator(editor);
    await input.fill(text);
    const retry = page.getByRole('button', { name: '重试', exact: true });
    await retry.waitFor();
    assert.match(await input.innerText(), /启动期间写下的草稿/);
    assert.ok(!(await page.locator(send).isEnabled()));
    await capture(page, 'desktop-retry');
    recover();
    await retry.click();
    await page.locator(send + ':not(:disabled)').waitFor({ state: 'visible' });
    assert.match(await input.innerText(), /启动期间写下的草稿/);
    results.push({ label: 'model timeout', draftAfterRetry: true });
  });
  for (const options of [
    {failSession: true}, {failSecondConfig: true}, {guest: true},
    {ui: {temporaryChatByDefault: true}, holdModel: true}, {deepLink: true, holdModel: true}
  ]) {
    await withFixture(candidate, options, async ({ page, origin, calls, unblock }) => {
      await page.goto(options.deepLink ? origin + '/?q=fixture-prefill' : origin, { waitUntil: 'commit' });
      if (options.guest) {
        await page.locator('#guest-message').waitFor();
      } else if (options.holdModel) {
        await page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/users/user/settings');
        assert.equal(await page.locator(editor).count(), 0);
        unblock();
        await page.locator(editor).waitFor();
        if (options.deepLink) {
          await page.waitForFunction(() => document.querySelector('#chat-input')?.textContent.includes('fixture-prefill'));
        }
      } else {
        await page.getByRole('button', { name: '重试', exact: true }).waitFor();
      }
      if (!options.holdModel) {
        assert.equal(await page.locator(editor).count(), 0);
        assert.ok(!calls.some(call => call.path === '/api/models'));
      }
      results.push({ label: Object.keys(options)[0], scopePreserved: true });
    });
  }
  fs.writeFileSync(path.join(evidence, 'results.json'), JSON.stringify(results, null, 2) + '\n');
  console.log(JSON.stringify(results));
} finally {
  await browser.close();
}
