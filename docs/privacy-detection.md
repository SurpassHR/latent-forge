# 隐私部位检测后端

Latent Forge 提供批量图像隐私部位检测 API 与 Studio 页面：分割模型优先输出 polygon，模型不支持实例分割或没有分割结果时回退到 bbox 模型。模型由本机缓存目录中的注册表管理，支持在 Studio「检测模型 → 管理模型」弹窗中列出、按 URL 下载、激活/停用、删除与重新下载；未显式激活时继续兼容内置 bbox 与 seg 缓存扫描。本功能不包含插件注册系统。

## 快速开始

推理依赖是可选的，并且只在真正加载模型时懒加载。没有安装推理依赖时，FastAPI 仍可正常启动，检测任务会返回可读错误。

```bash
.venv/bin/pip install "ultralytics>=8.3"   # 会自动安装 torch 与推理运行时
```

默认缓存路径是仓库下的 `models/privacy_detection/`（已被 `.gitignore` 的 `/models` 忽略）。权重不会进入 `data/` 归档，也不会提交到 git。

预下载并校验 bbox 回退权重（固定 Hugging Face commit，可重复执行）：

```bash
curl -X POST http://127.0.0.1:8000/api/privacy-detection/models/download
```

查看本地模型清单（包含内置 bbox 预置项、已下载模型、校验状态与激活状态）：

```bash
curl http://127.0.0.1:8000/api/privacy-detection/models
```

按 URL 下载、激活或删除模型（`url` 只允许 `http://` / `https://`）：

```bash
curl -X POST http://127.0.0.1:8000/api/privacy-detection/models/download \
  -H 'Content-Type: application/json' \
  -d '{"name": "my-seg", "kind": "seg", "url": "https://example.com/my-seg.pt", "sha256": "<64位十六进制>"}'

curl -X PATCH http://127.0.0.1:8000/api/privacy-detection/models/seg_my-seg \
  -H 'Content-Type: application/json' -d '{"active": true}'

curl -X DELETE http://127.0.0.1:8000/api/privacy-detection/models/seg_my-seg
```

## Studio 模型管理界面

隐私检测页「检测模型」卡片右上角的「管理模型」会打开模型管理弹窗；弹窗独立加载并刷新模型清单，不阻塞页面已有的检测任务、结果与模型状态卡片。弹窗内展示：

- 当前生效摘要：优先使用的 seg 模型（显式激活或缓存扫描）与 bbox 回退模型（显式激活或默认内置 bbox），以及是否存在缺失。
- 本地模型清单：内置预置项与自定义本地模型，逐项显示名称、类型（`seg` / `bbox`）、来源链接、文件大小、SHA-256、校验状态、激活状态、当前生效状态和缺失状态；来源链接来自后端脱敏后的 URL。
- 按链接下载表单：名称、URL、类型（`seg` / `bbox`）与可选 SHA-256。提交后调用 `POST /api/privacy-detection/models/download`，显示下载中、成功、已存在（相同来源校验通过跳过或 409 冲突）、URL 非法（400）、校验失败（422）和网络/服务失败（503）等可读状态；失败后保留表单内容，可直接修改重试。下载成功或删除后自动刷新清单，并同步更新页面上的模型摘要。
- 激活控制：`seg` 模型可激活/停用（激活一个会自动停用其他 seg）；`bbox` 模型可逐个设为回退或停用，全部停用时回退到内置 bbox。激活状态由后端注册表持久化，刷新页面后保持一致。
- 删除与重新下载：每个本地模型都有删除按钮，点击后需在行内明确确认；若模型正被活跃检测任务使用，展示后端 409 的可读提示（含任务 id）且不删除文件。缺失或校验失败的内置预置项（以及有来源 URL 的自定义模型）提供「重新下载」入口；下载、删除、激活期间禁用重复提交。

页面与弹窗不会记录提交的 URL、URL 中的凭据或模型内容到日志；错误文本只使用后端脱敏后的信息并移除本机绝对路径。

也可以用环境变量或请求参数指定设备后创建检测任务：

```bash
curl -X POST http://127.0.0.1:8000/api/privacy-detection/jobs \
  -H 'Content-Type: application/json' \
  -d '{"files": ["/abs/path/a.png", "/abs/path/b.jpg"], "confidence": 0.25}'
```

任务在后台线程运行，创建请求会立即返回 `job`。用 `GET /api/privacy-detection/jobs/{job_id}` 查询进度与逐图结果，用 `POST /api/privacy-detection/jobs/{job_id}/cancel` 请求取消。

## 模型策略

### 1. 分割模型优先（`kind=seg`）

只要存在可用的分割权重，任务会优先加载它，优先级如下：

- 注册表中显式激活的 `seg` 模型（`active: true`，同一时间只保留一个激活的 seg 模型）。
- 未显式激活（或激活模型不可用）时，环境变量 `LATENT_FORGE_PRIVACY_SEG_MODEL=/abs/path/your-seg.pt`。
- 否则扫描缓存目录 `models/privacy_detection/seg/`：依次查找 `privacy-seg.pt`、`seg.pt`，再取按文件名排序的第一个 `*.pt`。

权重必须是 Ultralytics YOLO 实例分割模型（加载后 `model.task == "segment"`）。推理时优先使用模型输出的 `masks.xy` 多边形；如果只有 `masks.data`，后端会用纯 NumPy 轮廓追踪把二值 mask 转成 polygon，再做 RDP 简化。每个实例输出一个最大的外轮廓 polygon，坐标为归一化 `[0, 1]`。

如果权重是普通检测模型（`task=detect`），加载阶段会识别为不支持实例分割，并自动回退到 bbox 模型。

### 2. bbox 回退（`kind=bbox`）

回退模型的选择规则：

- 注册表中存在显式激活的 `bbox` 模型时，只运行这些激活模型（可同时激活多个，结果合并）。
- 没有任何显式激活的 bbox 模型时，继续使用下面两个内置 bbox 模型（兼容旧行为）。

内置 bbox 模型固定到 Hugging Face commit `e07b01219ff1807e1885015f439d788b038f49bd`，并作为可管理的预置条目出现在模型清单中；删除后仍保留预置项，可通过 `POST /api/privacy-detection/models/{id}/download` 或空 body 的 `POST /api/privacy-detection/models/download` 从原固定 URL 重新下载：

| 模型 | 仓库路径 | 下载 URL（`/resolve/`） | 大小 | SHA-256 |
|---|---|---|---|---|
| vagina | `bbox/vagina-v2.6.pt` | `https://huggingface.co/ashllay/YOLO_Models/resolve/e07b01219ff1807e1885015f439d788b038f49bd/bbox/vagina-v2.6.pt` | 22,491,694 | `a86b183e49cc9b1facc18d43cea6d44cf9c0cff0b83e9a6f80e593b454e940e3` |
| penis | `bbox/penis.pt` | `https://huggingface.co/ashllay/YOLO_Models/resolve/e07b01219ff1807e1885015f439d788b038f49bd/bbox/penis.pt` | 6,252,014 | `70298e4304075fdca36cdb8860540f62694a000019da64ef31e6f78983d175b9` |

以下情况会回退到 bbox（逐图判断，不阻塞整批）：

- 没有配置分割权重，缓存中也没有分割权重；
- 分割权重不支持实例分割或加载失败；
- 分割模型推理失败；
- 分割模型对当前图片没有返回任何 polygon（包括空结果或只有 box）。

多个 bbox 模型会依次运行，结果合并；每个检测输出归一化 bbox（`x/y/width/height`）。

## 模型缓存与下载

### 缓存位置

- 默认根目录：`<repo>/models/privacy_detection/`
- 覆盖方式：`LATENT_FORGE_PRIVACY_MODEL_DIR=/abs/cache/dir`
- 分割权重目录：`<cache>/seg/`
- bbox 权重目录：`<cache>/bbox/`
  - `<cache>/bbox/vagina-v2.6.pt`
  - `<cache>/bbox/penis.pt`
- 模型注册表：`<cache>/models.json`（原子写入、权限 `0600`）

注册表记录每个模型的 `id`、`name`、`kind`（`seg` / `bbox`）、`filename`、`sourceUrl`、`sha256`、`size`、`downloadedAt`、`verified`、`active`、`builtin` 等元数据。模型文件只会写入 `<cache>/seg/` 或 `<cache>/bbox/`，不会写入仓库其他目录、`data/` 或 `artifacts/`；测试也不下载权重。

### 支持的文件格式与类型

- 只接受 Ultralytics YOLO 权重 `.pt`（下载接口固定以 `.pt` 保存）。
- `kind=seg`：实例分割模型，加载后要求 `task == "segment"`；普通检测模型会被识别为不支持分割并回退到 bbox。
- `kind=bbox`：目标检测模型，输出归一化 bbox。
- 模型 `name` 只允许 ASCII 字母、数字、点、下划线和连字符（以字母或数字开头，最长 64 字符）；模型 id 形如 `seg_<slug>` / `bbox_<slug>`，内置条目为 `bbox_vagina`、`bbox_penis`。

### 下载与校验

- 内置 bbox 使用固定 commit 的 `/resolve/<commit>/...` URL，不跟随分支最新版本。
- 按 URL 下载只允许 `http://` / `https://`，拒绝 `file://`、`ftp://`、`data:` 等协议；拒绝 URL 路径中的 `..` / 编码路径穿越；模型名、id、文件名均校验为单层 ASCII 安全名称，不能包含 `/`、`\`、`..` 或控制字符。
- 先写入同目录的唯一 `.part` 文件，流式写入并计算大小与 SHA-256；默认大小上限 4 GiB、连接/读取超时 10s/60s、总时长上限 30 分钟。全部校验通过后再 `os.replace()` 原子重命名到目标路径。
- 校验失败、网络错误、超时或取消时只清理 `.part`，不会留下半个模型文件；已有损坏缓存可通过重新下载修复。
- 默认不覆盖已有同名模型：相同来源 URL 且文件校验通过时幂等返回 `downloaded: false`；不同来源的同名模型或目标路径上的孤儿文件返回 `409`。文件缺失时可用同一 URL 重新下载（包括删除后的内置预置项）；只有显式传入 `replace: true`（兼容 `overwrite: true`）才允许原子替换已有文件（内置模型已有文件时不可通过 `replace` 覆盖）。
- 下载与删除均幂等可恢复：失败后重试不会残留半文件或错误注册项；已删除的模型重复删除返回 `deleted: false`。
- 并发下载同一模型时按目标路径加锁，避免重复写入。
- 不记录下载 URL 日志；错误信息与 API 响应中的 URL 会隐藏 userinfo 和常见敏感 query 参数（如 `token`、`access_key`、`signature`）。原始 URL 仅保存在权限 `0600` 的本地注册表中，用于后续重新下载。

### 自动下载

环境变量 `LATENT_FORGE_PRIVACY_AUTO_DOWNLOAD` 默认开启（`1`）。任务工作线程在准备阶段自动下载缺失的 bbox 权重，不占用 FastAPI 请求线程。

设置为 `0` 时不会自动联网：

- 没有可用分割权重且 bbox 缓存不完整时，创建任务立即返回 HTTP 503，并在 `detail` 中列出缺失文件、缓存路径和下载方式；
- 已有分割权重时仍可离线运行；bbox 回退不完整会写入 `model.warnings`。

无论自动下载是否开启，下载失败都只会让当前任务进入 `failed` 状态并记录可读错误，不会让服务崩溃。

## 设备选择

- 环境变量：`LATENT_FORGE_PRIVACY_DEVICE`，默认 `auto`。
- 请求字段：`device`，例如 `"auto"`、`"cpu"`、`"mps"`、`"cuda"`、`"cuda:0"`。
- `auto` 的解析顺序：`torch.cuda.is_available()` → `cuda:0`；`torch.backends.mps.is_available()` → `mps`；否则 `cpu`。
- 显式指定 `cuda:N` 时直接交给 Ultralytics；设备不可用或依赖缺失会作为任务失败/模型错误返回可读信息。

## API

### 创建任务

`POST /api/privacy-detection/jobs`

```json
{
  "assetIds": ["asset-id-1"],
  "collectionIds": ["col-id-1"],
  "files": ["/abs/path/image.png"],
  "confidence": 0.25,
  "device": "auto",
  "includeSubcollections": true
}
```

- `assetIds`：素材库中的图片素材；不存在、已回收或非图片会作为逐图错误记录，不阻塞整批。
- `collectionIds`：集合内的图片；默认递归包含未回收子集合，`includeSubcollections: false` 可关闭。集合不存在返回 400。
- `files`：本机文件路径列表；不存在或不是文件会作为逐图错误记录。
- 三类来源会按素材 id / 路径去重；全部为空时返回 400。
- `confidence` 默认 `0.25`，也可用 `LATENT_FORGE_PRIVACY_CONFIDENCE` 设置；范围 `[0, 1]`。
- 创建成功后返回 `{"job": {...}}`，`status` 初始为 `queued`。

### 查询、列表与取消

- `GET /api/privacy-detection/jobs/{job_id}`：返回完整任务（包含 `items` 与 `results`）；不存在返回 404。
- `GET /api/privacy-detection/jobs?limit=50`：返回最近任务摘要（不含 `results`，附带 `resultCount` 与 `lastResult`）。
- `POST /api/privacy-detection/jobs/{job_id}/cancel`：请求协作式取消；立即返回 `canceling` 或已结束状态。任务在下一张图片/下载块边界停止并进入 `canceled`。

### 保存到标注数据集

`POST /api/privacy-detection/save` 与 `POST /api/privacy-detection/jobs/{job_id}/save` 将人工复核结果保存为新建或已有标注数据集：

```json
{
  "name": "privacy_review_20261220",
  "sourceCollectionId": "col-id-1",
  "model": "privacy-detector-v1",
  "jobId": "pd_...",
  "assetIds": ["asset-id-1", "asset-id-2"],
  "detections": [
    {
      "assetId": "asset-id-2",
      "label": "face",
      "geometry": {"kind": "bbox", "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4},
      "confidence": 0.93,
      "reviewed": true
    }
  ]
}
```

- `assetIds` 显式列出要加入数据集的源图片；即使 `detections` 为空，只要 `assetIds` 非空也可以保存。这样无检测、检测结果为空或用户删除全部误检的图片仍可保留为数据集成员。
- 每张源图必须存在、未回收、类型为 `image`，且源文件可读；非法或缺失项返回 `400`，不会复制或改写源图。
- 新建（提供 `name`）与追加（提供 `datasetId`）都按 `assetIds` 与 `detections` 中的 `assetId` 去重；已有源图链接幂等跳过，不重复创建链接，名称冲突返回 `409` 且不覆盖。
- 响应包含 `addedAssets`、`addedAnnotations`、`totalAssets`、`totalAnnotations`、`dataset` 与 `target`。零标注图片会出现在数据集详情与编辑器中，可打开后手动新增标注。
- 带标注保存继续接受 `detections`（以及兼容字段 `annotations`），`bbox` 的 `width/height` 会归一化为 `w/h`。

### 模型状态与下载

- `GET /api/privacy-detection/models`：返回本地模型清单与状态。
  - `models[]`：所有本地/内置模型，包含 `id`、`name`、`kind`、`filename`、`path`、`sourceUrl`、`sha256`、`size`、`actualSize`、`downloadedAt`、`exists`、`verified`、`available`、`active`、`effective`、`builtin`、`error`、`version`。
  - 兼容字段：`seg`（`configured`、`source`、`path`、`available`、`version` 等）、`bbox`（当前生效的 bbox 模型摘要，保留 `name`、`label`、`url`、`repoId`、`revision`、`repoPath`、`sha256`、`size`、`available`、`error`、`version`）、`cacheDir`、`segDir`、`bboxDir`、`registryPath`、`device`、`autoDownload`、`dependencies`。
  - `active`：`{"seg": <id|null>, "bbox": [<id>...]}`。
- `POST /api/privacy-detection/models/download`：
  - 无 body（或 body 不含 `name`/`url`/`kind`）：兼容旧接口，幂等下载并校验两个内置 bbox 回退权重。
  - 带 JSON body：`{"name": "...", "url": "https://...", "kind": "seg|bbox", "sha256": "<可选64位hex>", "replace": false}`（`overwrite` 为 `replace` 的兼容别名）；成功返回 `{"ok": true, "downloaded": true, "model": {...}, "models": [...], "cacheDir": "..."}`，相同来源已校验通过时 `downloaded` 为 `false`。
  - 状态码：非法名称/URL/类型/SHA 格式返回 `400`；同名冲突或内置模型替换返回 `409`；大小/SHA/Content-Length 校验失败返回 `422`；网络/超时/写入失败返回 `503`。
- `PATCH /api/privacy-detection/models/{id}`：body `{"active": true|false}`。激活 seg 会自动停用其他 seg；bbox 可同时激活多个；激活不存在的模型返回 `404`，激活文件缺失或校验失败的模型返回 `409`。停用全部 bbox 后自动回退到内置 bbox。
- `POST /api/privacy-detection/models/{id}/download`：按注册表记录（内置模型用固定 URL）重新下载并校验；文件已通过校验时幂等返回 `downloaded: false`；损坏或缺失时修复。
- `DELETE /api/privacy-detection/models/{id}`：只删除 `<cache>/<kind>/<filename>` 内对应文件与注册表条目；拒绝路径穿越、符号链接越界或模型目录外文件（`400`）。若有活跃检测任务（`queued` / `running` / `canceling`）正在使用或准备使用该模型，返回 `409` 并给出任务 id，不会破坏运行中任务；删除后 seg 回退到环境变量/缓存扫描，bbox 回退到内置模型。未知 id 返回 `404`，已删除 id 重复删除返回 `200` 且 `deleted: false`。

### 任务状态

| 状态 | 含义 |
|---|---|
| `queued` | 已创建，等待工作线程 |
| `running` | 正在准备模型或逐图检测 |
| `canceling` | 已收到取消请求，等待当前步骤收尾 |
| `completed` | 全部图片处理完成，无逐图错误 |
| `partial` | 批次完成，但部分图片失败（损坏图、缺失文件、推理错误等） |
| `failed` | 没有可用模型或准备阶段失败，`error` 为可读原因 |
| `canceled` | 用户取消；`processed` 保留已完成数量 |
| `interrupted` | 服务重启时任务仍处于活动状态，启动时明确标记中断 |

进度字段：`total`、`processed`、`completed`、`failed`、`progress`（0–1）、`percent`（0–100）、`current`（当前图片序号与来源）。

### 逐图结果

每个结果包含：

```json
{
  "index": 0,
  "source": {"kind": "file", "path": "/abs/path/a.png"},
  "status": "ok",
  "detections": [
    {
      "label": "vagina",
      "confidence": 0.92,
      "kind": "seg",
      "geometry": {
        "kind": "seg",
        "points": [[0.1, 0.2], [0.4, 0.2], [0.4, 0.6], [0.1, 0.6]]
      },
      "bbox": {"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.4},
      "model": "local:privacy-seg.pt@<sha256前12位>"
    }
  ],
  "error": null,
  "width": 100,
  "height": 50,
  "durationMs": 42,
  "engine": "seg",
  "fallbackReason": ""
}
```

- `status`：`ok`（有检测）、`empty`（模型正常但没有检测）、`error`（损坏图、缺失文件或推理失败）。
- `geometry.kind` 与顶层 `kind` 一致：`seg` 使用归一化 polygon 点数组；`bbox` 使用归一化 `x/y/width/height`。
- `bbox` 字段始终存在，方便裁剪；分割结果使用 polygon 的外接矩形。
- `model` 是模型版本字符串：bbox 为 `<repo>@<commit>#<path>@<sha256前12位>`，分割为 `local:<文件名>@<sha256前12位>`。
- `engine` 是实际产出检测的引擎（`seg` 或 `bbox`）；`fallbackReason` 记录回退原因。

### SSE 事件

任务复用现有 `/api/events` SSE 总线：

- `privacy_detection.progress`：`{"job": <任务摘要>}`，在准备、每张图片完成和结束状态变化时发布。
- `privacy_detection.result`：`{"jobId": "...", "result": <逐图结果>}`，每张图片完成后发布。

## 持久化与重启

任务快照以 JSON 原子写入：

```text
<data_dir>/privacy_detection/jobs/<job_id>.json
```

默认 `<data_dir>` 是 `data/workspace`（由 `LATENT_FORGE_DATA_DIR` 覆盖）。文件权限为 `0600`，目录权限为 `0700`。这里只保存任务状态、来源路径与检测结果，不保存模型权重，也不是数据集归档。

服务启动时 `sync_jobs_on_startup()` 会加载持久化任务；任何仍处于 `queued` / `running` / `canceling` 的任务会被明确标记为 `interrupted`，附带可读错误 `服务重启，检测任务已中断；请重新创建任务`，不会假装仍在运行。

## 测试

```bash
.venv/bin/python -m pytest tests/test_privacy_detection.py tests/test_privacy_detection_models.py tests/test_privacy_detection_empty_save.py -q
```

测试使用 fake backend、临时模型目录与本地 mock HTTP，不联网，覆盖：

- 分割模型优先（mask → polygon，bbox 模型不被调用）；
- 分割模型不支持实例分割或没有 polygon 时回退 bbox；
- 模型缺失返回可读 503、模型状态接口与依赖状态；
- 空结果、损坏图片、缺失文件不阻塞整批；
- 素材/集合/文件来源解析与去重；
- 取消任务、进度与 SSE 事件；
- 重启后活动任务标记为 `interrupted`；
- 模型下载的固定 commit、SHA-256 校验、`.part` 清理、幂等与损坏缓存恢复。
- 模型注册表清单、内置预置条目与兼容摘要字段；
- URL 下载流式 `.part`、大小/Content-Length/超时/SHA 校验、失败清理与可恢复重试；
- `file://`、非法协议、路径穿越、非法名称/id/SHA 拒绝，URL 凭据与令牌脱敏；
- 重复下载不覆盖、显式 `replace`、孤儿文件拒绝；
- 删除文件与注册表条目、内置模型删除后按固定 URL 重新下载、重复删除幂等；
- 活跃检测任务使用模型时删除返回 409（seg 与 bbox）；
- 激活 seg 优先、bbox 激活与回退内置模型、检测计划与真实任务执行。
- 零标注图片新建/追加、已有链接幂等、源图回收/缺失/非图片校验、手动补标与空检测批量保存。

真实权重推理不依赖测试环境，也不会在测试中联网下载。

## 已知限制

- 不实现插件框架或插件注册系统；模型选择为「激活 seg 优先 + bbox 回退」，未激活时兼容内置 bbox 与 seg 缓存扫描。
- 标注数据集只保存源图链接与标注文件，不复制源图。
- 分割权重需由用户提供或按 URL 下载；仓库只固定内置 bbox 回退权重的下载版本。
- 每个 mask 实例只输出最大的外轮廓 polygon；不处理孔洞或多个分离区域。
- 当前只支持图片文件，不处理视频、PDF 或压缩包。
