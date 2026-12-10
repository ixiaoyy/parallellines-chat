# Chat 纯前端制品

[构建工作流](../.github/workflows/build-release-bundle.yml) 只在 Chat 仓库的 `main` 上手动触发。它读取固定的 Open WebUI `v0.12.5` 提交、核原版依赖锁，使用 Node `22.14.0` 和 Python `3.12`，复用统一前端入口构建。制品链在原八层后依次追加报错指引、模型能力对齐、首个配置请求预加载和已登录首页启动优化。旧构建入口的八层默认值不变。纯前端模式只应用浏览器源码补丁，不改构建源的后端文件，也不下载或替换运行镜像里的 Pyodide。

配置预加载仅让同源 `/api/config` 与脚本下载重叠，带原来的浏览器凭据。它不是 CDN 或持久缓存，不替代登录后重新读取，也不更改超时、响应内容和鉴权。在真实部署中仍要分别量首屏和接口响应，不能把隔离弱网实验的耗时当成线上结果。

普通匿名首页可用同一次配置读取结果提前显示 `登录`，不等待完整聊天界面。配置必须明确启用主站登录；已有会话、草稿、回跳、嵌入页和非普通入口仍由原应用接管。提前入口只发起现有的 Open WebUI 单点登录导航，不自动登录或提交草稿。

本地用实际发布候选运行 `node openwebui-profile-overlay/frontend-config-preload/browser-smoke.mjs <OUTPUT>/frontend-build`。隔离夹具延迟入口模块 550 毫秒、配置接口 1100 毫秒，同一产物去掉预加载时首页可用为 2524 毫秒，保留时为 1483 毫秒。首次仅发一个带凭据的配置请求，下一次同页读取仍请求服务端，模拟 503 时保留重试。未测线上链路或真实登录。

构建工作流只交付 GitHub Actions 制品，不写 GitHub Release、镜像仓库或生产环境。个人连接、Tavern、授权恢复的发布入口不消费这个制品；生产纯前端更新走主站 `chat-ops` 的 `deploy-frontend`。

## 已登录首页启动

`frontend-home-startup` 只在统一登录的普通新对话首页，且会话、带身份配置和用户设置均已完成后，提前挂载原生编辑器。历史、带参数入口、临时对话默认设置、有内容的草稿和工具回跳沿用原处理；原生保存的空草稿不阻止普通重载走快路径。等待期间可打字；模型、默认工具未就绪前不能发送、上传或启用工具，不自动提交草稿。初始化成功不重挂输入框。超时保留当前文字，并沿用原普通对话草稿及其存储限制供显式重试恢复。

普通首页的横幅读取仍单独受原有 12 秒截止及页面销毁取消约束，不再阻塞聊天；设置、模型和工具读取继续按原顺序和截止处理。登录校验、账号权限、默认模型规则、计费、静态缓存及其它路由不随本层改变。

用构建完成的同一上游基线（最后一层为 `frontend-config-preload`）和候选验证，不使用线上账号或模型：

```powershell
node openwebui-profile-overlay/frontend-home-startup/browser-smoke.mjs <原制品>/frontend-build <新制品>/frontend-build <检查输出目录>
```

隔离浏览器记录从导航起算的可编辑时间及首条消息发送按钮可用时间，分别测冷访问和同标签普通重载，并检查桌面、手机、草稿续写及失败重试。夹具延时用于验证等待关系；上线后的毫秒数须按相同终点另测。撤回本层时重新使用上一版经验证的前端制品和原发布规则，不动账号及数据库。

2026-12-10 同一夹具对比（旧制品 → 新制品）：冷访问可编辑 `3095 → 1036 ms`，发送按钮可用 `3489 → 2099 ms`；普通重载分别为 `2904 → 945 ms`、`2982 → 2044 ms`。桌面和手机尺寸下，模型就绪前后编辑器保持原实例、焦点和草稿；模型超时后显式重试可恢复文字。未访问线上服务，未发起模型生成。

## 生产纯前端入口

`frontend-status` 只读核对 Chat 及现有注册程序的镜像约束。发布包使用 `chat-frontend-<Chat SHA>` 标签下的 `parallellines-chat-frontend-<Chat SHA>.tar.gz`，由已核对的对应源码、公开制品和根清单组成；不含调试文件、用户配置或数据库。以带现行流量采集脚本的制品和整个归档 SHA-256 派发 `deploy-frontend`。

入口从当前运行镜像离线叠加，不重建后端、变更卷或重启其他服务。在同一个已有注册任务锁内切换，校验健康、已发布文件和继承的后端后，只同步注册 dispatcher 中 Chat 的镜像值，不停止计时器、不执行注册任务。失败恢复上一版镜像及对应 dispatcher；私有回执保留前像，供未自动恢复的情况核对。上线后用已登录浏览器冷重载复测可编辑时刻，不发送消息。

## 制品和校验

从同一次成功运行下载 `chat-frontend-<Chat 提交>-<run ID>-<attempt>`，解包后的根目录只有：

```text
frontend-build/
frontend-build-manifest.json
```

- **资产与清单**：工作流只读校验后直接上传统一构建的原输出，不复制或重写字节。清单记录上游提交、有序叠加层和每个公开文件的 SHA-256。校验拒绝额外文件、缺项、链接、路径穿越、私有 source map、Pyodide、后端、环境文件和密钥。品牌说明和许可证仍在公开资产中；不上传 Dockerfile、数据库、源码或 `frontend-debug/`。
- **来源**：以已核对的 Actions 运行、提交和工作流摘要里的制品 ID、归档 SHA-256 为准，不另设包内回执。下载后先核可信归档，再在无生产凭据的隔离目录解包。用对应的已审 Chat 源码复核两项公开输出：

  ```powershell
  node deploy/build-chat-frontend.mjs --verify-public '<已解包制品目录>'
  ```

## 限制与恢复

- Actions 制品保留 **14 天**，过期后不能把旧包当新提交的交付。工作流总时限 **40 分钟**，依赖安装最多 **12 分钟**；前端构建沿用单步 **20 分钟**限制和 **8 GiB** Node 堆。失败、超时或校验不一致不上传；修正输入后重跑，生成独立的重试制品，不覆盖原版本。
- 制品最多 **12,000** 个公开文件、**512 MiB** 公开字节，单个文件最多 **128 MiB**，清单最多 **2 MiB**。超限直接拒绝，不截断。不把本地部分输出当成候选；本地再次构建时使用新目录。
- 消费接线另审：用清单对应的已审叠加层核对后端前置，只叠加到包含对应后端的运行基线。不能直接用官方原版镜像上线，也不能把制品传给旧个人连接发布。待单独批准后再验账号恢复、个人连接、既有静态文件与 Pyodide、继承的旧资源可见性和前端回退。构建及逐文件校验不代替真实登录或模型调用验收。

## Exact-input reuse

The production asset chain is selected by `--frontend-only --release`; legacy callers still get their existing eight-layer default. The manual workflow fingerprints the checked-out build recipe, upstream lock, builder/packager files, the overlay tree and the analytics setting. An exact cache hit skips upstream checkout, dependency installation and bundling, but still verifies the complete public manifest and each file before uploading a fresh, current-run artifact. Source maps and debug output are never cached. An unrelated docs or operator-only change does not invalidate the cached build.

A cache miss builds normally. A malformed cached payload fails verification before upload; use `force_rebuild` for a fresh package without reading or replacing that cache, and remove a stale/corrupt entry separately if necessary. Record the run's artifact ID and archive digest for rollout as before. The cache is not a deployment or rollback record; retain live/predecessor image or asset receipt using the existing application-specific procedure. Do not dispatch the personal-connections or unified-login rollout just to apply a browser artifact.
