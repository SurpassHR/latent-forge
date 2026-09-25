# 数据集制作流水线 —— 实施方案与验收线

> 目标：从「抓到图」到「可训练的 LoRA 数据集」，每一步都能在这台机器上闭环或明确交给外部 GPU。
> 机器事实（2026-09-25 体检）：Apple M1 Pro / 16GB 统一内存 / 289GB 可用磁盘；
> **全机没有 torch、没有 kohya/sd-scripts、没有 ComfyUI、没有放大权重**；
> 唯一模型资产是 JoyCaption GGUF（约 5.4GB，≈6GB 常驻、≈10s/张）；
> ffmpeg-full 9.0.2（videotoolbox / zscale）、ImageMagick 7.1.2、Pillow 12。

## 1. 阶段图

```
本机                                                    外部 GPU（CUDA）
┌───────────────────────────────────────────────┐        ┌──────────────────────┐
│ fetch（去重 md5+dhash / 尺寸过滤 / meta.jsonl）│        │                      │
│   ↓                                           │        │  SeedVR2 等比放大     │
│ review（人工审核，✕ 立即删除）                 │        │  （ComfyUI /prompt   │
│   ↓                                           │        │    /history /view）  │
│ normalize（几何整理：去边框 / 限制长边）◀──────┼────────┼── 待实现(阶段④)      │
│   ↓                                           │        │                      │
│ caption（JoyCaption 本地打标）                 │        └──────────────────────┘
│   ↓                                           │
│ build（0000.jpg + 0000.txt，自动选 _hr/_norm） │        ┌──────────────────────┐
│   ↓                                           │        │  kohya/sd-scripts    │
│ pack（train_network.toml + 训练前自检）────────┼───────▶│  训练（本机没有）     │
└───────────────────────────────────────────────┘        └──────────────────────┘
```

**依赖顺序是硬的**：去重必须在任何像素变换之前（变换后 md5/dhash 失效）；几何整理在打标之前
（caption 必须对应最终像素）；放大在去重之后、可与打标并行（在不同机器上）；
`build` 自动按 `_hr` > `_norm` > 源文件 选取素材，`src` 始终保留原始文件名。

## 2. 已实现（本轮）

| 能力 | 入口 | 说明 |
|---|---|---|
| 训练底座预设（**可选**） | `GET /api/presets`；采集表单「训练底座」下拉；`JobConfig.preset` | `sd15`(512/256–1024/64)、`sdxl`(1024/512–1536/64)、`flux`(1024/512–2048/64，VAE 16 对齐)；`""` = 不启用，保持旧行为 |
| 几何整理 | `ldp normalize`；`POST /api/datasets/{n}/stages/normalize`；数据集页「几何整理」 | 去均匀边框（角落同色才算边框；不透明图最多裁 40%、透明边最多 90%）、长边上限 = `max_bucket_reso`、透明合成白底；**永不放大**；产物 `raw/<n>/_norm/`，日志 `normalize.json`，幂等可续跑 |
| 训练包 | `ldp pack`；`POST /api/datasets/{n}/stages/pack`；数据集页「生成训练包」 | 写 `train_network.toml`（`enable_bucket` / `resolution` / `min|max_bucket_reso` / `bucket_reso_steps` / `num_repeats` / `batch_size` / `shuffle_caption` / `keep_tokens` / `caption_tag_dropout_rate`）+ `preflight.json` + `preflight.md` |
| 训练前自检 | 同上（`preflight.md`） | 尺寸分布、桶内裁剪估计、caption 覆盖率、触发词首位率、md5 重复、打不开的文件、标签长尾；状态 `ok/warn/fail` |
| 自动流水线 | 采集表单选预设后 `POST /api/jobs` | 审核通过 → 几何整理 → 打标 → 组装 → 训练包，日志逐步可见 |

### 验收线（已用测试固化，`tests/test_trainpack.py` + `tests/test_stages.py`）

- 预设：未知/空值回落默认；桶参数都是步长整数倍；`resolution` 落在 `[bucket_min, bucket_max]`。
- 放大门控：短边 < `resolution` 才需要放大，目标短边 = `upscale_short_edge`（≤ `bucket_max`）。
- 几何整理：边框被裁掉（±1% 安全边距）、长边被限制、小图**不放大**、透明边裁掉并合成 RGB、
  二次调用走缓存不改文件 mtime、`overwrite=true` 才重做。
- 组装：数据集里的像素来自 `_norm`（`items.json.variant == "norm"`），`src` 仍是原始文件名。
- 训练包：TOML 含全部 kohya 键、`image_dir` 是绝对路径；自检能报出重复 md5、空 caption、
  损坏文件、极端长宽比（裁剪 >3%）并把状态判为 `fail`。
- 流水线：带 `preset` 的任务跑完 `done` 后，`raw/<n>/normalize.json`、`train_network.toml`、
  `preflight.md` 都存在，且 `dataset_info.json.cfg.preset` 记录了预设。

## 3. 已实现：阶段④ SeedVR2 等比放大 worker（v0.3.6）

**集成方式**：studio 直连 ComfyUI（方案 ①，`POST /prompt` → `/history` → `/view`），地址取
`$COMFYUI_BASE_URL` / 数据集页输入框（默认 `http://127.0.0.1:8188`）。

| # | 任务 | 状态 | 落地 |
|---|---|---|---|
| ④-1 | 放大清单：按预设门控（短边 < `resolution`） | ✅ | `ldp.upscale.plan_upscale`（纯本地，CLI `--plan-only` 可先看清单） |
| ④-2 | ComfyUI 客户端：上传/排队/轮询/取图，超时与可读错误 | ✅ | `ldp.upscale.ComfyUIClient`（`/upload/image`、`/prompt`、`/history/{id}`、`/view`） |
| ④-3 | 结果落 `raw/<n>/_hr/<同名>` + `_hr/manifest.json`，幂等/续跑/原图不动 | ✅ | `ldp.upscale.upscale_dir`；已有 `_hr` 跳过，`force` 重做，单张失败隔离 |
| ④-4 | API + UI：任务型阶段 + WS 进度 + 可达性提示 | ✅ | `POST /api/datasets/{n}/stages/upscale`、`GET /api/comfyui/status`、数据集页「等比放大」 |
| ④-5 | 视频：先放大 webm/mp4 再抽帧（时序一致、比逐帧便宜） | ⏳ | 未做；当前只处理图片，视频仍走「审核页截帧」 |

工作流不是照搬 minidream 的 JSON，而是由 `compose_workflow()` 生成同样节点结构的最小图：
`LoadImage → SeedVR2LoadDiTModel / SeedVR2LoadVAEModel → SeedVR2VideoUpscaler(batch_size=1, resolution=目标短边, color_correction=lab) → SaveImage`。
两个关键点已按分析结论处理：① 结尾用 **SaveImage**（`filename_prefix=lds_<stem>`）而不是
`PreviewImage`；② **不做** minidream 那条「先把长边压到 1024」的前置缩放——门控已经保证只有
低清图进队列，输入保持原样。

**验收线（`tests/test_upscale.py`，用本地 stub ComfyUI，无需 GPU）**

- 门控：短边 < `resolution` 才入队，目标短边 = 预设 `upscale_short_edge`；高分图 `needed=False`。
- 契约：工作流含四个端点所需节点，`SaveImage` 带前缀，`image/dit/vae` 链接正确。
- 落盘：`_hr/<同名>` 存在且**按源格式回写**（jpg→JPEG、png→PNG），尺寸来自 stub 的目标短边。
- 幂等：二次运行 `skipped=1` 且**没有再排队**；`force=True` 才重做；原图尺寸不变。
- 失败隔离：第一张模拟 OOM 失败、第二张成功；manifest 记录 `status=failed` + 错误文本。
- 不可达：客户端指向死端口时抛 `ComfyUIError("ComfyUI 不可达…")`，且不留下半个产物。
- API：`/api/comfyui/status` 可达性、阶段接口返回 `job_id`/`needed`、任务跑完 `done`、
  不可达时任务以 `error` 结束并带可读信息、无目标时是 no-op。

**仍待真机验证**：需要一个真实 ComfyUI（含 SeedVR2 节点与 3B FP8 / VAE 权重）来跑通一次
真图；离线链路已用 stub 全量验证。

## 4. 仍未决

1. **真实 ComfyUI 地址**：本机 `127.0.0.1:8188` 没有服务；地址填在数据集页输入框或
   `$COMFYUI_BASE_URL`。用户那份 `~/Downloads/.../SeedVR upscale.json` 是 7B +
   blocks_to_swap + sageattn，只能在 CUDA 机器上跑；studio 默认用
   `seedvr2_ema_3b_fp8_e4m3fn.safetensors` + `ema_vae_fp16.safetensors`（可用
   `$SEEDVR2_DIT_MODEL` / `$SEEDVR2_VAE_MODEL` / `$SEEDVR2_DEVICE` 覆盖）。
2. 阶段④-5：视频先放大再抽帧（时序一致、比逐帧便宜）尚未实现。
3. 训练侧（kohya）在哪台机器、用哪个版本，需要在那边验证 `train_network.toml`。
4. 放大结果目前是 `_hr/` 覆盖层（`build` 自动优先取用，原图可回退），不做原地替换。

