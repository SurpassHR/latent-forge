# AGENTS.md — 归档与产物约定

本文件约束 Latent Forge 仓库内所有**归档文件/目录**的命名、位置、清单和生命周期，适用于 agent、脚本和维护者。
目标不是“把文件摆整齐”，而是让任何一份训练产物、数据集快照或实验记录都能回答三个问题：
**从哪来、包含什么、能不能删**。

`data/raw/` 与 `data/dataset/` 是流水线工作区，会在审核、裁剪、组装阶段变化；
`data/exports/`、`data/train_outputs/`、`data/backups/` 与 `artifacts/` 是归档快照。

> 全局规则仍然有效：主 agent 不轮询；长任务写成带阶段标记、超时和幂等续传的后台脚本，或交给子 agent。

## 1. 硬规则

1. `data/` 与 `artifacts/` 是运行时归档区，已在 `.gitignore` 中；禁止 `git add -f`，也不要把大文件复制到 `docs/`、`frontend/` 或仓库根目录。
2. 归档快照写入后不原地修改。内容变化 → 新时间戳/新版本；禁止覆盖同名文件。工作区按流水线阶段修改，但导出/训练完成后不得回头改快照。
3. 新归档路径只用 ASCII：`[a-z0-9._-]`。路径中禁止空格、中文、`:`、`#`、`?`、`%`；中文只放在 manifest 的 `title` / `display_name` 字段。
4. 时间戳统一为 `YYYYMMDD-HHMMSS`（本机时区）；manifest 同时写 ISO 8601 带时区的时间。
5. 每个归档必须有清单：目录用 `manifest.json`，zip 用同名 sidecar `<archive>.manifest.json`。清单至少包含 `schema`、`kind`、`created_at`、`source`、`files[]`（`path` / `size` / `sha256`）。`data/review/`、`data/.thumbs/` 等可再生产物可无 manifest，但必须能从数据集/源文件重建。
6. 先写 `.part`，校验大小和哈希后再 `rename`；失败只清理 `.part`，不要留下半个文件。
7. 密钥、令牌、Cookie、API Key 不进入归档、文件名、manifest、日志或 README。含密钥的配置只能 `0600`，配置备份也必须是 `0600`。
8. 不静默删除。清理/迁移先 dry-run 出清单，保留可回滚快照，再由用户确认。
9. 不手工 `mv` 数据集或队列目录。改名必须同时更新 `dataset_info.json`、`items.json`、`train_network.toml`、`train_queue.sqlite3`、`workflows.json` 中的引用。
10. 归档写完后在回复里报告：绝对路径、文件数、总大小、manifest 路径、是否已校验。

## 2. 唯一位置

| 类型 | 位置 | 命名 | 说明 |
|---|---|---|---|
| 采集原始 | `data/raw/<dataset>/` | `<dataset>` | `meta.jsonl`、`captions.json`、`_original/`、`_rejected/`、`_hr_src/`、`_hr/`、`crop_state.json`、`normalize.json` 都留在这里；不要另建 `raw-archive/` |
| 审核联系表 | `data/review/<dataset>/` | `<YYYYMMDD-HHMMSS>_sheet-<NN>.jpg` + `.html` | 可再生产物；不要当训练输入 |
| 组装数据集 | `data/dataset/<dataset>/` | `0000.<ext>` + `0000.txt` | `items.json` / `dataset_info.json` 是溯源清单，不要删 |
| 数据集导出 | `data/exports/<dataset>_<kind>_<YYYYMMDD-HHMMSS>.zip` | `kind` 见 3.5 | 禁止裸 `<dataset>.zip`；同名已存在就加 `-02`，不覆盖 |
| 训练样例 | `data/train_samples/<queue_id>/` | `<NN>_<sanitized-original>` | 不重编码；多 epoch 可放 `e<epoch>/` 子目录 |
| LoRA 本机缓存 | `data/train_outputs/<archive_id>/` | 最终 `<lora>_r<rank>_e<epoch>.safetensors`；中间件放 `checkpoints/` | `archive_id` 普通队列用 `tq_*`，工作流用 `wf_*`（历史例外；manifest 同时记录 `queue_id` 与 `workflow_id`） |
| 训练准备 | `data/train_prepared/<dataset>_<run>[_resume].json` | `<dataset>_<run>.json` | 只放规划/请求快照，不放权重；续训加 `_resume` |
| Hugging Face 归档 | `<hf-owner>/<target>/<dataset>/<lora>/` | `loras/`、`samples/`、`states/` | 长期唯一副本；本机 `train_outputs/` 只是缓存 |
| 配置 | `data/<name>.json` | `<name>.json` | 含密钥的文件必须 `0600`；API Key 只写不读 |
| 运行时状态 | `data/train_queue.sqlite3`、`data/workflows.json`、`data/workflows_agents.json`、`data/modal_state.json`、`data/fizgig_process_state.json` | 固定名 | 不是归档；备份前先停写，SQLite 用 `.backup`，不要把 `-wal`/`-shm` 单独拷走；`workflows_agents.json` 是实验性节点工作流状态 |
| 缩略图缓存 | `data/.thumbs/` | 内容哈希 | 可丢弃，随时重建；不要备份 |
| 配置备份/迁移 | `data/backups/<name>_<YYYYMMDD-HHMMSS>.json`、`data/migrations/` | `<name>_<timestamp>.json` | 禁止新的 `*.bak`、`*.old`、`*.imported-*` 落在 `data/` 根 |
| Agent 会话 | `data/agent/sessions/<session_id>.json`、`data/agent/pi_sessions/<session_id>.json`、`data/agent/workspaces/<session_id>/` | 平台生成的 id | `pi_sessions` 是 Pi 模型上下文快照（`0600`，不是归档）；workspace 是 scratch，不是数据集归档 |
| Agent 模型选择 | `data/agent_model.json` | 固定名 | Studio 选择的 Pi Agent 模型；只影响新建对话，`0600`，不含密钥 |
| Agent 运行时配置 | `data/agent/runtime/` | `settings.json`、`models.json`、`models-store.json`、`auth.json` | Pi Agent 独立于全局 `~/.pi/agent`；目录 `0700`，`auth.json` `0600`，密钥不进入响应/日志 |
| 实验产物 | `artifacts/<YYYYMMDD>-<slug>/` | `<YYYYMMDD>-<slug>` | 可丢弃；必须带 `manifest.json`；禁止把最终 LoRA 只放这里 |
| 文档 | `docs/<kebab-case>.md` | `<kebab-case>.md` | 持久说明放 `docs/`，临时笔记不要放 `artifacts/` |

## 3. 命名细则

### 3.1 数据集

- 新数据集名：`<subject>_<content>[_v<N>]`，小写、下划线、3–64 个字符；需要迭代/重训时加 `_v<N>`（从 `_v1` 开始）。
- i2i 配对：两侧使用同一 `<pair>` 前缀 + `_start` / `_end`，例如 `example_pair_start` / `example_pair_end`；禁止把 `start`、`end` 当独立数据集名。
- 禁止的通用名：`start`、`end`、`test`、`tmp`、`new`、`final`、`latest`、`dataset`、`data`、纯随机 hex、`run_<随机>`。
- 名称一旦出现 `data/raw/<name>/` 就冻结；改名必须走迁移脚本，不能只 `mv` 目录。
- 中文显示名放 manifest/`dataset_info.json` 的 `title`，不要放进路径。

### 3.2 队列与工作流 id

- 队列 id 形如 `tq_<10 hex>`（旧数据可能有 12 位），工作流 id 形如 `wf_<10 hex>`；由代码生成，不手写、不复用。
- 目录名使用 id 本身，不附加时间戳；时间戳写进 manifest。

### 3.3 LoRA 与 checkpoint

- 最终产物：`<lora>_r<rank>_e<epoch>.safetensors`。rank、epoch 用整数，不写 `latest` / `final` / `best`。
- 训练中间 checkpoint：放在 `checkpoints/` 子目录，保留上游文件名（例如 `<lora>-000031_r16.safetensors`），不要混进最终产物层。
- 可续训 state：`checkpoints/<name>-state/`；上传 HF 时打包为 `states/<name>.tar.gz`。
- 同名最终文件已存在时：比较 sha256；相同则跳过，不同则用新的 `archive_id`，禁止覆盖。
- 每个 `train_outputs/<archive_id>/` 必须有 `manifest.json`，至少记录 `queue_id`、`workflow_id`、`dataset`、`lora`、`rank`、`epochs`、`files[]`。

### 3.4 训练样例

- 文件名：`<NN>_<sanitized-original>`，`NN` 从 `00` 开始；保留原扩展名，不重编码。
- 多 epoch 可以放 `e<epoch>/` 子目录；不要在同一目录混不同 epoch。
- 每个 `data/train_samples/<queue_id>/` 写 `manifest.json`，记录 epoch、prompt、原文件名与 sha256。
- 样例不是训练输入；不要放进 `data/train_outputs/` 或数据集导出 zip。

### 3.5 数据集导出

- 统一格式：`<dataset>_<kind>_<YYYYMMDD-HHMMSS>.zip`。
- `kind` 取值：
  - `dataset`：已组装图片 + 同名 txt，可直接作 kohya `image_dir`；
  - `sources`：原始采集溯源（图片、`meta.jsonl`、`captions.json` 等）；
  - `curate`：审核删除/排除项（`removed/`、`rejected/`）；
  - `captions`：caption 快照；
  - `review`：联系表/审核记录；
  - `pack`：`train_network.toml`、`preflight.*` 等配置，不含图片；
  - `backup`：完整备份。
- 每个 zip 旁边必须有 `<zip>.manifest.json`；禁止裸 `<dataset>.zip` 和覆盖旧包。
- `dataset` 导出只放成对图片和 caption；配置文件、绝对路径、manifest 放 zip 外或 `MANIFEST.json`。

### 3.6 实验产物

- 统一放 `artifacts/<YYYYMMDD>-<slug>/`，目录内必须有 `manifest.json`（工具、prompt、模型、文件哈希）。
- `artifacts/` 是可丢弃区：可以放对比图、contact sheet、prompt、失败样例；不要把它当唯一权重仓库。
- 含唯一权重的实验必须先转存到 `data/train_outputs/` 或 HF，再清理。

### 3.7 配置备份与迁移墓碑

- 配置备份：`data/backups/<name>_<YYYYMMDD-HHMMSS>.json`；含令牌/Key 时 `chmod 600`。
- SQLite/JSON 迁移墓碑：`data/migrations/<name>_<YYYYMMDD-HHMMSS>.<ext>`；不要继续在 `data/` 根写 `.imported-*`、`.corrupt-*`、`.bak`。
- 发现明文密钥文件：先改权限、再轮换令牌，最后写入本机私有审计记录（不要写令牌值，也不要把具体路径写进公开 README）。

## 4. Manifest 格式

目录归档用 `manifest.json`；zip 用 sidecar `<archive>.manifest.json`。推荐字段：

```json
{
  "schema": 1,
  "kind": "lora",
  "created_at": "2026-12-02T01:23:45+00:00",
  "title": "example_subject_v2 · r16 · e36",
  "dataset": "example_subject_v2",
  "queue_id": "tq_0123456789",
  "workflow_id": "",
  "source": "fizgig",
  "tool": "studio_train_download_outputs",
  "files": [
    {"path": "example_subject_v2_r16_e36.safetensors", "size": 0, "sha256": "..."}
  ]
}
```

- `kind` 取值：`dataset`、`dataset-export`、`sources-export`、`curate-export`、`captions-export`、`review`、`lora`、`samples`、`checkpoints`、`artifact`、`config-backup`、`migration`。
- 已组装数据集的 `dataset_info.json` / `items.json` 就是溯源清单；不要重复造一份内容相同的 manifest，只补缺失字段。
- 哈希统一 SHA-256；大文件允许流式计算，但写入前必须完成校验。

## 5. 生命周期与清理

| 类型 | 默认保留 | 可清理条件 |
|---|---|---|
| `data/raw/` | 长期 | 已组装 + 导出 `sources`/`backup` 校验通过；合并时不得删除源目录 |
| `data/dataset/` | 长期 | 有可恢复的 raw + export；删除前必须用户确认 |
| `data/review/` | 可再生产物 | 数据集已组装，联系表可重新生成 |
| `data/train_samples/` | 30 天或到对应 run 不再需要 | 样例仍在 Fizgig/HF 可取，或已确认不再查看 |
| `data/train_outputs/` | 最终产物长期 | 最终 LoRA 已在 HF 校验；checkpoint 可先删，最后一个副本不能删 |
| `data/exports/` | 每种 kind 保留最新 | 旧包可转外部存储；删除前保留 manifest |
| `data/agent/workspaces/` | 30 天 | 会话结束且无未保存产物 |
| `artifacts/` | 30 天 | 已确认没有唯一权重/结论 |

- 批量清理必须：dry-run → 生成 `cleanup_<timestamp>.json` 清单 → 用户确认 → 执行 → 记录结果。
- 不要用 `find ... -delete`、`rm -rf` 直接扫目录；先按 manifest/队列记录筛选。

## 6. Agent 操作清单

写入前：

1. 确认类型与唯一位置（第 2 节），检查目标不存在；
2. 用规范名创建目录或 `.part` 文件；
3. 写入后校验大小和 SHA-256；
4. 写 `manifest.json` / sidecar；
5. 原子更新 `train_queue.sqlite3`、`workflows.json` 或 `dataset_info.json` 中的引用；
6. 报告绝对路径、大小、manifest 和校验结果。

写入后：

- `git status --short` 确认没有 `data/`、`artifacts/` 或大文件被暂存；
- 如果改了归档规则或写入代码，同时更新 `README.md`、相关 `docs/` 和 `CHANGELOG.md`；
- 新增/修改归档逻辑必须带测试：命名、拒绝覆盖、manifest、孤儿检测、密钥权限。

## 7. 旧归档与迁移

- 现有不符合本文件的归档**冻结**：不自动重命名、不批量移动。真实审计清单保留在本机私有记录中，不写入公开 README；迁移单独做。
- 迁移脚本必须支持 `--dry-run`，输出 before/after 清单、sha256 和回滚路径；迁移前后都要能通过 `tests/`。
- 已知旧例（不要模仿）：`data/raw/{start,end}`、`data/dataset/{start,end}`、裸 `data/exports/<dataset>.zip`、`data/<legacy-config>.bak.json`、`artifacts/<legacy-smoke>/`。
- 历史 `data/train_outputs/<legacy-id>/` 顶层同时有最终 LoRA 和 checkpoint；迁移时把 checkpoint 移入 `checkpoints/`，不要删除。

## 8. 禁止事项

- 把图片、zip、权重、日志写进仓库根、`docs/`、`frontend/`；
- `git add -f data/ artifacts/`；
- 覆盖已有归档、用 `latest`/`final`/`best` 当文件名；
- 把 token 写进 manifest、README、CHANGELOG、issue 或日志；
- 合并数据集时顺手删除源 raw；
- 手工重命名数据集/队列目录；
- 把 `start`/`end` 当正式数据集名；
- 把 checkpoint 和最终 LoRA 混在同一层；
- 在 `data/` 根新增 `.bak`、`.old`、`.imported-*`、`.corrupt-*`。

## 9. Pull Request 规范

### 9.1 分支与标题

- 从最新 `main` 开分支，目标分支默认 `main`；不要直接向 `main` push。
- 分支名默认 `codex/<short-kebab-slug>`，例如 `codex/archive-manifest-audit`。
- 一个 PR 只做一件事。重构、行为变更、数据迁移分开提；不要顺手清理无关归档。
- PR 标题用英文祈使句、不超过 72 个字符，不带 `[WIP]`；例如 `Add archive manifest audit`。
- 正文可以用中文，保留代码/路径/命令的英文原名。
- 草稿 PR 可以提前开，但合并前必须去掉 WIP、补齐验证结果并自审最终 diff。

### 9.2 PR 必须包含什么

1. **变更内容**：用户可见行为、关键实现、涉及的文件/目录；不要只写“fix bug”。
2. **为什么**：问题、动机、复现方式、关联 issue；如果是取舍，写清放弃了什么。
3. **影响面**：API、数据格式、配置、训练队列、归档路径、兼容性、是否需要迁移。
4. **验证**：实际执行的命令和结果；不要写“应该能跑”。至少覆盖与改动相关的测试。
5. **风险与回滚**：失败模式、数据/权重/归档影响、如何回滚；没有风险也要写“无”。
6. **UI**：有界面变更时贴前后截图或短录屏；没有则写“无”。
7. **归档/数据**：新增、移动、删除的 `data/` 路径；manifest 路径、文件数、总大小、SHA-256；确认没有密钥。
8. **成本/资源**：Modal/Fizgig GPU、训练时长、费用或配额影响；没有则写“无”。
9. **关联**：`Closes #...` 或 `Refs #...`；没有 issue 就写“无”。

纯文档 PR 可以省略 UI/成本/数据迁移，但仍必须写清改了哪些章节、链接检查结果和验证命令。
小 PR 可以合并小节，但不能省略“验证”和“风险与回滚”。

### 9.3 描述模板

仓库模板：`.github/PULL_REQUEST_TEMPLATE.md`；下面是最小内容。

```markdown
## 变更内容

<!-- 2–4 句：做了什么、为什么、用户会看到什么。 -->

## 为什么

<!-- 问题、复现、关联 issue；取舍与替代方案。 -->

## 影响面

- API / 数据格式：
- 配置 / 迁移：
- 归档 / 产物：
- 成本 / GPU：

## 验证

- `命令` → 结果
- [ ] `git diff --check`
- [ ] 后端 / 前端 / Playwright（按改动选择）
- [ ] 归档 manifest / SHA-256（如有）

## 风险与回滚

<!-- 失败模式、兼容性、回滚步骤；没有写“无”。 -->

## UI

<!-- 前后截图/录屏；没有写“无”。 -->

## 关联

Closes #...
```

- 第一段必须让人不展开 diff 也能判断“这个 PR 该不该合”。
- 不要贴大段构建/训练日志；只贴命令、关键输出和结论。
- 截图放 PR 正文或评论，不要提交进仓库；归档截图放 `artifacts/` 时必须带 manifest。
- PR 描述与最终 diff 保持一致；追加提交后同步更新验证结果和影响面。

### 9.4 合并前检查清单

- [ ] 已从最新 `main` 同步并解决冲突；没有无关文件、调试代码、临时日志。
- [ ] `git diff --check` 通过；改到代码时相关测试通过（后端 / 前端 / Playwright 按需）。
- [ ] 文档、`README.md`、`CHANGELOG.md` 与实际行为一致；归档规则变更同步 `AGENTS.md`。
- [ ] 没有提交 `data/`、`artifacts/`、模型权重、密钥、`.env` 或大文件。
- [ ] 文档、示例与测试数据没有真实数据集名、账号、路径、训练产物或凭据。
- [ ] 涉及归档时：manifest 存在、SHA-256 已校验、旧归档未被覆盖。
- [ ] 涉及迁移时：`--dry-run` 结果、回滚路径、兼容性说明齐全。
- [ ] 涉及 UI 时：截图/录屏齐全，空状态、加载、错误、窄屏至少检查一项相关场景。
- [ ] 涉及训练/Modal 时：GPU 类型、显存/费用影响、停止/释放资源的路径已说明。
- [ ] 自审最终 diff；PR 标题、描述与 diff 一致。
- [ ] 合并方式遵循仓库设置；默认 squash merge，保留一个清晰的英文祈使句提交信息。

### 9.5 PR 禁止事项

- 直接 push `main`，或把多个无关改动塞进一个 PR；
- 提交 `data/`、`artifacts/`、模型权重、密钥、Cookie、API Key 或大段日志；
- 在描述里写“已测试”但没有命令和结果；
- 用 `latest` / `final` / `best` 命名产物，或覆盖已有归档；
- 无回滚方案地改数据格式、归档路径、训练队列或配置结构；
- 用 force-push 改写已经 review 的分支而不说明原因；
- 把生成式大段总结当 PR 描述，缺少影响面、验证和风险。

## 10. 训练状态查询

- 汇报训练任务执行状态时，只通过 `latent-forge_ldp` MCP 工具获取数据（如 `studio_train_queue`、`studio_status`、`studio_servers_list`）。
- 禁止用本地 `sqlite3` 查询 `data/train_queue.sqlite3`，也禁止用 shell/Python 脚本解析 MCP 返回文件或本地状态文件来拼凑训练状态。
- 若 MCP 返回内容较长，直接在回复中提炼关键字段汇报，不依赖额外脚本。
