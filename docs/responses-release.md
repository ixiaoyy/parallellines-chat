# 平台模型的原生 Responses 修复

## 行为与边界

本次兼容范围为 `gpt-6-luna`、`gpt-6.1-terra`、`gpt-6.2-sol`、`gpt-6.2-astra`、`gpt-6.3-astra`，共用现有
`https://api.pingxingxian.space/oauth-relay/v1` 连接。将该连接的 `api_type`
设为 `responses`，由 Open WebUI 原生入口转换消息、工具、结果及流式事件。
不在 New API 启用 Chat-to-Responses 转换，不改变现有计费保护。

`apply_responses.py` 只修改固定版本的原生转换函数，原函数不匹配时停止：

- 将 `reasoning_effort` 搬到 `reasoning.effort`，不强制关闭或降低推理。
- 若已经提供原生 `reasoning.effort`，以该值为准，保留其他 reasoning 字段。
- 未显式选择 `none` 时，保留模型推理默认值，移除不兼容的 `temperature`、
  `top_p`、`top_logprobs` 和对应 logprobs include；删除 Chat 专属的顶层 `logprobs`。
- 上述参数调整只针对列出的精确模型 ID 和旧版 `gpt-6.1-sol`；其他模型，包括 `openrouter/free`，沿用原生转换行为。兼容列表不是模型授权清单，平台可用模型仍由网关决定。

模型 ID、默认模型、各模型参数记录、登录、OAuth 用户身份、权限、余额、
计费和后台任务的模型归属均不修改。图片输入和工具回传继续使用原生转换。
无新生产依赖或数据库结构迁移。

## 发布前验证

使用未修改的 Open WebUI `v0.12.5`（提交 `f7ac7ee10962ddec0017f5c29b6740d9b9c5faca`）源码。在 Chat 仓库根目录运行：

```powershell
$env:OPENWEBUI_SOURCE_ROOT = '<固定源码目录>/backend/open_webui'
python -B -m unittest discover -s openwebui-profile-overlay -p test_apply_responses.py -v
```

须实际运行 6 项测试，不接受因未设源码目录而跳过。测试覆盖原版和两版已核对的旧转换函数、新旧模型推理参数、免费与其他模型行为不变，以及未知转换函数应拒绝。测试不启动 Chat、不访问数据库，也不请求模型。

## 部署

Chat 自动发布入口将模型升级分两步。准备操作 `prepare-responses` 接收已审核的 Chat 提交、三份源文件按 `Dockerfile.responses`、`apply_responses.py`、`configure-openrouter-free-storage.py` 顺序拼接后的 SHA-256，以及新旧模型 ID。它以运行中的镜像 ID 为基线，构建时验证转换器，只生成私有制品回执，不切换服务。

正式切换操作 `deploy-responses` 只接收上一步返回的 `prepared_id`。基线、候选镜像或维护脚本有变化即停止，不现场重建。确认网关定价可用后只切 Chat；新镜像与回退后的旧镜像使用同一个 210 秒就绪期限，要求 Docker 健康且公网 `/health` 返回 200，只有失败才采集容器诊断。模型权限和旧模型可见性仍在切换后按原逻辑处理。回退不恢复整库。

### 手工维护入口

正式发布须另获授权。先只读核对目标 Chat 的运行镜像引用和 ID、`routers/openai.py` 前像、目标 Compose 服务块和 OAuth 代理连接，确认旧镜像和本次服务块备份可用于回退。仅接受原版转换函数或已核对的旧 Responses 转换函数；前像不匹配时停止，不改摘要绕过检查。词库审核不在本次发布范围。

先提交源文件，再将该 Git 提交的归档放在服务器 `/data` 下的专属发布目录。
`python3 deploy/deploy-responses.py /data/.../scope.json` 复用已有的
`deploy-profile-sync.py` 与 `profile-deploy-utils.py`，仅部署 `chat` 阶段。

scope 顶层沿用 `source`、`receipts`、`chat`。`chat` 沿用当前容器、项目、服务、
Compose 文件列表、工作目录、env 文件路径、当前镜像引用与 ID、当前源文件摘要、
`source_root` 和 `interpreter`，另需：

- `new_image`：未使用的新镜像标签。
- `source_commit`：本次完整 Git 提交 ID。
- `config_backup`：目标容器挂载数据目录内的全新私有 JSON 路径，必须位于
  `/app/backend/data` 下；不得使用旧发布的快照路径。

`desired_source` 由增量镜像构建生成；不要手填或用本机候选的摘要替代。
镜像以已确认的当前运行镜像为基底，保留其全部既有补丁与前端产物；构建只应用
Responses 转换补丁，不执行语法检查、测试、lint 或前端重建。原生授权恢复补丁
是否上线，仍须按其独立发布记录确认，不能由此次增量发布推定。

仅重建目标 Chat 容器，不重启 New API、issuer、主站或旧 LibreChat。新镜像健康后，
`configure-responses-storage.py` 在授权维护进程中使用原生 Config 模型和相同存储类型，
条件更新 `openai.api_configs` 这一行，仅增加/修改目标连接的 `api_type`。
不读取管理员密码或令牌，不创建管理员，不导出配置内容。若有合法管理员会话，
也可单独使用 `configure-model-access.mjs` 的 `responses-only` 模式走原生管理 API。

## 读回与恢复

核对部署回执中的镜像、提交、运行源码摘要与 `api_type: responses` 读回。回执里的模型是本次兼容清单，不代表已逐个调用，也不代表已核实网关授权。若配置原本已是 `responses`，不会生成新的配置快照；以回执的 `configuration_changed` 区分。
快照为 mode 0600，父目录为 mode 0700，留在挂载数据目录，不进入 Git 或日志。
写入前检测同一配置行是否被并发修改，冲突即停止；不写其他配置行或用户记录。

镜像激活失败时沿用现有局部 Compose 恢复。配置激活失败时先用同一维护脚本恢复
配置，再按目标服务的条件更新恢复旧镜像。若配置已被其他维护操作改变，恢复拒绝
覆盖，并在回执中明确 `configuration_restored: false`。此时保留已健康的新镜像，
不继续自动切回旧镜像，由部署负责人先按私有快照确认配置状态。
旧镜像、Compose 私有备份、配置快照均保留，不恢复整库、不删除用户数据。

手工回退按以下顺序执行：

1. 如果回执确认本次修改了连接配置，将已提交的 `configure-responses-storage.py` 通过标准输入交给目标容器的 `python - rollback <config_backup>`，确认 `restored: true`。如果本次未修改配置，则保留发布前协议；如果快照缺失或配置已被其他维护操作改变，停止，不覆盖配置或贸然切旧镜像。
2. 用现有局部 Compose 帮助器恢复本次备份的 Chat 服务块，仅重建 Chat 服务。核对旧镜像 ID、容器健康和连接协议读回；不要用整份 Compose 备份覆盖正在维护的文件。

发布成功只证明镜像、健康和配置读回符合预期。真实登录、模型响应、工具调用和扣费仍需独立验收；不自动发起付费请求。

## Chat 旗舰档切换至 GPT-6.3 Astra

本次只替换新建 Chat 会话的旗舰选项。默认模型、后台任务、其他模型、免费入口和个人连接均不改；已有 6.2 Astra 会话保留原模型 ID 和扣费路径，不做迁移。新模型沿用标准 `Responses`；推理显式选 `low` 至 `max`，不使用 `none`、Pro 或 Ultrafast。本次不启用音视频等新能力。

获发布授权后，按此顺序切换：

1. 先核对 Chat 和 New API 的运行版本、当前默认模型和任务模型、旧 Astra 的权限与受影响分组。若默认或任务模型明确为 6.2 Astra，暂停隐藏操作，先确认目标行为。New API 应保留 6.2 Astra 渠道及原生能力，并为实际 Chat 分组在已审核的 OpenAI 直连渠道新增精确 ID `gpt-6.3-astra`；不使用模型映射。
2. 自动发布先准备镜像，再使用准备回执切换；手工部署沿用 `deploy/configure-openrouter-free-storage.py --model gpt-6.3-astra` 的 `plan` / `apply`（复用 [已有恢复流程](openrouter-free-release.md)）。两种入口均不套用全量模型配置，只给新模型增加登录用户只读授权。动态目录保持动态；有显式过滤列表则保留 6.2 Astra 并追加 6.3。
3. 用普通账号刷新核对 6.3 可见、旧会话仍读到 6.2，经过单独授权后验收新模型的流式回复、工具调用和实际扣费。在 Chat 管理后台的模型页把 6.2 Astra 标为隐藏，保留启用状态、授权和渠道；再核对新对话只显示 6.3 旗舰选项、旧会话仍用原 ID、默认和后台任务未变。

回退时先恢复 6.2 Astra 的原可见状态，暂停 6.3 新选用并排空在途请求。若需撤下 6.3，先处理已选 6.3 的会话，再撤本次配置差异及渠道授权，按各自的镜像回退流程恢复 Chat 和网关，不回灌账本或会话数据。

依据：[OpenAI GPT-6.3 Astra 迁移说明](https://developers.openai.com/api/docs/guides/latest-model)、[接口与标准定价](https://developers.openai.com/api/docs/models/gpt-6.3-astra)。
