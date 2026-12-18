// 仅显式安装此可选覆盖层后启用；空闲时加载匿名流量采集，不接触聊天内容或登录状态。
(() => {
  // 直达会话、登录回调和分享链接连统计域的脚本都不请求；空闲后再核一次。
  const home = () => location.href === 'https://chat.pingxingxian.space/';
  if (!home() || globalThis.__pingxUmamiScheduled) return;
  globalThis.__pingxUmamiScheduled = true;

  const load = () => {
    if (!home() || document.getElementById('pl-umami-loader')) return;
    const script = document.createElement('script');
    script.id = 'pl-umami-loader';
    script.src = 'https://stats.pingxingxian.space/pingx.js';
    script.async = true;
    script.defer = true;
    script.referrerPolicy = 'no-referrer';
    // 统计脚本不可用时浏览器停止此次加载，不重试，也不参与业务请求或页面启动。
    document.head.appendChild(script);
  };

  if (typeof globalThis.requestIdleCallback === 'function') {
    globalThis.requestIdleCallback(load, { timeout: 2000 });
  } else {
    globalThis.setTimeout(load, 1000);
  }
})();
