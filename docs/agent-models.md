# Pi Agent 运行时与辅助模型

Studio 的 Web Agent 由项目内锁定的 Pi Agent sidecar 执行，不再启动 Codex CLI。
本页说明模型来源、工具边界和辅助生成 Provider 的分工。

## Pi Agent 运行时

- `pi_runtime/` 固定 `@earendil-works/pi-agent-core@1.7.0`、`pi-ai`、`pi-mcp`
  与作为配置适配器的 `pi-coding-agent`。它是纯 agent loop：不创建 coding-agent
  session，不加载 Pi 的技能、扩展、主题或 coding tools。
- 运行时使用 **Studio 自己的配置目录** `data/agent/runtime/`，不会把
  `PI_CODING_AGENT_DIR` / `~/.pi/agent` 当作运行配置。目录权限为 `0700`，
  `auth.json` 为 `0600`。
- 首次初始化只从全局 Pi 复制非秘密模型目录：`models.json`、`models-store.json`；
  `settings.json` 初始为空，认证初始为空。之后 Studio 不再读取全局认证。
- 「设置 → Pi Agent」支持逐 Provider 配置认证方式：
  - **API Key**：只写不读，保存到自己的 `auth.json`；
  - **OAuth**：可从全局 Pi 显式导入一次该 Provider 的 OAuth 凭据，之后由本目录独立持有。
- 「设置 → Pi Agent」新增 **Custom Provider**：填写 provider id、必填的 http/https
  Base URL 和可选 API Key。保存时会读取该端点的 `/models` 并写入 runtime
  `models.json`，因此 OpenAI-compatible 本地服务可以直接出现在 Pi 模型目录；
  无法发现模型时保存仍成功，但会在设置页显示可读 warning。
- Custom Provider 的空 API Key 表示端点不需要密钥：Studio 在 `models.json` 使用
  Pi 文档要求的非秘密占位 Key，让模型在无真实凭据时保持可选；非空 Key 只写入
  `auth.json`（`0600`），不会进入 `models.json`、响应或日志。编辑已有 Custom
  Provider 时留空 Key 会保持原 Key，不会意外清除；需要改为无 Key 端点时先点
  「清除运行时凭据」。
- 同目录的 `custom-providers.json` 只保存 Custom Provider 的非秘密元数据
  （Base URL、无 Key 标记与最近一次模型发现 warning），不会保存身份凭据。
- 默认模型由 Studio 选择覆盖新建对话；未覆盖时取运行时自己的 `settings.json`，
  再回退到当前已认证的第一个模型。指定模型不存在或没有凭据时不会静默换成别的 Provider。
  已有对话继续使用创建时保存的模型。
- 每个 Studio 会话拥有一个常驻 sidecar，多轮复用；30 分钟空闲后回收。关闭页面
  或后端重启后，再次发送会从 `data/agent/pi_sessions/<session>.json`（`0600`）
  恢复模型上下文；恢复时丢弃旧 system message，重新注入当前系统提示与工具集。

## Studio Agent 模型选择

- 「设置 → Pi Agent」会调用 `GET /api/agent/models` 列出当前 Studio 运行时凭据可用的模型。
- 保存后写入 `data/agent_model.json`（`0600`），只影响之后新建的 Studio 对话；
  已有会话保持创建时保存的模型。
- 「跟随 Pi 默认」会删除这个覆盖文件，继续使用 Pi 的 `settings.json` 默认模型。
- 如果保存的模型后来从运行时模型目录或凭据中消失，新建对话会回退到运行时默认模型，
  并在会话里写入一条提示；设置页会标记选择不可用。

## 工具边界

- 唯一的数据变更入口是项目自带的 `latent-forge` MCP server；工具以
  `mcp__latent_forge__<tool>` 直接暴露给模型。
- `bash` 只用于诊断：cwd 是 `data/agent/workspaces/<session>/`，
  经 macOS `sandbox-exec` 限制为 workspace 可写、项目其余位置只读、默认禁网。
  沙箱不可用时 shell 被禁用，不回退到无保护执行。
- Agent 不加载 Pi 的 `read` / `edit` / `write` / coding prompt；数据集删除、
  Modal 花费和测试通过仍由 MCP 工具的显式确认参数与浏览器人工门禁控制。

## 辅助模型

打标后端和训练 sampling prompt 生成仍使用 `#/settings → 辅助模型`：

- Provider 是 OpenAI-compatible 端点，地址与密钥保存在
  `data/model_providers.json`（`0600`）；默认选择在
  `data/model_provider_settings.json`。
- 支持 `/v1/models` 发现、手工模型和未验证模型开关；调用使用
  `/v1/chat/completions`。
- 打标后端实例选择 Provider 或填写 Base URL 后，会通过 `POST /api/caption/models` 自动读取
  `/models` 并显示模型下拉，不再需要手动输入模型 ID；API Key 不进入响应或日志。
- 运行时与探测都会先把 `provider_id` 解析成 Provider 的 `base_url` 和 token；
  `caption.json` 只保存 `provider_id`，不会复制 Provider 地址或密钥。
- 打标会优先使用模型元数据里的 `recommended_api` 与对应 endpoint：支持 Chat Completions
  和 Responses；OpenCode Go 还会自动补 `x-opencode-session`。模型明确不支持图片时会在
  发起请求前拒绝，并列出同一 Provider 下可用的视觉模型。
- 推理模型的 reasoning token 与最终 caption 共用 completion 预算；打标时会使用
  `reasoning_effort=low` 并至少预留 2048 tokens，避免只返回思考过程、没有正文。
- 首次读取时会把旧 `data/codex_providers.json` 和
  `data/agent_settings.json` 复制到新文件；旧文件原样保留，不读取 `~/.codex`。
- 密钥不会出现在前端响应、日志或 MCP 工具参数中。

## UI 与排查

- 顶栏 Agent 面板显示当前 Studio 选择或 Pi 默认模型；`#/agent` 会话详情显示该会话保存的模型。
  保存的模型失效时会回退到当前默认模型并写入提示。
- `#/settings → Pi Agent` 显示运行时版本、独立 agent dir、shell/告警，并提供模型选择、
  Provider 认证方式、API Key 保存/清除和 OAuth 导入。
- 终端排查时显式带上 Studio 配置目录：

```bash
pi --agent-dir data/agent/runtime --list-models
pi --agent-dir data/agent/runtime auth check --provider opencode-go
pi --agent-dir data/agent/runtime auth login opencode-go
```
