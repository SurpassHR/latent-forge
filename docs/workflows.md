# Agent 工作流

Agent 工作流把数据集生产串成一条持久、可观察、带人工门禁的流程。它由 Studio 后端执行，
MCP 和 `#/workflows` 页面读写同一份状态，刷新页面或重启 Studio 都不会丢掉计划。

## 流程

`采集 → 人工审核 → 数据准备 → Modal / Fizgig → 测试训练 → 人工确认 → 正式训练 → 产物归档 → 资源释放`

- `mode=collect`：从现有数据源采集，停在人工审核门；用户在浏览器完成裁剪和确认后自动继续。
- `mode=existing`：使用已组装数据集；缺少 caption 时补打标，可按需 normalize / upscale / rebuild / pack。
- 测试训练固定先生成样例，工作流停在 `waiting_test_approval`，绝不会自动排正式训练。
- 正式训练完成后先把全部 `.safetensors` 下载到 `data/train_outputs/<workflow-id>/`，再停止由
  本工作流启动且允许 `auto_stop` 的 Modal。已有 Modal 不会被流程擅自停止。

## 人工门禁

- Agent 没有审核 approve / crop-done 工具；裁剪和最终审核只能在 Web 完成。
- 测试确认由用户点击工作流节点或训练队列按钮；对话中的 Agent 只有在用户明确同意后才能调用
  `studio_workflow_approve_test(confirm_user_approval=true)`。
- 启动付费 GPU 必须显式 `confirm_spend=true`；否则停在 `waiting_spend`。

## MCP

| 工具 | 作用 |
|---|---|
| `studio_workflow_start` | 从新采集或已有数据集创建流程 |
| `studio_workflow_list/status` | 查看全局或单个流程 |
| `studio_workflow_resume` | 立即推进，必要时确认 GPU 花费 |
| `studio_workflow_approve_test` | 用户看样例后确认正式训练 |
| `studio_workflow_cancel/retry` | 停止流程或从失败步骤继续 |
| `studio_modal_status/start/stop` | 查看或控制 Modal；start 必须确认花费 |
| `studio_train_download_outputs` | 手动归档训练 safetensors |
| `studio_dataset_rebuild/export` | 重建或导出数据集 zip |

## API 与存储

- `GET/POST /api/workflows`
- `GET /api/workflows/{id}`
- `POST /api/workflows/{id}/resume|approve-test|cancel|retry`
- 状态持久化：`data/workflows.json`
- LoRA 归档：普通队列手动归档用 `data/train_outputs/<queue-job-id>/`；工作流归档用
  `data/train_outputs/<workflow-id>/`（目标：两种 id 都写进 `manifest.json`，后续统一为队列 id）
- 数据集导出：`data/exports/`

归档命名、manifest 和清理条件见 [AGENTS.md](../AGENTS.md)。

工作流只负责任务编排和状态观察，不替代现有审核、裁剪、打标、放大、组装与训练队列实现。
