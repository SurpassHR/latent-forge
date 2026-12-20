# 插件与标注数据集接口

Latent Forge 的隐私检测结果以独立的 **标注数据集**（`datasetType: "annotation"`）保存。
该类型只负责持久化检测结果与人工确认状态，不参与 T2I/I2I 训练，也不能作为合并数据集的来源。
检测推理本身由外部插件/服务完成，插件只需把结果提交到下面的 Studio API。

## 数据模型

- 每个标注数据集是一个独立 `collections` 记录（`dataset_type = 'annotation'`），元数据存
  `annotation_datasets`。
- 创建时为每张源图写入独立的 `assets` 记录，并在 `annotation_assets` 保存稳定引用：
  `source_asset_id`、`source_collection_id`、`source_sha256`、`image_path`、`width`、`height`。
  新资产直接引用源图文件，不重编码、不覆盖原始数据集；后续源集合被移动或裁剪不会改变已保存的引用。
- 标注记录存 `annotations`：`collection_id`、`asset_id`、`source_asset_id`、`label`、
  `geometry`（`kind=bbox|seg`，归一化坐标）、`confidence`、`model`、`source_run`、
  `reviewed`、`created_at`、`updated_at`。同一张图可以有多条标注。

### 坐标约定（`normalized-v1`）

- 坐标空间：`normalized`，范围 `[0, 1]`，原点在左上角，x 向右、y 向下。
- `bbox`：`{"kind":"bbox","x":0.1,"y":0.2,"w":0.3,"h":0.4}`，`x/y/w/h` 为归一化位置与宽高，
  需满足 `w > 0`、`h > 0` 且不越界。
- `seg`：`{"kind":"seg","points":[[x,y], ...]}`，至少 3 个归一化顶点，按多边形顺序排列。
- 坐标相对于创建标注时源资产的 `current_path` 图像；导出时会重新校验源图 SHA-256。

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

- 位置：`data/exports/<dataset>_annotation_<YYYYMMDD-HHMMSS>.zip`（ASCII slug，时间戳为本机时区）。
- 同名已存在时追加 `-02`、`-03`…，绝不覆盖；写入先落 `.part`，校验大小、SHA-256 和 ZIP
  完整性后再 `rename`。
- 同级 sidecar：`<archive>.manifest.json`。
- ZIP 布局：

  ```
  images/0000.png
  annotations/0000.json
  images/0001.png
  annotations/0001.json
  dataset.json
  ```

  每张图片与同名编号的标注 JSON 成对；`annotations/NNNN.json` 记录图片路径、图片 SHA-256、
  源资产引用与全部标注，`dataset.json` 记录数据集级元数据，可据此完整重建。
- manifest 字段：`schema`、`kind: "annotation-export"`、`created_at`（ISO 8601 带时区）、
  `source: "annotation-dataset"`、`sourceCollectionId`、`sourceRun`、`model`、`models`、
  `coordinateSpace`、`imageCount`、`annotationCount`、`reviewedCount`、`archive`（文件大小与
  SHA-256）以及 `files[]`（每个归档成员的 `path` / `size` / `sha256`）。
- 源图按原始字节写入 ZIP，不重编码、不改像素；若源图文件缺失或 SHA-256 与创建时记录的
  `source_sha256` 不一致，导出失败而不是生成不可追溯的包。
