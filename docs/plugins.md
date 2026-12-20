# 插件与标注数据集接口

Latent Forge 的后端隐私检测引擎或外部插件可以产生检测结果，并以独立的 **标注数据集**
（`datasetType: "annotation"`）保存。该类型只负责持久化检测结果与人工确认状态，不参与
T2I/I2I 训练，也不能作为合并数据集的来源；插件只需把结果提交到下面的 Studio API。
内置检测引擎与任务 API 见 [privacy-detection.md](privacy-detection.md)。

## 数据模型

- 每个标注数据集是一个独立 `collections` 记录（`dataset_type = 'annotation'`），元数据存
  `annotation_datasets`。
- `annotation_assets` 仅保存 `collection_id -> source_asset_id` 链接、来源集合、源图
  SHA-256 与尺寸；创建标注数据集不会新增 `assets` 行，也不复制或硬链接源图。后续源集合
  被移动或裁剪不会改变已保存的引用。
- 标注记录存 `annotations`：`collection_id`、`asset_id`、`source_asset_id`、`label`、
  `geometry`（`kind=bbox|seg`，归一化坐标）、`confidence`、`model`、`source_run`、
  `reviewed`、`created_at`、`updated_at`。同一张图可以有多条标注。
- 源资产被移入回收站、文件缺失或永久删除时，链接与标注保留，API 返回明确的
  `unavailable` 状态；旧版克隆资产数据集只读兼容，可通过迁移接口转换。

### 坐标约定（`normalized-v1`）

- 坐标空间：`normalized`，范围 `[0, 1]`，原点在左上角，x 向右、y 向下。
- `bbox`：`{"kind":"bbox","x":0.1,"y":0.2,"w":0.3,"h":0.4}`，`x/y/w/h` 为归一化位置与宽高，
  需满足 `w > 0`、`h > 0` 且不越界。
- `seg`：`{"kind":"seg","points":[[x,y], ...]}`，至少 3 个归一化顶点，按多边形顺序排列。
- 坐标相对于创建标注时源资产的 `current_path` 图像；显式携带源图导出时会重新校验
  SHA-256。

## HTTP API

- `POST /api/annotation-datasets` 从检测结果创建标注数据集：

  ```json
  {
    "name": "privacy_review",
    "parentId": null,
    "sourceCollectionId": "col-...",
    "model": "privacy-detector-v1",
    "sourceRun": "run-20261220-001",
    "detections": [
      {
        "assetId": "ast_...",
        "label": "face",
        "geometry": {"kind": "bbox", "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4},
        "confidence": 0.93,
        "model": "privacy-detector-v1",
        "sourceRun": "run-20261220-001",
        "reviewed": false
      }
    ],
    "assetIds": ["ast_clean_..." ]
  }
  ```

  `assetIds` 可选，用于把没有命中的图片也纳入标注数据集（导出时仍会生成空标注文件）。

- `GET /api/annotation-datasets` 列出标注数据集摘要（`assetCount`、`annotationCount`、
  `reviewedCount`、`model`、`sourceRun` 等）。
- `GET /api/annotation-datasets/{collection_id}` 读取数据集详情（含 `assets` 与 `annotations`）。
- `GET /api/annotation-datasets/{collection_id}/annotations?assetId=` 读取标注，可按图片过滤。
- `POST /api/annotation-datasets/{collection_id}/annotations` 手动新增标注。
- `PATCH /api/annotation-datasets/{collection_id}/annotations/{annotation_id}` 编辑
  `label` / `geometry` / `confidence` / `model` / `sourceRun` / `reviewed`。
- `DELETE /api/annotation-datasets/{collection_id}/annotations/{annotation_id}` 删除标注。
- `POST /api/annotation-datasets/{collection_id}/export` 或
  `POST /api/collections/{collection_id}/export` 导出标注归档。
- 标注 CRUD 也提供集合作用域别名：
  `GET/POST /api/collections/{collection_id}/annotations`、
  `PATCH/DELETE /api/collections/{collection_id}/annotations/{annotation_id}`。

## 训练与合并限制

- 标注数据集不能加入训练队列（含作为验证集），`POST /api/training/jobs` 返回 `400`。
- 不能作为 T2I/I2I 动态合并来源，`sourceCollectionIds` 校验会返回 `400`。
- 不能把已有集合直接切换为标注数据集，也不能把标注数据集切换为其他类型；也不能把普通素材
  直接移动/复制进标注数据集。标注数据集只能通过检测结果接口创建或手动维护标注。

## 导出归档格式

导出遵循 `AGENTS.md` 的归档规则：

- 位置：`<data_dir>/exports/<dataset>_annotation_<YYYYMMDD-HHMMSS>.zip`（ASCII slug，时间戳
  为本机时区）。
- 同名已存在时追加 `-02`、`-03`…，绝不覆盖；写入先落 `.part`，校验大小、SHA-256 和 ZIP
  完整性后再 `rename`。
- 同级 sidecar：`<archive>.manifest.json`。
- 默认只导出标注文件与源图引用/哈希，不复制图像；显式传入
  `{"includeImages": true}` 才携带源图并校验 SHA-256。
- 默认 ZIP 布局：

  ```
  annotations/0000.json
  annotations/0001.json
  dataset.json
  ```

  `annotations/NNNN.json` 记录源资产引用、源图 SHA-256、可用性与全部标注，
  `dataset.json` 记录数据集级元数据；携带图像时另含 `images/NNNN.*`，原样写入源图字节。
- manifest 字段：`schema`、`kind: "annotation-export"`、`created_at`（ISO 8601 带时区）、
  `source: "annotation-dataset"`、`sourceCollectionId`、`sourceRun`、`model`、`models`、
  `coordinateSpace`、`includeImages`、`layout`、`imageCount`、`embeddedImageCount`、
  `annotationCount`、`reviewedCount`、`archive`（文件大小与 SHA-256）以及 `files[]`
  （每个归档成员的 `path` / `size` / `sha256`）。
- 携带图像时按原始字节写入，不重编码、不改像素；若源图文件缺失或 SHA-256 与记录的
  `source_sha256` 不一致，导出失败而不是生成不可追溯的包。
- 完整字段、源图不可用语义与旧数据迁移见
  [annotation-datasets.md](annotation-datasets.md)。
