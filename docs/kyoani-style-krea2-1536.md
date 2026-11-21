# 京阿尼（KyoAni）风格 LoRA × Krea 2 · 1536 桶（任务记录）

本文件是这条任务的**唯一进度与遗留清单**。每完成一步就更新「进度」；有未完成项一律记进「遗留」，
不靠记忆。

## 1. 目标与硬约束

- 风格：**京阿尼（京都动画）作畫风格**——不是某一个角色，是这一家 studio 的笔触。
- 底座：**Krea 2**（RAW 训练 → Turbo 推理），**bucket size 1536**。
- 素材范围：Danbooru 上带 `kyoto_animation` studio tag 的图，**外加 5 部 KyoAni 作品**
  （`k-on!` / `violet_evergarden` / `free!` / `hyouka` / `tamako_market`）作为风格面。
- 必须覆盖：**landscape（横构图/风景）、portrait（竖构图）、fullbody（全身）**，以及
  近景/中景、背影、天空/户外场景等不同远近。
- 抓取 → 打标 → 组装 → 训练包，全流程走本仓库既有流水线。

## 2. 关键决策与依据

### 2.1 新增底座预设 `krea2-1536`

仓库原有的 `krea2` 预设是 **1024 桶**（resolution 1024 / 桶 512–2048/64 / 放大目标 1536）。
任务要求 bucket size = 1536，于是新增一档（照 `moss-image-1536` 的先例）：

| 字段 | 值 |
|---|---|
| resolution | 1536 |
| min/max_bucket_reso | 768 / 3072 |
| bucket_reso_steps | 64 |
| upscale_short_edge | 2048 |

`ldp/presets.py` + 别名 `krea-1536`；测试 `tests/test_curate.py::test_krea2_1536_preset_uses_the_wider_bucket_grid`。

### 2.2 为什么主源是 Danbooru 而不是 Google

- Danbooru 的 **`kyoto_animation` 就是 studio tag**（436 张），另有 `k-on!` 27.5k /
  `violet_evergarden` 1.2k / `free!` 2.2k / `hyouka` 3.7k / `tamako_market` 1.7k /
  `mob_psycho_100` 2.9k —— 每张都自带 `full_body` / `scenery` / `outdoors` / `sky` /
  `from_behind` / `depth_of_field` 等构图与背景标签，可以按维度精确抓。
- Google Images 走 Chrome 中继实测可用，但返回的多是**新闻配图与海报**（实测 anime 查询命中
  知乎/新闻站缩略图，多在 255×600 ~ 720×1280），尺寸小、内容杂，进不了训练集。
- 本机**没有 ComfyUI**（`./start.sh status` 报 8188 不可达），所以不能靠放大把 850px 样本救回来
  —— 采集阶段必须直接拿**原图**（`full_res=True`）。

### 2.3 两个踩过的坑

1. **Danbooru 匿名查询最多 2 个 tag**。第一轮把 `rating:general` 也当 tag 发出去
   （`kyoto_animation` + `full_body` + `rating:general` = 3 个），
   26 条 framing 查询全部报 `ValueError`。**`ratings="g,s"` 参数已经在客户端过滤了**，
   这个 tag 本来就是多余的 —— 去掉后 framing 查询全部正常。
2. **第一轮抓到的是 850px sample**（`prefer_sample=True` 的默认值）。
   桶是 1536，样本像素不够。已按 URL 里的 `/sample/` 路径把 23 条样本记录连同文件删掉
   （`_rejected/` 不收它们，meta.jsonl 的行也去掉），重抓时就会拿原图。

### 2.4 清洗：为什么先剔 596 张

风格 LoRA 最怕**画面里的文字**——签名、日文吐槽、汉化字幕会变成高频特征被学进去。
Booru tag 只能覆盖上传者认真打标的那部分，所以做了两层：

- **标签层**（`/tmp/apply_filter.py` 口径，已落进 `data/raw/kyoani_style_v1/_rejected/`）：
  `text`（commentary / english_commentary / signature / logo / artist_name …）269 张、
  `crowd`（5+ 角色）19 张、`nsfw`（nude / bikini / swimsuit / large_breast …）38 张、
  `panel`（comic / multiple_views / character_sheet）6 张、`layout`
  （border / letterboxed / monochrome / copyright_notice / sign / profile / chibi）63 张。
- **caption 层**（`/tmp/caption_text_scan.py`）：JoyCaption **看得见画面里的字**，
  用它的原话反查（`the text "…"` / `signature` / `is written in` / `kanji` 等），
  能抓出 tag 漏掉的、没打 `bad_id` 的水印图。

## 3. 进度

- [x] `krea2-1536` 预设 + 测试（`./start.sh test` 全绿）
- [x] 修 `ldp/cli.py` 的模型目录查找（原来只看项目根，漏掉同级
      `lora-dataset-pipeline/models`，导致 `./start.sh caption` 直接 FileNotFoundError）
- [x] 采集：Danbooru 两轮共 **745 张**（6 部 KyoAni 作品 × 24 组 (作品, 构图) 查询）
- [x] 清洗：标签层 + caption 层共剔掉 **684 张**（见 §2.4），剩 **61 张**全部可用
- [x] 按配额挑选（`ldp_curate`）：候选 349 → 入选 **117 张**
- [x] 打标：JoyCaption `long` 模式，**117/117 张，0 失败**（≈10s/张，约 20 分钟）
- [x] 几何整理（`krea2-1536`）：`ldp_normalize` → 34 张进 `_norm/`（去边框/限长边），27 张原样
- [x] 组装（`ldp_build`）：**61 组 jpg/png/webp + txt**，caption 覆盖率 100%，触发词 `kyoani_style`
- [x] 训练包（`ldp_pack`）：`train_network.toml` + `preflight.md`，状态 **warn**

### 3.1 最终数据集

| 项 | 值 |
|---|---|
| 位置 | `data/dataset/kyoani_style_v1/`（61 组配对文件） |
| 触发词 | `kyoani_style`（每行 `kyoani_style, 描述`） |
| 短边 | min 1080 / **中位 1755** / max 2589 |
| 构图 | 横 14 / **竖 43** / 方 4 |
| 短边 < 1536 | 21 张（会在训练时被拉升，见「遗留」2） |
| 桶内裁剪 | 中位 1.8%，最大 3.2% |
| caption | 61/61，均值 611 字符 |
| 底座预设 | `krea2-1536`：resolution 1536、桶 768–3072/64 |

预检只剩一条告警（真实限制、非阻塞）：21 张短边 <1536。

## 4. 遗留

1. **`close_up` 只有 3 张、`three_quarter` 0 张**：Danbooru 上 `kyoto_animation close-up` 全站
   只有 2 条、`three_quarter_view` 0 条 —— 近景与 3/4 侧是这套素材的**结构性稀缺**，
   不是抓取不够。下次补 `portrait` / `upper_body` / `cowboy_shot` 专项查询。
2. **本机没有 ComfyUI**：`ldp_upscale` 跑不了。短边 <1536 的图在训练时会被普通重采样拉上去，
   质量不如扩散放大（实测中位短边 1448，有 86 张 <1024）。**上 GPU 机器后建议补跑放大步**。
3. **本机的正片视频是《无职转生》（Studio Deen），不是京阿尼**——已核对第 2 集画面确认，
   因此没有拿它当素材。京阿尼作品的正片如果能拿到，`ldp_frames` 抽帧是最干净的风格来源
   （真正的 TV 作画，比同人图干净得多）。
4. **Danbooru 样本图的 850px 上限**：`full_res=True` 已经拿到原图，但原图本身小的
   （<1024 短边 86 张）仍偏多，`ldp_normalize` 只限长边不放大会把它们留小。
5. **触发词**：默认用 `kyoani_style`（`data/dataset/kyoani_style_v1/`），
   换词只要 `ldp_build(trigger=…)` 重建即可。
6. **清洗把 745 张压到 61 张，压缩比很高（13%）**，主因是「画面里有字」这条硬标准
   一次砍掉 269 + 34 张（签名/汉化/日文吐槽/标题/贴纸/emoji），其次是群像、NSFW、
   3D 渲染、分镜与加框。如果后续要**扩到 100+ 张**，优先补的是
   **正片帧**（`ldp_frames` 抽帧，没有水印也没有文字）——那是唯一能又快又干净地补量的路。
7. **`/posts.json?ids=…` 这个参数 Danbooru 会忽略**（返回最新 20 条而不是指定 id）。
   查单个帖子要用 **`/posts/<id>.json`**。踩过这个坑：一度给 9 张图写进了同一份错误元数据。

## 5. 流水线（MCP / CLI）

```
ldp_fetch(sources=["danbooru"], tags="kyoto_animation", limit=N)   # 按 (作品, 构图) 多轮抓
# 清洗：文字 / 群像 / NSFW / 分镜 / 加框 → _rejected/
ldp_curate(name, target=150, quotas={framing/angle/background})        # 按配额挑
ldp_caption(name, mode="long")                                      # 本地 JoyCaption ≈10s/张
ldp_normalize(name, preset="krea2-1536")                            # 几何整理（永不放大）
ldp_upscale(name, preset="krea2-1536")                              # 需要 ComfyUI，本机不可用
ldp_build(name, trigger="kyoani_style")
ldp_pack(name, preset="krea2-1536", repeats=10)
```
