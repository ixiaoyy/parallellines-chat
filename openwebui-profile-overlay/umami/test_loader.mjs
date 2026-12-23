import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const source = fs.readFileSync(new URL('./route-loader.js', import.meta.url), 'utf8');

function harness({ hostname = 'chat.pingxingxian.space', idle = true } = {}) {
  const scripts = [];
  const jobs = [];
  const context = vm.createContext({
    location: new URL('https://' + hostname + '/'),
    document: {
      getElementById: id => scripts.find(script => script.id === id),
      createElement: name => { assert.equal(name, 'script'); return { dataset: {} }; },
      head: { appendChild: script => scripts.push(script) },
    },
    setTimeout: (callback, delay) => jobs.push({ callback, delay }),
    ...(idle ? { requestIdleCallback: (callback, options) => jobs.push({ callback, options }) } : {}),
  });
  return { scripts, jobs, location: context.location, run: () => vm.runInContext(source, context) };
}

test('waits for idle before loading the fixed anonymous collector entry', () => {
  const browser = harness();
  browser.run();
  assert.equal(browser.scripts.length, 0);
  assert.equal(browser.jobs.length, 1);
  assert.equal(browser.jobs[0].options.timeout, 2000);
  browser.jobs[0].callback();
  const script = browser.scripts[0];
  assert.equal(script.src, 'https://stats.pingxingxian.space/pingx.js');
  assert.equal(script.async, true);
  assert.equal(script.defer, true);
  assert.equal(script.referrerPolicy, 'no-referrer');
});

test('old browsers use one bounded delayed load and duplicate execution does not retry', () => {
  const browser = harness({ idle: false });
  browser.run();
  browser.run();
  assert.equal(browser.jobs.length, 1);
  assert.equal(browser.jobs[0].delay, 1000);
  browser.jobs[0].callback();
  browser.jobs[0].callback();
  assert.equal(browser.scripts.length, 1);
});

test('unapproved hosts do not load or schedule analytics', () => {
  for (const hostname of ['localhost', 'chat.pingxingxian.space.evil.test', 'api.pingxingxian.space']) {
    const browser = harness({ hostname });
    browser.run();
    assert.equal(browser.jobs.length, 0);
    assert.equal(browser.scripts.length, 0);
  }
});

test('direct conversations and in-app navigation share one no-referrer adapter', () => {
  for (const suffix of ['c/synthetic', 's/shared-example', 'workspace']) {
    const initial = harness();
    initial.location.href += suffix;
    initial.run();
    assert.equal(initial.jobs.length, 1);
    initial.jobs[0].callback();
    assert.equal(initial.scripts.length, 1);
    assert.equal(initial.scripts[0].src, 'https://stats.pingxingxian.space/pingx.js');
    assert.equal(initial.scripts[0].referrerPolicy, 'no-referrer');
    const delayed = harness();
    delayed.run();
    delayed.location.href += suffix;
    delayed.jobs[0].callback();
    assert.equal(delayed.scripts.length, 1);
  }
});

test('loader does not read inputs, storage, cookies, or authorization', () => {
  assert.doesNotMatch(source, /location\.(pathname|search|hash)|document\.(cookie|title)|localStorage|sessionStorage|fetch\(|XMLHttpRequest|Authorization|history\./);
});
