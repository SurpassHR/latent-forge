# 遮一下（Mask Desk）

「遮一下」是集成在 Latent Forge Studio 中的本地图片打码工作台，由原 `fast-censoring`
工具移植并接入当前活动工作区的集合、素材与导出链路。它不是插件，也不需要单独启动服务：
浏览器侧画布负责交互与实时预览，FastAPI 侧提供同一套打码引擎给 API / MCP agent 使用。

页面采用 Studio 原生结构，而非嵌入原独立工具的整页外壳：沿用全局顶栏、工作区侧栏、Studio
设计令牌（蓝/绿强调色、Google Sans 字体、16px 卡片、原生 `.flow-modal-*` 弹窗与共享按钮/分段控件），
页面主体为「Hero + 左侧图像队列/输出卡片 + 右侧画布/打码记录卡片」的工作区布局。

## 入口与导航

- 左侧栏工作区级入口 **遮一下**（路由 `mask`，可拖拽排序，与 隐私检测 / 归档同级）。
- 素材右键菜单：图片资产 → **用遮一下打码**；多选 → **用遮一下打码**；
  集合右键菜单 → **用遮一下打开集合**（读取该集合最新原图，只读）。
- 遮一下页面不使用右侧 Agent dock，专注于画布与本机队列。

## 页面功能

- 本地导入：添加图片、文件夹、拖拽文件/文件夹、剪贴板粘贴（`⌘V` / `Ctrl+V`）、
  内置 4 张示例 SVG。
- 工具：马赛克（`M` / `1`）、高斯模糊（`G` / `2`）、心形贴纸（`H` / `3`）、
  直线条带（`R` / `4`）；支持涂抹笔刷与框选/直线。
- 画笔 / 光标模式（仿 Photoshop）：工具栏切换或 `B` = 画笔打码、`V` = 光标调整。
  画笔模式始终用当前打码工具绘制，不拦截已有区域；光标模式点击任意打码区域选中并
  移动、缩放、旋转（`Shift` 等比或 15° 步进），点击空白处取消选择；点击打码记录也会切到
  光标模式并选中该记录。
- 变换：选中已绘制的区域后可移动、缩放、旋转；`Esc` 取消拖动或取消选择。
  多选：光标模式下按住 `Ctrl`（或 `Cmd`）点击画布中的打码痕迹，或在打码记录列表中 `Ctrl`/`Cmd` + 点击可多选；
  也可以在画布空白处按住左键拖动出矩形选区，实时选中与选区相交的可编辑打码区域，按住 `Ctrl`/`Cmd`/`Shift` 拖动则叠加到已有选择。
  拖拽选区过程中按 `Esc` 或指针取消会恢复拖动前的选择，松手后保留本次框选结果；普通点击空白仍取消选择。
  多选后可批量修改颜色、画笔/条带粗细和强度，`Delete` 批量删除。
- 贴纸与条带：预设色板、自定义颜色、每次随机颜色；心形与条带均可在选中后改色并撤销。
- 笔刷范围环、粗细（条带最小 1px，画笔最小 10px）、力度/像素大小/模糊半径。
  按住 `Alt` 滚动鼠标滚轮可缩放当前画笔/条带粗细（仅画笔模式且工具支持大小时生效）。
- 画布缩放：按住 `Ctrl`（或 `Cmd`）+ 滚轮以鼠标指针位置为中心缩放图像（25%–800%）；
  普通滚轮不缩放，切换图片或重新载入时恢复适配视图。
- 画布平移：在画布上按住鼠标中键拖动，或按住 `Space` + 左键拖动，可移动当前画面。
- 每张图片独立撤销/重做（最多 80 步）；导出原图像素尺寸的 `<stem>-masked.png` /
  `<stem>-masked.jpg`，或全部打包为 ZIP。
- 本机持久化：IndexedDB 数据库按工作区隔离
  （`latent-forge-mask-desk:<workspaceId>`），刷新/重开自动恢复图片与打码记录；
  只有点击「清空全部图片」并确认才会清空持久化数据。
- 与数据集编辑器联动：导回工作区时上传的新资产会同时保存可编辑 `maskData` 与底图；在数据集中打开该图像（AssetEditor）后，点击底部「修改」即可直接继续调整马赛克/模糊/贴纸/条带并重新应用，无需回到单独的遮一下页面，也不额外增加独立按钮。
- 导入/导回工作区均沿用当前活动工作区，无需外部地址或 CORS 代理。

## 与工作区联动

### 从工作区导入（只读）

「从工作区导入」列出当前工作区的未回收、非标注集合（合并集合解析其来源子集合），
显示 `根 / 子集合` 路径与图片数。导入时通过 `/media/<assetId>/orig` 读取原图
（不可用时回退 `/media/<assetId>`）；若来源资产带有可编辑打码数据（`maskBaseUrl` / `maskData`），
则优先读取 `/media/<assetId>/mask-base` 作为干净底图，并恢复 `maskData` 到队列，再次导回不会丢失打码记录。
不写回来源集合或原资产。

### 导回工作区

「导回工作区」提供两种范围：

1. **导回当前图**：直接上传到已有集合或未归类，不新建集合；默认选中当前图片的来源集合
   （若仍可写）。同一图片 + 工作区 + 目标集合 + 格式在本次会话中不会重复上传。
2. **全部导回**：先在所选父路径下创建新集合（类型 `normal` 或 `t2i`），再逐张上传所有已加载
   图片；新集合名称默认 `<来源>_masked_<YYYYMMDD-HHMMSS>`，可修改。失败项重试时复用已创建的
   新集合，不重复创建或上传已成功项；全部成功后可「再次新建集合并导回」另建新集合。

约束：

- 始终以新文件名 `<stem>-masked.<ext>` 上传为新资产，绝不覆盖已有资产或原图。
- 标注数据集不可导入/不可作为目标；合并集合为只读视图，不能直接上传。
- 新建集合会拒绝复用已有 ID / 来源集合 ID，并校验父路径与上传后的 `collectionId`。
- 上传成功后只追加新资产到工作区，不修改原资产。
- 当前图没有打码记录时，导出面板会提示只保存当前像素、不包含可编辑打码数据。

### 数据集编辑器内联打码（AssetEditor）

导回工作区上传的新资产会同时保存可编辑 `maskData`（MaskEffect JSON 数组）与底图
（`maskBase`，通过 `/media/<assetId>/mask-base` 读取）。在数据集中打开任意图片时，
AssetEditor 底部保持原有操作栏（修改 / 裁切 / 打标 / SeedVR2 放大），点击 **修改** 即直接进入
内联打码编辑（无论是否已有打码数据，不跳转到单独的遮一下页面，也不新增独立「打码」按钮）：

- 已有 `maskData` / 底图的导出资产：加载底图与可编辑区域，可继续移动、缩放、旋转、删除或新增打码。
- 尚未打码的图片：以当前图像作为干净底图，从空白打码记录开始编辑。
- 点击 **应用打码修改** 会调用 `POST /api/assets/<assetId>/mask` 原位更新当前图像、缩略图、
  `maskData` 与底图，底图与 `orig_path` 保留，不会新增或删除图像。
- 内联打码工具栏在宽度不足、内容将溢出时自动隐藏按钮文字与快捷键标记，仅保留图标
  （悬停仍显示名称与快捷键）；宽度恢复后自动还原。
- `Esc` 先取消选中区域，再次按下返回查看模式；**取消** 丢弃本次修改。

## 后端 API

所有接口在 `/api/mask-desk` 下，使用 Studio 当前活动工作区（`X-Workspace-Id` 或
`?workspaceId=`）。会话与导出运行状态保存在后端进程内存中，服务重启后需重新打开会话。

| 方法与路径 | 说明 |
|---|---|
| `GET /collections` | 列出可导出的未回收非标注集合及解析后图片数 |
| `POST /sessions/open-collection` | 打开集合图片并创建打码会话（`collectionId`、`maxDimension` 默认 1600、`maxImages` 1..100、`includeSubcollections`、`variant`） |
| `POST /sessions/open-asset` | 打开单张工作区素材（`assetId`、`variant` = `current` 默认 / `orig`） |
| `POST /sessions/open-image` | 打开本地图片路径（供 API / agent 使用） |
| `POST /sessions/{id}/masks` | 追加或替换（`replace: true`）打码区域；返回新增 maskId、完整 masks 与预览 |
| `GET /sessions/{id}/preview` | 渲染当前预览 PNG（base64） |
| `POST /sessions/{id}/export-image` | 导出原尺寸图片到本地文件；默认拒绝覆盖来源文件（`overwriteSource: true` 才允许） |
| `POST /export` | 将一张或多张会话导出到工作区集合；返回 `complete`、`collection`、`uploaded`、`failed`、`operationKey` |
| `DELETE /sessions/{id}` | 关闭会话并释放内存 |

### 区域坐标与形状

- 坐标统一使用会话 **预览像素坐标**（左上角原点，`preview.width × preview.height`）。
- 公共字段：`mode`: `mosaic` | `blur` | `bar` | `heart`；`shape`: `rect` | `ellipse` |
  `polygon`（`heart` 固定 `rect`）；`label?`。
- 矩形/椭圆：`x`, `y`, `width`, `height`。
- 多边形：`points: [[x, y], ...]`，至少 3 点。
- 参数：`mosaic` 用 `pixelSize`（2..512，默认 10）；`blur` 用 `blurRadius`
  （0.5..512，默认 10）；`bar` / `heart` 用 `color`（hex，如 `#000000` / `#ff0000`）。
- 渲染时按原图比例映射回原始分辨率，并应用 EXIF 方向；输出文件名 `<stem>-masked.<ext>`。
- 单会话最多 500 个区域，内存中最多保留 60 个会话（超出按创建顺序淘汰）。

### 导出到工作区的幂等与重试

`POST /export` 接受 `sessionIds`（或单数 `sessionId`）、`targetCollectionId`、
`parentId` / `parentPath`、`collectionName`、`datasetType`（`normal` / `t2i`）、
`format`（`png` / `jpeg`）、`quality`、`operationId`、`forceNew`。

- 传 `targetCollectionId` 时只允许单会话，直接上传到该已有集合（含来源集合），不得与 `forceNew` 同用。
- 不传 `targetCollectionId` 时创建新集合；`forceNew: true` 时即使同名也生成唯一后缀 `-2` 等。
- 相同参数 + 相同 `operationId` 重试会复用已有运行：只补传失败项，不重复创建集合或重复上传。
- `operationId` 已绑定不同参数时返回 400。
- 被回收、标注或合并只读的目标集合会被拒绝；所有上传验证返回的资产 ID 为全新且落点为预期集合。

## MCP 工具

Studio 可达时 `ldp/mcp_server.py` 注册以下 9 个 `studio_mask_desk_*` 工具：

| 工具 | 作用 |
|---|---|
| `studio_mask_desk_collections` | 列出可用于只读导入的集合（含路径与图片数） |
| `studio_mask_desk_open_collection` | 打开集合创建会话；`inline=True` 返回首张预览图 |
| `studio_mask_desk_open_asset` | 打开单张素材创建会话；`inline=True` 返回预览图 |
| `studio_mask_desk_open_image` | 打开本地图片路径创建会话 |
| `studio_mask_desk_apply_masks` | 叠加打码区域（`replace=True` 替换）；`inline=True` 返回预览图 |
| `studio_mask_desk_preview` | 生成当前预览；默认 `inline=True` 返回 PNG image content |
| `studio_mask_desk_export_workspace` | 导出为工作区新资产 / 新集合，支持 `operation_id` 与 `force_new` |
| `studio_mask_desk_export_image` | 导出原尺寸本地文件 |
| `studio_mask_desk_close` | 关闭会话 |

## 验证

```bash
.venv/bin/python -m pytest tests/test_mask_desk.py tests/test_mask_desk_page.py -q
.venv/bin/python -m pytest tests/test_mcp.py -q -k mask_desk
npm --prefix frontend run build
```
