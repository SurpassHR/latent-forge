# 标注数据集：源图链接与标注文件持久化

标注数据集（`datasetType: "annotation"`）是独立的集合类型，只保存标注文件与元数据，
通过链接引用源资产；它不拥有图像资产，也不参与 T2I/I2I 训练、验证或动态合并。

## 数据模型

- `collections`：一条 `dataset_type = 'annotation'` 的记录，用于集合树与回收站。
- `annotation_datasets`：数据集级元数据（`source_collection_id`、`model`、`source_run`、
  `coordinate_space`、`storage_mode`、创建/更新时间）。
- `annotation_assets`：仅保存源资产链接，不再保存克隆资产 id：
  `collection_id -> source_asset_id`，并记录 `source_collection_id`、`source_sha256`、
  `width`、`height`、`created_at`。创建标注数据集不会新增 `assets` 行，也不会复制或硬链接图片。
- `annotations`：标注索引（用于查询与旧接口兼容），持久化来源是磁盘上的标注文件；
  `asset_id` 在新数据集中等于 `source_asset_id`，旧数据保留克隆资产 id 以便兼容。
- 源资产被移入回收站、文件缺失或永久删除时，链接行与标注不会被级联删除；API 返回明确的
  `unavailable` 状态，标注仍可读取与导出。

## 标注文件

标注文件写入配置的数据目录（`LATENT_FORGE_DATA_DIR` 或默认 `data/workspace`）：

```text
<data_dir>/annotations/<collection_id>/
  dataset.json
  annotations/
    <annotation_id>.json
    <annotation_id>.r<revision>.<random>.json   # 更新产生的新版本，旧文件保留
```

- 路径只使用 ASCII 组件（`[A-Za-z0-9._-]`），先写同目录 `.part`、`fsync` 并校验大小与
  SHA-256，再以不覆盖目标的方式发布（`os.link` / 独占创建，失败回退）。目标已存在时拒绝覆盖。
- 创建标注写入 revision 1；更新写入新的 revision 文件；删除写入带 `"deleted": true` 的
  tombstone 文件。旧版本文件保留用于恢复与审计。
- `dataset.json` 记录 `collectionId`、来源集合、模型/运行、坐标空间与 `images[]`
  （`sourceAssetId`、`sourceCollectionId`、`imageSha256`、宽高、创建时间）。
- 每个标注文件至少记录：`sourceAssetId`、`sourceCollectionId`、`imageSha256`、
  `coordinateSpace`（`normalized-v1`，bbox 为 `x,y,w,h`，seg 为 `[[x,y],...]`）、
  `label`、`geometry`、`confidence`、`model`、`sourceRun`、`reviewed`，以及 `id`、
  `collectionId`、`revision`、`deleted`、`createdAt`、`updatedAt`。
- 读取数据集时会从标注文件同步缺失的链接与标注索引；数据库索引丢失后可由文件重建。

## API 响应

`GET /api/annotation-datasets` 与 `GET /api/annotation-datasets/{collection_id}` 保持原有字段，
并补充：

- 数据集：`storageMode`（`linked` / `legacy-cloned`）、`legacy`、`writable`、`linked`、
  `availableAssetCount`、`unavailableAssetCount`。
- 图片项：解析链接的源资产，返回源资产的 `id`、`assetId`、`sourceAssetId`、
  `sourceCollectionId`、`sourceSha256`、`sourceImagePath`、`thumbnailUrl`、宽高、尺寸等；
  并带 `linked: true`、`source`、`availability`（`available` / `trashed` / `missing` /
  `deleted`）、`unavailable`、`unavailableReason`。不可用时 `thumbnailUrl` 为空，
  但标注仍保留在 `annotations` 与计数中。
- 标注项：保留 `assetId`、`sourceAssetId`、`label`、`geometry`、`confidence`、`model`、
  `sourceRun`、`reviewed` 等原有字段，并补充 `sourceCollectionId`、`imageSha256`、
  `coordinateSpaceId`。

## 导出

`POST /api/annotation-datasets/{collection_id}/export` 与
`POST /api/collections/{collection_id}/export` 默认**只导出标注文件与源图引用/哈希**：

```text
annotations/0000.json
annotations/0001.json
dataset.json
```

- 不复制图像进 ZIP；`dataset.json` 与 `annotations/NNNN.json` 记录 `sourceAssetId`、
  `sourceCollectionId`、`imageSha256`、`availability` 与全部标注。
- 显式传入 `{"includeImages": true}` 时才会把源图原始字节写入 `images/NNNN.*`，并在
  `dataset.json` 与 sidecar manifest 中标记 `includeImages: true`、`layout:
  "annotations+images"`、`embeddedImageCount`。携带图像前会校验源图存在且 SHA-256 与记录一致；
  不可用或内容变化时拒绝导出。
- 默认导出在源图被回收、缺失或删除时仍成功，并在标注文件中记录 unavailable 原因，不静默丢标注。
- 归档命名 `<dataset>_annotation_<YYYYMMDD-HHMMSS>.zip`，同名自动追加 `-02` 不覆盖；
  先写 `.part`，校验 ZIP 完整性、大小与 SHA-256 后再 rename；sidecar
  `<archive>.manifest.json` 记录 `schema`、`kind: "annotation-export"`、带时区时间、
  `includeImages`、`layout`、`imageCount`/`linkedImageCount`/`embeddedImageCount`、
  `availableImageCount`/`unavailableImageCount`、`sourceImages[]`（源资产 id、来源集合、
  源图 SHA-256、可用性与对应标注文件）、`annotationCount`、`reviewedCount`、`archive`
  与逐文件 `files[]` 哈希。

## 旧数据兼容与迁移

旧实现为每张源图创建了克隆 `assets` 记录。启动时 schema 迁移会把旧
`annotation_assets` 保留为 `annotation_assets_legacy`，把源图链接复制到新的
`annotation_assets`，并把旧数据集标记为 `storage_mode = 'legacy-cloned'`：

- 旧数据集保持只读兼容：API 仍返回克隆资产的 `assetId` 与源资产 `sourceAssetId`，
  标注、源图和克隆资产均保留；写标注接口返回 400 并提示先迁移。
- 源资产不可用且克隆资产仍可用时，响应包含 `legacyFallback: true` 与 `legacyClone`，
  但顶层仍明确标记 `unavailable`。
- 迁移接口 `POST /api/annotation-datasets/migrate?dryRun=true`（或 JSON
  `{"dryRun": true}`，默认 dry-run）只返回计划与冲突；`dryRun=false` 时写入新的标注文件、
  切换为 `linked` 并保留源资产与克隆资产，
  不覆盖任何已有文件；目标文件已存在时报告 `conflict` 并跳过。

## 约束

- 标注数据集不能加入训练队列（含验证集），不能作为 T2I/I2I 动态合并来源，也不能切换为
  其他数据集类型；不能通过上传、选择集或集合转移接口直接写入素材。
- 回收或删除标注数据集不会删除源图或源资产；回收站清空只影响被回收的资产/集合。
