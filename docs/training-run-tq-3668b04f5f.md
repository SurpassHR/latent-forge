# 训练任务参数记录：tq_3668b04f5f

> 数据集：`decensor_anything_moss_edit_dedup` · LoRA：`decensor_anything_dedup_v1` · 运行节点：`Colab · Fizgig (kev.hu)` · GPU：`NVIDIA L4 (24GB)`
>
> 说明：任务 `tq_3668b04f5f` 已不在 2026-12-21 工作区迁移后的当前数据库中；以下参数取自该轮实际下发给 Colab Fizgig 的运行参数快照（`Fizgig run id: de061341192f`）及启动日志。

---

## 1. 任务与运行环境

| 参数 | 值 |
|---|---|
| 任务 ID | `tq_3668b04f5f` |
| Fizgig run ID | `de061341192f` |
| 数据集 ID / 名称 | `col-f33a9c93e4` / `decensor_anything_moss_edit_dedup`（i2i，94 对） |
| LoRA 名 | `decensor_anything_dedup_v1` |
| targetLora | `decensor_anything_dedup` |
| 训练模式 | `i2i` |
| Family | `moss_image`（`FAMILY_KIND`: Edit (original + edited photo pairs)） |
| 训练节点 | `srv-fizgig-colab-b86e4ab406` · Colab · Fizgig (kev.hu) |
| GPU | NVIDIA L4 (24GB) |
| 启动时间 | 2026-12-19 19:26:49（Fizgig 日志头，UTC） |
| 数据规模 | 94 items × 14 epochs = 1316 steps（94 steps/epoch，total batches 94） |
| 有效 Batch | 配置 `BATCH_SIZE="3"`，实际 I2I Edit 路径按 batch_size = 1 运行 |
| LoRA 结构 | rank 16 / alpha 16，168 个模块，16.5M 可训练参数 |
| 峰值显存（观测） | 16.68 GB / 24.15 GB（常驻约 11.5 GB） |

---

## 2. 核心训练参数

| 参数 | 值 | 说明 |
|---|---|---|
| `NETWORK_TYPE` | `LoRA (standard)` | 标准 LoRA |
| `NETWORK_DIM` | `16` | Rank |
| `NETWORK_ALPHA` | `16` | Alpha |
| `LOKR_FACTOR` | `"8"` | LoKr 参数（LoRA 模式下未使用） |
| `MOSS_LORA_SFT` | `true` | Train attention only（只训 attention 层） |
| `LEARNING_RATE` | `0.0002` | 目标学习率 2e-4 |
| `ADAPTIVE_LR` | `false` | 未开自动动态学习率 |
| `ADAPTIVE_LR_MIN` / `ADAPTIVE_LR_MAX` | `"1e-4"` / `"4e-4"` | 仅默认保留，未生效 |
| `LR_SCHEDULER` | `"cosine"` | 余弦退火 |
| `LR_WARMUP_STEPS` | `30` | 前 30 步线性预热 |
| `OPTIMIZER_TYPE` | `"muon"` | Muon 优化器 |
| `OPTIMIZER_ARGS` | `"adjust_lr_fn=match_rms_adamw weight_decay=0.01 momentum=0.95 nesterov=True ns_steps=5"` | |
| `MAX_GRAD_NORM` | `1.0` | 梯度裁剪 |
| `GRADIENT_ACCUMULATION` | `1` | |
| `BATCH_SIZE` | `"3"` | 实际有效 batch = 1 |
| `MAX_TRAIN_EPOCHS` | `"14"` | |
| `SAVE_EVERY_N_EPOCHS` | `1` | 每轮保存 `.safetensors` |
| `SEED` | `42` | |
| `FAMILY_EMA` | `"0.98 (recommended)"` | 实际：EMA ON, decay 0.98 |
| `MOSS_LOWNOISE_PCT` | `"11:7:40:8:3"` | 日志实况：约 11% 步数处于 clean end（sigma < 0.5） |
| `DATASET_MEGAPIXELS` | `"1.05"` | |
| `STAGE_MP` / `STAGE_UNTIL` | `"Off"` / `"30%"` | 未启用 |
| `CONTEXT_LORA_PATH` | `""` | 未加载上下文 LoRA |
| `CONTEXT_LORA_STRENGTH` | `"1.0"` | |

---

## 3. 精度 / 显存 / 编译 / 保存

| 参数 | 值（配置 → 实际） |
|---|---|
| `FAMILY_PRECISION` | `"Auto (fits your free VRAM)"` → `int8`（加载 `moss_image_base_bf16.safetensors`） |
| `BLOCKS_SWAP` | `"Auto (detect from GPU)"` → `0`（不换块） |
| `COMPILE_BLOCKS` | `"Auto"` → 主训练段 ENABLED（checkpoint outside）；Edit 参考条件步 eager |
| `SAVE_STATE` | `true` |
| `SAVE_STATE_ON_TRAIN_END` | `true` |
| `KEEP_LAST_N_STATES` | `"2"` |
| `LORA_OUTPUT_DIR` | `""`（默认 `/content/fizgig/output_loras`） |
| `RESUME_TRAINING` | `""`（从头训练） |

---

## 4. 数据集与打标

| 参数 | 值 |
|---|---|
| `LORA_NAME` | `decensor_anything_dedup_v1` |
| `FAMILY_KIND` | `Edit (original + edited photo pairs)` |
| `FAMILY_EDIT` | `true` |
| `FAMILY_EDIT_DIR` | `/content/fizgig/datasets/decensor_anything_moss_edit_dedup_start` |
| `FAMILY_EDIT_CAPTION` | `Remove the white censor bars over his penis.` |
| `FAMILY_EDIT_REF` | `/content/fizgig/datasets/sample_refs/decensor_anything_moss_edit_dedup/00_paste_20261219-034512.jpg` |
| `TRAIN_SUBFOLDERS` | `false` |
| `TRAIN_SUBFOLDER_REPEATS` | `false` |
| `MULTI_CAPTION` | `false` |
| `DATASET_CAPTION_EXT` | `".txt"` |
| `CAPTION_TRIGGER_WORD` | `""`（未指定触发词） |
| `ENABLE_BUCKET` | `true` |
| `BUCKET_NO_UPSCALE` | `true` |
| `CAPTION_DROPOUT` | `"Off"` |
| `TRAINING_MAPS` | `""` |
| `ENABLE_CACHE` | `true` |
| `MASKED_TRAINING` | `false` |
| `MASK_FLOOR` | `"0.1 (recommended)"` |
| `MASK_PRIOR` | `"Off"` |
| `FACE_BOOST` | `false` |
| `FACE_BOOST_AREA` | `"Face and hair"` |

---

## 5. 采样 / 验证集

| 参数 | 值 |
|---|---|
| 验证集 | `decensor_moss_edit_val_set`（`col-6387d65d01`，`i2i_val`） |
| 参考图 | 3 张：`ast_7f3c9a0cfdd0`、`ast_a24748bca611`、`ast_33dfc28f9a82` |
| `SAMPLE_ENABLED` | `true` |
| `SAMPLE_AT_FIRST` | `false` |
| `SAMPLE_CHECKPOINT` | `false` |
| `SAMPLE_EVERY_N_EPOCHS` | `2` |
| `SAMPLE_PAIRING` | `one_to_one` |
| `SAMPLE_MAX_OUTPUTS` | `"4"` |
| `SAMPLE_REFERENCE_DIR` | `/content/fizgig/datasets/sample_refs/decensor_anything_moss_edit_dedup` |
| `SAMPLE_REFERENCE` | `/content/fizgig/datasets/sample_refs/decensor_anything_moss_edit_dedup/00_paste_20261219-034512.jpg` |
| `SAMPLE_WIDTH` / `SAMPLE_HEIGHT` | `"1024"` / `"1024"`（实际按参考图比例出图，如 768×1344、832×1280） |
| `SAMPLE_STEPS` | `"30"` |
| `SAMPLE_CFG_SCALE` | `"4.0"` |
| `SAMPLE_SEED` | `"1234"` |
| `SAMPLE_NEGATIVE` | `worst quality, bad anatomy, watermark, jpeg artifact` |
| `CACHE_SAMPLE_MODEL` | `"auto"` |
| `FAMILY_PREVIEW_LOOK` | `true` |
| `FAMILY_PREVIEW_SMALL` | `false` |
| `FAMILY_TURBO_ON` | `true` |
| `FAMILY_TURBO_STRENGTH` | `"0.6"` |
| `__SAMPLE_LIVE` | `""` |
| `SAMPLE_PROMPT`（启动时编码 2 条） | 1. `decensor_anything_moss_edit_dedup, Remove the mosaic over the penises.`<br>2. `decensor_anything_moss_edit_dedup, Remove the censor bars over her pussy and his penis.` |

> 注：启动时因提示词去重只编码了 2 条；12-19 22:22 通过 `sample_override` 热更新为 3 条（Epoch 6 生效，但也因此走了单参考图），22:59 关闭 `sample_override`。

---

## 6. 其余未启用 / 默认参数

| 参数 | 值 |
|---|---|
| `KREA2_LOSS_WATCH` | `false` |
| `KREA2_PER_IMAGE_LR` | `false` |
| `KREA2_WARMUP_LOOK` | `false` |
| `KREA2_AUTO_RECAPTION` | `false` |
| `FAMILY_FAST_ID` | `false` |
| `RECAPTION_FIRST` | `"Training caption (person or character)"` |
| `RECAPTION_SECOND` | `"Exhaustive detail (person or character)"` |
| `RECAPTION_REVISE` | `true` |
| `FAMILY_SLIDER` | `false` |
| `FAMILY_SLIDER_SOURCE` | `"Photo pairs"` |
| `FAMILY_SLIDER_DIR` | `""` |
| `FAMILY_SLIDER_CAPTION` | `""` |
| `FAMILY_SLIDER_BASE` | `""` |
| `FAMILY_SLIDER_POS` | `""` |
| `FAMILY_SLIDER_NEG` | `""` |
| `FAMILY_SLIDER_ANCHORS` | `""` |
| `FAMILY_SLIDER_GUIDANCE` | `"3"` |
| `FAMILY_SLIDER_ANCHOR_WEIGHT` | `"1"` |
| `FAMILY_FT` | `false` |
| `FAMILY_FT_ROTATIONS` | `"10"` |
| `FAMILY_FT_SAVE_EVERY` | `"1"` |
| `FAMILY_FT_ROTATE_EVERY` | `"1"` |
| `FAMILY_FT_MAX_PARTS` | `"Auto - as few windows as fit"` |
| `FAMILY_FT_FUSED` | `true` |
| `FAMILY_FT_REG_DIR` | `""` |
| `FAMILY_FT_REG_MULT` | `"0.2"` |
| `METADATA_TITLE` | `""` |
| `METADATA_AUTHOR` | `""` |
| `METADATA_DESCRIPTION` | `""` |
| `METADATA_LICENSE` | `""` |
| `METADATA_TAGS` | `""` |
| `METADATA_TRIGGER_PHRASE` | `""` |
| `METADATA_THUMBNAIL` | `""` |
| `FAMILY_SUBJECTS` | `"1 subject"` |
| `FAMILY_SUBJECT_KIND` | `"From its captions"` |
| `FAMILY_SUBJECT_KIND2` | `"From its captions"` |
| `FAMILY_SUBJECT_KIND3` | `"From its captions"` |
| `FAMILY_SUBJECT_KIND4` | `"From its captions"` |
| `FAMILY_CONCEPT_DIR` | `""` |
| `FAMILY_CONCEPT_DIR3` | `""` |
| `FAMILY_CONCEPT_DIR4` | `""` |
| `FAMILY_PEOPLE_MODE` | `"Off - a normal LoRA"` |
| `FAMILY_MP_MANUAL` | `false` |
| `FAMILY_MP_FACECROPS_FIRST` | `true` |
| `FAMILY_SUBJECT_FIX` | `false` |
| `FAMILY_CONCEPT_BALANCE` | `false` |
| `FAMILY_DOP_TRIGGER` | `""` |
| `FAMILY_DOP_CLASS` | `""` |
| `FAMILY_DOP_TRIGGER2` | `""` |
| `FAMILY_DOP_CLASS2` | `""` |
| `FAMILY_DOP_TRIGGER3` | `""` |
| `FAMILY_DOP_CLASS3` | `""` |
| `FAMILY_DOP_TRIGGER4` | `""` |
| `FAMILY_DOP_CLASS4` | `""` |
| `FAMILY_REG_ON` | `false` |
| `FAMILY_REG_DIR` | `""` |
| `FAMILY_REG_MULT` | `"1.0"` |
| `FAMILY_REG_USE` | `"Match my training pictures"` |
