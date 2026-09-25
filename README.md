# LoRA Dataset Studio

本地 LoRA 图像训练集一站式工具：**Web 界面选主题 → 自动采集 → 本地打标 → kohya 格式数据集 → 画廊查看**。
打标由本地 JoyCaption（llama.cpp GGUF + Metal）完成，**不使用任何云端多模态 LLM API**。

## 界面功能

- **三页面布局**：顶部导航「采集 / 人工审核 / 数据集画廊」，hash 路由（`#/collect`、
  `#/review`、`#/gallery/{name}`），刷新后停留在当前页面
- **控件状态持久化**：数据源勾选、各源标签、目标数量、内容分级、打标模式、触发词、
  任务名、补抓数量默认值自动保存到服务端 `data/ui_settings.json`（不用 localStorage，
  换浏览器/设备也生效），修改即存、刷新恢复
- **多数据源**：Danbooru / Bing / Gelbooru / rule34.xxx 可**同时勾选**，**每个源独立填写
  标签/关键词**；数量自动分配、前源不足后源补足、跨源感知去重（dhash）；
  bing 自动剔除 booru 元标签
- **阶段化生命周期**：数据集显式分为**抓取 → 打标 → 组装**三个阶段，处于任意阶段
  都会出现在画廊（live 卡片带阶段徽标 + 进度，未组装时可打开看原图）；
  任务状态持久化到 `data/raw/<任务名>/job.json`，**服务重启后中断任务自动恢复**，
  历史无记录采集以「未登记 · 可恢复」卡片进画廊，可一键恢复组装或丢弃
- **人工审核（独立页）**：抓取完成后任务暂停，整页大图网格逐张过目（🔍 放大看细节），
  操作栏吸顶；**视频帖可播放预览，「✂ 截帧」在面板里拖动进度条抓取想要的画面**
  （可截多张，帧作为图片进入审核，视频本体自动排除，不截帧的视频确认时自动排除）；
  每张卡片右上角的「✕」**点了就删**——该媒体立刻移入 `data/raw/<任务名>/_rejected/`
  并从网格消失（不留红色标记，误删可在磁盘上找回）；点「补抓替换」把删掉的数量
  **重新抓取补回**，再进入下一轮审核，多轮确认后才打标；抓取不足目标数时也可零删除补抓；
  待审核时导航出现计数徽标、采集页出现「前往审核」引导
- **任意阶段可重跑**：数据集详情页可「补抓图片」（走审核后增量并入，手工编辑不丢失）、
  「重跑打标」（只补未打标，本地模型）、「重建」（换触发词/标签开关重新组装）
- **训练底座预设（可选）**：采集表单可挑 SD1.5 / SDXL·Illustrious / Flux·Qwen-Image，
  预设决定 kohya 桶参数与放大目标短边；选「不启用」则只出图 + `.txt`
- **几何整理 + 训练包**：数据集页可「几何整理」（去边框、限制长边，**永不放大**，产物落
  `raw/<任务>/_norm/`）与「生成训练包」——产出 kohya `train_network.toml`（含
  `enable_bucket` 全部桶参数）和训练前自检 `preflight.md`（尺寸分布、桶内裁剪、
  caption 覆盖率、重复/损坏文件），组装时自动优先取用 `_hr` > `_norm` > 原图
- **等比放大（外部 SeedVR2 / ComfyUI）**：studio 只做客户端——按预设门控（短边 < 训练
  分辨率的图才处理）提交到 ComfyUI（`/upload/image` → `/prompt` → `/history` → `/view`），
  结果落 `raw/<任务>/_hr/` 并记 manifest；原图保留、已有结果跳过、失败可续跑，
  数据集页有「等比放大」和 ComfyUI 地址输入（本机 16GB 不加载扩散权重）
- **采集配置**：目标数量、内容分级（默认 SFW）、打标模式、触发词
- **实时进度**：抓取 → 审核 → 打标 → 组装 进度条 + 逐张日志（WebSocket 推送）
- **数据集画廊（CRUD，独立页）**：封面卡片列表；点开看整页网格，未打标图像带「未打标」徽标；
  单图可编辑标注、重新打标（本地模型）、删除，支持上传新图，数据集可重建/删除
- 服务状态徽标；任务中断刷新页面自动重新接上（审核暂停中的任务直接回到审核页）

## 测试

```bash
.venv/bin/python -m pytest tests/ -q   # 62 例：去重/校验/并行抓取/组装/画廊 API/阶段生命周期/设置持久化
```

## 启动

```bash
# 首次：安装依赖 + 下载模型（约 5.8GB，详见下方"模型"）
uv venv .venv && uv pip install -p .venv/bin/python -r requirements.txt

# 启动
# 生产环境由 launchd 托管（推荐，开机自启 + 崩溃自动拉起）：
#   服务定义: ~/Library/LaunchAgents/com.lora-dataset-studio.plist（端口 8000）
#   停止: launchctl bootout gui/$(id -u)/com.lora-dataset-studio
#   启动: launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.lora-dataset-studio.plist
#   改了 server.py 后必须重启进程才会生效（web/ 静态文件不用）：
#     launchctl kickstart -k gui/$(id -u)/com.lora-dataset-studio
# 手动前台运行（调试用）：
.venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8000
# 打开 http://127.0.0.1:8000
```

模型目录解析顺序：`./models` → `../lora-dataset-pipeline/models`（已有模型则无需重复下载）。
没有 ffmpeg 时视频封面（`/thumb`）与抓取后的 `+faststart` 重排会静默跳过：手动启动的
shell 里有 ffmpeg 即可，launchd 托管时由 plist 的 `EnvironmentVariables/PATH` 提供。

## 模型（JoyCaption Beta One，本地推理）

```bash
mkdir -p models && cd models
BASE="https://huggingface.co/concedo/llama-joycaption-beta-one-hf-llava-mmproj-gguf/resolve/main"
curl -L -C - -o llama-joycaption-beta-one-mmproj-f16.gguf "$BASE/llama-joycaption-beta-one-llava-mmproj-model-f16.gguf"
curl -L -C - -o llama-joycaption-beta-one-Q4_K.gguf       "$BASE/Llama-Joycaption-Beta-One-Hf-Llava-Q4_K.gguf"
cd ..
```

需要 `brew install llama.cpp`（Metal 推理）。16GB Mac 上打标约 10s/张。

## 命令行（同一引擎）

```bash
.venv/bin/python -m ldp.cli run --source danbooru,bing --tags "hatsune_miku rating:general" \
  --name miku --limit 50 --ratings g --trigger miku --mode long
```

子命令：`fetch` / `caption` / `build` / `serve` / `run`。`--source` 支持逗号分隔多源
（`fetch_multi`：数量均分、不足补齐、跨源去重）。CLI 模式没有审核环节，适合全自动场景；
Web 界面默认带人工审核。

## 数据源

| source | 认证 | 说明 |
|---|---|---|
| `danbooru` | 匿名 ≤2 tag | `rating:general` 写进标签即可 SFW；webm/mp4 视频帖会被抓取，审核时可截帧 |
| `gelbooru` | **必须** API key（gelbooru.com 账号页） | 视频帖同样支持 |
| `rule34xxx` | **必须** API key（rule34.xxx 账号页） | NSFW 为主，仅限合法合规用途 |
| `rule34world` | — | API 当前 404 不可用 |
| `bing` | 无需 | 默认严格安全搜索；小图被 512px 过滤属正常 |

## 目录结构

```
lora-dataset-studio/
├── server.py            # FastAPI 后端（任务/进度/画廊 API）
├── web/                 # 前端（原生 HTML/CSS/JS，无构建）
├── ldp/                 # 流水线引擎（fetch/caption/build/serve）
├── data/
│   ├── raw/<任务名>/     # 原图 + meta.jsonl + captions.json（可换参数重新 build）
│   └── dataset/<任务名>/ # kohya 格式：0000.jpg + 0000.txt
└── models/              # JoyCaption GGUF
```

## API

- `GET /api/presets` 已移除（v0.2.0 起不再有主题预设）
- `GET /api/server` 打标服务状态 · `GET /api/version` 版本
- `GET/PUT /api/settings` 界面控件状态持久化（`PUT` 保存，`POST` 等价供 sendBeacon 使用）
- `POST /api/jobs` 创建任务（`sources: [{name, tags}]` 每源独立标签，多源并行抓取；
  同名数据集进行中时拒绝）
- `GET/POST /api/jobs/{id}/review` 审核列表/提交（`action: "approve" | "refetch"`，
  refetch 把已删除/已排除的数量重新抓取替换并循环审核）·
  `DELETE /api/jobs/{id}/review/{file}` 删除单个媒体（立刻移入 `_rejected/`）·
  `POST /api/jobs/{id}/cancel` 取消（仅审核阶段）
- `WS /ws/jobs/{id}` 实时事件
- `GET /api/datasets` 列表（合并进行中/中断恢复/未登记任务，live 卡片含 stage/progress）
  · `GET /api/datasets/{name}` 明细（未组装时返回原始抓取视图；`has_raw` = 是否还有原始采集目录）
- `PATCH /api/datasets/{name}/items/{file}` 编辑标注 · `DELETE` 删除单图
- `POST /api/datasets/{name}/items` 上传 · `POST .../items/{file}/recaption` 重打标
- `POST /api/datasets/{name}/stages/fetch` 补抓（`{count}`，走审核后增量并入）
  · `POST /api/datasets/{name}/stages/caption` 重跑打标（`{mode?, force?}`）
  · `POST .../stages/normalize` 几何整理（`{preset, no_trim?, force?}`）
  · `POST .../stages/pack` 生成训练包（`{preset, repeats?, batch_size?, tag_dropout?}`）
  · `POST .../stages/upscale` 等比放大（`{preset, base_url?, force?}`，返回 job_id）
- `GET /api/presets` 训练底座预设列表（`resolution` / `bucket_min|max` / `bucket_reso_steps` /
  `upscale_short_edge`）；`POST /api/jobs` 与阶段接口都接受 `preset`（`""` = 不启用）
- `GET /api/comfyui/status` ComfyUI 可达性（`?url=`，默认 `$COMFYUI_BASE_URL` 或
  `http://127.0.0.1:8188`）；放大用的模型可用 `$SEEDVR2_DIT_MODEL` / `$SEEDVR2_VAE_MODEL` /
  `$SEEDVR2_DEVICE` 覆盖
- `POST /api/datasets/{name}/recover` 恢复未登记采集（审核 → 打标 → 组装）
  · `DELETE /api/raw/{name}` 丢弃未登记采集记录
- `DELETE /api/datasets/{name}` 删除数据集（`?raw=1` 同时删除 `data/raw/<name>` 原始采集，
  否则画廊会留一张「未登记」卡片）· `POST /api/datasets/{name}/rebuild` 重建

## 故障排查

- 页面打不开：确认 uvicorn 进程存活；端口占用换 `--port`
- **页面行为和代码对不上 / 日志里 "error while attempting to bind ... address already in use"**：
  8000 端口被别的东西占着，launchd 服务会一直启动失败（crash-loop），页面连的是那个旧进程。
  查 `lsof -nP -iTCP:8000 -sTCP:LISTEN`：正常应看到
  `.venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8000`；如果看到手工启动的
  `python -m uvicorn server:app --port 8000`，把它停掉，launchd 会自动接管（`/tmp/lds_8000.log`）。
  版本号不一致时页面顶部会提示「服务端版本落后」，刷新即可
- 打标卡住：首次启动 llama-server 需 ~20s Metal 编译；看日志里的「打标服务就绪」
- danbooru 403：本工具已用诚实 UA 处理；仍失败多为代理/网络问题
- 想复用 LM Studio：先加载 JoyCaption GGUF，任务运行时它会自动探测 8765/1234 端口，
  或手动 `ldp caption --base-url http://localhost:1234/v1`
