// 只在正式站点安装适配器；不访问聊天内容、身份或真实页面标题。
(() => {
  if (location.origin !== 'https://chat.pingxingxian.space' || globalThis.__pingxUmamiScheduled) return;
  globalThis.__pingxUmamiScheduled = true;

  const load = () => {
    // 不再要求从首页进入；授权回调是否上报由共用适配器按真实路由判断。
    if (document.getElementById('pl-umami-loader')) return;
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
