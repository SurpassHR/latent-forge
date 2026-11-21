# 无职转生 × Krea 2 Turbo — 8 套角色 LoRA 训练集（任务记录）

本文件是这条任务的**唯一进度与遗留清单**。每完成一步就更新「进度」；有未完成项一律记进「遗留」，
不靠记忆。

## 1. 目标与硬约束

- 角色：鲁迪乌斯 / 洛琪希 / 艾莉丝 / 希露菲，**动画版形象**，成年 + 幼年各一套 = 8 套。
- 基座：**Krea 2 RAW 训练 → Turbo（8 步）出图与验收**；训练分辨率 1024，桶 512–2048/64，放大目标 1536。
- **只用动画正片帧（≥85%）+ 官方动画版权绘（≤15%）**；禁止小说插图（Shirotaka）、漫画版、同人/AI 二创、
  3D/手办/chibi、线稿设定画、画面里的字幕条/台标/OP-ED 字卡/次回预告。
- 触发词 = 番名简写 + 角色 + 形态：`mt_rudeus_adult` / `mt_rudeus_young` / `mt_roxy_adult` /
  `mt_roxy_young` / `mt_eris_adult` / `mt_eris_young` / `mt_sylphiette_adult` / `mt_sylphiette_young`。

## 2. 每套配额（成年 35–45 张 / 幼年 20–25 张）

| 维度 | 成年（40 张） | 幼年（22 张） |
|---|---|---|
| 构图 | 全身 14 / 半身 14 / 大头 8 / 背面 4 | 8 / 8 / 4 / 2 |
| 角度 | 正面 17 / 3-4 侧 12 / 纯侧 7 / 背面 4 | 10 / 6 / 4 / 2 |
| 背景 | 场景 28 / 远景 8 / 简单 4 | 14 / 6 / 4 |
| 其它 | 服装 ≥3 套、单套 ≤16；表情 ≥7 种；站姿 ≥10；单集 ≤6 张；同一镜头只留 1 帧 | 服装 ≥2、表情 ≥5、单集 ≤8 |

硬门：短边 ≥768、长宽比 0.45–2.2、非字幕/台标/宽景小人（角色 <15% 画面高）、多角色同框 ≤4 张且不被遮挡。

## 3. 已完成（本次提交）

| 项 | 位置 | 验证 |
|---|---|---|
| `krea2` 预设 | `ldp/presets.py` | `tests/test_curate.py::test_krea2_preset_exists…` |
| 抽帧 | `ldp/frames.py` + `ldp_frames` | `tests/test_frames.py`（探测条/场景切分/幂等/元数据） |
| 逐张标注 | `ldp/labels.py` + `ldp_label` | `tests/test_curate.py`（字段校验/覆盖率） |
| 配额挑选 | `ldp/curate.py` + `ldp_curate` | `tests/test_curate.py`（稀缺桶优先/硬门/幂等/缺口报告） |
| 联系表 | `ldp/sheet.py` + `ldp_contact_sheet` | `tests/test_sheet.py` |
| 导入 | `ldp/ingest.py` + `ldp_import` | `tests/test_ingest.py` |
| MCP 往返 | `ldp/mcp_server.py` | `tests/test_mcp.py`（工具注册 + label→curate→sheet） |

## 4. 流水线（MCP）

```
ldp_frames(name, videos=[…], probe_only=True)     每集 12 帧探测条 → 定 skip_start/skip_end
ldp_frames(name, videos=[…], skip_start=…, per_episode=40)
ldp_contact_sheet(name, page=n)                   我看图，一屏 12 张
ldp_label(name, {文件: {framing, angle, background, verdict}})
ldp_curate(name, target=25)                       配额挑选；缺桶回第 2 步补抽
ldp_normalize(name, preset="krea2")
ldp_caption(name, mode="long")                    ≈10s/张
ldp_build(name, trigger="mt_…")
ldp_pack(name, preset="krea2", repeats=10)        → preflight.md
```

## 5. 实测时间轴与字幕带（第一季 01–11，2026-10-17 复核）

- 11 集全部 1949s（32:30）、1920×1080 h264 24fps。
- **正片 ≈ 0:00–21:55；22:00 起是「無職転生」标题卡 + 字幕黑场 credit roll（22:10–23:40）；
  约 23:40 起是 B 站拼接的另一部动画 ED 与「切换下一集继续观看」水印，一直糊到 32:30。**
  第 01、05 集分别核对一致（ED 标题卡都在 22:00）。
- 第 01/02/05 集前 4 分钟**没有 OP 画面**（本季无独立 OP，OP 歌当插曲用），所以 `skip_start` 不必留 1:40。
- **抽帧窗口：`skip_start=5, skip_end=660`（≈0:05–21:29）**。此前记的「正片到 23:00 / skip_end=570」是错的，
  那样会把标题卡和 credit roll 抽进来。
- 字幕烧录在画面底部。**底部裁 11%（1080→961）可完整去掉中文+日文两行字幕**，主体不受影响
  （第 01 集裁前裁后逐像素带比对确认）。

## 6. 本轮工具改动

| 改动 | 位置 | 验证 |
|---|---|---|
| 抽帧改为**跨全片均匀取样** | `ldp/frames.py` `_spread` + 候选池上限 `CANDIDATE_POOL` | `test_spread_picks_across_the_episode_not_the_opening_minutes` |
| 新增 `ldp_crop`（裁字幕 / 还原原图） | `ldp/mcp_server.py` | `test_ldp_crop_removes_a_subtitle_band_and_can_undo_it` |
| 预检的触发词判据改读 `.txt` | `ldp/trainpack.py` `preflight` | `test_trigger_check_reads_the_txt_the_trainer_actually_gets` |

**抽帧取样是真 bug**：原实现按时间顺序取满 `per_episode` 就 `break`。第 05 集实测 20 帧
**全部来自开头 90 秒的同一个车厢场景**——等于每套数据集只采片头。修好后同样 20 帧覆盖整集
（车厢 → 艾莉丝特写 → 走廊 → 结尾）。`test_docs_and_config_only_name_real_tools` 要求工具
必须写进 `docs/mcp.md`，`ldp_crop` 已加。

**预检误报**：`items.json` 存的是不带触发词的裸描述，`preflight` 优先读它，于是所有用
`ldp_build` 组装的数据集都会报「0% 的 caption 以触发词开头」。改成先读训练器真正吃到的
`.txt`（触发词 + 描述）后消失。

## 7. 进度

- [x] `krea2` 预设 + 抽帧/标注/配额/联系表/导入 五个工具 + 测试（`./start.sh test` 全绿 274）
- [x] 片源盘点：只有 **第一季 01–21**，12–21 仍是半包（`ffprobe` 能读时长、seek 失败）；S2/S3 未到。
- [x] 时间轴 + 字幕带实测（§5）与工具修复（§6）
- [x] **`mt_rudeus_young_v1` 已组装**（28 张，Krea 2 训练包已生成）
- [ ] 艾莉丝幼年（第一季 05–11 + 12–21）
- [ ] 希露菲幼年（第一季 02–04 为主，素材最薄）
- [ ] 洛琪希成年（第一季素材充足，她全程成年形象；第一季**没有**幼年洛琪希）
- [ ] 4 个成年套（S2/S3）

### 7.1 `mt_rudeus_young_v1` 明细

| 项 | 值 |
|---|---|
| 候选 | 220 帧（第一季 01–11，每集 20，`skip 5/660`）+ Google 抓取 110 张 |
| 逐张审核 | 330 张全部标注（`labels.json`），通过 49、废 281 |
| 配额挑选 | `target=40, min_short_edge=640, max_per_episode=6` → **入选 28 张** |
| 入选构成 | 构图 全身 9 / 半身 11 / 特写 8；角度 正面 18 / 3-4 侧 6 / 纯侧 1 / 背面 3；背景 场景 19 / 天空 5 / 简单 4 |
| 字幕裁切 | 5 张带烧录字幕，`ldp_crop bottom=0.11` 全部裁掉（原图留 `_original/`） |
| 几何整理 | `ldp_normalize preset=krea2` → `_norm/` 3 张（其余已在长边上限内） |
| 打标 | 本地 JoyCaption `mode=long`，28/28，均值 603 字符 |
| 组装 | `ldp_build trigger=mt_rudeus_young` → `data/dataset/mt_rudeus_young_v1/` |
| 训练包 | `ldp_pack preset=krea2 repeats=10` → `train_network.toml` + `preflight.md`（状态 `warn`） |

预检剩余两条告警（均为真实限制，非阻塞）：6 张短边 720–1013 < 1024（训练时拉升，或走 `ldp_upscale`
放大阶段）；25% 的图在桶内裁掉 >3%（1920×1080 与 2048 桶网格不完全对齐，可把 `max_bucket_reso` 提到 2176）。

**只有 28 张而不是 40**，卡点在角度维度：正面 38 张远超配额上限 18，而 3-4 侧只有 7、纯侧只有 1、背面只有 3。
`ldp_curate` 的桶上限是按 `target` 比例算的，角度维度供不上，总数就被压到 28。

## 8. 遗留

1. **S2/S3 缺失** → 4 个成年套无法开工。
2. **12–21 集仍是半包** → `videos_in` 只挡 0 字节/`.part`，挡不住「下了一半的 mp4」；
   抽帧前先看 `probe()`，`probe_stills` 少于 12 张的集推迟。
3. **正片帧里全身照是结构性稀缺**：330 张候选里构图 `full_body` 只有 13 张（≈4%）。
   剧集是对话驱动的，绝大多数是特写/半身。**靠抽帧凑不出 14 张全身，必须走抓取**——
   本轮 Google（Chrome 转发）抓的官方立绘/设定图贡献了 8 张全身照。
4. **Bing 图源当前不可用**：`bing` 的 images/async 接口对任何查询都返回无关内容
   （实测 anime 查询返回海绵宝宝、Westlife 歌手），不能入库。**可用的是 `google`**：
   无凭据时自动走本机 Chrome 转发（`chrome_available()==True`），结果质量正常。
5. **抓取结果里绝大多数是成年版/周边/海报**：110 张里只有 8 张幼年全身可用。
   设定图（一张画布上多个视角）、亚克力立牌图、海报必须逐张剔除——多视角拼图会让模型学成「网格」。
6. **角度维度是下一轮的补充目标**：需要更多 3-4 侧 / 纯侧 / 背面。可行做法：
   （a）用 `無職転生 ルーデウス 横顔/後ろ姿` 之类关键词再抓；
   （b）对第一季 05–11 再抽一批（跨集均匀取样已修好，纯侧镜头主要出现在对话场景）。
7. **联系表审图的边界**：12 张/屏足以判「废/不废」（字幕、构图、水印、成年 vs 幼年），
   但**不足以稳定区分同为幼年、发色相近的角色**（尤其希露菲与其他小孩）。希露菲那套要
   单图放大核对身份，必要时由你指定主场集数。
8. **`ldp_curate` 的 `max_per_episode` 对抓取图会被误判**：抓取图没有 `episode` 字段，
   `_episode_of` 会从文件名哈希里取到前几位数字当集号（如 `google_47d774...` → 47）。
   目前不绑约束，但同哈希前缀的图会被归到同一「集」。
9. **`train_network.toml` 是 kohya 格式**，Krea 2（12B DiT）实际训练建议 ai-toolkit / musubi；
   桶参数照抄本文件产出的值。

## 9. 训练配方（Krea 2）

RAW 基座、1024、batch 1、LR 1e-4、linear LoRA dim/alpha 32（或 LoKr 预设）；40 张 × repeats 10
≈ 2000 步，每 250 步存 checkpoint（1600/1750/2000/2250）；Turbo 8 步、guidance 0 出图，
用固定 12 条 prompt（3 构图 × 2 角度 × 2 服装）同 seed 对比「无 LoRA」基线。
风格锁定：纯动画帧会绑定 TV 作画，跨季混用时单季占比 ≤60%。
