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

## 标注编辑器

在 Studio 中打开标注数据集里的图片（网格卡片 →「编辑标注」，或列表行 →「编辑标注」）会打开
标注编辑器。编辑器直接读取链接源图与标注文件，不复制或改写源图像素。

- **查看与选择**：画布显示当前图片的全部 `bbox` / `seg` overlay 与标签；可在画布或右侧列表
  选择标注，选中后显示控制点与检查器。
- **拖动编辑**：选中 `seg` 后可拖动任一多边形顶点；选中 `bbox` 后可拖动四角与四边共 8 个
  控制点或整体移动。拖动时实时更新 overlay 预览与归一化坐标，坐标限制在 `[0,1]`。
- **精确输入**：检查器可直接编辑 `label`、`reviewed` 以及 `bbox` 的 `x/y/w/h` 或 `seg` 的
  逐顶点坐标（`seg` 至少保留 3 个点）。
- **添加与删除**：工具栏可添加矩形（在图像上拖拽或单击放置）与多边形（逐点点击后按 Enter /
  双击完成）。选中标注后按 `Delete` / `Backspace` 或点击删除按钮删除；焦点位于
  `input` / `textarea` / `contenteditable` 时不拦截按键。
- **零标注图片**：没有检测结果、检测结果为空或用户删除全部误检的源图仍可作为数据集成员；
  详情、网格与编辑器都会显示该图片，打开后可直接新增 `bbox` / `seg` 标注。
- **保存与刷新**：保存时新建走 `POST`、修改走 `PATCH`（携带 `expectedUpdatedAt`）、删除走
  `DELETE`（写 tombstone）。成功后重新拉取数据集并派发 `lf:annotation-updated` 刷新集合计数与
  卡片；刷新页面或重新打开仍显示新位置。保存只新增标注 revision 文件，不修改图像、`assets`
  行或 `dataset.json`。
- **未保存保护**：存在未保存修改时，切换图片、关闭编辑器或离开页面会弹出确认提示；取消则保留
  当前草稿。
- **只读与不可用**：源图被移入回收站、源文件缺失、源资产被删除或图像加载失败时，编辑器显示
  明确的只读横幅与占位提示，已有标注仍可查看，工具栏/保存禁用，可随时返回列表。后端在源图
  不可用时同样拒绝新建/更新（`409`），且不写任何标注文件。
- **错误处理**：`409` 冲突（标注已被其他操作更新）、`404`、`400/422` 校验失败与网络错误都会
  显示可读提示，并保留未保存草稿供重试；错误信息不包含图像字节或标注内容。

后端校验补充：

- `PATCH /api/annotation-datasets/{id}/annotations/{annotation_id}`（及
  `/api/collections/...` 兼容路由）支持可选 `expectedUpdatedAt` 查询参数；与当前
  `updatedAt` 不一致时返回 `409`，成功更新会保证 `updatedAt` 严格递增。
- 几何校验要求 `kind` 为 `bbox` / `seg`，数值有限且位于 `[0,1]`；`bbox` 需 `w,h > 0`
  且 `x+w <= 1`、`y+h <= 1`，`seg` 至少 3 个 `[x,y]` 点；`bbox` 与 `seg` 字段互斥。
- 标注必须属于 URL 中的标注数据集（否则 `404`），且对应源资产必须存在且可用（否则 `409`）。
  更新只写标注 revision 文件，不允许修改图像。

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
