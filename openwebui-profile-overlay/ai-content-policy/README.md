# Chat 中文和英文审核候选

只应用于固定的 Open WebUI `v0.12.5` 完整候选。新增后端叠加层 `ai-content-policy`，现有纯前端发布不变，也不能用纯前端发布来开启审核。此目录不保存真实用户、连接密钥或聊天内容，不新增运行时服务或 Python 依赖。

## 实际行为

- Chat 主入口和原生任务分发先检查输入；OpenAI 兼容 Chat Completions / Responses 在最终正文发送前再查一次。因此正常聊天、平台付费/免费模型、标题/标签/建议等走同一出口审核，原有模型授权和账务仍由原代码负责。
- `parallellines_ai_lexicon.json` 采用 [LDNOOBW](https://github.com/LDNOOBW/List-of-Dirty-Naughty-Obscene-and-Otherwise-Bad-Words) 固定版本的中英文精选词条，另有明确的词形和繁体变体，见文件内 CC BY 4.0 署名和变更说明。两种语言同时查，英文按单词边界匹配。词表只在本地加载，不把正文交给翻译或外部审核。日语等词表可另行审查；不宣称已覆盖。
- 向模型发送前的文本检查限 **256 KiB UTF-8**。输出检查在现有上游连接超时之外，至多缓冲 **2 MiB**、**90 秒**；分片拼接后审核，通过才交给 Open WebUI 的保存及推送处理。首段显示会变慢，不会先发一段再撤回。失败或未知响应结构明确停止。
- 浏览器个人直连无法通过这一出口，严格候选拒绝生成，保留原密钥、配置及历史，不切平台付费。旧生成协议、未审核的任意代理、上传进入对话的图片和附件、内置/外接工具、可执行过滤器和管线均不能用于严格模式。普通文本老会话和已有登录不迁移。
- 命中或拒绝只记录规则编号、阶段、结果、规则版本和请求关联。原生请求正文审计对本层负责的入口不再采集正文；供应商错误保留状态码和安全的机器错误码，不保留错误正文。
- 词库只能确定已知字面命中，不替代上下文审核；工具执行另有拒绝入口。入站拒绝不调用模型；上游已生成后才拒绝的回复可能已按原生规则结算，客户端不重试。

## 准备与验收

先按已有发布链准备完整、可写的固定版本候选，并核对叠加顺序和前像：

```powershell
node deploy/build-chat-frontend.mjs <candidate-source> <output> --extend frontend-chat-error-guidance,frontend-model-capabilities,ai-content-policy --from-feature ai-content-policy --dry-run
python openwebui-profile-overlay/ai-content-policy/apply.py <candidate-source> --check
```

在完整源码构建中去掉 `--dry-run`，不要传 `--frontend-only`。若在已验证的运行镜像基线上做后端候选，使用相同的 `apply.py <app-root>` 应用到独立候选层；不在运行容器上热改。只有前端制品的 `Dockerfile.chat-release` 不包含本后端，不能当作已启用。启用生产须另行授权并验证实际镜像中的后端、词库及输入/输出门禁，旧服务和镜像保留为恢复依赖。

先跑纯本地用例及固定候选前像检查，环境变量 `AI_POLICY_CHAT_SOURCE` 仅指向现有锁定源码，不会调用真实模型：

```powershell
python -m unittest discover -s openwebui-profile-overlay/ai-content-policy -p "test_*.py"
```
