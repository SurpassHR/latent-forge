# Rick & Morty 风格 Edit LoRA 源图筛选记录

本记录对应 2026-12-16 的源图采集与筛选任务。只生产真实摄影源图与审核材料，未调用 Nano Banana、未生成目标图、未创建最终 i2i 数据集，也未改动代码。

## 最终产物

MCP 服务实际使用的运行时数据根为 `/Users/xmsthc/Projects/Code/latent-forge/data`，原始图片与审核缓存位于该忽略目录，不进入 Git。

| 用途 | 运行时路径 | 图片数 | 图片总大小 | `_rejected` |
|---|---|---:|---:|---:|
| 训练池 | `/Users/xmsthc/Projects/Code/latent-forge/data/raw/rickmorty_style_edit_v1_start` | 120 | 302,010,913 bytes | 154 |
| Holdout | `/Users/xmsthc/Projects/Code/latent-forge/data/raw/rickmorty_style_holdout_v1` | 6 | 18,553,742 bytes | 60 |

归档报告：

- 目录：`/Users/xmsthc/Projects/Code/latent-forge/artifacts/20261216-rickmorty-source-curation`
- Manifest：`/Users/xmsthc/Projects/Code/latent-forge/artifacts/20261216-rickmorty-source-curation/manifest.json`
- 内容：`curation_report.md`、`curation_stats.json`、`train_selected.json`、`holdout_selected.json`、`rejected_index.json`、`manifest.json`，共 6 个文件、300,229 bytes。
- 清单中的 5 个文件已复算 size 与 SHA-256，均一致。

## MCP 采集与筛选摘要

- `studio_status`：Studio v0.16.0 可达；按任务指定的离线筛选路径使用 `ldp_fetch` → `ldp_contact_sheet(inline=True)` → `ldp_label` → `ldp_reject` / `ldp_curate` → `ldp_dataset_detail`。
- `ldp_list_datasets`：采集前两个目标目录均不存在，未覆盖其他数据集。
- 训练池：16 个批次（1 个初始 Google 探针、1 个 Bing、14 个 Google；其中后 5 个为补充批次），全部 `min_size=1024`、`ratings=g,s`，累计候选 274 张；最终入选 120 张，淘汰 154 张。
- Holdout：Google 7 次 + Bing 2 次，累计候选 66 张；最终保留 6 张，淘汰 60 张。Bing 回退返回的 24 张 CNC/手作烛台/ occupational therapy 课件均与摄影主题无关，已全部淘汰。
- 联系表：训练 `data/review/rickmorty_style_edit_v1_start/sheet-raw-1.jpg` 至 `sheet-raw-10.jpg`（外加同名 HTML）；holdout `data/review/rickmorty_style_holdout_v1/sheet-raw-1.jpg` 与 `.html`。全部候选均逐屏视觉审核。
- `ldp_curate` 训练池 dry-run：`selected=120, rejected=123, reserved=0`，framing/angle/background 缺口全部为 0；正式落盘 `selected=120, moved=123`。
- `ldp_reject`：训练池先移出 31 张硬性质量问题图，其余 123 张配额落选由 curate 移入 `_rejected/`；holdout 60 张全部由 `ldp_reject` 移入 `_rejected/`。

## 最终配比

| 维度 | 结果 |
|---|---|
| 内容类别 | 单人 55（45.8%）、多人互动 22（18.3%）、宠物/物品/食物 18（15.0%）、纯场景 25（20.8%） |
| 工具 framing | `close_up=24, upper_body=42, full_body=42, back=12` |
| 工具 angle | `front=54, three_quarter=36, profile=18, back=12` |
| 工具 background | `scene=84, sky=24, simple=12` |
| 来源 | Google 118 张（Pexels/免费 Unsplash）、Bing 2 张 |
| 方向 | 竖幅 83、横幅 35、原生 1:1 方形 2；覆盖常见竖向/横向比例，Pexels 原生 2:3/3:2 为主 |

Holdout 6 张覆盖：老人侧面读刊特写、低照度持烟斗老人近景、黑人长者窗光、纽约街头多人全身、室内女子与两只白犬、雨夜霓虹街景。

## 校验

- `ldp_dataset_detail` 回读：训练池 `images=120, rejected=154`；holdout `images=6, rejected=60`。
- `ldp_label` 回读：训练 `labeled=120/120`，`keep=120, reject=154`；holdout `labeled=6/6`，`keep=6, reject=60`。
- PIL `verify()` + `load()` 全部通过；训练短边最小 1080px，holdout 短边最小 3611px，全部 ≥1024px。
- MD5 重复 0；dHash Hamming ≤4 的近重复对：训练内部 0、holdout 内部 0、跨池 0。
- 两个 raw 根目录仅含 active 图片与 MCP 元数据/审核报告，文本文件未命中密钥模式。

## 淘汰原因

- 训练池 154 张：绘画/插画 10、水印 9、过度精修/AI 观感 9、图内销售文字 2、印刷海报干扰 1、合格但配额落选 123。
- Holdout 60 张：无关 Bing 回退批次 24、Unsplash+ 付费水印 5、插画 1、与训练候选 MD5 重复 2、合格备选未入选 28。

## 残余说明

- Bing 入选的 2 张来自 Pinterest/Squarespace 转载页，画面干净且无水印，但公开再分发授权未独立核验；正式发布前应核验或替换。
- 两次后续 Google Chrome relay 补充请求分别因 Google 无图链和 Chrome 窗口 ID 错误失败，未放宽分辨率或质量。
- `data/review` 下保留了筛选前训练候选联系表第 11–23 页作为可再生审核缓存；最终有效页为 1–10 及 holdout 第 1 页。
