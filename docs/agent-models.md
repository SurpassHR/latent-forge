# Agent Provider 与模型设置

Studio 的 Agent 仍由本机 Codex CLI 执行，但 Provider 与模型改由 Studio 选择。这样可以避免
`~/.codex/config.toml` 中的一个失效模型让项目内所有对话都无法启动，同时不修改其他项目的全局配置。

## 数据来源

- **Codex Provider**：只读读取 `~/.codex/config.toml` 的 `model_providers`，包括默认 Provider；
  不复制或回显其中的 token。
- **Studio Provider**：`#/settings` 新增 OpenAI-compatible Responses Provider；API Key 保存在
  `data/codex_providers.json`（`0600`）。
- **模型发现**：请求 Provider 的 `/models`（自动尝试 `/v1/models`），并与 `models.json` 的
  显示名、上下文窗口、reasoning levels 合并；结果缓存 60 秒。
- **手工模型**：允许添加发现接口未列出的模型，默认显示为未验证；Provider 可显式允许未验证模型。

## 选择与生效

- Studio 默认选择保存在 `data/agent_settings.json`。
- 每个 Agent 会话可保存自己的 `model_selection`，优先于 Studio 默认。
- Codex 不允许在 `thread/resume` 时切换 Provider；Studio 会检测该情况，自动携带最近对话上下文
  开启新 thread，并在消息流里显示提示。同一 Provider 内切换模型仍复用原 thread。
- Codex 通过 `-c model=... -c model_provider=...` 使用选择；Studio 自定义 Provider 通过
  `env_key` 配置，密钥仅注入 Codex 子进程环境，不在命令行、日志或 API 响应中。
- Studio 不启用 Codex 的 `--approve-for-me`：自动审批固定请求 `codex-auto-review`，第三方
  Provider 通常没有该模型。Studio 改为对自带 MCP server 使用
  `default_tools_approval_mode="approve"`，同时把 Codex 限制在 `workspace-write` 沙箱；
  数据集删除、Modal 花费、测试通过等危险动作仍由 MCP 的显式确认参数拦截。
- 第三方 Provider 常使用短模型 ID（如 `deepseek-v4.1-flash`），而共享 catalog 可能只有
  `opencode-go/deepseek-v4.1-flash`。Studio 会生成 `data/agent/model_catalog.json`，用同一份
  元数据补一个短 ID 别名并通过 `model_catalog_json` 注入，避免 Codex 退回 fallback metadata。
- 发送消息前会校验模型：Provider 模型列表成功返回且不含目标模型时，API 返回
  `model_unavailable`，不会写入用户消息；界面提供候选模型和设置入口。
- Codex 运行时仍出现 403 / `No usable ... account lists the model` 时，错误会归一化为简洁中文，
  并在错误卡上提供“切换模型”。

## UI

- 顶栏模型胶囊显示当前 Provider / Model 与健康状态，点击进入 `#/settings`。
- `#/settings` 左侧为 Provider，右侧为可搜索模型注册表，检查器显示默认选择、连接测试和刷新。
- Agent 面板上下文栏提供当前会话模型下拉；标题栏齿轮进入完整设置。
- `#/preview/settings` 是纯 fixture Demo，可体验无效模型提示、模型切换和 Provider 切换，不写真实配置。

## 安全边界

- 不修改 `~/.codex/config.toml`。
- 不向前端或 MCP 返回 Provider 密钥。
- 仅支持 Codex 当前接受的 `wire_api="responses"`。
- 所有设置 API 仍只接受本机回环访问。
