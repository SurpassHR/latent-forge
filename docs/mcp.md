# MCP：让 agent 驱动离线流水线与 Studio v2 工作区

本项目的 MCP server（`ldp/mcp_server.py`，stdio 传输）把两层能力暴露成工具，agent（Claude Code / Codex / Cursor 等）既可以直接驱动离线文件系统流水线，也可以操作运行中的 Latent Forge v2 FastAPI 后端与 SQLite 工作区。

| 层 | 工具前缀 | 需要什么 | 适合 |
|---|---|---|---|
| 离线引擎 | `ldp_fetch` 等 23 个 | 只需要本项目 venv；打标可选内置 JoyCaption，放大可选 ComfyUI | 全自动抓取、抽帧精筛、裁剪与离线组装，写入 `data/raw/` 与 `data/dataset/` |
| Studio v2 工作区 | `studio_workspace_summary` 等 52 个 | 需要 `./start.sh` / `uvicorn backend.main:app` 在 `http://127.0.0.1:8000` 运行 | 操作 Web 工作区集合（T2I / I2I）、素材、批量放大/打标/裁切、I2I 配对、隐私部位检测、遮一下打码、节点管理、训练队列与离线数据导入桥接 |

启动时通过 `GET /api/health` 探测一次 Studio：不可达时**只注册 23 个 `ldp_*` 工具**（并保留说明原因的 `studio_status`），不会把用不了的工具塞给 agent。

Web 后端同时提供 `GET /api/agent/mcp`，供前端与调试查看当前已适配注册的 `ldp_*` 与 `studio_*` 工具清单。

## 一次性准备

```bash
# 1) 安装依赖（含 mcp SDK 与 FastAPI 后端依赖）
./start.sh setup

# 2) 启动 v2 前后端（可选，仅在需要 studio_* 工具时运行）
./start.sh             # 前端 http://127.0.0.1:5173 + 后端 http://127.0.0.1:8000
# 或单端口模式：
./start.sh web         # → http://127.0.0.1:8000
```

自检（不用接外部客户端）：

```bash
./start.sh mcp         # 真跑一次 stdio 握手并列出已注册工具
./start.sh status      # 查看前后端服务与 workspace.sqlite3 状态
./start.sh test        # 运行后端 + MCP pytest 与前端构建检查
.venv/bin/python -m ldp.mcp_server --help
```

**打标服务说明**：离线引擎 `ldp_caption` 支持内置 JoyCaption GGUF（端口 8765）或 OpenAI 兼容视觉模型；想预先查看状态、预热或释放可用 `ldp_caption_status` 与 `ldp_caption_service`。

## 客户端配置

### Antigravity（项目内本地插件 `.agents/plugins/latent-forge/`，已随仓库提供）

Antigravity 不读 `.mcp.json`，只读 `~/.gemini/config/mcp_config.json`（全局）与
`plugins/<name>/mcp_config.json`（插件）。要在本项目内启用，用随仓库提供的本地插件
`.agents/plugins/latent-forge/`，它把 server 配置和路径一起收进项目：

```text
.agents/plugins/latent-forge/
├── plugin.json       # 清单
└── mcp_config.json   # server 配置，路径用 ${PLUGIN_ROOT} 相对定位
```

`mcp_config.json` 用 `${PLUGIN_ROOT}` 相对路径指向仓库根，因此绝对路径不进版本控制，
换机器或换 checkout 位置都不需要改（注意 `${PLUGIN_ROOT}` 只在 `args` / `env` / `cwd`
里展开，`command` 必须是字面命令，所以用 `env` 把解释器路径放进 `args`）：

```json
{
  "mcpServers": {
    "ldp": {
      "command": "env",
      "args": ["${PLUGIN_ROOT}/../../../.venv/bin/python", "-m", "ldp.mcp_server"],
      "env": {
        "PYTHONPATH": "${PLUGIN_ROOT}/../../..",
        "LDP_DATA_DIR": "${PLUGIN_ROOT}/../../../data",
        "LATENT_FORGE_DATA_DIR": "${PLUGIN_ROOT}/../../../data/workspace",
        "LDP_STUDIO_URL": "http://127.0.0.1:8000"
      }
    }
  }
}
```

启用后在 **Additional Options (...) > MCP Servers** 里能看到 `latent-forge_ldp`，
工具名为 `ldp_*`（23 个，离线）与 `studio_*`（52 个，需 8000 后端）。

> [!IMPORTANT] `mcpServers` 的键名是**短后缀**，Antigravity 拼上插件目录名作前缀：
> 键 `ldp` + 插件 `latent-forge` → 实际 server 名 `latent-forge_ldp`。键名再写一遍
> `latent-forge` 会拼成 `latent-forge_latent-forge`，用裸名查询匹配不上。

> [!NOTE] 首次加载需要重载窗口让 Antigravity 重新扫描自定义目录。插件默认启用；
> 想临时关掉用 `config.json` 的 `plugins` 映射（键是目录名 `latent-forge`）。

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

首次启动会询问是否信任项目级 server；若客户端工作目录不在项目根目录，请把 `command` 改成绝对路径的 `.venv/bin/python`。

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

### 环境变量

| 变量 | 默认 | 作用 |
|---|---|---|
| `LDP_DATA_DIR` | 项目内 `data/` | 离线采集与数据集根目录（`data/raw/<名>`、`data/dataset/<名>`） |
| `LATENT_FORGE_DATA_DIR` | 项目内 `data/workspace/` | Studio v2 后端 SQLite 工作区、blobs、exports 与训练产物根目录 |
| `LDP_STUDIO_URL` | `http://127.0.0.1:8000` | Studio FastAPI 后端地址；决定 `studio_*` 工具是否注册 |
| `LDP_CAPTION_URL` | `http://127.0.0.1:8765/v1` | 指定外部 OpenAI 兼容打标服务；设为不可达地址时会直接报错，不再拉起本地模型 |
| `COMFYUI_BASE_URL` | `http://127.0.0.1:8188` | 放大用的 ComfyUI 地址 |
| `GOOGLE_API_KEY` / `GOOGLE_CX` / `SERPER_API_KEY` | — | `google` 数据源凭据（无 key 时在 macOS 借用本机 Chrome） |

## 工具参考

### 数据集 scheme 与预设

`ldp_schemes` 返回四种策略：`anime_character`、`real_person`、`style`、`scenery`，决定 caption 省略规则、触发词行为、建议张数和起始 rank；详情见 [dataset-schemes.md](dataset-schemes.md)。`ldp_presets` 返回训练底座预设（分辨率、桶范围与放大目标短边）。

### 离线流水线（不需要 Studio，23 个）

| 工具 | 作用 |
|---|---|
| `ldp_list_datasets` | 列出 `data/` 下的采集与数据集：名称、阶段、张数、打标数、`_norm`/`_hr` 衍生图数、底座与触发词 |
| `ldp_dataset_detail` | 单个数据集逐张明细（打标/衍生图状态、裁剪丢弃数、`job.json`、`dataset_info.json`） |
| `ldp_presets` | 训练底座预设列表与默认参数 |
| `ldp_schemes` | 数据集 scheme（动漫角色 / 真人 / 画风 / 景色）定义 |
| `ldp_caption_status` | 检查打标服务是否可达、模型名、模型目录与 `llama-server`（只读报告，不起服务） |
| `ldp_caption_service` | 本地打标服务开关：`start` / `stop` / `status` |
| `ldp_comfyui_status` | 检查 ComfyUI 连通性与可用 SeedVR2 模型 |
| `ldp_fetch` | 多源并行采集到 `data/raw/<name>`，自动跨源去重与断点续抓 |
| `ldp_caption` | 为 `data/raw/<name>` 生成描述写入 `captions.json`（断点续打，`overwrite` 重跑） |
| `ldp_normalize` | 几何整理：去边框、限长边（不放大）→ `_norm/` |
| `ldp_build` | 组装 kohya 数据集：`0000.<ext>` + `0000.txt`（取 `_hr` > `_norm` > 原图） |
| `ldp_pack` | 生成 `train_network.toml` 与 `preflight.md/json` 自检报告 |
| `ldp_upscale` | 等比放大不足短边的图到 `_hr_src/`（`plan_only=True` 可仅预览计划） |
| `ldp_frames` | 本地视频抽帧（场景切分、黑屏剔除、dhash 去重，`probe_only=True` 出探测条） |
| `ldp_import` | 导入本地图片目录（md5 + dhash 去重，`include_txt=true` 复制同名 `.txt`） |
| `ldp_import_dataset` | 导入已有 kohya 成对目录（`01.jpg` + `01.txt`），立刻落盘为 `data/raw` + `data/dataset` |
| `ldp_flow_convert` | 调用 Chrome 已登录的 Google Flow 项目生成并下载 1K 原图到 `data/raw/<dataset>` |
| `ldp_label` | 逐张审核标注（`framing`/`angle`/`background`/`verdict` 等）写入 `labels.json` |
| `ldp_crop` | 裁掉底部字幕带、`box` 自由裁剪、`aspect="auto"` 或规范比例居中裁剪（支持 `dry_run` 与 `restore`） |
| `ldp_reject` | 将明确列出的文件移入 `_rejected/`，不覆盖同名文件 |
| `ldp_restore` | 从 `_rejected/` 或 `_reserve/` 撤回文件到活动目录 |
| `ldp_contact_sheet` | 生成 12 张/屏联系表（JPG + HTML；`inline=True` 直接返回图像给视觉模型看图） |
| `ldp_curate` | 按构图/角度/背景配额精选到 `target` 张，废图入 `_rejected/`、备选入 `_reserve/` |

### Studio v2 工作区（后端运行时注册，52 个）

#### 连接与工作区总览

| 工具 | 作用 |
|---|---|
| `studio_status` | Studio v2 后端是否可达、`studio_*` 工具是否已注册；未运行时返回启动命令 |
| `studio_workspace_summary` | 读取工作区实时总览：项目标题、侧栏顺序、资产统计、非回收站集合、服务节点与训练队列摘要 |

#### 集合与导出

| 工具 | 作用 |
|---|---|
| `studio_list_collections` | 列出工作区集合（含资产数、I2I 配对数、`triggerWord`、`scheme`、`captionMode`），支持过滤回收站与 `normal`/`t2i`/`i2i`/`i2i_val`/`annotation` 类型 |
| `studio_create_collection` | 创建 `normal` / `t2i` / `i2i` / `i2i_val` / `annotation` 集合；T2I 可传 `asset_ids` 直接从选中素材建集；拒绝已移除的 `t2i_val` |
| `studio_update_collection` | 更新集合名称、父集合、`dataset_type` (`t2i`/`i2i`/`i2i_val`/`annotation`)、`trigger_word`、`scheme`、`caption_mode` 或收藏状态；拒绝更新为 `t2i_val` |
| `studio_delete_collection` | 软删除集合及其子集合（`trashed=1`，资产回到未归类库） |
| `studio_transfer_collection` | 跨集合批量复制（带 SHA-256 去重）或移动全部素材，可选包含子集合 |
| `studio_export_collection` | 按 [AGENTS.md](../AGENTS.md) 规范导出集合 ZIP + sidecar `.manifest.json`（T2I 扁平导出；I2I 导出 `start/` + `end/`） |

#### 资产管理与批量处理

| 工具 | 作用 |
|---|---|
| `studio_list_assets` | 分页查询与筛选工作区资产（按集合、未打标、未放大、收藏、回收站过滤） |
| `studio_upload_assets` | 上传本机图片或视频文件到工作区（可选直接归入指定集合） |
| `studio_update_asset` | 修改单个资产的 `title`、`caption`、`favorite` 或所属集合 |
| `studio_move_assets` | 批量移动（`mode="move"`）或复制（`mode="copy"`）资产到目标集合 |
| `studio_trash_assets` | 批量移入回收站（`restore=False`）或从回收站恢复（`restore=True`） |
| `studio_crop_asset` | 对单个资产执行百分比裁切（`action="crop"`）、跳过裁切（`"skip"`）或还原裁切前原图（`"restore"`） |
| `studio_ops_upscale` | 批量高清放大（优先 ComfyUI SeedVR2，支持 `allow_local_fallback=True`；可按 `asset_ids` 或 `collection_id` 指定） |
| `studio_ops_caption` | 批量 AI 打标（支持 `long` / `short` / `tags`；可按 `asset_ids` 或 `collection_id` 指定） |
| `studio_ops_auto_crop` | 按最接近的标准训练比例自动居中裁切一批图片 |

#### 隐私部位检测

检测是异步的：`studio_privacy_detect` 立刻返回 `job_id`，之后必须反复调用
`studio_privacy_job_status` 轮询，直到 `status` 变成 `completed` / `partial` /
`canceled` / `failed`；审核检测结果后再用 `studio_privacy_save_annotations` 写入标注数据集。

| 工具 | 作用 |
|---|---|
| `studio_privacy_models` | 查看隐私检测模型缓存状态：已下载/已校验的 seg 与 bbox 模型、当前生效模型、缓存目录与推理设备 |
| `studio_privacy_detect` | 按 `asset_ids` 或 `collection_id`（可含子集合）发起检测任务，可选 `confidence` 阈值与 `device`；异步返回 `job` |
| `studio_privacy_job_status` | 查询任务状态与逐图 `detections`；`include_items=False` 省略待检清单以减小返回体积 |
| `studio_privacy_list_jobs` | 列出最近的检测任务摘要（不含逐图结果） |
| `studio_privacy_save_annotations` | 把审核后的标注（`bbox` 归一化 `x/y/w/h` 或 `seg` 归一化 `points`）保存到新建（`name`）或已有（`dataset_id`）标注数据集 |

#### 遮一下（Mask Desk）

本地打码工作台：打开会话后按**预览像素坐标**叠加马赛克 / 高斯模糊 / 心形贴纸 / 直线条带，
可返回 PNG 预览供视觉核对；导出始终上传为新资产，不覆盖原图或来源集合。
界面入口是左侧栏「遮一下」，也支持右键素材 / 集合直接打开。

| 工具 | 作用 |
|---|---|
| `studio_mask_desk_collections` | 列出当前工作区可用于只读导入的未回收非标注集合（路径、图片数） |
| `studio_mask_desk_open_collection` | 只读打开集合并创建打码会话（`collection_id`、`max_dimension`、`max_images`、`inline`）；返回每个会话的 `sessionId`、`original` 与 `preview` 尺寸 |
| `studio_mask_desk_open_asset` | 只读打开单张工作区素材创建会话（`variant` 取 `current` / `orig`） |
| `studio_mask_desk_open_image` | 打开本地图片路径创建会话 |
| `studio_mask_desk_apply_masks` | 向会话叠加或替换（`replace=True`）打码区域；每项含 `mode`、`shape`、`x/y/width/height`（或 `points`）、`pixelSize`/`blurRadius`/`color`；`inline=True` 返回预览图 |
| `studio_mask_desk_preview` | 生成当前会话预览；默认 `inline=True` 返回 PNG image content |
| `studio_mask_desk_export_workspace` | 导回工作区：单会话可传 `target_collection_id` 到已有集合；否则在 `parent_id`/`parent_path` 下新建集合（`dataset_type` 取 `normal`/`t2i`，`format` 取 `png`/`jpeg`）。`operation_id` 幂等重试、`force_new=True` 另建新集合；返回 `uploaded` / `failed` / `collection` / `complete` |
| `studio_mask_desk_export_image` | 把会话渲染成原图像素尺寸的本地文件（默认拒绝覆盖来源文件） |
| `studio_mask_desk_close` | 关闭会话并释放内存中的图像与区域 |

区域坐标一律是预览像素坐标（左上角原点）。`mosaic` 参数为 `pixelSize`（2..512），
`blur` 为 `blurRadius`（0.5..512），`bar` / `heart` 为 hex `color`；`heart` 固定 `rect`。
完整区域格式、导出幂等语义与前端行为见 [docs/mask-desk.md](mask-desk.md)。

#### I2I 图像配对工作台

| 工具 | 作用 |
|---|---|
| `studio_pairing_list` | 列出全部 I2I 配对项目及其 Start/End 池与已配对数量 |
| `studio_pairing_state` | 读取指定 I2I 集合的 `startPool`、`endPool`（含已配对可复用的 End）、已配对 `pairs` 与 `endPairCounts` |
| `studio_pairing_add_pool` | 向 `start` 或 `end` 池装入素材（三选一：`source_collection_id` / `asset_ids` / `files`） |
| `studio_pairing_remove_pool` | 从 `start` 或 `end` 池移出未配对素材 |
| `studio_pairing_create_pair` | 将一张 Start 图与一张 End 图配对（Start 集合内唯一，End 可被多个 Start 复用；自动校验 2% 长宽比容差），并可选写入编辑指令 |
| `studio_pairing_update_pair` | 修改已有 I2I 配对的编辑指令（`instruction`） |
| `studio_pairing_delete_pair` | 解除一条 I2I 配对；其他共享同一 End 的配对与 End 池记录保持不变 |
| `studio_i2i_caption_pairs` | 按 agent 提供的编辑指令批量写入 I2I 配对的 `instruction`（`dict[pairId->instruction]` 或 `list[{pairId, instruction}]`，不依赖打标模型；支持 `pair_ids` 子集与 `only_uncaptioned`） |

#### 服务节点与训练队列

| 工具 | 作用 |
|---|---|
| `studio_servers_list` | 列出 Fizgig / Modal / ComfyUI / Caption 节点实例，可选按 `kind` 过滤并附带 GPU 规格目录 |
| `studio_server_create` | 添加服务节点并立即探测连通性（返回中仅保留令牌是否已配置的布尔值） |
| `studio_server_update` | 更新服务节点的 URL、GPU、模型名、空闲自动停止或认证凭据 |
| `studio_server_test` | 实时探测指定服务节点的连通性与延迟 |
| `studio_server_select` | 将指定节点切换为该类型的当前激活实例 |
| `studio_server_power` | 唤醒或停止节点；唤醒离线 Modal GPU 节点会产生按分钟计费，必须传 `confirm_spend=true` |
| `studio_server_delete` | 删除指定服务节点 |
| `studio_train_queue` | 查看全局训练队列中所有任务的状态、阶段、进度与采样图 |
| `studio_train_job` | 读取指定任务（`job_id`）或某数据集最新任务的完整参数与状态，用于复刻配置 |
| `studio_train_save_template` | 将当前/指定训练任务的完整参数保存为全局训练模板（`job_id` 留空取队列最新任务，也支持 `dataset_name`） |
| `studio_train_enqueue` | 打包集合（自动校验 T2I/I2I）并推入训练队列；支持完整训练参数、`template_job_id` 复用历史任务参数、`sample_enabled=false` 强制关闭采样 |
| `studio_train_continue` | 为已有训练任务追加 `extra_epochs` 继续训练 |
| `studio_train_resume` | 从原训练机最新保存的 state 继续完成中断任务到原定 `epochs`，不追加轮数 |
| `studio_train_control` | 控制队列任务：`action="stop"`（停止）/ `"retry"`（重新入队）/ `"delete"`（删除） |
`dataset_type="t2i_val"` 已移除：创建、更新和按该类型过滤都会被拒绝；未过滤的
`studio_list_collections` 仍会返回旧记录，但训练流程不会把它当作 T2I 验证集。
T2I 采样直接使用 `sample_prompts`（每行一条，留空按训练集打标自动采样），无需图像验证集；
I2I 才通过 `val_collection_id` 关联 `i2i_val` 集合及其逐图编辑指令。
使用 `studio_train_enqueue(template_job_id=...)` 复刻历史任务时，`epochs` 优先取模板任务的实际完成
epoch（产物文件 `_eN` 或 `currentEpoch`），不会直接照抄未完成任务记录里的配置目标 `epochs`；
`studio_train_job` 返回的 `summary` 会同时给出 `configuredEpochs` / `actualEpochs` / `warning`，
需要覆盖数值时显式传 `epochs`。

#### 离线资产导入工作区桥接

| 工具 | 作用 |
|---|---|
| `studio_import_scan` | 只读扫描 `data/raw`、`data/dataset`、`train_queue.sqlite3` 与旧服务器配置 |
| `studio_import_execute` | 将离线 `ldp_*` 产出的采集/数据集、本机目录或历史训练/节点导入 Studio v2 SQLite 工作区 |

## 典型工作流

**1) 离线采集 → 导入 Studio v2 工作区**

```text
ldp_fetch → ldp_caption → ldp_normalize → ldp_build
  → studio_import_scan → studio_import_execute
```

先通过 `ldp_*` 完成批量抓取与本地预处理，再通过 `studio_import_execute` 选择性导入 SQLite 工作区，在前端画廊与集合树中继续裁切、放大和组织。

**2) Web 工作区 I2I 配对与训练**

```text
studio_create_collection(name="style_edit_v1", dataset_type="i2i")
  → studio_pairing_add_pool(side="start", ...) / studio_pairing_add_pool(side="end", ...)
  → studio_pairing_create_pair(collection_id=..., start_asset_id=..., end_asset_id=..., instruction=...)
  → studio_ops_caption / studio_ops_upscale
  → studio_export_collection(collection_id=...)   # 产出 start/0000.png + end/0000.png + end/0000.txt
  → studio_train_enqueue(dataset_id=..., train_mode="auto")
```

**3) 工作区图片遮一下打码**

```text
studio_mask_desk_collections → studio_mask_desk_open_asset(asset_id=..., inline=True)
  → studio_mask_desk_apply_masks(session_id=..., regions=[{mode:"mosaic", shape:"rect", x:..., y:..., width:..., height:..., pixelSize: 12}], inline=True)
  → studio_mask_desk_preview(session_id=...)   # 视觉核对预览
  → studio_mask_desk_export_workspace(session_id=..., collection_name="redacted_set", dataset_type="normal", operation_id="run-1")
  → studio_mask_desk_close(session_id=...)
```

多张图可先 `studio_mask_desk_open_collection` 一次创建多个会话，再对返回的 `sessionIds`
批量 `studio_mask_desk_export_workspace`。同一 `operation_id` 重试会复用已创建集合并只补传失败项；
始终生成新资产，来源资产与来源集合保持不变。

**4) Modal 费用门禁**

- 唤醒离线 Modal GPU 节点前必须先向用户说明 GPU 费用并征得同意，然后调用 `studio_server_power(..., confirm_spend=true)`。
- 训练入队后直接按正式参数执行。
- 重置整个工作区与永久清空回收站仅在浏览器界面操作，MCP 故意不暴露这两类破坏性工具。
