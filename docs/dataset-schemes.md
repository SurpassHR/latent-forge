# 数据集 scheme：动漫角色、真人、画风与景色

Latent Forge 现在用两个轴描述一次 LoRA 训练：

- **训练底座 preset** 决定像素：分辨率、桶范围、放大目标。
- **数据集 scheme** 决定语义：caption 省略什么、触发词是否有效、建议多少张、步数怎么长、从什么 rank 起步。

两者互不替代。同一个 Krea 2 / SDXL 底座可以训练动漫角色，也可以训练画风或景色；同一个 scheme 换底座时，只改变几何与模型容量。

参考实现：[perfectgf/lora-dataset-studio](https://github.com/perfectgf/lora-dataset-studio)。
它把 Character / Style / Concept 分开，并在 Character 下继续区分 human、animal、creature、object、anime。
本项目采用同样的“按学习目标拆策略”思路，但适配 kohya + Fizgig 的现有流水线，并显式增加“景色 / 场景”这一常用目标。
参考仓库没有单独的 Landscape 数据集类型，景色在那边通常落在 Concept 里；这里把它独立出来，因为地点 LoRA 的 caption 规则足够不同。

## 四种 scheme

| scheme | 学什么 | 触发词 | 建议图片 | 步数 | 起始 rank |
|---|---|---|---|---|---|
| `anime_character` | 动漫角色的脸、发型、眼睛、标志性造型 | 必填 | 12 / 25 / 50（最少 / 目标 / 上限） | 120×n，夹 1500–3500 | 32 / 32 |
| `real_person` | 真人授权的身份与体貌 | 必填 | 15 / 30 / 60 | 120×n，夹 1500–3500 | 32 / 32 |
| `style` | 画风、材质、渲染语言 | 不需要 | 20 / 50 / 120 | 50×n，夹 1500–3000 | 16 / 16 |
| `scenery` | 固定地点、地貌、场景语汇 | 必填 | 20 / 40 / 100 | 100×n，夹 1500–3000 | 24 / 24 |

rank 是起点，不是硬规则。底座、数据量、身份难度都会改变最佳值；先看 250 步一档的 checkpoint，再决定是否升 rank 或续训。

## Caption 规则

所有 scheme 的共同原则：

> LoRA 学到的是“所有图片里都固定、但 caption 没有解释”的东西。

因此 caption 要描述会变化的部分，省略应该绑定到触发词的部分。

### 动漫角色

省略：脸型、眼睛、头发、肤色、年龄、性别、体型，以及反复出现的标志性服装和配饰；同时不要写“动漫 / 插画 / 漫画 / 渲染”等媒介词。

描述：姿势、表情、视线、镜头角度、构图、场景、道具、光线；只有明显换了衣服时才描述服装。

### 真人角色

省略：脸、眼睛、头发、皮肤、年龄、性别、体型、族裔、永久性特征（痣、疤、纹身等）。

描述：姿势、表情、视线、镜头、构图、场景、可变服装、光线。

真人素材必须来自本人授权。这个 scheme 是一条数据处理策略，不构成对肖像权的许可。

### 画风 / 风格

省略：媒介、技法、渲染、线稿、笔触、纹理、胶片颗粒、整体调色、光照处理、艺术流派。

描述：主体、外观、姿势、服装颜色、物体、场景、构图、时间。

风格 LoRA 通常常驻，不需要触发词。组装时即使项目里仍记录着触发词，也不会把它写进训练 caption；采样 prompt 也不会自动前置触发词。用 LoRA 权重控制风格浓淡。

JoyCaption 即使收到“不要描述画风”的提示，仍常以 “Digital illustration of an anime-style …”
开头。style scheme 现在会在写入 caption 前去掉这类媒介开头，以及水印/UI 句；这只处理
style，不改变角色或景色 caption。

### 景色 / 场景

省略：地点名、地标、山体、建筑、标志性视角和固定构图。

描述：天气、季节、时间、机位、构图、前景/背景物体、人物（如果有）、光线方向与质感。不要描述画风或摄影风格。

如果训练的是“任意风景的审美”而不是一个具体地点，应改用 `style` 或未来的 concept scheme，不要用地点触发词。

## 在界面里使用

1. 新建数据集时选 scheme；已有数据集可在「数据集配置」里切换。
2. 切换 scheme 只改变打标与自检策略，**不会自动重写已有 caption**。界面会提示重跑打标。
3. 采集页的 scheme 会随任务记录；从数据集「开始」页去采集时会自动带上。
4. 生成训练包后，`preflight.md` 会显示 scheme、建议步数和起始 rank，并检查：
   - 动漫 / 真人 caption 是否提到固定外貌词；
   - 风格 caption 是否提到媒介、笔触或调色；
   - 图片数是否低于 scheme 下限或目标。

## 在 CLI / MCP 里使用

```bash
.venv/bin/python -m ldp.cli run --source danbooru --tags "example_character rating:general" \
  --name example_dataset --limit 30 --trigger example_character --scheme anime_character
```

`ldp_caption`、`ldp_build`、`ldp_pack`、`studio_create_job` 都接受 `scheme`。
不确定可用值时先调用 `ldp_schemes`；它同时返回图片数、步数公式和 rank 建议。

## 与参考仓库的差异

| 参考仓库 | Latent Forge |
|---|---|
| ai-toolkit 训练，Character / Style / Concept | kohya 配置 + Fizgig 训练队列 |
| 用数据库列记录 kind / subject_type | 用 `dataset_info.json` 与任务 marker 记录 scheme |
| 自动清洗 identity / style 词 | 先做 caption 泄露检查并给警告，保留人工判断 |
| 有 dedicated concept slider | 暂无；concept 可先用风格或角色路径手工控制 |

后续最值得补的是独立的 `concept` scheme（动作、物体、构图），以及可选的 caption 自动清洗。那需要明确的 concept 描述字段和更谨慎的误删防护，不能只加一个下拉框。
