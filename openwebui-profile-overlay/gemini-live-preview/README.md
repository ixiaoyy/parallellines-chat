# Gemini 视频通话：管理员试用

Open WebUI `v0.12.5` 的可选前后端叠加层。它不加入默认构建，不更换原生通话、文字模型、登录或 New API 计费。

## 填写 Key

用 Chat 管理员账号登录，打开侧栏 **Gemini 视频通话 → 配置 Gemini Key**，填写自己的免费档 Key 后保存。页面只显示配置状态，不回填已保存的 Key。可以更换或清除；保存和清除都不会调用 Google。生产无需设置 Key 环境变量。如果本地仍显式设置遗留试用变量 `CHAT_GEMINI_LIVE_TEST_KEY`，没有已保存 Key 时仍用该变量，页面会注明来源。

Key 在现有 Chat 持久配置里按账号加密保存，不增加表或迁移。保存请求和令牌响应不记录正文，其他审计规则不变。保留现有 `WEBUI_SECRET_KEY` 与数据库；密钥轮换后若旧凭据无法解密，要重新填写对应账号的 Key，不会换用别的账号或本地变量静默替代。

点击「开始通话」后授权摄像头和麦克风。Chat 后端以 Key 换一个至多两分钟、只用于 `gemini-4-live` 语音回复的一次性令牌。浏览器只在 Gemini 握手后发送 16 kHz 音频和每秒最多一张、长边最多 640 像素的画面。不支持屏幕共享，不自动重连，不写聊天记录。挂断、离开页面、设备或连接断开时停止采集。浏览器与后端都必须符合 Google 的可用地区要求；音视频直传 Google，免费项目请勿使用敏感画面。

## 构建与发布边界

用锁定的干净 Open WebUI 源码和该版本已安装的依赖执行 `node deploy/build-chat-frontend.mjs <SOURCE> <OUTPUT> --extend gemini-live-preview`。同一源码生成 `<OUTPUT>/frontend-build` 并应用后端补丁。不可使用 `--frontend-only` 制品启用此功能。

生产制品必须匹配现行 Chat 的前端叠加链及后端文件前像，保留原镜像、持久配置、数据库和加密密钥。主站当前固定的 Chat 混合发布入口仅核个人连接补丁，不消费本层；前端通道也不能带后端。没有匹配的固定发布入口时停在候选，不发布半套制品。不含本层的旧应用不会读取 Gemini 凭据；回退保留加密配置，不恢复旧数据库。

## 验证入口

- `python test_token.py`：需要 FastAPI、httpx 和 cryptography；用模拟鉴权、配置和上游响应检查管理员边界、加密与账号归属、一次性令牌、限流与错误脱敏。不会连接 Google。
- `node browser-smoke.mjs <OUTPUT>/frontend-build <EVIDENCE>`：复用工作区 Playwright，使用虚拟设备、模拟账号及模拟 Gemini 连接。不使用真实账号数据、设备或 Key。
- 真实模型验收须在目标具备有效免费档 Key 和受支持的连接条件后进行；构建、账户配置状态和服务健康不代替真实音视频通话。
