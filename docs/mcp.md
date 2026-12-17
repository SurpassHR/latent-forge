# MCP：让 agent 直接调用采集 / 打标 / 放大 / 组装

本项目的 MCP server（`ldp/mcp_server.py`，stdio 传输）把整条流水线暴露成工具，
agent（Claude Code / Codex / Cursor 等）可以自己完成「采集 → 打标 → 几何整理 → 放大 →
组装 → 生成训练配置」，也能驱动 web 后端的审核队列。

两层工具，按需要选：

| 层 | 工具前缀 | 需要什么 | 适合 |
|---|---|---|---|
| 库直调（离线） | `ldp_fetch` 等 | 只需要本项目 venv；打标要本地 JoyCaption，放大要 ComfyUI | 全自动跑批，无人工审核环节 |
| Studio API | `studio_create_job` 等 | 额外需要 `uvicorn` 常驻的 web 后端 | 想保留「人工审核 → 裁剪 → 打标」门禁，以及数据集库里的实时进度 |

启动时探测一次 Studio：不可达就**只注册 `ldp_*` 工具**（并保留一个说明原因的 `studio_status`），
不会把用不了的工具塞给 agent。

Web 界面顶栏的 `Agent`（`⌘J`）已经内置这个桥接：后端在本机启动 Pi Agent sidecar，显式注入本项目的
`latent-forge` MCP server，并把工具调用/命令/消息流式显示在对话面板里。会话记录保存在
`data/agent/`；详细安全边界见 README 的「Agent 任务助手」。
在悬浮输入框键入 `/?` 会调用 `GET /api/agent/mcp` 展示当前实际注册的工具（Studio 不可用时只有
`ldp_*`），继续输入可筛选；这个面板是本地查询，不会发送给模型。
Pi Agent 使用 Studio 独立的 `data/agent/runtime/` 配置；Provider 认证与模型选择在
「设置 → Pi Agent」管理，不再读取 `~/.pi/agent` 的运行时凭据。MCP server 不接收模型凭据。打标与采样
prompt 的辅助 Provider 在 Studio `#/settings` 管理，详见 [agent-models.md](agent-models.md)。

## 一次性准备

```bash
# 1) MCP SDK（mcp>=2.3）与项目依赖
./start.sh setup

# 2) 需要人工审核路线再启动 web 后端（可选）
./start.sh web         # → http://127.0.0.1:8000
```

**打标服务不用你准备**：它是项目内置的。工作台设置 →「打标后端」可以选择内置 JoyCaption
或 OpenAI 兼容的视觉 LLM；本地服务需要时先复用 8765 上已经在跑的服务
（比如你在另一个终端跑过 `./start.sh caption`，或 Studio 的任务把它拉起来过），
没有就自己用本地 JoyCaption GGUF 拉起 llama-server，并在 `ldp_*` 这条会话里保持复用——
首次约 20s、约 6GB 内存，之后每张约 10s。想预热或提前释放用 `start` / `stop`，
详见 `ldp_caption_service`。模型目录解析顺序 `./models` → `../lora-dataset-pipeline/models`
（`./start.sh status` 会告诉你实际用的是哪个）。

自检（不用接客户端）：

```bash
./start.sh mcp           # 真跑一次 stdio 握手并把工具名列出来
./start.sh status        # Web / 打标服务 / ComfyUI / 模型目录 / 数据集
.venv/bin/python -m ldp.mcp_server --help
```

## 客户端配置

### Claude Code（项目内 `.mcp.json`，已随仓库提供）

```json
{
  "mcpServers": {
    "latent-forge": {
      "command": ".venv/bin/python",
      "args": ["-m", "ldp.mcp_server"],
      "env": { "LDP_STUDIO_URL": "http://127.0.0.1:8000" }
    }
  }
}
```

首次启动会询问是否信任这个项目级 server；改完配置后用 `/mcp` 查看状态。
若客户端不把工作目录设为项目根目录，把 `command` 换成绝对路径的
`.venv/bin/python`（例如 `${PWD}/.venv/bin/python`）。

> 服务端**不用手动启动**（客户端会拉起它）；`./start.sh mcp` 只是自检。

### Codex（`~/.codex/config.toml`）

```toml
[mcp_servers.latent-forge]
command = "/绝对路径/latent-forge/.venv/bin/python"
args = ["-m", "ldp.mcp_server"]
env = { LDP_STUDIO_URL = "http://127.0.0.1:8000" }
```

### Cursor（`.cursor/mcp.json`，与 Claude Code 同格式）

```json
{
  "mcpServers": {
    "latent-forge": {
      "command": "/绝对路径/latent-forge/.venv/bin/python",
      "args": ["-m", "ldp.mcp_server"]
    }
  }
}
```

### Claude Desktop（`~/Library/Application Support/Claude/claude_desktop_config.json`）

同样用 `mcpServers` 键，`command` 填绝对路径的 `.venv/bin/python`。

### 环境变量

| 变量 | 默认 | 作用 |
|---|---|---|
| `LDP_DATA_DIR` | 项目内 `data/` | 采集与数据集的根目录（`data/raw/<名>`、`data/dataset/<名>`） |
| `LDP_STUDIO_URL` | `http://127.0.0.1:8000` | web 后端地址；决定 `studio_*` 工具是否注册 |
| `LDP_CAPTION_URL` | `http://127.0.0.1:8765/v1` | 指定打标服务（LM Studio 用 `http://127.0.0.1:1234/v1`）。**设了就用它，不可达就报错，不会再去起本地模型**；不设则由项目自己拉起内置服务 |
| `COMFYUI_BASE_URL` | `http://127.0.0.1:8188` | 放大用的 ComfyUI |
| `GOOGLE_API_KEY` / `GOOGLE_CX` / `SERPER_API_KEY` | — | `google` 数据源的凭据（有 key 走 API，没有则 macOS 借本机 Chrome） |

## 工具参考

### 数据集 scheme

`ldp_schemes` 返回四种策略：`anime_character`、`real_person`、`style`、`scenery`。
它决定 caption 省略什么、触发词是否写进训练行、建议图片数、步数公式和起始 rank。
完整规则与参考仓库对比见 [dataset-schemes.md](dataset-schemes.md)。

`ldp_caption`、`ldp_build`、`ldp_pack`、`studio_create_job` 都接受 `scheme`；
不传时会读取数据集已记录的 scheme，旧数据则保持原来的通用 caption 与触发词行为。

### 离线流水线（不需要 Studio）

| 工具 | 作用 |
|---|---|
| `ldp_list_datasets` | 列出 `data/` 下的采集与数据集：阶段（已采集/待审核/已打标/已组装）、张数、打标数、`_norm`/`_hr` 数量、记录的底座与触发词 |
| `ldp_dataset_detail` | 单个数据集的逐张明细（是否打标 / 有 `_norm` / 有 `_hr`）、被丢弃张数、`job.json` 状态、`dataset_info.json` |
| `ldp_presets` | 训练底座预设（分辨率、桶范围、放大目标短边）与默认值 |
| `ldp_schemes` | 数据集 scheme（动漫角色 / 真人 / 画风 / 景色）：caption 策略、触发词是否有效、建议张数、步数公式与起始 rank |
| `ldp_caption_status` | 打标服务能不能用：地址、模型名、本地模型目录与 `llama-server` 有没有装（只报告，不起服务） |
| `ldp_caption_service` | 打标服务的开关：`start` 预热 / `stop` 释放本会话拉起的服务 / `status` 看状态 |
| `ldp_comfyui_status` | 放大用的 ComfyUI 是否可达、会用的 SeedVR2 模型 |
| `ldp_fetch` | 采集：按 `sources` 多源并行下载到 `data/raw/<name>`，跨源去重、断点续抓；`tags_by_source` 可给单源单独关键词 |
| `ldp_caption` | 本地打标：给采集目录生成描述写进 `captions.json`（断点续打，`overwrite` 重跑；服务不可用时自动拉起内置的本地 JoyCaption） |
| `ldp_normalize` | 几何整理：去边框、限长边（不放大）→ `_norm/`，幂等 |
| `ldp_build` | 组装 kohya 数据集：`0000.<ext>` + `0000.txt` 成对文件（保留 png/webp 原扩展名；取 `_hr` > `_norm` > 原图） |
| `ldp_pack` | 生成 `train_network.toml`（含桶参数）与 `preflight.md/json` 自检报告 |
| `ldp_upscale` | 等比放大：短边不足的图提交 ComfyUI/SeedVR2 → `_hr_src/`；裁剪由用户在 Crop 页完成；`plan_only` 只看计划不连 ComfyUI |
| `ldp_frames` | 本地视频抽帧：`videos` 传文件/目录；场景切分 + 长镜头每 `interval` 秒补采 + 黑屏剔除 + dhash 去重，每集最多 `per_episode` 帧；`probe_only=True` 只出每集 12 帧探测条（`_probe/`），用来先定 OP/ED 区间、确认有没有烧录字幕/台标 |
| `ldp_import` | 导入本地图片目录（官方动画版权绘、手工截图）：md5 + dhash 去重、写 `meta.jsonl`（尺寸/哈希/来源路径）；`include_txt=true`（默认 `false`）只复制实际接受图片的同名 `.txt` |
| `ldp_import_dataset` | 导入现成的 kohya 成对数据集目录（`01.jpg` + `01.txt`）：txt 当 caption 收进 `captions.json`，立刻组装 `data/dataset/<名>`，之后可裁剪 / 放大 / 重打标 / 生成训练包；`trigger` 已在行首会挪进触发词字段，同名拒绝 |
| `ldp_flow_convert` | 在固定 Google Flow 项目内按文件名选择已有素材（缺失才上传），核对并设置目标宽高比、图片模式、`Nano Banana 3`、1K、x2 与默认思考等级，原样填入固定 Rick and Morty 提示词，生成并下载两张 **1K 原始大小**到新 raw 数据集；幂等跳过已成功源图，不覆盖已有文件，返回输出路径/尺寸/来源与错误指引 |
| `ldp_label` | 逐张审核标注：`{文件名: {framing, angle, background, outfit, expression, verdict, note}}` → `labels.json`；不带 `labels` 时只回覆盖率与未标列表。动画帧没有 booru 标签，构图/角度只能靠这一步 |
| `ldp_crop` | 裁掉烧录字幕或按比例居中裁图：`bottom` 切底部一条（`0.11` = 底部 11%），`box=[x,y,w,h]` 自定义裁剪框，`aspect="auto"` 为每个文件按当前像素尺寸匹配最接近的完整比例表（8:1、4:1、21:9、2:1、16:9、3:2、4:3、5:4、1:1、1:8、1:4、1:2、9:16、2:3、3:4、4:5），或传规范比例如 `"2:1"` 最大居中裁剪。`aspect` 与 `box`/`bottom` 互斥；`dry_run=True` 不改盘，返回原尺寸、匹配比例、裁剪后尺寸和 box。原图备份进 `_original/`、记账到 `crops.json`（含 `aspect`/`matched_aspect`/`ratio`）、失效的 `_norm`/`_hr` 自动清掉，`restore=True` 还原。只裁显式列出的文件 |
| `ldp_reject` | 把明确列出的图移入 `_rejected/`，不覆盖同名文件；单步替代手写 `mv` |
| `ldp_restore` | 单步撤回误删：把 `_rejected/`（或 `_reserve/`）整目录/指定文件移回原图目录；不覆盖活动文件，恢复 rejected 时把已有 verdict 改回 keep |
| `ldp_contact_sheet` | 联系表：`source` 取 `raw`/`probe`/`rejected`/`reserve`，12 张一屏带序号，写 `data/review/<名>/sheet-*.jpg` + `.html`；`inline=True` 会把 JPEG 作为 MCP image content 返回，供视觉模型实际看图 |
| `ldp_curate` | 按配额挑选：读 `meta.jsonl` 标签与 `labels.json`，按构图/角度/背景配额挑到 `target` 张；废图移 `_rejected/`、落选的合法图移 `_reserve/`；`dry_run` 只看报告，报告写 `curate_report.md/json` |

`ldp_import(include_txt=true)` 用于给多参考图采样补 caption：`.txt` 按字节原样复制，不改编码或内容；
只配对本次实际导入的图片，孤立 `.txt` 以及被尺寸过滤、去重或读取失败跳过的图片的 `.txt` 不会进入
`data/raw/<name>/`。目标已有同名 `.txt` 时不覆盖，图片与本次 `.txt` 会一起改用 `_1`、`_2` 后缀；
默认 `include_txt=false` 保持旧导入与去重行为。之前未带 txt 导入、但目标里已有同 basename 图片时，
再跑一次 `include_txt=true` 会只补缺失的同名 txt（md5 完全相同的重复图）；已有 txt 仍不覆盖。

**Google Flow 自动转换**只用传图片文件名与规范宽高比：

```text
ldp_flow_convert(image="google_07370d19bb947346.jpeg", aspect="3:2")
```

可选 `dataset` 指定新的 `data/raw/<dataset>/`，`dry_run=true` 只校验并返回计划。CLI 等价入口：
`python scripts/flow_convert.py --image <filename> --aspect <ratio> [--dataset <name>] [--dry-run]`；
`--batch jobs.json` 支持每项 `{"image": ..., "aspect": ...}` 的清单，`--concurrency` 只接受 1 或 2
（硬上限 2）。默认输出到 `data/raw/rickmorty_style_edit_v1_flow_targets/`，按
`<source_stem>__flow_01.<ext>` / `<source_stem>__flow_02.<ext>` 命名，并生成 `flow_converted.json`、
`meta.jsonl`、`dataset_info.json` 与 `manifest.json`。固定流程为图片模式、`Nano Banana 3`、1K、x2、
默认思考等级（中）；下载只选「1K 原始大小」。Flow 不支持的 `2:1` / `1:2` 会明确报错，不会悄悄改用
最近比例；图片不缩放，比例以 Flow 设置的规范比例生成。

真实 driver 在 macOS 上通过 Apple Events JavaScript 操作**已登录 Google Chrome 中固定 Flow 项目的
现有标签页**（不会复制 profile/cookie，也不会另开标签页），并用 macOS Accessibility 的真实按键
动作触发「开始生成」，用 CoreGraphics 鼠标事件在结果图上依次点开「下载 → 1K 原始大小」。首次使用需：

1. 在 Chrome 菜单「显示 → 开发者 → 允许来自 Apple 事件的 JavaScript」开启 JS 权限；
2. 在「系统设置 → 隐私与安全性 → 辅助功能」允许运行脚本的终端/osascript；
3. 保持已登录的 Flow 项目标签页打开（Chrome 159 默认禁用默认 profile 的 CDP 调试端口，因此走这个
   不复制 profile 的本机 bridge）。

Flow 的虚拟滚动图库会把新结果放在可视列表顶部或底部，driver 会定位对应 `media-id` 的图块；生成后若
页面跳到项目内 `/edit/<id>`，会通过 Flow 自己的返回按钮回到项目库。连续下载 x2 若触发 Chrome 的
「下载多个文件 / multiple files」权限提示，driver 会用同一 Accessibility 通道在确认属于本次 Flow 下载时
选择「允许」；若系统拒绝权限或页面改版，则返回 `browser_unavailable` / `ui_verification_failed` /
`download_failed` 与修复提示，不会假装成功。

生成成功后会先把两张结果的 `media_ids` 写入 `flow_converted.json`；若下载或发布中断，再次调用会直接
续传这两个结果，不会重复生成。已下载但因上次失败仍在 Chrome 下载目录中的同 `media-id` 原图会被优先
移入暂存区复用。下载到 1K 时 3:2 的实测尺寸为 `1248×832`（约 1.04MP），工具会拒绝比例不符或像素量
超过 1K 档阈值（2.5MP）的结果，不会改用 2K/4K 高清重塑。可用 `LDP_DATA_DIR`、`LDP_FLOW_SOURCE_DIR`、
`LDP_FLOW_DATASET`、`LDP_FLOW_TIMEOUT`（默认 600 秒）、`LDP_FLOW_DOWNLOAD_TIMEOUT`（默认 180 秒）与
`FLOW_DOWNLOADS_DIR`（Chrome 的实际下载目录，默认 `~/Downloads`）调整运行位置；下载文件会立即移入
数据集暂存 `.part` 并校验后再发布，不依赖随机下载文件名。

### Studio（web 后端在运行时才注册）

| 工具 | 作用 |
|---|---|
| `studio_status` | Studio 是否可用、`studio_*` 工具是否已注册；没注册时给出启动命令 |
| `studio_list_datasets` | 数据集库视图：数据集与进行中任务（阶段、进度、是否停在审核/已暂存） |
| `studio_create_job` | 创建「采集 + 流水线」任务（带人工审核门禁），返回 `job_id` |
| `studio_list_jobs` | 进行中的任务列表 |
| `studio_job_status` | 任务状态 + 增量事件日志（进度、错误原因） |
| `studio_review` | 审核门当前这一轮的图片清单、裁剪门状态 |
| `studio_reject_review` | 批量排除当前审核文件，服务端整批校验后移入 `_rejected/` |
| `studio_restore_review` | 单步撤回当前审核轮次误删；省略 files 恢复该轮全部 rejected，不覆盖活动文件 |
| `studio_refetch_review` | 补齐当前审核批次：按已排除数量补抓替换，并再次停在审核门 |
| `studio_rerun_stage` | 对已有数据集重跑单个阶段：`fetch` / `caption` / `normalize` / `pack` / `upscale` |
| `studio_i2i_from_collections` | 从两个已有采集创建 i2i：按同名文件配对；`source=raw/hr`，`reuse_captions` 复用源 caption，可选 `finalize` / `build` |
| `studio_i2i_add_collections` | 把两个已有采集追加到已有 i2i 数据集；同样支持 raw/hr 与 caption 复用 |
| `studio_i2i_add_pair` | 手动添加一对 inbox 文件；start/end 可不同名，适合裁剪后变成 `0018_1.png` 的修复 |
| `studio_i2i_remove_inbox` | 删除一个未配对的 inbox 文件，清理旧尺寸图 |
| `studio_i2i_remove_pair` | 解除一个已有配对，之后可重新配对 |
| `studio_i2i_state` | 读取 i2i 配对、finalize、end caption 状态与 warnings |
| `studio_i2i_finalize` | 把配对写入 `start/` 与 `end/` |
| `studio_i2i_caption` | 普通模式启动 i2i 打标；`mode=instruction` 同步写入逐对编辑指令，可 `analyze` / `dry_run` / `skip_degenerate` |
| `studio_i2i_instruction_rollback` | 回滚最近一次 instruction 写入，恢复 `_i2i/instruction.prev.json` 中的旧值 |
| `studio_i2i_build` | 组装 i2i：`end` 进 image_dir，`start` 进 `_control/` |
| `studio_fizgig_status` | 检查 Modal Fizgig 连接、GPU、当前 run、远端训练文件夹与输出 |
| `studio_fizgig_instance_list` | 只读列出全部 Fizgig 实例：当前实例、URL、令牌布尔、是否本地、在线状态、GPU 与失败原因 |
| `studio_fizgig_instance_activate` | 切换当前 Fizgig 实例；先探测，失败不改 `active_id`，成功后返回设备名 |
| `studio_fizgig_instance_update` | 更新实例 URL / 代理令牌并立即探测；令牌只回布尔，`clear_proxy_token=true` 清除 |
| `studio_fizgig_upload` | 把已组装的 Studio 数据集打包上传到 Fizgig |
| `studio_fizgig_run` | 读取当前 run 状态与增量日志 |
| `studio_fizgig_run_logs` | `studio_fizgig_run` 的同义名，便于按“日志”语义调用 |
| `studio_fizgig_stop` | 停止当前训练（已保存的 epoch/state 保留） |
| `studio_fizgig_outputs` | 列出 Fizgig 输出目录中的 LoRA 与 epoch checkpoint |
| `studio_train_queue` | 查看跨数据集的全局训练队列与当前 GPU run |
| `studio_train_sample_prompts` | 用设置里的 Provider/模型，根据数据集内容线索（显式 trigger、tags、非 instruction caption）生成多条采样 prompt |
| `studio_train_enqueue` | 把数据集加入全局队列；默认低分辨率 test，也可直接 formal；`train_mode` / `control_dataset` 显式声明 t2i/i2i 与控制集，`edit_instruction` 传入 i2i 逐对编辑说明；`overrides` 会回显实际生效/忽略项，并返回 `resolved_lora_name` 与 `estimate`；`on_conflict=fail\|suffix\|overwrite` 处理同名输出；`sample_reference_dataset` / `sample_reference_dir` / `sample_references` + `sample_pairing` 支持多参考图采样；`dry_run=true` 只预览、不建 job |
| `studio_train_approve` | 通过 waiting_approval 的测试；需用户确认并传 `confirm_user_approval=true` |
| `studio_train_continue` | 从最新 checkpoint 续训到更大的总 epochs；默认等当前 run 完成，不原地修改任务。不传 `sample_*` 时完整继承父 job 的参考图、pairing、prompt 与采样频率；传 `sample_reference_dataset` / `sample_reference_dir` / `sample_references` / `sample_pairing` / `sample_use_ref_captions` / `sample_max_outputs` / `sample_prompts_exact` / `sample_every_n_epochs` 时覆盖父值并重新解析本次参考图与远端路径 |
| `studio_train_stop` | 停止队列中的某个 run |
| `studio_train_retry` | 重试失败/中断/停止的队列项 |
| `studio_train_samples` | 读取测试/正式 run 的生成样例图片 URL（优先本地缓存，容器停止后仍可查看） |
| `studio_modal_status` | Modal/Fizgig 启动配置、阶段、自动释放与 workflow hold |
| `studio_modal_config_update` | 更新 Modal 的 GPU / auto_stop / min_containers / scaledown_seconds；GPU 白名单校验，常驻计费时返回 `cost_note` |
| `studio_modal_start` | 启动 Modal 并唤醒 Fizgig；必须传 `confirm_spend=true` |
| `studio_modal_stop` | 停止 Modal 应用并释放 GPU，Volume 内容保留 |
| `studio_workflow_list` | 列出所有 Agent 工作流及当前步骤 |
| `studio_workflow_plan` | 创建 v2 节点 DAG；多步任务由每个节点的独立子代理执行，可选 `dataset_pipeline` 模板 |
| `studio_workflow_start` | 从新采集或已有数据集创建持久工作流 |
| `studio_workflow_status` | 读取工作流步骤、事件、队列关联和产物 |
| `studio_workflow_resume` | 立即推进/恢复工作流，可确认 GPU 花费 |
| `studio_workflow_approve_test` | 用户确认样例后通过工作流测试；需传 `confirm_user_approval=true` |
| `studio_workflow_cancel` | 停止工作流活动训练、hold 与流程启动的 Modal |
| `studio_workflow_retry` | 重试工作流失败步骤，不重复入队 |
| `studio_workflow_node_gate` | 用户明确批准/拒绝 v2 节点人工门禁 |
| `studio_workflow_node_retry` | 重试 v2 工作流中的失败或取消节点 |
| `studio_train_download_outputs` | 把完成的正式训练 safetensors 拉回本机 |
| `studio_dataset_rebuild` | 从记录的 raw 目录重建已组装数据集 |
| `studio_dataset_export` | 把已组装数据集导出 zip 到 `data/exports/` |

## 几条典型工作流

**1) 全自动（无人值守）**

> 用 danbooru 抓 40 张 example_character rating:general 到数据集 example_dataset，
> 本地打标后按 sdxl 底座几何整理、组装并生成训练配置。

agent 会依次调用 `ldp_fetch` →（`ldp_caption_status`）`ldp_caption` → `ldp_normalize`
→ `ldp_build` → `ldp_pack`；每步都回传数据集当前状态，出错时消息里带原因（例如
「打标服务不可达」）。

**2) 本地视频（动画截图）路线**

> 把 `/path/to/无职转生` 里的三集抽成候选帧，挑出 25 张做希露菲幼年套。

agent 先 `ldp_frames(probe_only=True)` 出探测条（每集 12 帧，我看有没有字幕/台标、OP/ED 在哪），
再按实测区间跑 `ldp_frames(skip_start=…, skip_end=…)`；然后 `ldp_contact_sheet` 一屏 12 张地看图，
`ldp_label` 把每张的构图/角度/背景/取舍写回 `labels.json`，`ldp_curate(target=25)` 按配额挑选，
最后 `ldp_normalize` → `ldp_caption` → `ldp_build` → `ldp_pack`。

**3) 带人工审核**

> 采集 30 张 example_character 的图，停在审核让我挑。

agent 调 `studio_create_job`，轮询 `studio_job_status` 到 `review`，再 `studio_review`
把这一轮图片列给你；你在浏览器（http://127.0.0.1:8000/#/review，自动跳到项目的审核与裁剪阶段）里放大查看、删除、裁剪，
点「✂ 裁剪完成，返回审核」，最后在浏览器里点「确认并开始打标」。
最终确认是人工动作，agent 没有 approve / crop-done 工具；它只能在审核门外等待，
或在你要求时用 `studio_refetch_review` 补齐批次。

**4) 别人做好的数据集（kohya 成对目录）**

> 把 `~/Downloads/anime2real_v2_start`（42 组 `01.jpg` + `01.txt`）收进来，
> 裁掉几张的边、放大到 1536，再生成训练包。

agent 先 `ldp_import_dataset(name="anime2real_v2_start", source_dir=…, trigger="anime2real_v2")`
——txt 里的 caption 原样收下、触发词自动挪出、立刻组装成数据集；之后就是普通数据集：
`ldp_crop` 裁字幕/按 auto 或指定比例居中裁图（原图备份、`dry_run` 预览、`restore=True` 还原）、`ldp_upscale` 放大、`ldp_caption`
重打标、`ldp_build` 重建（新像素才进数据集）、`ldp_pack` 出 kohya 配置。
网页端对应「数据集库 → 导入数据集」（**选文件夹或选 .zip**，不填路径）与项目“组装与导出”里的
「✂ 裁剪 → / 等比放大 →」；HTTP 侧另有 `POST /api/datasets/import/upload`（multipart）
收浏览器上传，`POST /api/datasets/import`（JSON `source_dir`）收服务端路径。

**4b) 两个已有 T2I 采集合并成 i2i**

> 把两个已经组装好的 T2I 采集合并成一个 i2i；使用原始图并复用已有 caption。

agent 调用 `studio_i2i_from_collections(name="example_pair", start="example_start",
end="example_end", source="raw", reuse_captions=True, finalize=True, build=True)`。
`source="hr"` 会改读两侧的 `_hr/` 放大图；`build=True` 会自动 finalize 并写出
`data/dataset/example_pair/` 与 `_control/`。

如果源采集没有 end caption，先调用 `studio_i2i_caption(name="example_pair", side="end")`，
用 `studio_job_status` 等它完成，再调用 `studio_i2i_build`。编辑数据集不要用内容描述打标，
应调用 `studio_i2i_caption(name=..., mode="instruction", analyze=true, dry_run=true)` 先看
diff、退化 pair 和超尺寸提示，再 `dry_run=false` 写入；指令写入后 `studio_i2i_build` 会优先
复制逐对 `.txt` 到 image_dir 与 `_control/`。不要用 shell 复制、重命名或手写
`pairs.json` 绕过这套工具。

编辑数据集不要用内容描述打标，应调用
`studio_i2i_caption(name=..., mode="instruction", analyze=true, dry_run=true)` 先看 diff、
退化 pair 和超尺寸提示，再 `dry_run=false` 写入。显式文本可用 `instructions` 按 pair 覆盖，
`max_words` / `banned_words` / trigger 校验拒绝时不会改盘；返回的 `pairs[]` 每行都有
`status`（`written` / `would_write` / `rejected` / `skipped` / `error`）、
`requested_instruction`、`effective_instruction` 与 `skip_reason` / `rejection_reason`，
被拒绝的 pair 不再显示旧指令为本次写入。`written`、`would_write`、`skipped_pairs`、
`violations` 等汇总字段保持兼容。写入旧值保存在 `_i2i/instruction.prev.json`，可用
`studio_i2i_instruction_rollback` 一次性回滚。

如果裁剪后的 start 文件因为 inbox 已有同名文件而变成 `0018_1.png`，先
`studio_i2i_state` 查看两侧的 available 列表，再调用
`studio_i2i_add_pair(name="example_pair", start="0018_1.png", end="0018.png")`；
旧尺寸图可用 `studio_i2i_remove_inbox` 清理，配对后重新 `finalize` / `caption` / `build`。

编辑数据集先跑一次只读预览：

```text
studio_i2i_caption(name="example_pair", mode="instruction",
                   analyze=true, dry_run=true, skip_degenerate=true)
```

返回会列出逐对 `diff_pct`、bbox、连通块、`censoring_type`、`exclude_suggested` 和
`long_pairs`。确认后把 `dry_run` 改为 false；默认跳过已有指令，`force=true` 才覆盖。
`instructions` 优先于模板池，`assignment` 可把 pair 指定为 pixelation / bar / blur /
sticker / steam；写入旧值保存在 `_i2i/instruction.prev.json`，可用
`studio_i2i_instruction_rollback` 一次性回滚。

**5) Modal Fizgig 训练**

> 把这个项目的 LoRA 放到 Modal 的 Fizgig 上训练 12 个 epoch。

Fizgig 连接保存在本机 `data/fizgig.json`，MCP 工具不会返回代理令牌。agent 可以调
`studio_fizgig_instance_list` 查看全部实例及在线状态，用 `studio_fizgig_instance_update`
修改 URL / 代理令牌，再用 `studio_fizgig_instance_activate` 切换当前实例；切换失败不会改变
`active_id`。Modal 启动参数用 `studio_modal_config_update` 直接改 GPU / `auto_stop` /
`min_containers` / `scaledown_seconds`；GPU 必须在 `allowed_gpus` 内，常驻计费场景会返回
`cost_note`。`studio_modal_start` 会启动付费 GPU，必须由用户明确同意并传
`confirm_spend=true`；`studio_modal_stop` 释放 GPU。agent 只操作已经就绪的队列。
之后 agent 可以调 `studio_fizgig_status` 检查连接，`studio_train_enqueue` 把项目加入
全局训练队列。默认是低分辨率 test（0.25 MP / 2 epochs）；test 完成停在
`waiting_approval`，先调 `studio_train_samples` 把样例给用户看，用户明确确认后再调
`studio_train_approve` 排正式高分辨率训练。`studio_train_queue` 查看所有数据集的队列，
`studio_train_stop` / `studio_train_retry` 控制单项，`studio_fizgig_outputs` 读取 LoRA 输出。
`studio_train_enqueue` 的 `train_mode` 取 `auto`（默认）/ `t2i` / `i2i`，`control_dataset`
是 Fizgig 远端控制集名称；`edit_instruction` 是 i2i 的逐对编辑说明（例如
`remove censorship`），会随队列 job 传到训练端；t2i 忽略它。`auto` 读取
`data/dataset/<name>/dataset_info.json`：`type: i2i`
或非空 `control_dir` 按 i2i 入队；i2i 没有显式控制集时优先复用 `control_dataset`，其次在
`_control/` 存在时使用 `<name>_start`。显式 `train_mode: t2i` 不会携带控制集；i2i 找不到
控制集会直接报错。
`overrides` 传 Fizgig 训练参数（如 `FAMILY_PRECISION` / `OPTIMIZER_TYPE` /
`NETWORK_DIM`）；返回的 `overrides_applied` / `overrides_ignored` 是服务端按当前 family
schema 解析后的实际结果，未知或该 family 没有的 key 会进 `overrides_ignored` 并给 `warnings`。
值会先规范化：`check` 接受 `true`/`false`/`1`/`0`（字符串 `"false"` 不会当成真），数值项转成
整数/浮点，枚举与 `FAMILY_PRECISION`（`bf16` / `int8` / `nf4` / `hqq` / `auto`）按 family
choices 映射成 Fizgig 实际标签；非法值同样被忽略并给 warning。dry_run 的 `plan.train_cmd`
是训练阶段的真实命令行，可直接核对 `--precision` 等参数。返回还会带
`resolved_lora_name` 与 `estimate`（`total_steps` / `eta_seconds` / `usd_estimate`）。
`on_conflict` 默认 `fail`：同名 LoRA 已在队列或 Fizgig 输出中时拒绝入队并返回结构化
`conflict_details`（HTTP 409），不会启动训练。`suffix` 自动尝试 `<name>_2`、`<name>_3` …，
返回 `resolved_lora_name`、`requested_lora_name` 和 `conflict_resolution.action=suffix`。
`overwrite` 仅在调用方显式选择时保留原名，返回 `overwrite=true` 并让该 job 使用 Fizgig 的
显式覆盖路径；Studio 不删除输出目录或无关文件。`studio_train_approve` 同样接受
`on_conflict`，用于测试通过后正式输出名的冲突处理。
`sample_prompts` 原样使用入参，不拼接数据集指令或首条 caption。
`dry_run=true` 返回 `would_queue`、`job` 预览、`resolved_sample_references`、`overrides_*`、
`resource_plan`、`estimate`、可用的 Fizgig `plan` 与 `dataset_toml`，但不会创建队列项、启动队列
worker/GPU，也不会上传参考图。`conflicts` / `conflict_details` 报告队列内或 Fizgig 输出中的同名
LoRA 冲突；`on_conflict=fail` 时 `would_queue=false` 并保留冲突明细，`suffix` 会在预览里返回
最终 `resolved_lora_name`，`overwrite` 会标记 `overwrite=true`。数据集未组装等失败返回
`{ok:false, dry_run:true, error}`，不会先建 job 再报错。
多参考图采样可用 `sample_reference_dataset`（已导入采集）、`sample_reference_dir`（本地目录）
或 `sample_references`（显式文件）；`sample_pairing` 取 `one_to_one` / `matrix` / `first_only`，
`sample_use_ref_captions=true` 时优先读参考图同名 `.txt`。返回的 `resolved_sample_references`
包含每对参考图 / prompt / 远端路径，`sample_warnings` 会报告数量不匹配、缺 txt、短边过小和
matrix 截断；参考图会上传到远端 `sample_refs/<dataset>/`，同一内容哈希第二次入队返回 `cached: true`。
解析出的参考图按 basename 排序，与 Fizgig 扫描 `--sample_reference_dir` 的顺序一致；
`one_to_one` 的 prompt 会随参考图一起排序。多参考 plan 使用
`--sample_reference_dir` / `--sample_pairing` / `--sample_max_outputs` /
`--sample_prompts <本次 run 的 prompt 文件>`，prompt 文件按 run 的 `LORA_NAME` 生成，
不会指向全局共享的 `moss_image_edit_prompt.txt`；无显式参考图时保持旧的单参考行为。
需要多条采样 prompt 时，先调 `studio_train_sample_prompts`（按数据集内容线索生成），
把返回的 `prompts` 作为 `sample_prompts` 传给 `studio_train_enqueue` 或工作流。
`instruction_mode` 的 i2i 数据集只使用显式 trigger、tags 和真正的 caption：逐对编辑指令
以及 `0000.txt` 等 sidecar 文本不会进入 caption 上下文。排除后没有内容线索时生成通用预览，
不会复制 instruction 原文或把它加到每条 prompt 前面；普通 t2i 和 `ps2_style` 这类把
`edit_instruction` 单独存放的 i2i 数据集仍按 caption 生成。
入队只给采样 prompt 加**显式声明的 trigger**（`dataset_info.json` / `job.json` /
`t2i.json` / `i2i.json`）；没有显式 trigger 时保留调用方给的 prompt，不会读取
`items.json` 或 `0000.txt` 的第一条 caption。
如果训练中途发现步数不足，不要修改正在运行任务的 epochs：调用
`studio_train_continue(job_id, target_epochs=18)` 会新增一个续训队列项，默认等当前 run
完成后从 Fizgig 最新保存的 state 继续；`mode="now"` 会先停止当前 run，必须由用户确认并
传 `confirm_stop=true`。续训默认继承父 job 的 `sample_*`、`resolved_sample_references` 与
`sample_warnings`；需要换参考图或 prompt 时显式传 `sample_reference_dataset` /
`sample_reference_dir` / `sample_references` / `sample_pairing` / `sample_use_ref_captions` /
`sample_max_outputs` / `sample_prompts_exact` / `sample_every_n_epochs`，服务端会重新解析
`resolved_sample_references`、prompt 与远端路径，未传的字段仍从父 job 继承。
训练会占用 Modal GPU 并按分钟计费，开始前必须得到用户明确同意；不要自动 approve。

**6) Agent 全流程工作流**

> 用已有数据集训练一个 LoRA，测试后让我看图确认，完成后把 LoRA 拉回本地并释放 Modal。

Agent 用 `studio_workflow_start` 创建持久工作流。`mode=existing` 使用已组装、已打标的数据集；
`mode=collect` 从数据源开始，并停在现有审核门等待用户裁剪与确认。工作流会依次准备数据、
部署/唤醒 Fizgig、跑测试训练、停在 `waiting_test_approval`、排正式训练、下载 `.safetensors`
到 `data/train_outputs/<workflow>/`，最后停止由流程启动的 Modal。

Modal GPU 启动受 `confirm_spend=true` 门禁；没有用户明确授权时工作流停在 `waiting_spend`。
审核 approve / crop-done 仍不是 Agent 工具；测试确认也必须由用户看过样例后明确要求。
`studio_workflow_resume` 可推进/修复暂停流程，`studio_workflow_cancel` 会停止活动训练并释放
workflow hold，`studio_workflow_retry` 从失败步骤继续而不重复入队。

`#/workflows` 页面用流程图展示相同状态；节点可直接进入审核页、查看测试样例、授权 GPU、
确认正式训练或停止流程。

## 注意事项

- **长任务超时**：采集 100 张、打标几十张（≈10s/张）都可能超过 MCP 客户端的默认工具超时
  （Claude Code 默认 60s）。要长期跑就用 Studio 路线（创建任务立刻返回 `job_id`），
  或在客户端调大工具超时。进度写在 server 的 stderr（MCP 日志面板可见）。
- **打标服务随会话存活**：由本 MCP 会话拉起的 llama-server 会一直用到会话结束（模型只加载一次）；
  MCP 进程退出时它会跟着退出。想中途腾内存就调 `ldp_caption_service(stop)`。
- **stdout 是协议通道**：日志与进度全在 stderr，别往 stdout 打东西。
- **审核门不会绕过**：MCP 不再向 agent 暴露 approve 或 crop-done 工具；
  最终确认只能在 Web 界面完成。服务端的裁剪门仍然保留——
  没有本轮的 `crop_done` 标记时 approve 返回 400。
- **采集默认走人工审核**：用户说「采集 / 抓取 / 收集」时，agent 应使用
  `studio_create_job`；只有用户明确要求「全自动 / 跳过人工审核 / 无人值守」时，
  才使用 `ldp_fetch` 的离线全流程。
- **放大不是必成**：需要一台可达的 ComfyUI 且装好 SeedVR2 节点/模型；不可达时工具会直接报错，
  而不是悄悄跳过。库路线没有「跳过继续」的语义，Studio 流水线里才有。
- **数据源合规**：`rule34xxx` 以 NSFW 为主，请只用于合法合规用途；分级过滤用标签里的
  `rating:general`（danbooru）/ `--ratings g,s`（`ratings` 参数）控制。
- **数据落盘位置**：`data/raw/<名>/`（原图、`meta.jsonl`、`captions.json`、`_norm/`、`_hr_src/`、`_hr/`、`crop_state.json`、
  `_rejected/`）与 `data/dataset/<名>/`（组装好的成对文件与配置）。数据集中文名可用。
