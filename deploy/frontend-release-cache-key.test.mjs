import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { releaseCacheKey } from './frontend-release-cache-key.mjs';

test('exact-input key reuses unrelated edits but separates recipe, layout and analytics changes', t => {
  const cwd = fs.mkdtempSync(path.join(os.tmpdir(), 'chat-release-inputs-'));
  t.after(() => fs.rmSync(cwd, { recursive: true, force: true }));
  const git = (...args) => execFileSync('git', args, { cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();
  const set = (name, text) => {
    const target = path.join(cwd, name);
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.writeFileSync(target, text);
  };
  const commit = (message) => {
    git('add', '.');
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-m', message);
    return git('rev-parse', 'HEAD');
  };

  git('init');
  for (const input of [
    '.github/workflows/build-release-bundle.yml', 'deploy/build-chat-frontend.mjs',
    'deploy/frontend-build-artifacts.mjs', 'deploy/frontend-release-cache-key.mjs',
    'deploy/frontend-release-recipe.json',
    'openwebui-profile-overlay/feature/apply.py', 'upstream.lock.json'
  ]) set(input, 'first');
  const baseline = commit('build');
  const key = (revision, trafficAnalytics = false) => releaseCacheKey({ cwd, revision, trafficAnalytics });
  assert.notEqual(key(baseline), key(baseline, true));
  assert.match(key(baseline), /^chat-public-frontend-v1-[a-f0-9]{64}$/);

  set('docs/OPERATIONS.md', 'unrelated');
  set('deploy/configure-model-access.mjs', 'not part of browser assets');
  const unrelated = commit('docs and operator helper');
  assert.equal(key(baseline), key(unrelated));

  set('openwebui-profile-overlay/feature/apply.py', 'updated');
  const overlay = commit('overlay');
  assert.notEqual(key(unrelated), key(overlay));
  set('upstream.lock.json', 'updated');
  const lock = commit('upstream lock');
  assert.notEqual(key(overlay), key(lock));
  set('.github/workflows/build-release-bundle.yml', 'updated');
  const workflow = commit('build recipe');
  assert.notEqual(key(lock), key(workflow));
  set('deploy/frontend-release-recipe.json', 'different release order');
  const recipe = commit('release recipe changed');
  assert.notEqual(key(workflow), key(recipe));

  assert.throws(() => key('--not-a-ref'), /invalid_frontend_cache_inputs/);
  assert.throws(() => key(baseline, 'false'), /invalid_frontend_cache_inputs/);
});
