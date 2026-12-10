import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';

// Add any new build-helper imports here; the entire overlay tree covers the
// manifests, apply scripts, templates and their shared modules.
const BUILD_INPUTS = Object.freeze([
  '.github/workflows/build-release-bundle.yml',
  'deploy/build-chat-frontend.mjs',
  'deploy/frontend-build-artifacts.mjs',
  'deploy/frontend-release-cache-key.mjs',
  'deploy/frontend-release-recipe.json',
  'openwebui-profile-overlay',
  'upstream.lock.json',
]);

export function releaseCacheKey({ cwd, revision, trafficAnalytics }) {
  if (!/^[a-f0-9]{40}$/.test(revision) || typeof trafficAnalytics !== 'boolean') {
    throw new Error('invalid_frontend_cache_inputs');
  }
  const inputHashes = BUILD_INPUTS.map(file => execFileSync('git', ['rev-parse', '--verify', revision + ':' + file], { cwd, encoding: 'utf8' }).trim());
  if (inputHashes.some(hash => !/^[a-f0-9]{40}$/.test(hash))) throw new Error('invalid_frontend_git_object');
  const digest = createHash('sha256').update(JSON.stringify([BUILD_INPUTS, inputHashes, trafficAnalytics])).digest('hex');
  return 'chat-public-frontend-v1-' + digest;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [revision, traffic] = process.argv.slice(2);
  if (!['true', 'false'].includes(traffic)) throw new Error('invalid_traffic_analytics_option');
  console.log(releaseCacheKey({ cwd: process.cwd(), revision, trafficAnalytics: traffic === 'true' }));
}
