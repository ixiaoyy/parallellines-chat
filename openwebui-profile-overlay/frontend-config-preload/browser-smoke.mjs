import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { createRequire } from 'node:module';
import { performance } from 'node:perf_hooks';

const { chromium } = createRequire(new URL('../../../ParallelLines/apps/web/package.json', import.meta.url))('@playwright/test');
const dist = path.resolve(process.argv[2]);
const html = fs.readFileSync(path.join(dist, 'index.html'), 'utf8');
const preloadMatch = /<link\s+rel="preload"\s+href="\/api\/config"\s+as="fetch"\s+crossorigin="use-credentials"\s*\/?>/;
assert.match(html, preloadMatch, 'input must be the actual built candidate');
const original = html.replace(preloadMatch, '');
const config = { status: true, name: 'Open WebUI', version: '0.12.5', default_locale: 'en-US',
  features: { auth: true, main_unified_login: true, enable_websocket: false, enable_login_form: false }, oauth: { providers: {} } };
const mime = { '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json' };
let requests = [], testMode, entrySent, failure, configFinished;
const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://fixture');
  const file = path.resolve(dist, '.' + decodeURIComponent(url.pathname));
  const send = (type, data, cache = 'no-store') => res.writeHead(200, {'Content-Type': type, 'Cache-Control': cache}).end(data);
  if (url.pathname === '/') return send('text/html', testMode ? html : original);
  if (url.pathname === '/api/config') {
    requests.push({ start: performance.now(), cookie: req.headers.cookie });
    return setTimeout(() => {
      configFinished = performance.now();
      if (failure) return res.writeHead(503, { 'Content-Type': 'application/json' }).end('{"detail":"Fixture unavailable"}');
      send('application/json', JSON.stringify(config));
    }, 1100);
  }
  if (url.pathname.startsWith('/api/') || !file.startsWith(dist + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile())
    return res.writeHead(404).end();
  if (/\/(?:start|app)\.[\w-]+\.js$/.test(url.pathname)) {
    return setTimeout(() => {
      entrySent = performance.now();
      send('text/javascript', fs.readFileSync(file));
    }, 550);
  }
  send(mime[path.extname(file)] ?? 'application/octet-stream', fs.readFileSync(file));
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const origin = 'http://127.0.0.1:' + server.address().port;
const browser = await chromium.launch({ headless: true });
try {
  for (const mode of [false, true]) {
    testMode = mode; requests = []; entrySent = 0; failure = false; configFinished = 0;
    const context = await browser.newContext({ serviceWorkers: 'block', locale: 'en-US' });
    await context.addCookies([{ name: 'startup-fixture', value: 'present', url: origin }]);
    await context.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
    const page = await context.newPage();
    const started = performance.now();
    await page.goto(origin, { waitUntil: 'domcontentloaded' });
    await page.getByRole('heading', { name: 'How can I help you?' }).waitFor({ timeout: 15000 });
    const elapsed = Math.round(performance.now() - started);
    assert.equal(requests.length, 1, 'first page must only read backend config once');
    assert.equal(requests[0].cookie, 'startup-fixture=present');
    assert.ok(entrySent > 0, 'test must delay the actual entry module');
    assert.equal(requests[0].start < entrySent, mode);
    console.log(`${mode ? 'candidate' : 'baseline'}: ready ${elapsed}ms, config start ${Math.round(requests[0].start - started)}ms, config end ${Math.round(configFinished - started)}ms, entry sent ${Math.round(entrySent - started)}ms`);
    if (mode) {
      // 同页下一次读取不能再次消费首次预取的响应，也不能失去原本的凭据。
      await page.evaluate(() => fetch('/api/config', {
        credentials: 'include', headers: { 'Content-Type': 'application/json' }
      }).then(response => response.json()));
      assert.equal(requests.length, 2);
      assert.equal(requests[1].cookie, 'startup-fixture=present');
    }
    await context.close();
  }
  testMode = true; failure = true; requests = [];
  const failed = await browser.newContext({ serviceWorkers: 'block', locale: 'en-US' });
  await failed.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  const failedPage = await failed.newPage();
  await failedPage.goto(origin, { waitUntil: 'domcontentloaded' });
  await failedPage.getByRole('button', { name: 'Retry', exact: true }).waitFor({ timeout: 15000 });
  assert.equal(await failedPage.getByRole('heading', { name: 'How can I help you?' }).count(), 0);
  await failed.close();
  console.log('Existing initialization retry remains available on a 503');
} finally {
  await browser.close();
  await new Promise(resolve => server.close(resolve));
}
