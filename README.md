# LoRA Dataset Studio

本地 LoRA 图像训练集一站式工具：**Web 界面选主题 → 自动采集 → 本地打标 → kohya 格式数据集 → 画廊查看**。
打标由本地 JoyCaption（llama.cpp GGUF + Metal）完成，**不使用任何云端多模态 LLM API**。

## 界面功能

- **六页面布局**：顶部导航「采集 / 人工审核 / 裁剪 / 打标 / 放大 / 数据集画廊」，hash 路由（`#/collect`、
  `#/review`、`#/crop`、`#/caption`、`#/upscale`、`#/gallery/{name}`），**顺序即流水线
  （裁剪 → 打标 → 放大）**，刷新后停留在当前页面
- **控件状态持久化**：数据源勾选、各源标签、目标数量、内容分级、打标模式、触发词、
  任务名、补抓数量默认值、ComfyUI 地址自动保存到服务端 `data/ui_settings.json`（不用 localStorage，
  换浏览器/设备也生效），修改即存、刷新恢复
- **多数据源**：Danbooru / Bing / Gelbooru / rule34.xxx / Google 可**同时勾选**，**每个源独立填写
  标签/关键词**；数量自动分配、前源不足后源补足、跨源感知去重（dhash）；
  bing / google 自动剔除 booru 元标签
- **阶段化生命周期**：数据集显式分为**抓取 → 审核/裁剪 → 打标 → 等比放大（可选）→ 组装**各处理步，
  处于任意阶段都会出现在画廊（live 卡片带阶段徽标 + 进度，未组装时可打开看原图）；
  任务状态持久化到 `data/raw/<任务名>/job.json`，**服务重启后中断任务自动恢复**，
  历史无记录采集以「未登记 · 可恢复」卡片进画廊，可一键恢复组装或丢弃；
  审核阶段可「**暂存，稍后处理**」——保留本次抓取结果与审核进度，采集表单立刻解锁去跑下一轮，
  画廊卡片显示「已暂存 · 待审核」，点「继续审核」即回到上次的审核现场（放弃的采集也会立刻以
  「已放弃 · 可恢复」卡片留在画廊，不必等重启）
- **人工审核（独立页）**：抓取完成后任务暂停，整页大图网格逐张过目（🔍 放大看细节），
  操作栏吸顶；卡片「✂ 裁剪」打开裁剪弹窗；
  **视频帖可播放预览，「✂ 截帧」在面板里拖动进度条抓取想要的画面**
  （可截多张，帧作为图片进入审核，视频本体自动排除，不截帧的视频确认时自动排除）；
  每张卡片右上角的「✕」**点了就删**——该媒体立刻移入 `data/raw/<任务名>/_rejected/`
  并从网格消失（不留红色标记，误删可在磁盘上找回）；点「补抓替换」把删掉的数量
  **重新抓取补回**，再进入下一轮审核，多轮确认后才打标；抓取不足目标数时也可零删除补抓；
  只想先采集、回头再审核就点「**暂存，稍后处理**」（结果与进度都保留，画廊里点「继续审核」回来）；
  待审核时导航出现计数徽标、采集页出现「前往审核」引导（已暂存的不再计入徽标、也不会自动跳转）；
  **门禁：「确认，开始打标」在裁剪步完成之前不可点**（审核栏有「裁剪未完成 / 裁剪已完成 ✓」徽标和
  「✂ 去裁剪」入口，服务端也会拒绝提前 approve）——补抓产生的新一批图会重新上锁
- **裁剪处理步（`#/crop` 路由工作台 + 审核页弹窗）**：审核通过前逐张精细裁剪——拖拽裁剪框
  （可锁 1:1 / 4:5 / 3:4 / 16:9 等桶比例）把图片裁到训练桶的宽高比，实时显示
  「裁剪后 WxH · 进桶约 WxH · 预计再裁 %」；底部胶卷缩略图展示裁剪进度与状态（支持键盘 ← → 快速切图、
  「保存并下一张」连裁、单张「跳过」）；保存后原图自动备份到 `_original/`、随时「恢复原图」，
  **打标描述的就是裁剪后的画面**，训练进桶时也不会再被中心裁掉主体；
  本批看完点「**✂ 裁剪完成，返回审核**」标记完成，打标按钮随之解锁（不要求逐张都裁）
  **导入的/早已组装完的数据集也能在这里裁**：`#/crop` 没有审核任务时切换成「选数据集」模式
  （或从画廊详情点「✂ 裁剪 →」直接跳进来），裁的同样是 raw 原图（`_original/` 备份、`_norm`/`_hr` 失效），
  回画廊点「重建」后新像素进入数据集
- **打标处理步（`#/caption` 路由，裁剪与放大之间）**：本地 JoyCaption 生成描述（≈10s/张）；
  数据集下拉（显示已打标 N/M）、打标模式（默认沿用数据集记录）、「开始打标」默认只补未打标、
  勾「全部重跑」覆盖已有描述，实时进度日志；流水线任务会自动跑这一步，这里用于对已有采集补打/重跑
- **等比放大处理步（`#/upscale` 独立路由 + 流水线自动步）**：studio 作为 ComfyUI 客户端，按预设门控
  （短边低于训练分辨率的图才处理）提交 SeedVR2 / ComfyUI 流程，产物落 `raw/<任务>/_hr/`、
  组装时自动优先选用（输入取几何整理后的 `_norm`，几何成果不丢）；
  采集表单勾「**审核通过后自动等比放大**」即接入流水线——打标后自动跑放大步再组装，
  运行进度步骤条出现「等比放大」环节；**未选训练底座或 ComfyUI 不可达时只记日志跳过、
  流水线照常组装**（审核成果不丢），稍后可在「放大」页补跑再「重建」。
  「放大」页提供数据集下拉、底座选择（默认沿用数据集记录）、ComfyUI 连接探测与实时进度日志；
  画廊工具栏亦可一键跳转
- **放大可用自己的 ComfyUI 工作流**：「放大」页新增「放大工作流」输入框（随设置持久化，
  流水线自动放大步也吃这个设置）——填一条 **API 格式导出的 `.json`** 就替换内置 SeedVR2 图：
  只把其中**唯一**的 `LoadImage` 换成待处理的图、`SaveImage` 换个可读前缀，其余节点（分块、
  换模型、换采样器、自定义显卡布局）原样提交；`ldp upscale --workflow PATH` 与 MCP
  `ldp_upscale(workflow=/path/to.json)` 同样支持。导出时没有 LoadImage / 有多个 LoadImage /
  没有 SaveImage·PreviewImage 输出节点都会在提交前报错说明。**门控与目标短边仍按训练底座**
  （决定哪些图值得放大），实际输出尺寸由工作流自己决定
- **任意阶段可重跑**：数据集详情页可「补抓图片」（走审核后增量并入，手工编辑不丢失）、
  「重跑打标」（只补未打标，本地模型）、「重建」（换触发词/标签开关重新组装）
- **训练底座预设（按需指定）**：**无需在采集阶段填写**，改由审核/裁剪工作台（`review-preset` / `crop-preset`）
  或数据集处理页指定（SD1.5 / SDXL·Illustrious / Flux·Qwen-Image / Krea 2·RAW 训练 Turbo 推理 /
  Krea 2 · 1536 桶档 / Moss-Image · 1024 / Moss-Image · 1536 高清档）；
  预设决定 kohya 桶参数与放大目标短边；任务创建后在审核阶段随时可改，不启用则只出图 + `.txt`
- **几何整理 + 训练包 + 导出**：数据集页可「几何整理」（去边框、限制长边，**永不放大**，产物落
  `raw/<任务>/_norm/`）、「生成训练包」（**是训练配置，不是图片包**）——产出 kohya
  `train_network.toml`（含 `enable_bucket` 全部桶参数）和训练前自检 `preflight.md`
  （尺寸分布、桶内裁剪、caption 覆盖率、重复/损坏文件）；「**导出 .zip**」把已组装的
  **jpg + txt 成对文件**打包下载，可直接当 kohya 的 `image_dir` 带去别的机器训练；导出弹窗
  可以再前置一个**触发词**（预填数据集当前触发词，留空＝按现状导出）——每行统一写成
  `触发词, 描述`（英文逗号 + 一个空格），行首已有该词就只挪不重复，且**只改 zip 里的
  副本**，`data/dataset/<名>/` 一个字节不动。
  `.txt` 的组成为「**触发词 + 打标描述**」——**搜索标签/关键词永不进入 caption**
  （它们只是找图用的查询词；标签风格数据集请用「打标模式 = Booru 标签」由模型生成），
  抓回的标签仅作为溯源记录在 `items.json`（画廊标注面板可看）。
  组装时自动优先取用 `_hr` > `_norm` > 原图
- **采集配置**：目标数量、内容分级（默认 SFW）、打标模式、触发词、是否自动等比放大
  （训练底座从采集阶段解耦，改为审核/裁剪阶段按需选择）
- **实时进度**：抓取 → 打标 → 等比放大（按任务显隐）→ 组装 进度条 + 逐张日志（WebSocket 推送）
- **数据集画廊（CRUD，独立页）**：封面卡片列表；点开看整页网格，未打标图像带「未打标」徽标；
  单图可编辑标注、重新打标（本地模型）、删除，支持上传新图，数据集可重建/删除
- **导入数据集（画廊列表页「＋ 导入数据集」）**：把别处做好的 kohya 成对目录
  （`01.jpg` + `01.txt`，txt 就是 caption）整份收进来：弹窗里**选文件夹**或**选 .zip 压缩包**
  （也吃本站「导出 .zip」出来的包），不用填服务端路径；图片与描述复制进 `data/raw/<名>/`
  并立刻组装出 `data/dataset/<名>/`，导入后就是普通数据集：裁剪、等比放大、重打标、几何整理、
  训练包、导出 zip、补抓、重建全部可用；同名已存在会拒绝（不覆盖、不合并），
  md5 完全相同的文件跳过并报告，dhash 近重复只提示不丢图；
  填了触发词而 caption 行首已有它会自动挪出来，组装时再加回
- 服务状态徽标；任务中断刷新页面自动重新接上（审核暂停中的任务直接回到审核页）

## 测试

```bash
./start.sh test          # = .venv/bin/python -m pytest tests/ -q
```

296 例：去重/校验/并行抓取/组装/画廊 API/阶段生命周期/审核裁剪/裁剪门禁/导入数据集/
设置持久化/
MCP 工具（真 stdio 握手）/内置打标服务（探测与拉起）/启动脚本（真跑脚本与真起服务）。

## 启动

```bash
# 首次：安装依赖 + 下载模型（约 5.8GB，详见下方"模型"）
./start.sh setup

# 平时：一个命令记所有事
./start.sh            # 起 Web 界面 → http://127.0.0.1:8000（Ctrl-C 停止）
./start.sh help       # 全部命令（caption / mcp / cli / test / status）
./start.sh status     # 看现在什么在跑（Web / 打标服务 / ComfyUI / 模型目录 / 数据集）
```

`start.sh` 只是把下面这些原命令包了一层：

```bash
# Web 界面（改了 server.py 需重启此进程；web/ 静态文件刷新页面即可）
.venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8000
# 本地打标服务（不用手动起：跑任务时后端会自己拉起）
.venv/bin/python -m ldp.cli serve
```

换端口/监听地址：`PORT=8001 ./start.sh`、`HOST=0.0.0.0 ./start.sh`。

模型目录解析顺序：`./models` → `../lora-dataset-pipeline/models`（已有模型则无需重复下载）。
没有 ffmpeg 时视频封面（`/thumb`）与抓取后的 `+faststart` 重排会静默跳过：在有 ffmpeg 的
shell 里启动即可（`shutil.which("ffmpeg")` 按当前 PATH 查找）。
需要开机常驻时可选用 [docs/com.lora-dataset-studio.plist](docs/com.lora-dataset-studio.plist)
注册 launchd 服务——**当前未启用**（不随登录自启）；注意 `KeepAlive` 会和手动启动抢
8000 端口，两种方式二选一。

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

## 给 agent 用（MCP）

`ldp/mcp_server.py` 把整条流水线做成 MCP 工具（stdio），agent 自己就能跑
「采集 → 打标 → 几何整理 → 放大 → 组装 → 生成训练配置」：

```bash
.venv/bin/python -m ldp.mcp_server          # 被 MCP 客户端拉起（.mcp.json 已随仓库提供）
```

- **`ldp_*`**：库直调，只看 `data/`，不依赖 web 服务。采集 `ldp_fetch`、打标 `ldp_caption`、
  几何整理 `ldp_normalize`、放大 `ldp_upscale`、组装 `ldp_build`、训练包 `ldp_pack`，
  外加 `ldp_list_datasets` / `ldp_dataset_detail` / `ldp_presets` / `ldp_caption_status` /
  `ldp_caption_service`（预热/释放打标服务）等视图与开关——打标服务是内置的，
  不可用时 `ldp_caption` 会用本地 JoyCaption 自己拉起，不用你先准备
- **本地视频路线（动画截图）**：`ldp_frames` 从本地正片抽帧（场景切分 + 长镜头补采 +
  黑屏剔除 + 近重复合并，`probe_only` 先出每集 12 帧探测条看字幕/台标/OP-ED）、
  `ldp_label` 逐张写审核结论、`ldp_contact_sheet` 12 张一屏审图、`ldp_curate` 按
  构图/角度/背景配额挑选（废图 `_rejected/`、落选 `_reserve/`）、`ldp_import` 导入
  本地截图或官方版权绘、`ldp_import_dataset` 导入现成的 jpg + txt 成对数据集
  （导入即组装，可继续裁剪/放大/重打标/打包）——动漫角色的训练集不必再依赖 booru 标签
- **`studio_*`**：驱动正在运行的 web 后端（`studio_create_job`、`studio_job_status`、
  `studio_review`、`studio_mark_crop_done`、`studio_submit_review`、`studio_rerun_stage`），
  保留「人工审核 → 裁剪 → 打标」门禁；后端没跑时这些工具不会被注册，agent 只会拿到
  可用的 `ldp_*`

配置（Claude Code / Codex / Cursor / Claude Desktop）、环境变量、全部工具与两条典型工作流见
[docs/mcp.md](docs/mcp.md)。

## 数据源

| source | 认证 | 说明 |
|---|---|---|
| `danbooru` | 匿名 ≤2 tag | `rating:general` 写进标签即可 SFW；webm/mp4 视频帖会被抓取，审核时可截帧 |
| `gelbooru` | API key，或 macOS 本机 Chrome（免 key） | key 走 JSON API；无 key 借 Chrome 走网页（见下「Chrome 中继」） |
| `rule34xxx` | API key，或 macOS 本机 Chrome（免 key） | NSFW 为主，仅限合法合规用途；中继路线同样可用 |
| `rule34world` | — | 站点不可用（API 404，中继也取不到结果；界面上没有这个源） |
| `bing` | 无需 | 默认严格安全搜索；小图被 512px 过滤属正常 |
| `google` | key，或 macOS 本机 Chrome（免 key） | Google 图片搜索；单查询最多取 100 张（CSE 上限） |

### Chrome 中继（`google` / `gelbooru` / `rule34xxx` 的免 key 路线）

Google 不再给浏览器以外的客户端提供图片搜索，gelbooru 家族的 JSON API 要账号，
但**在真实浏览器里打开网页是匿名可用的**。这条路线借用你自己正在用的 Chrome
（AppleScript 驱动，带真实 profile、无 CDP/webdriver 指纹，不会被当机器人）：

- `google`：开新窗口打开结果页、从页面内联结果数据里读出原图链接、不够就沿「更多结果」翻页、关窗。
  一次查询通常拿到 80–170 个候选。
- `gelbooru` / `rule34xxx`：读列表页拿到帖子链接，然后**逐帖导航**进帖子页读原图链接、分级和标签
  （每帖约 3–4 秒，日志实时显示进度；rule34.xxx 的页面内 fetch 会被 Cloudflare 验证码拦，
  真实导航不会——已实测）。视频帖给 mp4，图片帖给**原图**（不是 850px sample）。

选择优先级：有 key 走 API/官方接口，没 key 且 macOS 有 Chrome 走中继，都没有则报错说明该设什么。
Google 源的 key 路线细分为：CX 在 → 官方 Custom Search API（**已停止对新用户开放，2027-01-01 下线**）；
只有 key → [serper.dev](https://serper.dev)（第三方 Google 图片代理，现在还能申请）。
凭据取 `GOOGLE_API_KEY` + `GOOGLE_CX` / `SERPER_API_KEY` 环境变量（启动 studio 前 export），
CLI 另有 `--api-key` / `--cx`。

**中继的一次性设置**：Chrome 菜单 **视图 > 开发者 > 允许 Apple 事件中的 JavaScript**
（View > Developer > Allow JavaScript from Apple Events）。没开时任务日志会直接提示这一句。
另外两点要知道：抓取时会**短暂弹出一个 Chrome 窗口**（结束自动关闭，不会动你现有标签页），
以及 macOS 首次使用会弹「允许控制 Google Chrome」的授权（已授权过一次就不用再点）。

## 目录结构

```
lora-dataset-studio/
├── server.py            # FastAPI 后端（任务/进度/画廊 API）
├── web/                 # 前端（原生 HTML/CSS/JS，无构建）
├── ldp/                 # 流水线引擎（fetch/caption/build/serve）
│   ├── cli.py           # 命令行入口
│   └── mcp_server.py    # MCP 工具（stdio，见 docs/mcp.md）
├── data/
│   ├── raw/<任务名>/     # 原图 + meta.jsonl + captions.json（可换参数重新 build）
│   └── dataset/<任务名>/ # kohya 格式：0000.jpg + 0000.txt
└── models/              # JoyCaption GGUF
```

## API

- `GET /api/server` 打标服务状态 · `GET /api/version` 版本
- `GET/PUT /api/settings` 界面控件状态持久化（`PUT` 保存，`POST` 等价供 sendBeacon 使用）
- `POST /api/jobs` 创建任务（`sources: [{name, tags}]` 每源独立标签，多源并行抓取；
  `upscale: true` 开启流水线自动放大步，`preset` 可选；同名数据集进行中时拒绝）
- `GET/POST /api/jobs/{id}/review` 审核列表/提交（`action: "approve" | "refetch"`，
  refetch 把已删除/已排除的数量重新抓取替换并循环审核；
  **approve 需先过裁剪门禁**：没有本轮的 `crop_done` 标记时返回 400，
  「确认，开始打标」在界面上同样是禁用的）·
  `POST /api/jobs/{id}/crop-done` 标记本轮裁剪完成（仅审核阶段；补抓的新一批会重置）·
  `DELETE /api/jobs/{id}/review/{file}` 删除单个媒体（立刻移入 `_rejected/`）·
  `POST /api/jobs/{id}/review/{file}/crop` 桶裁剪（`{x,y,w,h}` 取当前图的比例框，
  就地裁剪、原图备份 `_original/`、失效 `_norm`/`_hr` 衍生图，返回新尺寸与进桶估计）·
  `DELETE /api/jobs/{id}/review/{file}/crop` 恢复原图 ·
  `POST /api/jobs/{id}/preset` 审核阶段改训练底座（`{preset}`，`""` = 不启用）·
  `POST /api/jobs/{id}/cancel` 取消（仅审核阶段）
- `WS /ws/jobs/{id}` 实时事件
- `GET /api/datasets` 列表（合并进行中/中断恢复/未登记任务，live 卡片含 stage/progress）
  · `GET /api/datasets/{name}` 明细（未组装时返回原始抓取视图；`has_raw` = 是否还有原始采集目录）
- `PATCH /api/datasets/{name}/items/{file}` 编辑标注 · `DELETE` 删除单图
- `POST /api/datasets/{name}/items` 上传 · `POST .../items/{file}/recaption` 重打标
- `POST /api/datasets/import` 导入 kohya 成对目录（`{source_dir, name?, trigger?}`；
  复制进 `data/raw/<名>` 并立刻组装，返回导入/跳过/近重复统计；同名已有 409，目录不存在 400）
- `POST /api/datasets/import/upload` 浏览器导入（multipart `files` + `name` + `trigger`）：
  选中的文件夹（相对路径当文件名传）或单个 `.zip` 会先落到临时目录再走同一条导入路径，
  zip 里的目录层级与 `__MACOSX` 会被忽略、同名文件计入 `skipped`
- `GET /api/raw/{name}` 某个采集的原图清单（裁剪工作台用：`items` 带尺寸/是否已裁剪与记录的底座）
  · `POST /api/raw/{name}/{file}/crop` 数据集级裁剪（无需审核任务，就地裁 + `_original/` 备份 +
  失效 `_norm`/`_hr`；`{x,y,w,h}` 取当前图比例框）· `DELETE .../crop` 恢复原图
- `POST /api/datasets/{name}/stages/fetch` 补抓（`{count}`，走审核后增量并入）
  · `POST /api/datasets/{name}/stages/caption` 重跑打标（`{mode?, force?}`）
  · `POST .../stages/normalize` 几何整理（`{preset, no_trim?, force?}`）
  · `POST .../stages/pack` 生成训练包（`{preset, repeats?, batch_size?, tag_dropout?}`）
  · `POST .../stages/upscale` 等比放大（`{preset, base_url?, workflow?, force?}`，返回 job_id；
  `workflow` 为 API 格式 `.json` 路径，留空用设置里的 `upscaleWorkflow`，再留空用内置 SeedVR2 图）
- `GET /api/presets` 训练底座预设列表（`resolution` / `bucket_min|max` / `bucket_reso_steps` /
  `upscale_short_edge`）；`POST /api/jobs` 与阶段接口都接受 `preset`（`""` = 不启用）
- `GET /api/comfyui/status` ComfyUI 可达性（`?url=`，默认 `$COMFYUI_BASE_URL` 或
  `http://127.0.0.1:8188`）；放大用的模型可用 `$SEEDVR2_DIT_MODEL` / `$SEEDVR2_VAE_MODEL` /
  `$SEEDVR2_DEVICE` 覆盖
- `POST /api/datasets/{name}/recover` 恢复未登记采集（审核 → 打标 → 组装）
  · `DELETE /api/raw/{name}` 丢弃未登记采集记录
- `DELETE /api/datasets/{name}` 删除数据集（`?raw=1` 同时删除 `data/raw/<name>` 原始采集，
  否则画廊会留一张「未登记」卡片）· `POST /api/datasets/{name}/rebuild` 重建
  · `GET /api/datasets/{name}/export` 导出 .zip（已组装的 jpg + txt 成对文件，
  `filename*` 支持中文名；未组装报 400）· 可选 `?trigger=` 给包里每行 caption 前置触发词，
  统一为 `触发词, 描述`（英文逗号 + 空格），行首已有该词不重复，磁盘上的数据集不变

## 故障排查

- 页面打不开：确认 uvicorn 进程存活；端口占用换 `--port`
- **`killport 8000` 提示 freed，再启动还是 "address already in use"**：
  先查谁占着：`lsof -nP -iTCP:8000 -sTCP:LISTEN`。本项目**只有一个启动入口（uvicorn）**，
  杀掉旧进程再启动即可；若机器上曾经注册过 launchd 服务 `com.lora-dataset-studio`
  （`KeepAlive=true`，杀掉后毫秒级重新拉起抢回端口），先彻底卸载再手动启动：

  ```bash
  launchctl bootout gui/$(id -u)/com.lora-dataset-studio   # 已卸载过会报 "No such process"，无妨
  rm -f ~/Library/LaunchAgents/com.lora-dataset-studio.plist
  ```

  同理，**手动 uvicorn 还在运行时不要再注册 launchd**，否则两边抢端口（bind 失败的那边
  crash-loop，页面可能连的是旧进程）。改了 `server.py` 必须重启 uvicorn 进程才生效
  （`web/` 静态文件刷新即可）；版本不一致时页面顶部会提示「服务端版本落后」
- 打标卡住：首次启动 llama-server 需 ~20s Metal 编译；看日志里的「打标服务就绪」
- danbooru 403：本工具已用诚实 UA 处理；仍失败多为代理/网络问题
- 想复用 LM Studio：先加载 JoyCaption GGUF，任务运行时它会自动探测 8765/1234 端口，
  或手动 `ldp caption --base-url http://localhost:1234/v1`
