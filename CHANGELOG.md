# Changelog

## v0.3.9 (2026-09-25)

- **补齐阶段①/④的元数据回写**：`build` 现在把**实际入集文件的像素尺寸**写进 `items.json`
  （`width`/`height`）。几何整理/放大之后 `meta.jsonl` 里仍是抓取时的原始尺寸，清单此前描述的是
  旧值；`normalize.json` 与 `_hr/manifest.json` 继续记录每次变换的前后尺寸
- **不再伪造半截的采集配置**：放大阶段原来用 `info.setdefault("cfg", {})["preset"] = …` 记录预设，
  对一个没有采集配置的数据集就会写出 `cfg = {"preset": …}`，之后补抓时 `JobConfig` 校验必然失败
  （提示「原始采集配置已失效」）。现在只有存在原始采集配置时才写进 `cfg.preset`，否则写顶层
  `preset`；normalize / pack / upscale 三个阶段统一用 `_recorded_preset()` 读取
- 回归测试：入集尺寸取自衍生图、无采集配置时预设写顶层且不产生 `cfg`、pack 阶段能读到顶层预设
  —— 共 **118 passed**

## v0.3.8 (2026-09-25)

- **修复「采集还没组装成数据集时点删除 → 404」**：画廊卡片原来只按 live/orphan 分两种按钮，
  一个**有任务但还没组装**的采集（抓取完成停在审核、或服务重启后恢复的任务）被当成数据集卡片，
  给了「重建 / 删除数据集」——但 `data/dataset/<name>` 并不存在，两个按钮都只能拿到 404
  （实际点到的就是 `DELETE /api/datasets/run_mugr8v2g?raw=1` → `{"error":"not found"}`）。
  现在后端给每张卡片返回 `built`（磁盘上是否真有数据集），界面据此分三类：
  已组装 → 打开 / 重建 / 删除数据集；有任务未组装 → 打开 / **前往审核** / **丢弃采集**；
  孤儿采集 → 打开 / 恢复组装 / 丢弃采集。该名称只有原始采集时，`DELETE /api/datasets/{name}`
  返回可读提示（「请用『丢弃采集』」）而不是裸 404
- **修复：取消「重启恢复的任务」不生效**。这类 dormant 任务没有线程在审核门等待，`cancel` 只设了
  标志位，状态永远停在 `review` → 之后所有删除/丢弃都被「该采集有进行中的任务」挡成 400。
  现在 `cancel` 直接落状态（含保存与日志），运行中的任务取消也不再和随后的删除抢时序
- 数据集页的「未组装」视图新增**丢弃采集**按钮（此前那个页面除了「打开」没有任何删除入口）
- 回归测试：卡片 `built` 标志、只有原始采集时的 404 文案、dormant 任务取消后立即可丢弃、
  取消写入日志与状态 —— 共 **115 passed**

## v0.3.7 (2026-09-25)

- **修复「删除 / 丢弃点了没反应」**——三个问题叠在一起：
  1. 破坏性操作依赖 `window.confirm/alert/prompt`。浏览器可以把后续对话框静默屏蔽
     （Firefox/Zen 的「阻止此页面创建更多对话框」），被屏蔽的 `confirm()` 直接返回 false，
     于是整个动作提前 return：**既没有弹框，也没有任何提示**。现在全部改为**页内对话框**
     （新增 `web/dialog.js` + `#dlg`，支持复选框和文本输入），在页面里渲染、不可能被屏蔽；
     失败信息也显示在页内，不再依赖 `alert`。删除数据集从"两次串行 confirm"合并成
     **一个对话框**（见下）
  2. 删除数据集原来只删 `data/dataset/<name>`，抓取目录 `data/raw/<name>` 还在——画廊立刻
     用同名渲染一张「未登记 · 可恢复」卡片，看起来就像没删掉。现在对话框里带一个默认勾选的
     「同时删除原始采集记录 `data/raw/<name>`（已抓取的图片，不可恢复）」；
     接口 `DELETE /api/datasets/{name}?raw=1` 支持一并删除（**只删规范路径，绝不碰
     `dataset_info.json.from` 指向的外部目录**）
  3. 数据集/采集有进行中任务时接口返回 400，界面上没有任何出路。现在对话框会说明任务所处阶段：
     停在**审核阶段**的任务提供「放弃任务并删除 / 丢弃」（先 cancel 再删）；**正在运行**的任务
     明确告知无法中途放弃、请等它结束。删除成功但保留原始采集时也会说明该卡片仍在画廊
- 处理函数接线改为容错（`on(id, fn)` / `setHandler`：元素不存在就跳过），并把破坏性操作的接线
  排在新增控件之前——任何一个控件缺失（例如新旧静态文件被缓存错配）不会再让后面的按钮全部失效
- `GET /api/datasets` 列表卡片与 `GET /api/datasets/{name}` 明细都返回 `has_raw`，界面据此决定
  要不要把「同时删除原始采集」这一点摆出来
- **版本号提升到 0.3.7**：这一轮 `server.py` 有改动，不涨版本号则「服务端落后」横幅不会出现。
  实际就踩到了这一点：8000 端口被一个手工启动的旧进程占着，launchd 服务一直 bind 失败
  crash-loop，页面连的是旧代码；README 故障排查已补上排查方法
- 回归测试：`TestDeleteDatasetRegression`（纯删保留原始记录 / `?raw=1` 彻底清空画廊 /
  `has_raw` 标志 / 绝不动外部目录 / 404）、`TestDatasetDeleteGuards`（任务在跑时 400，
  取消后可删）——共 **111 passed**

## v0.3.6 (2026-09-25)

- **等比放大阶段（外部 SeedVR2 / ComfyUI）**：studio 不加载任何扩散权重，只驱动一台
  ComfyUI（本机或 GPU 机器）——`POST /upload/image` → `POST /prompt`（API 格式工作流：
  LoadImage → `SeedVR2LoadDiTModel`/`SeedVR2LoadVAEModel` → `SeedVR2VideoUpscaler`
  （`resolution` = 目标短边、`batch_size=1`）→ **`SaveImage`**，刻意不用 `PreviewImage`，
  否则产物只进 ComfyUI 临时缓存）→ `GET /history/{id}` 轮询 → `GET /view` 取图，
  再按源格式回写（jpg/webp 重新编码，png 原样）到 `raw/<任务>/_hr/<同名文件>`，并记
  `_hr/manifest.json`（模型、目标短边、耗时、prompt_id、单张错误）
- **按预设分档门控**：只有短边 < 训练分辨率的图才排队，目标短边取预设的
  `upscale_short_edge`（SD1.5 768 / SDXL 1280 / Flux 1536）；**原图永不覆盖**，已有
  `_hr` 的图跳过（`force` 才重做），单张失败只记错不影响其它图，可断点续跑
- **入口**：`ldp upscale`（`--plan-only` 只列清单）、`POST /api/datasets/{n}/stages/upscale`
  （任务型，WS 逐张推送进度）、`GET /api/comfyui/status`（可达性 + 设备显存）、数据集页
  「等比放大」按钮 + ComfyUI 地址输入（随 UI 设置持久化）；组装仍按 `_hr` > `_norm` >
  源文件 取像素，完成后提示「重建后生效」
- 测试：新增 `tests/test_upscale.py`，用本地 stub ComfyUI 覆盖上传/排队/轮询/取图全链路、
  门控、幂等与 `force`、失败隔离、不可达报错（共 104 passed）
- **修复「删除数据集」看起来没生效**：`DELETE /api/datasets/{name}` 只删 `data/dataset/<name>`，
  而抓取目录 `data/raw/<name>` 还在——画廊随即用同一名字渲染成一张「未登记 · 可恢复」卡片，
  看上去就像删除失败。现在接口支持 `?raw=1` 一并删除原始采集记录（**只删规范路径
  `data/raw/<name>`，绝不碰 `dataset_info.json.from` 指向的外部目录**），数据集页删除时
  弹第二个确认问「是否同时删除原始采集记录」：确定 = 连图一起删（不可恢复），取消 = 只删
  数据集、保留原始采集（仍是「未登记」卡片，可「恢复组装」或「丢弃」）。另外数据集有进行中
  任务时删除会被拒绝（400，提示先结束或放弃任务），`GET /api/datasets/{name}` 新增
  `has_raw` 供界面判断是否需要问第二个确认
- 回归测试：`TestDeleteDatasetRegression`（纯删保留原始记录 / `?raw=1` 后画廊里彻底消失 /
  `has_raw` 标志 / 绝不动外部目录 / 404）与 `TestDatasetDeleteGuards`（有任务在跑时 400，
  任务取消后可删）——共 **110 passed**

## v0.3.5 (2026-09-25)

- **训练底座预设（可选）**：采集表单新增「训练底座」下拉——`SD 1.5`(512 / 桶 256–1024)、
  `SDXL·Illustrious`(1024 / 桶 512–1536)、`Flux·Qwen-Image`(1024 / 桶 512–2048，VAE 16 对齐)，
  选「不启用」保持旧行为（只出图 + `.txt`）。预设决定 kohya 的 `resolution` /
  `min|max_bucket_reso` / `bucket_reso_steps`，以及等比放大的目标短边；随 UI 设置持久化，
  后端拒绝未知预设（`GET /api/presets`）
- **几何整理阶段（桶化准备）**：`ldp normalize`、`POST /api/datasets/{n}/stages/normalize`、
  数据集页「几何整理」。去均匀边框（四角同色才算边框；不透明图最多裁 40%、透明边最多 90% 作
  保险）、长边限制到 `max_bucket_reso`、透明合成白底，**永不放大**；产物写
  `raw/<任务>/_norm/`，决策写 `normalize.json`，幂等（已有派生图直接复用，`force` 才重做）；
  选了预设的任务会在打标之前自动执行这一步
- **训练包 + 训练前自检**：`ldp pack`、`POST /api/datasets/{n}/stages/pack`、数据集页
  「生成训练包」，产出 `train_network.toml`（`enable_bucket`/`bucket_no_upscale`/
  `min|max_bucket_reso`/`bucket_reso_steps`/`num_repeats`/`batch_size`/`shuffle_caption`/
  `keep_tokens`/`caption_tag_dropout_rate`，镜像 kohya `docs/config_README-en.md` 的键位）与
  `preflight.json`/`preflight.md`（尺寸分布、桶内裁剪估计、caption 覆盖率、触发词首位率、
  md5 重复、打不开的文件、标签长尾；结论 `ok`/`warn`/`fail`）
- **组装自动选用衍生素材**：`build` 按 `_hr`（放大）> `_norm`（几何整理）> 源文件 取像素，
  `items.json` 记录 `variant`，`src` 始终保留原始文件名（补抓/重建不会错位），
  `dataset_info.json` 增加素材版本计数
- 方案文档 `docs/dataset-pipeline-plan.md`：阶段图、每步验收线、SeedVR2 放大 worker 的
  任务清单（studio 直连 ComfyUI，待确认地址）

## v0.3.4 (2026-09-25)

- **审核卡片的「✕」点了就删**：原先只是把卡片标成红色（排除态），要等「排除并补抓」
  才真正移走——现在新增 `DELETE /api/jobs/{id}/review/{file}`，点 ✕ 立刻把该媒体移入
  `<raw>/_rejected/` 并从网格消失，不留红色/灰化状态（卡片上的红色蒙层、边框、灰度
  和 ✕ 按钮的红色 hover 一并去掉），计数行显示「共 N 张 · 已删除 M 张」；
  误删仍可在磁盘 `_rejected/` 找回。删除数记在任务的 `deleted` 上（随 job.json 落盘），
  「补抓替换」（按钮由「排除并补抓」改名）按删除数量精确补回，刷新/重开页面也不会复活
- **审核页视频卡片不再加载不出来**：网格原先给每个视频开一个
  `<video preload="metadata">`，一次 22 个视频 / 467MB 抢浏览器每主机约 6 条连接，
  大多数视频永远拿不到数据（Firefox 最严格，表现为「视频播放不了」）——改为服务端
  ffmpeg 抓一帧存成封面 `GET /api/jobs/{id}/review/{file}/thumb`（缓存在
  `<raw>/.thumbs/`，无 ffmpeg 时降级为占位卡片），真正的视频只在截帧面板按需加载
- **WebSocket 不再反复重连**：落在 `#/review` 时同一个任务会被宣告两次，第二次
  `connectJob` 拆掉刚建的 socket，被丢弃的 socket 随后每 3 秒触发一次重连——Firefox
  报「无法建立到 ws://… 的连接 / 加载页面时连接中断」即出于此。现在同一任务已在连接
  中就不再重连，只有当前 socket 能触发重连，服务端重启期间的重试不会提前放弃；关闭
  截帧面板时 Firefox 的媒体中止异常也不再刷控制台
- **后端进程落后于前端时会有可见提示**：静态文件每次从磁盘读取（总是最新），但
  Python 进程必须重启才会加载新路由——`/api/version` 与页面版本不一致时顶部横幅提示
  「服务端版本落后，请重启服务端后刷新本页」（0.3.3 的两个修复没有提升版本号，导致
  旧进程静默 404 掉 `/thumb`，视频卡片只剩空白）
- **launchd 服务补 `PATH`**：plist 没有 `EnvironmentVariables`，launchd 启动的进程
  看不到 `/opt/homebrew/bin/ffmpeg`——新视频既不会做 `+faststart` 重排（moov 在文件
  尾部时 Firefox 必须下完整个文件才能播放），也生不出封面；现在显式传入 PATH

## v0.3.3 (2026-09-24)

- **视频帖支持（截帧入集）**：抓取阶段接受 webm/mp4/mov/m4v（danbooru 等图源的动画帖
  不再被扩展名过滤直接丢弃；修复 `Post.ext` 把未知扩展名一律改写为 jpg 的问题）——
  - 视频免图片校验/尺寸检查/dhash，md5 去重照常；meta 标记 `media: video`
  - 审核网格内嵌可播放的视频卡片：「✂ 截帧」打开截帧面板，拖动进度条点「截取此帧」
    （浏览器 canvas 抓帧，无需 ffmpeg），可截多张；完成后截出的帧作为普通图片进入
    审核，视频本体自动移入 `_rejected/`
  - 不截帧的视频在确认审核时自动移入 `_rejected/`（有日志提示）
  - 截出的帧走正常打标/组装流程；新增 `POST /api/jobs/{id}/review/{file}/frames`
  - `Deduper.is_duplicate` 兼容空 dhash（视频仅按 md5 去重）
- **视频播放修复**：danbooru 视频常见「moov atom 在文件尾部」的封装，浏览器必须
  下载完整个文件才能播放（截帧面板一直转圈、时长 0:00）——抓取保存后自动用
  ffmpeg `-c copy -movflags +faststart` 无损重排（秒级，无 ffmpeg 时跳过）；
  截帧面板播放器改为固定高度居中容器（不再撑爆弹窗），并显示加载状态/时长/分辨率、
  加载失败有明确提示
- **WS 断线自愈**：服务重启会重新签发任务 id，旧页面的 WebSocket 从此连不上且无法
  自行恢复——现在断线后自动按任务名重新解析新 id 并重连（3 秒退避，最多 200 次），
  重连后审核网格自动刷新并唤醒休眠任务，页面无需手动刷新
- **服务进程托管（launchd）**：Web 服务注册为 macOS 用户服务
  `~/Library/LaunchAgents/com.lora-dataset-studio.plist`（端口 8000）——崩溃/误杀
  自动拉起（实测 kill -9 后 4 秒恢复）、开机自启；日志在 /tmp/lds_8000.log，
  卸载：`launchctl bootout gui/$(id -u)/com.lora-dataset-studio` + 删除该 plist

## v0.3.2 (2026-09-24)

- **采集记录持久化**：只要完成抓取，图片集就永久进入画廊记录，服务重启不再丢失——
  - 任务生命周期状态落盘 `data/raw/<任务名>/job.json`（配置/阶段/轮次/审核基线），
    每个阶段节点即时写入
  - 重启时未完成任务自动恢复为「待人工审核（中断恢复）」休眠状态；打开审核页即续上
    （不重抓，直接进审核门），确认后继续打标/组装；有配置的任务可继续补抓
  - 历史无记录采集（旧版本运行、进程被杀）扫描 `data/raw/` 后以「未登记 · 可恢复」
    卡片进画廊：可打开浏览原图、「恢复组装」（审核 → 本地打标 → kohya 组装，
    触发词可选）或「丢弃」删除；新增 `POST /api/datasets/{name}/recover` 与
    `DELETE /api/raw/{name}`
- **抓取产出可见性**：修复「某数据源零产出却毫无提示」的问题——
  - `fetch_done` 事件附带过滤原因分布（分级不符 / 尺寸不足 / 重复 / 下载失败等），
    日志显示如「新增 0，过滤 3（分级不符 3）」
  - 新增 `fetch_sources_summary` 事件：每轮抓取后显示「各源产出：danbooru 0 · bing 2」
  - 审核门消息自带各源产出分布：「抓取完成，N 张待人工审核（bing 2）」
  - 前端补上 `fetch_source_error` 处理，单源失败不再静默（此前只在服务端 stderr 打印）
- 说明：danbooru 标签 `honoka_(doa) 3d` 的结果大多为 e/q 分级，在 SFW/SFW+ 过滤下
  几乎必然零产出——这是过滤逻辑的正确行为，现在界面上能直接看到原因
- **修复**：「前往审核」引导条（`#review-cta`）样式未生效——CSS 写成了类选择器而
  元素用的是 id；版本过期横幅按方向区分提示：页面旧于服务端 → 提示刷新页面，
  服务端旧于页面（改完代码未重启进程）→ 提示重启服务端
- **修复**：未登记记录的原始视图里「删除数据集 / 上传图片」按钮未隐藏，点击后对
  不存在的数据集目录发请求必然 404 且前端不检查响应，表现为"删除失败"——原始视图
  现在只显示「恢复组装」，未登记记录的删除走卡片上的「丢弃」；所有删除操作开始
  校验响应并弹窗提示失败原因

## v0.3.1 (2026-09-24)

- **界面重构为三页面**：顶部导航「采集 / 人工审核 / 数据集画廊」+ hash 路由
  （`#/collect`、`#/review`、`#/gallery/{name}`），刷新后停留在当前页面，
  审核暂停中的任务刷新后直接回到审核页
- **人工审核独立整页**：从右栏 430px 小网格改为整页大图网格（缩略图 150→200px 起），
  操作栏（任务名/轮次/采用计数 + 三键）吸顶不随滚动消失；审核就绪时导航出现
  计数徽标、采集页出现「前往审核」引导，不打断当前操作
- **画廊独立整页**：列表与详情都在画廊页内切换（`#/gallery` ⇄ `#/gallery/{name}`），
  卡片与缩略图加大（230→260px / 170→200px 起）
- 运行进度保留在采集页，审核就绪时显示「前往审核」横幅
- **修复**：审核页切换页签后排除勾选丢失——排除状态按「任务+轮次」记忆，
  同轮回访自动恢复，新一轮补抓才重置；提交补抓后离开再回来不再误显示
  「没有待审核任务」，而是提示任务补抓进行中
- **修复**：「排除并补抓」在原始目录图片数不低于目标数时（如复用同名旧任务目录、
  排除文件名失效）会被静默降级为「确认开始打标」，跳过补抓直接打标——现在补抓
  动作始终被尊重：替换数 = max(目标缺口, 实际排除张数)，无图可抓时回到审核页
  并明确提示，绝不自动进入打标
- **控件状态持久化（服务端）**：数据源勾选、各源标签、目标数量、内容分级、打标模式、
  触发词、任务名、补抓数量默认值——变更防抖自动保存 + 页面关闭 sendBeacon 兜底，
  存于 `data/ui_settings.json`（不使用 localStorage，跨浏览器/设备生效）；
  新增 `GET/PUT/POST /api/settings`（Pydantic 校验、来源白名单、合并写入）
- **页面版本过期提示**：长期开着的旧标签页在服务端升级后继续运行旧版界面（无新功能
  且不保存设置），页面加载时对比前端内置版本与服务端 `/api/version`，不一致时顶部
  显示醒目横幅并提供一键刷新
- **测试**：pytest 套件扩至 62 例（新增设置持久化 API 往返/校验/合并/白名单过滤）

## v0.3.0 (2026-09-24)

- **阶段化数据集生命周期**：数据集（任务）显式分为抓取/打标/组装三个阶段，
  **处于任意阶段都会出现在画廊**——进行中任务以「阶段徽标 + 进度」的 live 卡片展示，
  未组装的数据集可打开查看原图（打标状态实时标记），画廊有 live 卡片时自动轮询
- **审核补抓循环**：审核时可「排除并补抓」——被排除图片移入 `_rejected/` 并
  **重新抓取等量替换**，再进入下一轮审核，可多轮循环直到满意；抓取不足目标数时
  也可零排除补抓；补抓轮次的 Deduper 用 meta.jsonl 预置指纹，不会重下已保留图的近邻重复
- **任意阶段可重跑**：
  - `POST /api/datasets/{name}/stages/fetch` 补抓图片（走审核门，确认后**增量并入**
    数据集，`append_to_dataset` 只追加新条目，手工编辑/上传不丢失）
  - `POST /api/datasets/{name}/stages/caption` 重跑打标（默认只补未打标，
    `force=true` 覆盖全部；打标任务后台运行，前端 WS 实时进度）
  - `POST /api/datasets/{name}/rebuild` 重跑组装（保留记录的采集配置，重建后仍可补抓）
- 构建/补抓后的 `dataset_info.json` 记录原始采集配置 `cfg`，作为补抓参数来源
- 同名数据集同时只允许一个进行中任务；`GET /api/jobs`、`GET /api/jobs/{id}` 增加
  kind/stage/progress 字段
- 修复：审核阶段取消任务后流水线仍会继续执行打标和组装的问题
- **测试**：pytest 套件扩至 54 例（补抓循环/阶段重跑/画廊 live 卡片/增量并入/守卫）

## v0.2.0 (2026-09-24)

- **数据集画廊 CRUD**：编辑标注（PATCH）、单张重新打标（本地模型）、上传图片（含校验）、
  删除图片、删除/重建数据集；新增 `items.json` 清单（旧数据集自动降级兼容）；
  未完成打标的图像也进入数据集并在画廊标记「未打标」
- **多源并行抓取**：`fetch_multi` 每源一个线程（数量均分），共享 Deduper 加锁跨源去重，
  meta.jsonl 写入加锁；单源失败不影响其他源（事件上报）
- **Bing 修复**：补充 Accept-Language 头 + 切换 images/async 端点，解决部分查询返回
  无关内容的问题
- **测试**：pytest 套件 38 例（去重/校验/并行抓取/数据集组装/画廊 API），`requirements-dev.txt`
- 修复重启后发现的 `/api/jobs` 500（残留 cfg.tags 引用）

## v0.1.0 (2026-09-24)

- 首个版本：多源采集（danbooru/gelbooru/rule34xxx/bing，每源独立关键词）、
  人工审核环节、JoyCaption 本地打标（llama.cpp GGUF）、kohya 格式输出、
  Web 界面（进度/审核/画廊）
