# Chat 纯前端制品

[构建工作流](../.github/workflows/build-release-bundle.yml) 在 Chat 仓库的 `main` 上保留手动入口；`CHAT_AUTO_DEPLOY=true` 时也接收相关源码推送。它读取固定的 Open WebUI `v0.12.5` 提交、核原版依赖锁，使用 Node `22.14.0` 和 Python `3.12`。正式构建、发布包和生产校验都使用同一份 [发布配方](../deploy/frontend-release-recipe.json)，追加叠加层时更新配方，不需要另改生产入口。旧构建入口的八层默认值不变。纯前端模式只应用浏览器源码补丁，不改构建源的后端文件，也不下载或替换运行镜像里的 Pyodide。

配置预加载仅让同源 `/api/config` 与脚本下载重叠，带原来的浏览器凭据。它不是 CDN 或持久缓存，不替代登录后重新读取，也不更改超时、响应内容和鉴权。在真实部署中仍要分别量首屏和接口响应，不能把隔离弱网实验的耗时当成线上结果。

普通匿名首页可用同一次配置读取结果提前显示 `登录`，不等待完整聊天界面。配置必须明确启用主站登录；已有会话、草稿、回跳、嵌入页和非普通入口仍由原应用接管。提前入口只发起现有的 Open WebUI 单点登录导航，不自动登录或提交草稿。

本地用实际发布候选运行 `node openwebui-profile-overlay/frontend-config-preload/browser-smoke.mjs <OUTPUT>/frontend-build`。隔离夹具延迟入口模块 550 毫秒、配置接口 1100 毫秒，同一产物去掉预加载时首页可用为 2524 毫秒，保留时为 1483 毫秒。首次仅发一个带凭据的配置请求，下一次同页读取仍请求服务端，模拟 503 时保留重试。未测线上链路或真实登录。

构建工作流默认只交付 GitHub Actions 制品。在 `main` 手动勾选 `publish_release` 时，GitHub Actions 也可把同一次构建的纯前端发布包交付到 GitHub Release；仍不写镜像仓库、不部署生产。个人连接、Tavern、授权恢复的发布入口不消费这个制品；生产纯前端更新走主站 `chat-ops` 的 `deploy-frontend`。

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

1. 在 Chat 的构建工作流选 `deployment_package=true`。同一次运行自动生成 `chat-frontend-deploy-<Chat SHA>-<run ID>-<attempt>`，里面是可直接发布的 `parallellines-chat-frontend-<Chat SHA>.tar.gz` 和 `release-receipt.json`。包只含该提交的对应源码、公开前端和根清单，不含调试文件、用户配置或数据库。不用人工重组。
2. 在主站 `main` 的 `chat-ops` 执行只读 `frontend-status`。确认目标健康、注册程序绑定当前镜像、数据挂载和 Compose 校验通过。若镜像约束漂移，先停止；正式入口不会代做首次迁移的补账。
3. 获准交付公开发布包时，在构建工作流同时选择 `deployment_package=true` 和 `publish_release=true`，保持 `gemini_live=false`。同一运行的发布任务核对构建摘要、打包回执和 GitHub 资产摘要，把原 `tar.gz` 与 `release-receipt.json` 发布到 `chat-frontend-<Chat SHA>`，不经本机。未勾选时仍可下载候选，按原流程另行发布。
4. 获得本次生产发布授权后，派发主站 `chat-ops` 的 `deploy-frontend`，填完整提交和运行摘要中的 **Deployable tar.gz SHA-256**；不要传包外层的 Actions 归档摘要。GitHub Release 已发布不代表 Chat 已上线。

只有 tag 和两件资产摘要完全吻合才复用现有 Release。遇到同名残留 tag、草稿或不一致的资产时停止，不覆盖、不删除；按运行日志和原回执核对后，另行处理该发布记录。发布任务只用仓库内置令牌，不需要额外密钥。

### 推送自动发布的接线与启用条件

先发布主站 `chat-ops` 的来源校验，再为 Chat 仓库配置 `CHAT_WORKFLOW_DISPATCH_TOKEN`。它只用于触发主站工作流；生产 SSH 密钥不进入 Chat 仓库。确认主站入口能按同一次构建的提交和内层 `tar.gz` 摘要切换、且回退可用后，才启用 `CHAT_AUTO_DEPLOY`。只读候选无需这个令牌。

推送按组件构建，主站 `deploy-components` 接收同一提交的前端包摘要和/或后端镜像摘要。纯前端不换镜像。混合发布先启动后端，核对旧网页、开户保护和服务健康，再切网页；网页失败只恢复网页，不抹掉已成功的后端。共享身份桥、模型升级与数据维护不由这个动作代做。

**首次安装**：核对已投产前端对应的 GitHub Release、后端补丁和恢复镜像。在 Linux 主机创建 root 所有、0755 的 `/data/services/parallellines-chat/ui`，部署主站同版本的 `chat_ops.py` 和 `chat_static_release.py`，执行 `python3 -B chat_static_release.py bootstrap <当前前端提交> <内层包摘要>`。它只准备目录，核对实际公网入口。再经授权给现有 Chat 服务追加 `deploy/external-web.overlay.yaml`，核对新增只读挂载与目录变量，保留数据卷和运行参数，只重建一次 Chat 容器。检查登录、旧对话、流量脚本和 Pyodide。首次失败还原原 Compose 链及镜像，不回灌数据库。

后续网页采用 Linux 同文件系统目录交换（需要支持 `renameat2`），保留旧入口和上一版指纹资源。若原生启动时复制的 `static/` 文件变化，拒绝热切换，不让加载器与网页错版。回退使用 `python3 -B chat_static_release.py rollback <上次发布回执的 rollback 目录名>`，只接受匹配当前网页的记录。目录不自动删除，需监控空间。

后端从固定官方镜像和有序源码补丁构建，沿用生产原有配置；不上传生产镜像、密钥或聊天数据。启用前须验证 GitHub 包写权限、生产主机对 `ghcr.io/ixiaoyy/parallellines-chat` 的拉取权限，以及候选与现网的后端能力一致。若基底、授权或依赖不匹配，应保持开关关闭。身份桥、数据库迁移与模型切换须单独评估，不随普通镜像重建运行。

旧环境尚未安装挂载时，手动 `deploy-frontend` 仍从当前运行镜像离线叠加并重启 Chat；安装后该入口也走静态切换。镜像切换在原注册任务锁内核对容器健康、回退镜像、公开入口及流量脚本，只同步 dispatcher 的 Chat 镜像值，不执行注册任务。

容器或公网验收失败都由原条件更新机制回退 Chat 和注册镜像约束，再检查恢复后的公网健康。若回执标明回退未验证，不盲目重派；用不占发布锁的 `frontend-health` 和私有前像查明现行镜像，再恢复。上线后用已登录浏览器冷重载复测可编辑时刻，不发送消息。纯前端可以追加浏览器叠加层，但不能改变已登记的后端依赖；需要先部署新后端时走对应的后端发布并另行核对前置。个人连接发布继续走原 `prepare`、`preflight`、`deploy` 入口。

## 制品和校验

从同一次成功运行下载 `chat-frontend-<Chat 提交>-<run ID>-<attempt>`，解包后的根目录只有：

```text
frontend-build/
frontend-build-manifest.json
```

- **资产与清单**：工作流只读校验后直接上传统一构建的原输出，不复制或重写字节。清单记录上游提交、有序叠加层和每个公开文件的 SHA-256。校验拒绝额外文件、缺项、链接、路径穿越、私有 source map、Pyodide、后端、环境文件和密钥。品牌说明和许可证仍在公开资产中；不上传 Dockerfile、数据库、源码或 `frontend-debug/`。
- **来源**：普通原始制品以已核对的 Actions 运行、提交和摘要里的制品 ID、Actions 归档 SHA-256 为准；生产部署包另带只读回执。下载后先核可信归档，再在无生产凭据的隔离目录解包。用对应的已审 Chat 源码复核两项公开输出；启用流量采集时给命令加 `--umami`：

  ```powershell
  node deploy/build-chat-frontend.mjs --verify-public '<已解包制品目录>'
  ```

## 限制与恢复

- Actions 制品保留 **14 天**，过期后不能把旧包当新提交的交付。工作流总时限 **40 分钟**，依赖安装最多 **12 分钟**；前端构建沿用单步 **20 分钟**限制和 **8 GiB** Node 堆。失败、超时或校验不一致不上传；修正输入后重跑，生成独立的重试制品，不覆盖原版本。
- 制品最多 **12,000** 个公开文件、**512 MiB** 公开字节，单个文件最多 **128 MiB**，清单最多 **2 MiB**。超限直接拒绝，不截断。不把本地部分输出当成候选；本地再次构建时使用新目录。
- 生产包（含对应源码）另有 **256 MiB** 压缩大小、**512 MiB** 展开大小和 **12,000** 个归档条目的上限。只能叠加到包含对应后端的运行基线，不能直接部署到官方原版镜像，也不能传给旧个人连接发布。构建及逐文件校验不代替真实登录或模型调用验收。

## Exact-input reuse

The production asset chain is selected by `--frontend-only --release`; legacy callers still get their existing eight-layer default. The manual workflow fingerprints the checked-out build recipe, upstream lock, builder/packager files, the overlay tree and the analytics setting. An exact cache hit skips upstream checkout, dependency installation and bundling, but still verifies the complete public manifest and each file before uploading a fresh, current-run artifact. Source maps and debug output are never cached. An unrelated docs or operator-only change does not invalidate the cached build.

A cache miss builds normally. A malformed cached payload fails verification before upload; use `force_rebuild` for a fresh package without reading or replacing that cache, and remove a stale/corrupt entry separately if necessary. Record the run's artifact ID and archive digest for rollout as before. The cache is not a deployment or rollback record; retain live/predecessor image or asset receipt using the existing application-specific procedure. Do not dispatch the personal-connections or unified-login rollout just to apply a browser artifact.
