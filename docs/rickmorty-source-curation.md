# Rick & Morty 混合现实 Edit LoRA 源图独立审核记录

本记录对应 2026-12-16 对两个 raw 采集池的独立逐图视觉审核。审核以修订后的混合现实计划矩阵为准；旧的默认配额 `curate_report.json` / `labels.json` 结论只保留作历史记录，不再作为入选依据。

本任务只整理真实摄影源图与审核材料；未生成目标图、未调用 Nano Banana、未组装最终数据集，也未修改受版本控制代码。

## 最终产物

MCP 服务与 Studio 实际使用的运行时数据根为 `/Users/xmsthc/Projects/Code/latent-forge/data`。原始图片与审核缓存位于忽略目录，不进入 Git。

| 用途 | 运行时路径 | 活动 | `_reserve` | `_rejected` | 总媒体文件 | 总大小 |
|---|---|---:|---:|---:|---:|---:|
| 训练池 | `/Users/xmsthc/Projects/Code/latent-forge/data/raw/rickmorty_style_edit_v1_start` | 120 | 31 | 123 | 274 | 589,725,562 bytes |
| Holdout | `/Users/xmsthc/Projects/Code/latent-forge/data/raw/rickmorty_style_holdout_v1` | 6 | 19 | 41 | 66 | 116,963,777 bytes |

最终审核快照（新建，未覆盖旧归档）：

- 目录：`/Users/xmsthc/Projects/Code/latent-forge/data/review/rickmorty_style_edit_v1/20261216-rickmorty-source-review-02`
- Manifest：`/Users/xmsthc/Projects/Code/latent-forge/data/review/rickmorty_style_edit_v1/20261216-rickmorty-source-review-02/manifest.json`
- 内容：`review_report.md`、`per_image_labels.json`、`coverage_training.json`、`holdout_validation.json`、`operation_summary.json`、`contact_sheets.json`、`active_media_verification.json`、`manifest.json`，共 8 个文件、695,891 bytes。
- Manifest 列出 7 个清单文件，合计 694,045 bytes；逐个复算 size 与 SHA-256 均一致，Manifest 自身 SHA-256 为 `b848fff1bf2a7eb5baa147cae3f331bfa36f6d627aa023293c5be278ae69a136`。

## 审核与整理摘要

- 审核前置：herdr-kanban 任务 `tld2gyl` 已完成，采集写盘停止后才开始读图与整理。
- 初始状态：训练池 `active=120 / _rejected=154 / _reserve=0`；Holdout `active=6 / _rejected=60 / _reserve=0`。
- 逐图复核：实际查看全部活动与旧 `_rejected/` 联系表（训练旧 13 页、Holdout 旧 5 页），并在整理完成后重新生成并逐屏查看最终联系表（训练 10 页、Holdout 1 页）。所有 274 + 66 条标注已独立重写，旧 verdict/结论被 V2 审核结果覆盖。
- 训练池：`ldp_restore` 从旧 `_rejected/` 取回 47 张最终入选，另有 25 张取回后转入 `_reserve/`；`ldp_reject` 将活动区 41 张明确不合格图移入 `_rejected/`；`ldp_curate` 在禁用默认配额干扰后执行安全落盘，将合格剩余图移入 `_reserve/`。
- Holdout：`ldp_restore` 取回 1 张餐馆餐桌强遮挡图入选，18 张合格候选与原活动区 1 张落选图进入 `_reserve/`；`_rejected/` 保留 41 张不合格图。
- 未调用 `ldp_fetch` 补采；所有筛除均来自已有候选，且无静默删除。
- `ldp_curate` 内置默认配额（full/upper/close/back 与 front/3q/profile/back/background 等）与修订计划不一致。为避免默认配额再次替入选名单做决定，先按实际看图确定名单，再临时归一化 keep 标签使默认配额上限不生效，仅用 `ldp_curate` 执行 `_reserve` 移动，随后恢复准确 V2 标签。因此 raw 根目录内旧 `curate_report.json` 不是权威报告；上述审核快照目录才是权威记录。

## 120 张训练源图配比

| 维度 | 目标 | 实际 | 差异（实际 - 目标） |
|---|---|---|---|
| 人物与交互 — 单人实景 | 68（55–60%） | 65（54.2%） | -3 |
| 人物与交互 — 多人实景交互 | 32（25–30%） | 35（29.2%） | +3（在计划区间内） |
| 人物与交互 — 强遮挡/接触 | 20（约 15%） | 20（16.7%） | 0 |
| 景别 — 特写/大头照 | 24（20%） | 24（20.0%） | 0 |
| 景别 — 半身/中近景 | 42（35%） | 39（32.5%） | -3 |
| 景别 — 全身/中远景 | 36（30%） | 39（32.5%） | +3 |
| 景别 — 大远景/环境人像 | 18（15%） | 18（15.0%） | 0 |
| 视角 — 正面 | 42（35%） | 36（30.0%） | -6 |
| 视角 — 3/4 半侧面 | 36（30%） | 27（22.5%） | -9 |
| 视角 — 正侧面 | 18（15%） | 18（15.0%） | 0 |
| 视角 — 背面/后脑勺 | 12（10%） | 29（24.2%） | +17 |
| 视角 — 俯拍/仰拍/斜角 | 12（10%） | 10（8.3%） | -2 |
| 背景 — 丰富真实环境 | 110（90–95%） | 110（91.7%） | 0 |
| 背景 — 纯色/简约/棚拍 | 10（5–10%，最多约 10） | 10（8.3%） | 0 |

现有合格候选池显著偏向背面街拍；在 simple 背景最多约 10 张的约束下，其余 rich 非背面候选已全部入选。上述角度与部分景别缺口为真实候选分布缺口，未用低质量图或伪造分类硬凑。若需进一步贴近角度矩阵，需要用户决定是否允许针对 front / three_quarter / angled 小批量补采，或放宽 simple 背景上限。

画幅：训练 120 张为竖幅 80、横幅 39、原生 1:1 方形 1；126 张活动图整体为竖幅 83、横幅 42、方形 1（覆盖 3:4/9:16、4:3/16:9 与 1:1）。

## Holdout 6 张与隔离校验

| 文件 | 难度/覆盖 |
|---|---|
| `google_4f2ca7853d4b5168.jpeg` | 近景/特写 + 真实室内背景（灯、窗、墙） |
| `google_8e1a8bf6414f075d.jpeg` | 全身 + 真实街面鞋底/接触阴影；双人实景交互 |
| `google_0a2f03edf34edb72.jpeg` | 雨雪夜景霓虹街景；双人撑伞背影与湿地反射，宽环境 |
| `google_bd7d0d3e66f10a73.jpeg` | 餐馆真实餐桌强前景遮挡；老年男性暖色室内 |
| `google_e8af10e7aed46021.jpeg` | 沙发 + 两只狗强遮挡/接触；复杂居家前景 |
| `google_1e07c2e836f02a35.jpeg` | 老年黑人男性窗边坐姿；真实家居与窗光，年龄/肤色多样性 |

隔离校验：对最终 126 张活动图逐文件实算 MD5 与 64-bit dHash。MD5 重复 0、dHash 重复 0、dHash Hamming ≤ 8 的近重复对 0；Holdout 与 120 张训练池无重合。

## 质量与工具校验

- `ldp_dataset_detail` 回读：训练 `images=120, rejected=123`；Holdout `images=6, rejected=41`；文件系统核对确认训练 `_reserve=31`、Holdout `_reserve=19`，且全部文件清单与逐图审核一致。
- PIL 读取全部 126 张活动图成功；短边最小 **1080 px**（门槛 512 px），所有活动图 ≥1024 px；最大宽高比 1.8963。
- 水印/授权风险：训练候选中的 Unsplash+ 网格水印图与 Holdout 候选中的 Unsplash+ 水印图均未入选；最终联系表逐屏复核未见水印、严重运动模糊、拼图边框。
- Studio real-window 人工检查：数据集库卡片显示训练 **120 张**与 Holdout **6 张**；分别打开两个 `去审核` 页可见 `当前 1 / 120` / `数据集原图 · 120 张` 与 `当前 1 / 6` / `数据集原图 · 6 张`，网格为最终活动图片。
- 最终联系表：训练 `data/review/rickmorty_style_edit_v1_start/sheet-raw-1.jpg` 至 `sheet-raw-10.jpg`（同名 HTML 配套），Holdout `data/review/rickmorty_style_holdout_v1/sheet-raw-1.jpg` 与 `.html`；审核快照中的 `contact_sheets.json` 给出文件清单、大小和 SHA-256。

## 残余说明

- `data/review` 下训练旧 `sheet-raw-11` 至 `23` 为历史缓存，不属于最终 120 张；最终有效页为 1–10 与 Holdout 第 1 页。
- 审核过程中的 MCP 调用、恢复/淘汰/保留文件清单及失败日志结尾（无失败）记录在审核快照的 `operation_summary.json` 与 `review_report.md`。
