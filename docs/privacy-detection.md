# 隐私部位检测后端

Latent Forge 提供批量图像隐私部位检测 API：分割模型优先输出 polygon，模型不支持实例分割或没有分割结果时回退到两个固定的 bbox 模型。本功能只包含后端检测与后台任务，不包含前端页面、标注数据集持久化或插件注册系统。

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

也可以用环境变量或请求参数指定设备后创建检测任务：

```bash
curl -X POST http://127.0.0.1:8000/api/privacy-detection/jobs \
  -H 'Content-Type: application/json' \
  -d '{"files": ["/abs/path/a.png", "/abs/path/b.jpg"], "confidence": 0.25}'
```

任务在后台线程运行，创建请求会立即返回 `job`。用 `GET /api/privacy-detection/jobs/{job_id}` 查询进度与逐图结果，用 `POST /api/privacy-detection/jobs/{job_id}/cancel` 请求取消。

## 模型策略

### 1. 分割模型优先（`kind=seg`）

只要配置或本地缓存中存在实例分割权重，任务会优先加载它：

- 环境变量 `LATENT_FORGE_PRIVACY_SEG_MODEL=/abs/path/your-seg.pt` 指定权重文件（优先级最高）。
- 否则扫描缓存目录 `models/privacy_detection/seg/`：依次查找 `privacy-seg.pt`、`seg.pt`，再取按文件名排序的第一个 `*.pt`。

权重必须是 Ultralytics YOLO 实例分割模型（加载后 `model.task == "segment"`）。推理时优先使用模型输出的 `masks.xy` 多边形；如果只有 `masks.data`，后端会用纯 NumPy 轮廓追踪把二值 mask 转成 polygon，再做 RDP 简化。每个实例输出一个最大的外轮廓 polygon，坐标为归一化 `[0, 1]`。

如果权重是普通检测模型（`task=detect`），加载阶段会识别为不支持实例分割，并自动回退到 bbox 模型。

### 2. bbox 回退（`kind=bbox`）

回退使用以下两个模型，固定到 Hugging Face commit `e07b01219ff1807e1885015f439d788b038f49bd`：

| 模型 | 仓库路径 | 下载 URL（`/resolve/`） | 大小 | SHA-256 |
|---|---|---|---|---|
| vagina | `bbox/vagina-v2.6.pt` | `https://huggingface.co/ashllay/YOLO_Models/resolve/e07b01219ff1807e1885015f439d788b038f49bd/bbox/vagina-v2.6.pt` | 22,491,694 | `a86b183e49cc9b1facc18d43cea6d44cf9c0cff0b83e9a6f80e593b454e940e3` |
| penis | `bbox/penis.pt` | `https://huggingface.co/ashllay/YOLO_Models/resolve/e07b01219ff1807e1885015f439d788b038f49bd/bbox/penis.pt` | 6,252,014 | `70298e4304075fdca36cdb8860540f62694a000019da64ef31e6f78983d175b9` |

以下情况会回退到 bbox（逐图判断，不阻塞整批）：

- 没有配置分割权重，缓存中也没有分割权重；
- 分割权重不支持实例分割或加载失败；
- 分割模型推理失败；
- 分割模型对当前图片没有返回任何 polygon（包括空结果或只有 box）。

两个 bbox 模型会依次运行，结果合并；每个检测输出归一化 bbox（`x/y/width/height`）。

## 模型缓存与下载

### 缓存位置

- 默认根目录：`<repo>/models/privacy_detection/`
- 覆盖方式：`LATENT_FORGE_PRIVACY_MODEL_DIR=/abs/cache/dir`
- 分割权重目录：`<cache>/seg/`
- bbox 权重目录：`<cache>/bbox/`
  - `<cache>/bbox/vagina-v2.6.pt`
  - `<cache>/bbox/penis.pt`

模型文件不会写入 `data/`、`artifacts/` 或仓库；测试也不下载权重。

### 下载与校验

- 使用固定 commit 的 `/resolve/<commit>/...` URL，不跟随分支最新版本。
- 先写入同目录的唯一 `.part` 文件，流式计算大小与 SHA-256；全部匹配后再 `os.replace()` 原子替换到目标路径。
- 校验失败、网络错误或取消时只清理 `.part`，不会留下半个模型文件；已有损坏缓存会在下一次成功下载后被原子替换。
- 下载是幂等的：目标文件已通过大小和 SHA-256 校验时直接复用，不重复下载。
- 并发下载同一模型时按目标路径加锁，避免重复写入。
- `POST /api/privacy-detection/models/download` 显式触发下载与校验；`GET /api/privacy-detection/models` 返回缓存状态、期望 commit、SHA-256、大小和推理依赖是否安装。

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

- `GET /api/privacy-detection/models`：返回 `seg`、`bbox`、`cacheDir`、`device`、`autoDownload`、`dependencies`。
- `POST /api/privacy-detection/models/download`：幂等下载并校验两个 bbox 回退权重；失败返回 503 和可读错误。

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
.venv/bin/python -m pytest tests/test_privacy_detection.py tests/test_privacy_detection_empty_save.py -q
```

测试使用 fake backend 与临时模型目录，覆盖：

- 分割模型优先（mask → polygon，bbox 模型不被调用）；
- 分割模型不支持实例分割或没有 polygon 时回退 bbox；
- 模型缺失返回可读 503、模型状态接口与依赖状态；
- 空结果、损坏图片、缺失文件不阻塞整批；
- 素材/集合/文件来源解析与去重；
- 取消任务、进度与 SSE 事件；
- 重启后活动任务标记为 `interrupted`；
- 模型下载的固定 commit、SHA-256 校验、`.part` 清理、幂等与损坏缓存恢复。
- 零标注图片新建/追加、已有链接幂等、源图回收/缺失/非图片校验、手动补标与空检测批量保存。

真实权重推理不依赖测试环境，也不会在测试中联网下载。

## 已知限制

- 不实现插件框架或插件注册系统；模型选择固定为「分割优先 + 两个 bbox 回退」。
- 标注数据集只保存源图链接与标注文件，不复制源图。
- 分割权重由用户自行提供；仓库只固定 bbox 回退权重的下载版本。
- 每个 mask 实例只输出最大的外轮廓 polygon；不处理孔洞或多个分离区域。
- 当前只支持图片文件，不处理视频、PDF 或压缩包。
