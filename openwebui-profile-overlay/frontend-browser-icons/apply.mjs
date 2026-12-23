import fs from 'node:fs';
import path from 'node:path';

const sizes = [96, 180, 192, 512];
const brandRoot = 'pingx-chat-icons';
const manifestName = 'pingx-chat.webmanifest';

/** 只在统一前端打包前换标签图标和安装入口；原生 /static 图标仍供页面与通知使用。 */
export function applyBrowserIcons(builtDir, repositoryRoot) {
  const index = path.join(builtDir, 'index.html');
  let html = fs.readFileSync(index, 'utf8');
  const nativeIcons = /<link\b\s+rel="(?:icon|shortcut icon|apple-touch-icon)"[^>]*\bhref="\/static\/[^"]+"[^>]*>/g;
  const nativeManifest = /(<link\b\s+rel="manifest"\s+href=")\/manifest\.json("[^>]*>)/g;
  if ([...html.matchAll(nativeIcons)].length !== 5 || [...html.matchAll(nativeManifest)].length !== 1) {
    throw new Error('unexpected_chat_native_browser_icons');
  }
  const source = path.join(repositoryRoot, 'openwebui-profile-overlay', 'frontend-browser-icons');
  const icons = sizes.map(size => {
    const name = `icon-${size}.png`;
    return [name, fs.readFileSync(path.join(source, name))];
  });
  const manifest = fs.readFileSync(path.join(source, manifestName));
  const links = [
    `<link rel="icon" type="image/png" sizes="96x96" href="/${brandRoot}/icon-96.png" />`,
    `<link rel="apple-touch-icon" sizes="180x180" href="/${brandRoot}/icon-180.png" />`
  ].join('\n\t\t');
  // 经过前像核对后替换整组候选，避免浏览器择优时仍用上游高分辨率图标。
  html = html.replace(nativeIcons, '').replace(nativeManifest, (_, before, after) =>
    `${links}\n\t\t${before}/${manifestName}${after}`
  );
  const assets = path.join(builtDir, brandRoot);
  fs.mkdirSync(assets);
  for (const [name, bytes] of icons) fs.writeFileSync(path.join(assets, name), bytes, { flag: 'wx' });
  fs.writeFileSync(path.join(builtDir, manifestName), manifest, { flag: 'wx' });
  fs.writeFileSync(index, html);
}
