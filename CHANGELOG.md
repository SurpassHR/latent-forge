# Changelog

## Unreleased

### 提示词模板页面

- 在「训练模板」上方新增全局「提示词模板」入口与页面（侧栏、主页全局入口、顶栏标题与路由同步接入）：支持新建、编辑、复制、删除、搜索与复制提示词。
- 提示词模板可填写名称、说明、提示词正文与生成模型，并可为每条模板上传本地示例图或从当前工作区素材库选择生成示例图（支持替换与移除）。
- 后端新增全局提示词模板 API（`GET/POST/PATCH/DELETE /api/prompt-templates` 及 `POST/GET/DELETE /api/prompt-templates/{id}/image`），模板持久化到 `training_templates.json` 旁的 `prompt_templates.json`，示例图存放在 `prompt_template_assets/`，删除模板时同步清理示例图。

### Colab 状态自动同步与探活修复

- Colab 会话列表与余额改为后台定时自动同步（`sessions` / `usage`，约每 25 秒），并通过 `server.updated` 推送前端；不再依赖手动点击「检测连通性」，也不再只在启动/停止生命周期线程存活时更新。
- 修复手动检测在会话未运行时仍执行 45 秒 `colab exec` 的问题；修复 `_session_in_list` 参数传反导致活动会话判断永远失败的问题；探活失败时保留已知活动会话而不是覆盖为空。
- Colab runtime 新增 `lastSyncAt` / `lastProbeAt` 字段并在配置面板展示最近自动同步时间。

### 训练完成后自动关机修复

- 修复 Colab 任务开启 `shutdownAfterTrain`（「结束后关机」/「训后关机」）后在训练与 HF 归档完成时未停止 Colab 的问题：现在任务级开关或节点级 `auto_stop_after_train` 任一开启都会释放 Colab 会话；探活超时但仍有活跃会话或隧道时也能正确触发停止，HF 上传异常结束时同样会尝试释放。

### 训练模板页面

- 新增全局「训练模板」页面：支持新建、编辑、复制、删除与搜索训练模板，保存基座系列、训练模式、LoRA 命名、rank、epochs、分辨率、节点、远端 preset、高级参数 overrides 与采样/关机设置，并可一键带入「推送训练」弹窗。
- 后端新增全局训练模板 API（`GET/POST/PATCH/DELETE /api/training/templates`）与 `data/workspace/training_templates.json` 原子持久化存储；侧栏入口固定在「训练队列」上方，主页全局快捷入口与顶栏标题同步接入。
- 训练队列卡片与任务详情新增「存为模板」：弹窗确认名称/说明后调用 `POST /api/training/jobs/{job_id}/save-template`，自动从任务参数提取基座、模式、LoRA 基础名与版本、rank、epochs、MP、节点、preset、overrides 与采样/关机设置；MCP 新增 `studio_train_save_template` 工具（`job_id` 留空时取队列最新任务）。
- 模板编辑弹窗支持「UI / 编辑器」双模式随时切换：UI 模式将核心高级参数、schema 动态字段与自定义 overrides 全部渲染为输入框/下拉/开关等控件（可增删自定义参数），编辑器模式使用 Monaco Editor 直接编辑并校验完整模板 JSON（语法高亮、括号匹配、查找、格式化与实时语法诊断）；切换时双向同步并校验。

### 设置开关隐藏底部创作对话框

- 视图设置新增「显示底部创作对话框」开关（`appSettings.showPromptComposer`，默认开启）；关闭后隐藏底部提示词/创作输入框。

### I2I 数据集禁止直接放入单张图像

- 后端统一拦截向 I2I 集合直接上传、生成、复制、移动、修改归属、集合转移和从选择创建 I2I 集合的单图写入；仅允许通过图像配对池上传、创建/粘贴 Pair 或拆开/删除 Pair 操作。
- 前端上传、拖拽、粘贴单图、生成、移动/复制到集合与集合转移目标列表同步禁用 I2I 目标；I2I 集合隐藏「从其他集合加入」入口。
- 配对池上传与 `paste-pairs` 内部复制保留允许写入 I2I 的专用通道。
- 配对工作台移除「上传 Start / 上传 End」按钮与拖入文件上传入口；新增图片改为在关联的普通数据集中添加后再从集合装入。

### I2I 多选复制与 Pair 粘贴

- I2I 数据集多选图片后，右键「复制」改为子菜单：复制 Start、复制 End、复制 Pair、复制所有单张图片。
- 内部剪贴板支持 Pair 载荷；在 I2I 集合按 `Cmd/Ctrl+V` 可粘贴 Pair，合并只读集合与非 I2I 目标会拒绝。
- 后端新增 `POST /api/pairing/{collection_id}/paste-pairs`：按 SHA-256 复用或复制图片并创建配对，保留指令；重复配对跳过并返回失败明细。

### 集合原地复制粘贴（创建副本）

- 库 / 集合视图选中集合后按 `Cmd/Ctrl+C` 再 `Cmd/Ctrl+V`，改为在当前目录原地复制一份相同的集合（不再提示「暂无副本语义」并错误移动）；集合右键菜单与选择操作栏新增「创建副本」入口。
- 后端新增 `POST /api/collections/{collection_id}/duplicate`（`backend/services/collection_service.py`）：默认落在源集合同一父目录，支持显式 `parentId`（含 `null` 根目录）与 `includeSubcollections`，自动生成不重名副本名（`名称 副本`、`名称 副本 2`…）。
- 副本会独立复制集合配置（类型、触发词、方案、打标模式）、递归复制未归档子集合、克隆全部未归档素材文件与元数据（原图/当前图/HR/缩略图/裁切/打标/打码底图与 `maskData`）、复制合并数据集的 `collection_sources` 引用，以及 I2I 配对池/配对与标注数据集的源图链接和标注文件；删除或修改原集合不影响副本。
- 前端 `useFlowStore` 新增 `duplicateCollections`，同步写入集合、素材与 I2I 配对状态并刷新标注摘要；`tests/test_collection_duplicate.py` 覆盖普通集合/子树、合并集合、I2I 配对、标注数据集与校验错误。

### 遮一下（Mask Desk）本地打码工作台接入 Studio

- 新增工作区级侧栏入口「遮一下」（`mask` 路由，可拖拽排序，随工作区偏好持久化），以及资产/多选/集合
  右键菜单入口，可直接带着素材或集合打开。
- 页面按 Studio 原生页面形态重做，不嵌入原独立工具的整页外壳：沿用全局顶栏/侧栏、设计令牌、原生弹窗与共享按钮/分段控件。
- React 19 移植原 `fast-censoring` 画布引擎：马赛克 / 高斯模糊 / 心形贴纸 / 直线条带；涂抹、框选与直线创建；
  选中区域的移动/缩放/旋转（`Shift` 等比或 15° 步进）；笔刷范围环、粗细/力度、预设/自定义/每次随机颜色；
  逐图撤销/重做；原尺寸 PNG/JPG 导出与全部 ZIP 导出；IndexedDB 按工作区隔离保存，仅在确认清空时删除。
- 新增仿 Photoshop 的「画笔 / 光标」模式：工具栏切换或 `B`（画笔打码）/ `V`（光标调整）快捷键；
  画笔模式始终绘制，光标模式点击任意打码区域选中并移动/缩放/旋转，空白处取消选择；
  高斯模糊快捷键改为 `G`（数字键 1–4 保留）；支持按住 `Alt` 滚动鼠标滚轮缩放画笔/条带大小。
- 工作区联动：只读导入当前活动工作区的未回收非标注集合原图（支持合并集合解析与素材多选）；
  导回工作区支持单图上传已有集合/未归类与全部导回新建集合（`normal`/`t2i`），校验新资产 ID 与落点、
  拒绝回收站/标注/合并只读目标、失败重试复用已创建集合、支持再次新建集合，始终不覆盖来源资产；
  导回的新资产会同时保存可编辑 `maskData` 与底图，可在数据集中打开 AssetEditor 后点击「修改」直接继续调整。
- 从工作区再次导入带打码数据的资产时，优先读取 `mask-base` 干净底图并恢复 `maskData`；
  无打码记录时导出面板会提示不会包含可编辑数据；旧版实验导出误烘焙的内置示例图会在恢复队列时自动重置。
- 后端新增 `backend/services/mask_desk_service.py` 与 `/api/mask-desk/*` 路由：同一套 PIL 打码引擎
  支持预览/原图分辨率渲染、EXIF 方向、矩形/椭圆/多边形区域、本地文件导出与工作区导出运行幂等重试
  （`operationId` / `forceNew`），并绑定当前工作区隔离。
- MCP 新增 9 个 `studio_mask_desk_*` 工具（列集合、打开集合/素材/本地图、叠加区域、预览、导回工作区、
  导出本地文件、关闭会话），`ldp/studio.py` 增加对应 HTTP 方法。
- 新增 `tests/test_mask_desk.py`、`tests/test_mask_desk_page.py` 与 MCP 闭环测试；文档新增
  `docs/mask-desk.md`，同步更新 `README.md` 与 `docs/mcp.md`。原侧栏顺序测试更新为包含 `mask`。

### Colab 检查点自动归档即时同步到训练卡片

- Colab Fizgig 训练期间每个新保存的 `.safetensors` checkpoint 都会自动上传 HF，但上传成功后
  从不写回 `training_jobs.hf_backup_json`；训练卡片读的是这一列，所以在训练跑完前 HF 面板和
  「下载 LoRA」一直不出现，也看不到已归档的中间 LoRA。
- `training_telemetry._record_colab_checkpoint_hf_archive()` 在每个 checkpoint 上传完成（或
  远端已有同尺寸文件被跳过）后，把 lora 条目合并进 `hf_backup_json`（`repo` / `prefix` /
  `repoUrl` / `files` / `finalDownloadUrl` / `executor: "colab-auto"`），并通过原有的
  `training.updated` 事件即时推送到前端；`finalDownloadUrl` 始终指向最新 epoch。
- 若同时存在显式全量上传（`state=running` 或 `executor=fizgig-host/modal-cpu`），只合并
  files，不覆盖其状态、executor 与 `finalDownloadUrl`。
- 重启恢复：`savedCheckpoints` 现在随日志状态一起落盘；远端 HF 已有同尺寸文件时先比对
  `Content-Length`，跳过重复下载与上传但仍把条目补进卡片；重试任务会清掉旧的 checkpoint
  上传去重记录。
- 前端训练卡片：HF 面板在训练中也展示「Colab 自动归档」与已归档 LoRA 数量/下拉下载；
  只要有已归档 LoRA，运行中的卡片也会显示「下载 LoRA (HF)」直链；产物框显示最新已归档
  checkpoint 文件名。
- 回归测试：`test_colab_checkpoint_auto_archive_updates_training_card`、
  `test_colab_checkpoint_archive_keeps_running_full_upload_state`。

### HF 归档写入完整训练配置的 model card

- 此前上传 HF 只传产物（`loras/`、`samples/`、`states/`、`dataset/`），仓库页面上除了文件名
  什么都没有：Studio 侧的任务 ID、入队时提交的原始 overrides、采样计划都不在任何上传物里。
  权重本身带 Fizgig 的 `__metadata__`，但那是训练端视角，缺 Studio 视角的溯源。
- `hf_upload.build_readme_card()` 生成 `README.md`：训练任务表（LoRA/数据集/模式/家族/rank/
  epochs/lr/分辨率/任务 ID/run id/节点/GPU）、提交的表单参数表、采样提示词、采样配置、
  仓库文件清单，并注明完整配置见 safetensors 的 `__metadata__`。
- 上传链路新增 `job` 上下文：`upload_job_to_hf` → `_build_hf_job_context()`（白名单字段，
  不含 token 与本机绝对路径）→ Modal `--job-json` / Fizgig `job` → `upload_local_run(job=...)`，
  在 `create_repo` 之后、上传权重之前写入，卡片失败不阻塞权重上传。
- Colab 侧 `colab_fizgig/patches/fizgig-hf-upload.patch` 同步：`start_background_upload` 与
  `/api/runs/upload_hf` 端点接收 `job`，Modal spawn 分支序列化为 `job_json`。
- 回归测试 `test_hf_upload_sends_studio_job_context_for_the_model_card` 校验上下文字段完整、
  且不含 token 与 `/Users/` 路径。

### 训练队列：删除任务不再误杀同名的活 run

- `delete_job()` 此前用 **LoRA 名**兜底判断"远端当前 run 是否属于本任务"，而 `client.stop()`
  停的是节点上**当前**的 run。重排队同一数据集时新旧任务 LoRA 名相同，删除已停止的旧任务
  会把新任务正在跑的训练一起停掉（实测 `tq_58e2567d88` 在 step 37 被旧任务的删除操作终止）。
- 现在只认 `fizgig_run_id` 严格相等，且要求被删任务自己仍在派发
  （`_ACTIVE_STOP_EVENTS` 中有该 job）：删别人的活 run 只删远端结果，不停训练。
- 回归测试 `test_delete_job_does_not_stop_another_jobs_live_run` 覆盖两条路径。

### Colab 节点状态与任务释放

- `_release_colab_if_idle()` 的活跃任务查询用 `colab_id` 匹配 `training_jobs.server_id`，
  而任务行存的是 Fizgig 节点 id，查询恒为 0 行 —— "还有其他任务在跑就别停 VM"的保护从未生效，
  停任意一个任务都会释放 VM。现同时按 `colab_id` 与 `server_id` 查询。
- 节点探测加**滞回**：连续 3 次失败才判离线，单次成功立即恢复；探测超时 2.5s → 4s。
  Colab 隧道在 VM 初始化、数据集上传占满带宽、隧道握手抖动时单次超时不再让 UI 在
  在线/离线之间闪烁。回归测试 `test_probe_hysteresis_keeps_node_online_until_threshold`。

### 工作区切换菜单与首页侧边栏

- 工作区菜单行去掉前导单选圆点（读起来像"必选项"），改为文件夹图标 + 右侧「当前」标签；
  `role` 从 `menuitemradio` 改为 `menuitem`，点击任意行（含当前行）都进入该工作区。
- 菜单与 home 图标视为**同一个悬停区域**：取两者矩形并集判定，指针跨越图标与菜单之间的
  缝隙不再触发关闭，离开该区域立即关闭（无延时）。
- 行内文字硬左对齐：名称 span 改为 `flex: 0 1 auto` + `text-align: left`，不再吃掉整行剩余
  宽度后居中渲染；「当前」标签移除 `margin-left: auto`。
- 菜单高度改为 `min(70vh, 100dvh - 24px)` + `scrollbar-gutter: stable`，9 个工作区不再被
  320px 硬上限切掉半行；视口过矮时菜单翻转到图标上方。
- 首页排序下拉的两层渐变三角形位置错开，渲染成两个箭头；改为重叠成单个三角形并垂直居中。
- 首页 / 训练队列 / 服务在线复用同一侧边栏（`LeftSidebar` 新增 `globalOnly`），只显示
  训练队列、服务在线、收起；库、图像配对、归档、隐私检测等工作区级入口进入工作区后才出现。

### 移除 0.25 MP 低清测试阶段

- 按用户要求彻底删除：`TrainingEnqueueIn.lowResTestFirst`、`training_jobs.low_res_test_first`
  列与序列化、`approve-test` 路由与 `approve_training_test()`、MCP `studio_train_approve_test`、
  前后端 `testing` / `awaiting_approval` 阶段、`is_test_stage` 判定与各处阶段集合、README/docs/tests。
- 入队即直接正式训练；首跑即正式 run（`run_1`），相关测试断言随之更新。

### 媒体缩略图 URL 修复

- `_media_scope_query(*, first=False)`：素材原图 URL 此前生成 `/media/<id>/thumb&workspaceId=`
  （缺 `?`），训练详情里的参考图/样例图全部 404。现按首个查询参数正确拼接，
  并在 `serialize_training_job` 中把历史 `&workspaceId=` 归一化为 `?workspaceId=`。

### Antigravity 项目内 MCP 插件

- 新增 `.agents/plugins/latent-forge/`（`plugin.json` + `mcp_config.json`）：Antigravity 只读
  `~/.gemini/config/mcp_config.json`（全局）与 `plugins/<name>/mcp_config.json`（插件），
  不读项目根的 `.mcp.json`（那是 Claude Code 的项目级文件名），导致 `ldp_*` / `studio_*`
  工具在 Antigravity 会话里始终不可见。
- 插件的 `mcp_config.json` 用 `${PLUGIN_ROOT}` 相对路径指向仓库根的 `.venv/bin/python`、
  `data/` 与 `data/workspace/`，并设置 `PYTHONPATH`，因此绝对路径不进版本控制，
  换机器或换 checkout 位置无需修改；`.agents/` 未被 `.gitignore` 覆盖，随仓库分发。
- `.mcp.json` 保持不变，Claude Code / Cursor 的既有接线不受影响；
  `docs/mcp.md` 新增「Antigravity（项目内本地插件）」小节并说明两种文件名的差别。

### 侧边栏入口重排：工作区可拖拽，全局入口固定底部

- 归档（`trash`）与隐私检测（`privacy`）纳入 `sidebarOrder` 拖拽体系，默认顺序 =
  库 → 图像配对 → 归档 → 隐私检测；隐私检测移除「独立」徽章，改为带拖拽手柄的普通导航项。
- 训练队列 / 服务在线为**全局固定入口**：不进入 `sidebarOrder`（前后端 normalize 均过滤），
  渲染在弹性空隙下方的分割线之后、紧贴「收起」上方，无拖拽手柄不可拖动。
- 后端 `DEFAULT_SIDEBAR_ORDER` 改为四项可拖拽项；旧六项顺序数据自动过滤全局项并补全新项。
- 侧边栏细节：库行固定顶部不可拖拽（无抓手、前后端 normalize 强制第一）；库行三个操作按钮
  右侧对齐；数字 badge（配对/归档/训练/服务在线）紧贴左侧文字；集合行的合并徽章（∞）移到
  数据集类型 badge 左侧。

### 工作区隔离与首页

- 顶层数据域拆分为互相隔离的**工作区**（每个工作区独立 SQLite + blobs），移除“主工作区”层级；
  首页列出全部工作区卡片，右键菜单、框选（marquee）与持久化导航沿用桌面交互习惯。
- 后端 `backend/workspaces.py` 管理工作区注册表与活动工作区切换；`X-Workspace-Id` 请求头/查询参数
  把每次请求 scoped 到对应数据域；媒体路径解析（`media_service`/`db._media_scope_query`）按活动工作区重锚定。
- 前端新增 `HomePage.tsx`，`HeaderBar`/`App`/`useFlowStore`/`apiClient`/`flow.css` 适配工作区切换与首页导航。
- 修复首页所有工作区卡片显示同一张封面：`/api/workspaces/summaries` 现在在**每个工作区自己的库**里
  选出代表素材（优先 i2i 配对目标图，其次最新有集合的素材）并返回 `coverAssetId`，只读连接不误写；
  首页对非活动工作区改用 `/media/<id>/thumb?workspaceId=<id>` 取自己的图，活动工作区仍走本地状态解析。

### 找回丢失的训练队列与服务在线信息

- 工作区拆分后旧全局队列 `data/train_queue.sqlite3`（5 条）与旧服务配置
  （`data/{fizgig,modal,comfyui,caption}.json`）从未迁入各工作区的 `workspace.sqlite3`，
  导致训练队列显示 0 条、服务在线只剩 4 个占位节点。
- 新增 `scripts/restore_train_queue_and_servers.py`（支持 `--dry-run`/`--all-workspaces`）：
  按数据集归属把 5 条历史训练写回对应工作区（decensor 2 条、gonggong_ill_v2 2 条、
  ps2_style 1 条），保留 train_mode/rank/loss/steps/lr/HF 仓库/fizgig run id/采样提示词，
  额外溯源写入新表 `training_job_provenance`；服务节点按 `active_id` 选真实实例
  （Fizgig → myhost `127.0.0.1:18081`，ComfyUI → SeedVR2 Modal 端点）并带 proxy token。
- 修复旧队列 `hf_backup.files` 存成**数字**（旁边是 `paths`）导致训练队列整页白屏：
  恢复脚本 `_normalize_hf_backup()` 按路径重建 `{kind,name,repoPath,size,downloadUrl}`
  数组（重复运行会修复旧行），前端新增 `hfBackupFiles()` 只在真数组时返回。
- 找回**服务节点的真实配置体**：首次恢复只写入 URL/token，`servers.config_json` 停在默认值，
  Modal 丢失项目目录/GPU/卷，ComfyUI 丢失 max_short_edge 与颜色校正，Fizgig 丢失启动器。
  恢复脚本 `_config_for()` 按各服务实际读取的键映射旧实例
  （Modal → project_dir/app_file/gpu L4/volume，ComfyUI → max_short_edge 1536/wavelet 等顶层键，
  Fizgig → launcher/colab_fizgig，Caption → backend openai + deepseek-v4.1-flash），
  Modal 的裸 GPU id 升级为规格标签（L4 → L4 (24GB)）；`_node_is_current()` 按映射键+GPU 标签
  幂等判断，重复运行只补差异。
- **Colab 配置确认不可恢复**：`data/` 无 colab.json、10 个工作区库 0 行 colab、备份中也无，
  CHANGELOG 从未提及；恢复脚本按 `colab_runtime` 默认值（session `latent-forge`、T4、oauth2、
  端口 18082/8081）为全部工作区补种 `srv-colab` 节点，服务在线页不再是空状态，
  后续用户在 UI 里改过的值优先于默认值。
- **补全 Colab 的 Fizgig 训练配置**：旧配置已丢（`data/fizgig.json` 全历史无 `colab` 字段、
  无历史版本存过非空 `colab_server_id`），按现有证据直接填写：`fizgig_enabled=true`
  （Colab 节点的核心用途就是在租用 Colab 算力上跑 Fizgig 训练）、`accelerator=L4`
  （`colab_state.json` 提示“可申请 L4”，与 Modal 节点一致）、`model_families=moss_image,krea2`、
  Drive 缓存 `/content/drive/MyDrive/fizgig_cache`、端口 18082/8081；`servers.gpu` 同步写为
  `L4 (24GB)` 供 UI 徽章渲染。验证：`find_colab_server_for_training` 能解析到 `srv-colab`，
  `resolve_colab_config` 返回 `fizgig_enabled=true`、无 configError，Colab→Fizgig 训练链路打通。

### 服务节点改为全局共享

- 服务节点（Fizgig/Modal/ComfyUI/Caption/Colab）是**机器/账户级**配置而非工作区数据，
  从每工作区 `workspace.sqlite3` 的 `servers` 表迁到数据根的全局库
  `data/workspace/servers.sqlite3`：改一次配置全工作区生效，不再需要逐工作区刷 10 份。
- 新增 `backend.config.servers_db_path()` 与 `backend.db.get_server_conn()`/`init_servers_db()`；
  首次初始化把各工作区旧 `servers` 行合并进全局库（id 冲突先到先得）并幂等重跑 Colab→Fizgig 拆分。
- `server_service`/`colab_manager`/`modal_manager`/`modal_bridge`/`ops_service`/`agent_service`/
  `import_service`/`training_service` 的 servers 读写全部切到全局连接；混合查询（servers +
  training_jobs/assets）拆成两个连接。`_pick_training_server`/`_list_unique_online_training_servers`
  内部改读全局库，调用方签名不变。
- `_chmod_db_private` 与导入 chmod 改指向全局库（0600）；`reset_db` 不再清全局 servers；
  工作区 `init_db` 不再 seed/migrate servers。conftest 新增 autouse fixture 重置工作区与全局库
  初始化缓存，测试切换 `LATENT_FORGE_DATA_DIR` 后能干净重初始化。
- `scripts/restore_train_queue_and_servers.py` 的 `restore_servers` 改写入全局库并只跑一次
  （不再逐工作区）；训练队列仍按工作区写入。验证：384 后端测试通过、前端构建成功、
  浏览器确认两个工作区服务节点列表完全一致、改一次配置全工作区生效。

- 训练队列为**全局层级**：`training_service.list_jobs(all_workspaces=True)` 合并每个工作区的
  `training_jobs`（只读、跳过坏库），`/api/training/jobs` 默认 `scope=all`（`scope=workspace`
  为逃生口），快照也改用全局列表；任务卡只在属于其他工作区时显示工作区徒章。
- 单任务端点（logs/approve-test/continue/stop/shutdown/retry/delete/download）先用
  `scoped_to_job_workspace(job_id)` 切到任务所属工作区，跨工作区操作不再 404。
- 恢复的训练任务绑定真实训练节点（优先 Fizgig），修复续训目标选择器掉到「请选择」占位符；
  恢复脚本会修复 `server_id` 为空的旧行。
- 训练队列分组默认只展开有进行中任务的组（不再强制展开第一组）。

- 修复续训行的「框中框」：训练机选择器去掉自己的边框/背景（只留文字 + caret），
  epochs 输入框改为透明并隐藏原生微调箭头（22px 胶囊里误点下箭头会把 10 改成 9）。

### 顶栏标题改名写回对应对象

- 修复工作区内顶栏标题改名无效：输入框显示的是**工作区名**，而 `handleHeaderTitleChange`
  只调 `setProjectTitle()`（写项目标题偏好），注册表未变，标题立即弹回原名。
- 现在按当前视图写回对应对象：集合视图改集合名，否则改活动工作区名，
  仅在无活动工作区时退回项目标题；`renameWorkspace` 同步首页摘要名并提示成功。

### 顶栏导航按钮常驻

- 返回键与主页键常驻所有路由：返回键走真实页面历史栈（`navHistory`，最多 40 条位置快照，
  含路由/集合/编辑器/工作区），逐页回退而不是回上级；无可回退时置禁用而不是隐藏。
- 主页键点击回主页；悬停弹出工作区切换菜单（固定定位按触发器矩形计算，
  容器接管 hover 并用连接条跨进 4px 间隙），键盘 ArrowDown 也能打开。

### 侧边栏宽度可拖拽调整

- 修复网格切到「小」（150px 卡片）时集合卡不适配：三个徒章整行 ≈168px 从卡左缘顶出、
  「N 源」徒章折行、底部条吃掉 1/3 卡高、hover 按钮组与徒章重叠。
- 小尺寸下改用**迷你徒章**保留信息：新增 `microLabel`（普/T2I/I2I/I2I·V/标），
  关联徒章只留图标+数字，完整文案留在 `title`；徒章缩到 9px、hover 按钮 24px、
  hover 时徒章整行淡出让位；底部条内边距 6/7px、标题 11px。中/大尺寸不变。

- 左侧「项目导航」侧栏右缘新增拖拽手柄：指针拖动改宽，夹在 `168–520px`，
  双击回默认 `231px`；收起态（63px）不显示手柄。拖拽中关掉宽度过渡并禁选文本。
- 宽度存在 `useFlowStore.sidebarWidth`（与 `.project-sidenav` 的 CSS 宽度一致），
  手柄带 `aria-valuemin/valuenow/valuemax`。

### 移除媒体过滤器胶囊

- 删除顶栏中部的「媒体过滤器」胶囊及其全部功能：搜索框、「所有媒体/图片/上传的内容」分段切换、
  「高级过滤器」弹层（类型/宽高比/来源与收藏/分辨率/处理状态/排序方式）。
- 一并清掉失去入口的死状态：`filterTab`/`advancedFilters`（`types`/`orientations`/`origins`/
  `durations`/`resolutions`/`forgeStates`/`sortBy`）与 `searchOpen`/`searchQuery`；素材固定按
  `createdAt` 倒序，不再做类型/比例/来源/分辨率/处理状态过滤。
- 同步删除 `FilterTab`/`SortMode`/`ForgeFilterState`/`AdvancedFilters` 类型与
  `.filter-capsule*`/`.capsule-search*` 样式（`.filter-divider`、`.segmented-*` 仍在用，保留）。

### decensor 数据集恢复与补全

- 浏览器验证误删真实数据后，从 `data/raw`、备份与 Hugging Face（`poke7887/decensor_anything_dedup`）
  重建 decensor 工作区：恢复 33 个集合树、合并去重、重挂孤儿配对、导入 HF dedup 数据集。
- 新增一系列 `scripts/`（`rebuild_workspaces`/`rebuild_collection_tree`/`recover_collection_tree`/
  `import_hf_dedup_dataset`/`merge_imported_collections`/`dedupe_workspaces`/`repair_pairings`/
  `restore_i2i_variants`/`rebuild_variant_pairs`/`complete_patch_packs`/`rebuild_doujin_from_*`/
  `rebuild_style_collections`/`fill_censored_collections`/`rehome_then_archive_dedup`/
  `sync_patch_collections`/`split_workspace_datasets`）完成采集、配对、去重与归档。
- 按感知哈希把各风格（illustration/doujin/3d/real）的 censored/i2i 集合归位，修正此前按编号区间
  猜风格导致的 illustration 混入 doujin 问题。

### 合并数据集为纯引用视图

- 合并数据集**不拥有自己的数据**：资产/池子/配对全部来自关联的同类型源集合（纯引用）。
  `decensor_anything_moss_edit_merged` 关联 8 个 i2i 源；归档的 `dedup` 清掉自持的 94 对/188 池子。
- 6 个 bar/mosaic i2i 集合从“引用 dedup 资产”改为**自包含**（复制所需资产并重指向池子/配对），
  归档 dedup 后不产生孤儿。配对台继承自源的配对正确显示“关联”标签（`isInherited`）。

### 数据集配置保存修复

- 修复“保存数据集配置失败：[object Object]”：重建脚本曾把 `caption_mode` 写成非法值 `auto`
  （合法为 `long`/`short`/`tags`），导致保存关联时 Pydantic 校验 422。迁移 DB 中 33 个集合的
  `auto`→`long`，并修正 `rebuild_collection_tree.py` 不再写 `auto`。
- `apiClient` 新增 `formatDetail()`：把 FastAPI 422 的对象数组 `detail` 拼成可读的“字段: 消息”，
  不再显示 `[object Object]`。

### 归档视图按集合聚合与右键菜单

- 归档一个集合时，其内容不再与空集合卡片拆成两组：集合卡片用自己的内容做封面并显示「N 项内容」角标，
  选中与恢复/永久删除以「集合 + 全部内容」为单位；侧栏角标与归档页计数一致（之前只计图片，漏掉集合）。
  被归档子集合的内容向上归属到被归档的祖先集合，不再泄漏到「图像」分组。
- 归档视图新增右键菜单：右键集合/图片卡片弹出「恢复此归档项 / 下载 / 取消选择 / 永久删除」，
  批量选中时显示「恢复选中 (N)」；右键空白处清空选中并弹出画布菜单（新建集合 / 新建合并数据集 / 上传素材）；
  视图内统一抑制浏览器原生右键菜单。归档页选中状态提升到 App，菜单据此决定恢复/删除范围。
- 卡片选中改由 `onPointerDown` 处理（支持普通点击与 Cmd/Shift 加选），框选 marquee 保持可用；
  勾选图标移到右下角，不再被悬停按钮条遮挡。

### 桌面快捷键对集合生效

- `frontend/src/hooks/useFlowStore.ts` 的全部状态（资产、集合、选区、导航等）从 hook 内部提升为**模块级单例**：
  之前 Vite HMR / StrictMode 会在同一文档里留下多个互相独立的 hook 实例，水合把 460 个资产写进一个实例，
  而界面渲染与全局键盘处理器读写另一个实例，导致部分标签页里 Cmd/Ctrl+A「看似被屏蔽」。现在所有挂载共享
  同一份 store（`useSyncExternalStore` 订阅），水合、按键与界面永远操作同一数据。
- `frontend/src/App.tsx` 的全选改注册在**捕获阶段**（capture + `stopImmediatePropagation`）并通过 `storeRef`
  读最新 store：HMR 残留的旧冒泡监听器会先 `preventDefault` 吞掉事件，捕获阶段保证全选永远先执行，不再依赖监听器注册顺序。
- 全选范围按视图收敛：库首页只选中**可见的集合卡片**（不再把集合内全部素材塞进提示词输入框）；集合视图选中当前可见素材与配对；其他视图不再无条件吞掉快捷键，浏览器默认行为（选中文本等）恢复正常。
- 焦点位于 `.flow-modal-card` 弹窗内时，全局快捷键（A/Z/C/X/V、删除、粘贴）让位给弹窗，不再在弹窗输入框自动聚焦失败时被应用静默截获。
- `frontend/src/App.tsx` 的选择操作栏改用 `partitionSelection` 拆分素材与集合选区：库首页只选中集合时也会显示操作栏，
  计数区分「N 项素材」「N 个集合」与混合，并按选区类型给出对应动作（集合走「移到当前集合」「移到根目录」，
  素材保留「加入 / 移动到集合…」「新建集合」），不再出现按 Cmd+A 毫无反馈的情况。
- 新增 `pasteSelection`：Cmd/Ctrl+V 与操作栏按钮共用同一条粘贴路径，剪贴板里的集合 id 现在会调用
  `moveCollectionsToParent` 落到目标父级，而不是像以前那样被 `copyAssetsToCollection` /
  `moveAssetsToCollection` 静默丢弃。集合没有副本语义，复制集合时明确提示按移动处理。
- 集合移动遵循合并数据集只读约束：合并视图下提示「不允许直接移动集合」，与拖拽行为一致。
- 新增仓库级 `scripts/verify-affected.mjs` 与根 `package.json`：`npm run verify:affected -- --files <path>`
  按改动文件选择聚焦校验（前端 `tsc -b` + `vite build`、`tests/test_frontend_selection.mjs`、Python 侧
  `pytest --collect-only`），未映射路径直接失败而不回退到全量测试；支持 `--plan` 预览。

### 隐私检测 MCP 工具

- `ldp/mcp_server.py` 在 Studio 可达分支新增 5 个隐私检测工具：`studio_privacy_models`（模型缓存与生效模型状态）、
  `studio_privacy_detect`（按 `asset_ids` / `collection_id` 发起异步检测，可选 `confidence` 与 `device`）、
  `studio_privacy_job_status`（任务状态与逐图 `detections`，`include_items=False` 可裁剪待检清单）、
  `studio_privacy_list_jobs`（最近任务摘要）与 `studio_privacy_save_annotations`（把审核后的 bbox/seg 标注
  保存到新建或已有标注数据集，自动把 `width`/`height` 归一化为 `w`/`h`）。工具描述明确检测是异步的，
  需要轮询 `studio_privacy_job_status` 到 `completed` / `partial` / `canceled` / `failed`。
- `ldp/studio.py` 的 `StudioClient` 增加 `create_privacy_job` / `privacy_job` / `privacy_jobs` /
  `privacy_save` / `privacy_models`，1:1 映射 `/api/privacy-detection/*`；空来源、越界 `confidence`
  与缺少 `assetId` 在发请求前就返回可读错误。
- `tests/test_mcp.py` 新增 `test_studio_privacy_detection_flow`：真实 stdio MCP 子进程 + 真实 FastAPI 后端，
  用假权重与假推理后端覆盖模型状态、空来源报错、异步创建、轮询到完成、任务列表与标注保存；
  同步更新 `docs/mcp.md`（工具数 38 → 44）与 `README.md`。

### 隐私检测模型管理

- 在 `privacy_models_dir` 下新增原子写入的模型注册表 `models.json`（`0600`），记录 `id`、`name`、`kind`（`seg`/`bbox`）、`filename`、`sourceUrl`、`sha256`、`size`、`downloadedAt`、`verified`、`active` 等元数据；内置 bbox 模型作为可管理预置条目，删除后保留预置项并可按固定 URL 重新下载。
- `GET /api/privacy-detection/models` 返回完整 `models[]` 清单（存在/校验/大小/类型/激活/生效/错误）与 `active` 摘要，同时保留原有 `seg`/`bbox` 兼容字段；`POST /api/privacy-detection/models/download` 支持 `{name, url, kind, sha256?, replace?}` 按链接下载，无 body 继续兼容固定 bbox 下载。
- 按 URL 下载只允许 `http`/`https`，拒绝 `file://` 等协议与 URL/名称/id 路径穿越；流式写 `.part`，限制 4 GiB、连接/读取超时与 30 分钟总时长，校验大小/Content-Length/SHA-256 后原子重命名，失败只清理 `.part`；默认不覆盖已有同名模型（冲突 409，显式 `replace: true` 才替换），错误与 API 响应脱敏 URL 凭据和敏感 query 参数。
- 新增 `PATCH /api/privacy-detection/models/{id}`（`{active: bool}`）激活/停用模型：seg 单激活、bbox 可多激活，未激活时继续兼容内置 bbox 与 seg 缓存扫描；检测计划按“激活 seg 优先，bbox 回退”解析。
- 新增 `DELETE /api/privacy-detection/models/{id}` 与 `POST /api/privacy-detection/models/{id}/download`：只删除模型目录内对应文件与注册表条目，拒绝路径穿越/目录外文件；活跃检测任务正在使用或准备使用该模型时返回 409；删除与重新下载幂等可恢复。
- 新增 `frontend/src/components/PrivacyModelManagerModal.tsx` 并在隐私检测页「检测模型」卡片增加「管理模型」入口：展示内置与自定义本地模型的名称、类型（`seg`/`bbox`）、脱敏来源链接、文件大小、SHA-256、校验/激活/当前生效/缺失状态；支持输入名称、URL、类型与可选 SHA-256 按链接下载，显示下载中、成功、校验失败、URL 非法、模型已存在与活跃任务 409 等可读状态；支持 seg/bbox 激活与停用、缺失内置模型重新下载、行内确认删除，操作期间防重复提交并在成功后同步刷新弹窗清单与页面模型摘要。
- `apiClient` 与 `flow.ts` 补充模型下载/重新下载/激活/删除接口与清单类型；页面摘要显示当前生效的 seg 与 bbox 模型名称，刷新后从后端注册表恢复一致状态。
- 新增 `tests/test_privacy_detection_models.py`（本地 mock HTTP、fake backend，不联网）：覆盖注册表清单、URL 下载、大小/SHA/超时校验、`.part` 清理、路径穿越与凭据脱敏、重复/不覆盖、删除与内置重下、活跃任务 409、seg 优先与 bbox 回退计划；同步更新 `docs/privacy-detection.md` 与 `README.md`。

### 标注数据集编辑器

- 新增 `frontend/src/components/AnnotationEditorModal.tsx`：在标注数据集中打开链接源图即可查看全部 `bbox`/`seg` overlay，拖动 `seg` 顶点、`bbox` 四角/边控制点或整体移动并实时预览；支持坐标/标签/人工确认编辑、添加矩形/多边形、选择与删除标注（`Delete`/`Backspace`，输入框/textarea/contenteditable 聚焦时不拦截）。
- 保存以归一化坐标写入标注文件（新建 `POST`、修改 `PATCH` + `expectedUpdatedAt`、删除 `DELETE` tombstone），成功后重新拉取并派发 `lf:annotation-updated` 刷新集合计数与卡片；刷新/重开后位置保留，不复制或改写源图。
- 未保存修改在切换图片/关闭时确认，并注册 `beforeunload` 保护；源图被回收、文件缺失、资产删除或加载失败时显示只读横幅与占位，保留已有标注并可返回列表；保存冲突（409）、校验失败与网络错误显示可读提示并保留草稿。
- 后端补齐标注编辑 API 校验：`bbox`/`seg` kind 与字段互斥、有限数值与 `[0,1]` 范围、`seg` 至少 3 点、标注归属与源资产存在性；过期 `expectedUpdatedAt` 返回 409，成功更新保证 `updatedAt` 递增，源图不可用时拒绝新建/更新；只写标注 revision 文件，不修改图像。
- 新增 `tests/test_annotation_editor_api.py`，覆盖归一化更新持久化、源图/资产不变、409 冲突、越界/非法 kind/NaN/归属校验、源图回收/缺失/删除只读、新建与删除文件；同步更新 `README.md` 与 `docs/annotation-datasets.md`。

### T2I 纯文本采样验证与 `t2i_val` 移除

- 从数据集类型选项、前端类型/排序/徽章/合并兼容、HTTP API schema、SQLite 新写入校验和 MCP 工具中移除 `t2i_val`；`i2i_val` 与 `annotation` 保持不变。
- T2I 训练配置新增多行纯文本采样提示词输入，直接绑定 `samplePrompts`（每行一条），无需创建或选择图像验证集；留空继续按训练集打标自动采样。I2I 继续使用 `i2i_val` 集合与逐图编辑指令。
- 旧 `dataset_type='t2i_val'` 记录保留只读兼容：仍可读取/导出，数据库触发器与 API/MCP 拒绝新建或更新为 `t2i_val`；T2I 训练忽略其作为验证集且不读取其图片，旧队列任务也不会再显示为 T2I 验证集。
- 新增 `tests/test_t2i_validation_prompts.py`，覆盖创建/更新拒绝、T2I 纯文本入队、I2I 验证集、旧 `t2i_val` 兼容和 annotation 回归；同步更新 README、`docs/fizgig-training.md` 与 `docs/mcp.md`。

### 隐私检测标注数据集

- 新增独立数据集类型 `dataset_type="annotation"`（显示「标注数据集」），同步前端类型/排序、SQLite 建表与旧库兼容迁移、MCP 类型校验；旧类型行为保持不变。
- 新增 `annotation_datasets` / `annotation_assets` / `annotations` 表与 `/api/annotation-datasets` API：从检测结果创建独立集合；`annotation_assets` 只保存 `collection_id -> source_asset_id` 链接与源图哈希/尺寸，不再为源图新建 `assets` 记录，也不复制或硬链接图片。
- 标注文件成为持久化来源：写入 `<data_dir>/annotations/<collection_id>/dataset.json` 与 `annotations/<annotation_id>.json`，更新写新 revision、删除写 tombstone；使用 ASCII 路径、`.part` 原子发布、校验大小/SHA-256、拒绝覆盖已有文件，并可从文件重建数据库索引。标注文件包含 `sourceAssetId`、`sourceCollectionId`、`imageSha256`、`coordinateSpace`、`label`、归一化 `bbox`/`seg` 几何、`confidence`、`model`/`sourceRun`、`reviewed`。
- API 解析链接的源资产（图片路径、尺寸、缩略图等）并补充 `storageMode`/`legacy`/`writable`/`linked`/`availability` 等字段；源图被回收、缺失或删除时返回明确 unavailable 状态且保留标注；回收或删除标注数据集不影响源图与源资产。
- 标注数据集被训练入队（含验证集）、T2I/I2I 合并来源、类型切换和素材移入路径拒绝；前端禁用推送训练入口并展示「标注数据集」不可训练提示。
- 标注导出默认只导出标注文件与源图引用/哈希，不复制图像；显式 `includeImages: true` 才携带源图并在 manifest 中标记 `includeImages`/`layout`/`embeddedImageCount`。导出遵循归档规范：`data/exports/<slug>_annotation_<YYYYMMDD-HHMMSS>.zip`，先写 `.part` 并校验大小、SHA-256 与 ZIP 完整性后 rename，同名自动追加 `-02` 不覆盖；sidecar manifest 记录 schema、带时区时间、来源、模型信息、坐标约定、归档与逐文件哈希。
- 旧版克隆资产的标注数据集保留 `annotation_assets_legacy` 并以 `legacy-cloned` 只读兼容；提供 `POST /api/annotation-datasets/migrate?dryRun=true|false` 迁移，保留源图与克隆资产、不覆盖已有文件。
- 新增/更新 `tests/test_annotation_dataset.py`，覆盖无新增 assets、无图片复制、标注文件重建与不可覆盖、源图回收/缺失/删除行为、导出 manifest/哈希、显式携带图像、旧数据只读兼容与 dry-run 迁移；同步更新 README 与 `docs/annotation-datasets.md`。
- 新增 Studio 独立「隐私检测」页面（左侧栏独立入口，与主导航视觉分离且不参与 `sidebarOrder` 拖拽排序，不属于插件系统）：支持从集合/本地图像批量检测、实时进度与取消、seg 优先/bbox 回退叠加、逐条复核与 `Delete`/`Backspace` 删除、保存到新建或已有标注数据集，并恢复刷新前的任务与已保存标注。
- 结果画布按图片 URL 跟踪加载状态，修复缓存缩略图先触发 `onLoad` 后叠加层不显示的问题；来源选择排除标注数据集中的引用副本，避免待处理数量虚高与重复检测。
- 隐私检测 API 新增 `POST /api/privacy-detection/save` 与 `POST /api/privacy-detection/jobs/{job_id}/save`：校验并保存人工确认标注（bbox `width/height` 归一化为 `w/h`），新建数据集名称冲突返回 409 不覆盖，追加已有数据集时复用源图引用并发布 `collection.updated`。
- 修复零检测/全部删除误检后无法保存图片：保存接口显式接收 `assetIds`，新建与追加均支持无标注源图、校验存在/未回收/图片类型、已有链接幂等跳过，并返回 `totalAssets`；隐私检测页收集所有成功处理图片的源 `assetId`，允许 `0 条标注 / N 张图` 保存，详情与编辑器可显示零标注图片并手动补标。新增 `tests/test_privacy_detection_empty_save.py` 回归测试。
- 新增 `tests/test_privacy_detection_page.py`，覆盖保存/冲突/追加契约、独立路由与侧栏入口、overlay、键盘保护、任务恢复/取消/错误态与日志脱敏；同步更新 README 使用步骤与限制。

### 隐私部位检测后端

- 新增 `backend/services/privacy_detection_service.py` 与 `backend/routers/privacy_detection.py`：
  批量图像隐私部位检测 API（创建任务、查询进度/结果、列表、取消、模型状态与下载），
  来源支持素材、集合（可递归子集合）与文件列表，按素材 id / 路径去重。
- 检测几何优先实例分割：配置 `LATENT_FORGE_PRIVACY_SEG_MODEL` 或把 Ultralytics 实例分割
  权重放入 `models/privacy_detection/seg/` 时，使用 `masks.xy` 或 `masks.data` 轮廓追踪转
  polygon（归一化坐标，`kind=seg`）；模型不支持实例分割、加载/推理失败或没有 polygon 时
  逐图回退到 `ashllay/YOLO_Models@e07b01219ff1807e1885015f439d788b038f49bd` 的
  `bbox/vagina-v2.6.pt` 与 `bbox/penis.pt`（`kind=bbox`）。
- bbox 权重下载固定 commit，使用 `.part` 流式写入、大小与 SHA-256 校验、原子 `os.replace`
  和按路径加锁；支持幂等复用、损坏缓存修复与失败清理 `.part`。默认缓存
  `models/privacy_detection/`（`/models` 已 gitignore），可用 `LATENT_FORGE_PRIVACY_MODEL_DIR`
  覆盖；模型缺失返回可读错误，服务不崩溃。`ultralytics` 在 `requirements.txt` 中标注为可选懒加载依赖。
- 检测任务在后台线程执行，不阻塞 FastAPI 请求线程；任务快照原子持久化到
  `<data_dir>/privacy_detection/jobs/<job_id>.json`（`0600`），启动时把 `queued` /
  `running` / `canceling` 任务标记为 `interrupted`；复用 `/api/events` 发布
  `privacy_detection.progress` / `privacy_detection.result`。
- 逐图输出 `label`、`confidence`、`kind`、归一化 `geometry` / `bbox`、`model` 版本与
  `error`；损坏图、缺失文件与空结果不阻塞整批（任务可进入 `partial` / `completed`）。
- 新增 `tests/test_privacy_detection.py`（fake backend，无真实权重、无联网）与
  `docs/privacy-detection.md`；同步更新 README API/目录说明。

### I2I 配对复用 End 资产

- Studio I2I 集合允许同一 End 资产被多个不同 Start 配对，Start 仍在集合内保持唯一；旧 SQLite 数据库会在启动时幂等重建 `i2i_pairs` 表移除 End 唯一约束，并保留 `pair_index`、`instruction`、`created_at` 与池数据。
- 配对状态新增 `endPairCounts` / `endUsed` / `endAvailable`，`endPool` 保留已配对 End；前端 End 卡片显示「可复用 · 已用 N 次」，仍可点击或拖拽继续配对；拆掉其中一条配对不会影响其他配对或 End 池记录。
- 导出与训练打包按配对逐条生成独立编号的 start/end/instruction 文件，共享 End 会复制到每个配对条目；补充旧 schema 迁移、共享 End 配对/拆分/状态/导出与训练 ZIP 测试。

### 移除 latent-forge 内的 Modal 部署代码

- 删除 `modal/seedvr2/`、`docs/seedvr2-modal.md` 与 `tests/test_seedvr2_modal.py`：Modal App 部署不再由 latent-forge 承担，Studio 只保留对已部署 worker 的调用配置。

### Raw 审核模式排除/恢复与全阶段图像 CRUD

- rawMode 原图审核页现在支持单张 tile / 检查器「排除」、多选「排除 N」、键盘 X 与撤销；新增
  `POST /api/raw/{name}/reject` / `restore`，不覆盖同名文件、校验 bare 文件名、批量预检、幂等处理已排除/已恢复项，
  并恢复标签 verdict（reject ↔ keep）。`GET /api/raw/{name}` 返回 `rejected` / `rejected_count`；刷新后活动图与
  已排除状态保持正确。
- 图像变更不再因进行中任务、`job.review_files` 快照、built 状态或审核/裁剪/打标阶段而隐藏入口或返回门禁错误：
  job review 列表/导出/排除/恢复/裁剪保留活动原图操作能力，caption/stages 与裁剪完成/跳过改为 `warnings` 提醒，
  数据集单图删除会把 raw 源图移入 `_rejected/` 可恢复。
- raw 排除/恢复/裁剪失效 `_norm`/`_hr`/`_hr_src` 与裁剪完成状态（保留 `_original/` 备份）；已组装数据集明细与
  列表新增 `needs_rebuild` / `stale` / `stale_reason` / `missing_from_raw` / `rejected_raw`，Package/Library/Train
  显示「图像已变更，需重建/重新处理」提醒但继续允许查看、导出与训练旧副本。
- 新增 raw review API/派生失效/过期审计/阶段提醒与 Curate rawMode 前端交互测试；同步更新旧 `review_files`
  白名单测试断言和 README。

### Studio 缩略图右键复制与操作区粘贴

- 统一 `Thumbnail` 组件默认提供右键「复制图片」菜单：复制完整图 URL（视频缩略图取 poster），通过 fetch / canvas 转成 `image/png` Blob 写入系统剪贴板；菜单挂载 portal，支持 `role="menu"` / `role="menuitem"`、Escape、点击外部关闭和视口边缘钳制，使用 `--studio-*` 令牌适配明暗主题。右键不触发原按钮 click，裁剪画布与普通截图不接管右键。
- Curate 审核/原图操作区、i2i START/END pane 和 t2i Package 数据集操作区空白处新增右键粘贴与 Ctrl+V / ⌘V；分别复用 `importRawImages`、`importI2iSide`、`uploadItems`，保留原导入/skip/failure toast 与查询刷新，i2i 按聚焦或刚右键过的 pane 决定粘贴侧。
- 新增共享 clipboard helper：统一 jpg / jpeg / png / webp 过滤与 MIME/扩展名一致性、clipboardData `files` + `items` 兜底、文件 input accept/清空/过滤、拖入过滤、PNG 转换、可读剪贴板错误、可编辑字段/弹窗/空白区判定和菜单粘贴与 paste 事件去重，避免 GIF 等格式在页面间表现不一致。
- 补充 helper、统一 Thumbnail/ContextMenu 与 Curate、i2i 配对、i2i caption、Package 页面测试，覆盖复制 PNG、右键不激活、菜单关闭/钳制、无图片禁用/提示、分侧粘贴、输入框与 Modal 保护以及各页面导入 API。
### i2i 侧边栏手动打标

- i2i 打标页现在可以点选任意 pair，在侧边栏直接修改 START / END caption 与 pair 级编辑指令；保存后写回 raw 的 `captions.json` 和两侧 `.txt`。
- 编辑指令留空会删除两侧 `.txt` 并回退到 END caption；已组装的数据集需要重新组装后生效。
- 新增 `PATCH /api/datasets/{name}/i2i/pairs/{pair_id}`，补充 core / API / 前端交互测试。

### Pi Agent Custom Provider 认证

- 「设置 → Pi Agent → 运行时认证」新增 Custom Provider：支持 provider id、必填 http/https Base URL 与可选 API Key；Base URL 会校验，provider id 继续使用安全字符规则。
- 保存时读取 OpenAI-compatible 端点的 `/models`，把发现的模型写入 Studio 自己的 `data/agent/runtime/models.json`；无法发现时保存成功并返回可读 warning，不静默吞掉。
- 空 API Key 按无 Key 端点保存（使用 Pi 要求的非秘密占位 Key），非空 Key 只写入 `auth.json`（`0600`）；响应、日志和 `models.json` 不含真实 Key。编辑已有 Custom Provider 时留空 Key 保持原 Key。
- 新增后端、Pi runtime 与 AgentRuntimePanel 的 custom provider 覆盖，保持现有 API Key、OAuth、清除凭据和模型选择流程。

### 数据集内容指纹与远端上传缓存

- 新增 `sha256-tree-v1` 数据集指纹：覆盖 Fizgig 上传包内每个图片/`.txt` 的相对路径、大小和内容 SHA-256；mtime 不参与，改一条 caption 或替换同大小图片都会失效。
- 上传收据持久化到 `data/dataset_uploads.json`，队列 job 保存 `dataset_fingerprint` / `dataset_cached` / `dataset_uploaded` / `dataset_remote`；服务重启后仍能复用，旧 job 缺字段时按当前内容安全重算。
- enqueue 与 continue 在复用远端数据集前重新比较指纹和远端 folder 路径；变化时重新上传。返回 `dataset_cached: true|false`，上传时返回 `dataset_uploaded: {files, bytes, ...}`。
- 补充内容变化重传、未变化/仅改 mtime 跳过、continue 复检、重启持久化与 legacy job 重算测试。

### 训练入队同名 LoRA 冲突策略

- `studio_train_enqueue`、`POST /api/train/queue` 与 `studio_train_approve` 新增 `on_conflict: fail | suffix | overwrite`，默认 `fail`；同名输出已存在时返回结构化 `conflict_details`，不会先建 job 再在 worker 里 blocked。
- `suffix` 自动选择 `_2`、`_3` … 中第一个在本地队列与 Fizgig 输出中都未占用的名称，并在响应/job 中回显 `requested_lora_name`、`resolved_lora_name` 与 `conflict_resolution`。
- `overwrite` 只有调用方显式选择时才保留原名并让该 job 使用 Fizgig 的显式覆盖路径；Studio 不删除输出目录或无关文件。`dry_run` 同样展示冲突检测与最终名称。
- 非法 `on_conflict` 值返回 400；补充 fail/suffix/overwrite、dry-run、approve 与 MCP schema 测试。

### 续训继承与覆盖采样设置

- `studio_train_continue` / `POST /api/train/queue/{id}/continue` 新增 `sample_reference_dataset` / `sample_reference_dir` / `sample_references` / `sample_pairing` / `sample_use_ref_captions` / `sample_max_outputs` / `sample_prompts` / `sample_prompts_exact` / `sample_every_n_epochs` 可选覆盖参数；未传时从 parent job 完整继承，不再回落到空的 `first_only`。
- 显式覆盖会重新解析 `resolved_sample_references`、prompt 配对与远端参考图路径，续训 job 保留 `sample_*`、`resolved_sample_references`、`sample_warnings` 和 `sample_refs_remote_dir`。
- 旧队列项可从 `run.values` 的 `SAMPLE_PROMPT` / `SAMPLE_REFERENCE` / `SAMPLE_REFERENCE_DIR` / `SAMPLE_PAIRING` / `SAMPLE_EVERY_N_EPOCHS` 恢复继承；worker 会把 job 的 `sample_every_n_epochs` 写入实际 plan。
- 补充 MCP → HTTP → queue 的采样透传/继承、显式 dataset 覆盖与 legacy parent 恢复测试。

### Agent 自动打开最新对话

- 进入 `#/agent` 时自动打开最近更新的持久对话；从侧栏或悬浮面板点「新对话」仍停留在空白输入页，不会被自动跳转覆盖。

### `web --restart` 真正重启到热重载

- `./start.sh web --restart` 现在会先停掉当前监听端口的进程，再以 `--reload` 启动；已有任务时仍会拒绝，传 `--force` 才中断。
- `./start.sh web --reload` 保持不变；仅当端口已有非热重载进程时，`--restart` 才会完成切换。

### 训练完成后立即显示 LoRA 产物

- 训练队列的 LoRA 下载入口统一来自 Hugging Face 归档：备份完成后用一个下拉框选择 `.safetensors`，不再平铺 Fizgig/本机文件链接。
- Hugging Face 备份验证成功后自动删除本机 `data/train_outputs/<job>` 缓存，并删除对应 Fizgig run；不再自动下载到本机。
- 备份状态停在 `running` / `error` / `queued` 时，Studio 重启后从已有 Hugging Face 仓库读取 LoRA 文件列表并恢复下拉框，**不会重新上传**；只有仓库里确实没有 LoRA 才标记失败。
- 缺失的 state tar 只跳过该 state，不再让整次备份失败。
- 启动时清理已备份队列项的本机缓存，以及没有队列记录的 `tq_*` 孤儿缓存；旧的远端/本地 artifact 链接不再显示。

### 多参考图采样

- `studio_train_enqueue` 新增 `sample_reference_dataset` / `sample_reference_dir` / `sample_references`、`sample_pairing`（`one_to_one` / `matrix` / `first_only`）、`sample_use_ref_captions` 与 `sample_max_outputs`；返回 `resolved_sample_references`、`sample_outputs_per_epoch` 和 `sample_warnings`。
- 参考图与同名 `.txt` 上传到 `/mnt/fizgig/datasets/sample_refs/<dataset>/`，按内容哈希缓存；第二次入队返回 `cached: true`。
- 训练端新增 `--sample_reference_dir` / `--sample_pairing` / `--sample_max_outputs`，按参考图与 prompt 配对渲染，采样文件名带 `_r{ref_idx}`；不传新参数时保持原有单参考图行为。
- 多参考 plan 固定发送 `--sample_reference_dir` / `--sample_pairing` / `--sample_max_outputs` / `--sample_prompts <run prompt>`；prompt 文件按本次 run 的 `LORA_NAME` 生成，不再指向全局共享的 `moss_image_edit_prompt.txt`。
- `resolved_sample_references` 按参考图 basename 排序，与 Fizgig 的目录扫描顺序一致；`one_to_one` 的 prompt 会随自己的参考图移动，显式 `sample_references` 与 prompt 顺序不再交叉。
- 补充 dry-run / 实际队列 plan 对 one_to_one、matrix、first_only、无参考图回归及 run 专属 prompt 文件的集成测试。
- `ldp_import` 新增 `include_txt=true`（默认 `false`）：只把实际接受图片的同名 `.txt` 按原字节复制进 `data/raw/<name>/`，供 `sample_use_ref_captions` 直接读取；孤立 txt 和被过滤图片的 txt 不带入，已有同名 txt 不覆盖，冲突时图片与 txt 成对改用 `_1` 后缀；同 basename 的精确重导可补齐之前漏掉的 txt。
- `studio_train_enqueue` 的 `dry_run=true` 现在只返回解析结果、`resolved_sample_references`、override 回显、`resource_plan`、`estimate`、可用的 Fizgig `plan` 与 `dataset_toml`，不会创建队列项、启动队列 worker、启动 GPU 或上传参考图。
- dry-run 用 `conflicts` / `conflict_details` 报告队列内或 Fizgig 输出中的同名 LoRA 冲突；数据集未组装等失败返回 `{ok:false, dry_run:true, error}`，不会先建 job 再报错。
- 补充配对、captions、数量不匹配、短边、matrix 截断、缓存复用和远端路径测试，并更新 MCP / Fizgig 文档。

### Agent 全链路 Fizgig 配置

- 新增 MCP 工具 `studio_fizgig_instance_list`、`studio_fizgig_instance_activate`、`studio_fizgig_instance_update` 与 `studio_modal_config_update`：agent 可直接查看/切换/修改 Fizgig 实例，调整 Modal GPU、`auto_stop`、`min_containers` 与缩容时间，无需进设置页。
- 实例列表返回每个实例的 `reachable`、`device` 与 `error`；激活先探测，失败不改变 `active_id`；更新 URL 后立即探测。代理令牌只返回布尔值。
- `studio_modal_start` 发现的 Fizgig URL/token 现在写入 Modal 绑定的实例（优先当前 `.modal.run` 实例，其次名为 `modal` 的实例），不再覆盖当前激活的本地实例 URL。
- `studio_train_enqueue` 新增 `overrides` 参数，并回显 `train_mode`、`control_dataset`、`resolved_lora_name`、`overrides_applied`、`overrides_ignored`、`resource_plan` 与 `estimate`；未知 override 进入 `overrides_ignored` 并返回 `warnings`。
- `sample_prompts` 保持调用方传入内容，不再拼接数据集指令；新增 i2i 解析、override 生效/忽略、估算与 Modal 配置门禁测试，并更新 MCP 文档。

### 后端控制显示多实例在线状态

- 「后端控制」页的 Fizgig、放大、打标卡片在存在多个实例时显示完整实例列表，逐项探测并标记在线 / 离线；当前实例高亮，可一键「检测全部」。
- Fizgig 实例探测先确认页面可达；`/api/stats` 超时或繁忙时仍显示在线（设备留空），不再因为状态接口慢而误报离线；每个实例行直接带「打开 Fizgig」链接。
- Fizgig 与 ComfyUI 的单实例探测接口新增 `timeout` 查询参数；后端控制页用 5 秒短探测，避免离线实例长时间占住状态检测，设置页原有的默认超时行为不变。
- 打标实例探测改用该实例自己的本地端口；此前所有本地实例都会探测当前实例的端口。
- Modal 卡片列出全部实例并检查项目目录、`app.py` 与 Modal CLI 配置；仍只有当前实例会被实际启动。
- 新增实例状态列表组件、前端在线/离线与刷新测试，以及探测超时的后端测试。

### 采样 prompt 不使用 i2i 编辑指令

- `dataset_prompt_context` 跳过 `items.json` 中 `instruction: true` 的条目；`dataset_info.instruction_mode` 为真时，也会识别并排除旧数据里被写成 caption 的编辑指令。
- `instruction_mode` / `type: i2i` 数据集不再把 `dataset_dir/*.txt` 当 legacy caption，`0000.txt` 等 sidecar 编辑文本不会进入 `Captions:` 上下文；没有内容线索时走通用预览分支，不再用 instruction 兜底。
- `studio_train_sample_prompts` 对没有 caption/tags/trigger 的 instruction 数据集也能生成通用 prompt，不会复制第一条 instruction 或给每条 prompt 加 instruction 前缀；普通 t2i 与 `ps2_style` 这类独立 `edit_instruction` 数据集的 caption 行为不变。
- 补充 instruction_mode 新旧数据、sidecar txt 排除、`build_messages` 不泄漏 instruction 和 API 通用分支测试，并更新 MCP 文档。

### 训练入队显式 train_mode / control_dataset

- `studio_train_enqueue`、`POST /api/train/queue` 与队列 job 新增 `train_mode`（`auto` / `t2i` / `i2i`，默认 `auto`）和 `control_dataset`；MCP → HTTP → 队列全程透传，解析后的实际值保存在 job 中。
- 服务端统一解析：显式 mode/control 优先；`auto` 读取 `data/dataset/<name>/dataset_info.json`，`type: i2i` 或非空 `control_dir` 判为 i2i；i2i 先复用已记录的 `control_dataset`，再在 `_control/` 存在时使用文档化约定 `<name>_start`。显式 `t2i` 会清空控制集，i2i 找不到控制集直接报错。
- 队列 tick 按 job 的实际 `control_dataset` 查找/上传控制集，不再固定拼 `<name>_start`；上传后把实际名称写回 `dataset_info.json`，approve / continue / rename 保留 mode 与控制集。
- `_dataset_trigger` 只读显式 trigger（`dataset_info.json` / `job.json` / `t2i.json` / `i2i.json`），移除 `items.json` 第一条 caption 回退；enqueue 不再把数据集 caption/txt 追加进 `sample_prompts`。
- 补充 MCP body、auto/t2i/i2i 解析、显式控制集 tick、approve/continue/rename 保留、`control_dir` 识别与 prompt 不被污染测试，并更新 MCP / Fizgig 训练文档。

### i2i instruction 结果行自解释

- `write_instructions` / `studio_i2i_caption(mode="instruction")` / `POST /api/datasets/{name}/i2i/caption` 返回的 `pairs[]` 每行新增 `status`（`written` / `would_write` / `rejected` / `skipped` / `error`）、`written`、`requested_instruction`、`effective_instruction`、`skip_reason` 与 `rejection_reason`；被拒绝的显式文本会在行内回显清理后的请求值和原始违规原因（例如 `exceeds max_words (20)`），`instruction` 保持为空，不再把旧值误呈现为本次写入。
- 已有指令、退化 pair、无模板、显式文本违规和写入 `OSError` 都在 `pairs[]` 行内带一致原因；dry-run 与正式写入使用相同的拒绝/跳过原因，只把成功状态区分为 `would_write` / `written`。
- i2i 打标面板在 instruction 调用后无论是否写入都刷新数据集，并展示逐对拒绝/跳过原因；仍保留 `written`、`would_write`、`skipped_pairs`、`violations` 等汇总字段以兼容既有调用方。
- 补充显式 `max_words` 拒绝、旧值保留、dry-run/正式写入状态一致性和 API/MCP 返回形状测试。

### Pi Agent 独立配置与 Studio 认证

- Pi Agent sidecar 不再使用 `PI_CODING_AGENT_DIR` / `~/.pi/agent` 作为运行配置，改为独占 `data/agent/runtime/`（目录 `0700`，`auth.json` `0600`）；首次仅复制非秘密模型目录，运行时的认证、默认模型与状态均来自 Studio 配置。
- 新增 `GET/PUT /api/agent/auth` 与 `DELETE /api/agent/auth/{provider_id}`：支持 API Key 写-only 保存、OAuth 从全局 Pi 显式导入、清除运行时凭据；接口不回传 Key，API Key 不进入日志、manifest 或全局配置。
- 「设置 → Pi Agent」新增认证卡片：Provider、认证方式（API Key / OAuth 导入）、API Key 输入、保存/清除、独立配置路径和 0600 权限说明；模型列与运行时列统一间距。
- `pi_runtime.py`、probe、Node 工作流和 sidecar 启动均显式传入独立 agent dir；新增配置迁移、权限、密钥不回传、API 认证和前端认证表单测试。

### i2i 编辑指令模式

- `studio_i2i_caption` / `POST /api/datasets/{name}/i2i/caption` 新增 `mode="instruction"`：同步写逐对编辑指令，不调用 JoyCaption；支持 `instructions` 显式覆盖、`template_pool` 轮换、`per_template` 按打码类型分组、`assignment` 类型指定、`seed`、`keep_clause_prob`、`max_words`、`language` 与 `banned_words`。
- 新增 `analyze=true`：基于 start/end 像素差（缩略图 + ICC 转 sRGB）计算 `diff_pct`、bbox、连通块、边缘平滑度和打码类型建议；`skip_degenerate=true` 跳过近似相同 pair，`exclude_suggested` / `long_pairs` 只报告不自动删除。
- instruction 写入 `start/<stem>.txt` 与 `end/<stem>.txt`，不修改 `captions.json`；写入前保存 `_i2i/instruction.prev.json`，新增 `studio_i2i_instruction_rollback` / `POST .../instruction/rollback`。默认跳过已有指令，`force=true` 才覆盖；重复调用保持幂等。
- `studio_i2i_build` 优先读取逐对 `.txt`，同步复制到 image_dir 与 `_control/`，并在 `items.json` / `dataset_info.json` 标记 instruction 模式；普通 caption 路径保持兼容。
- i2i 打标页新增逐对图像列表：左右显示 start/end 缩略图（可点开原图）、两侧 caption / instruction、分辨率与打标状态，并支持筛选全部、缺少文本或已有编辑指令的 pair。
- i2i 打标面板新增 instruction 选项、dry-run、像素分析、退化跳过和模板池输入；补充 dry-run、退化/超尺寸、显式指令、banned/max_words、幂等、回滚、build 与 API/MCP 测试。

### 界面纵向节奏

- `InspectorSection` 统一增加 10px 的正文纵向间距，右侧各阶段面板的 label、控件、提示和按钮不再贴在一起。
- 设置弹窗的实例列 / 模型列改为 flex-column + 10px gap；Pi Agent、Fizgig、Modal、放大、打标和辅助模型面板共用一致的卡片间距。
- i2i 打标检查器进一步使用 14px 的表单栈，主操作按钮独占整行，修复 checkbox 与按钮同排或重叠。

### 审核页全选与图片导出

- 审核联系表新增「全选图片 / 取消全选」，作用于当前文件夹筛选下的可见图片；选中后显示「导出所选」，也保留原有的多选、批量排除和批量移动。
- 导出弹窗提供两条路径：下载扁平图片 `.zip`，或写入本机指定目录。目录导出会新建带时间戳的 ASCII 子目录，先写隐藏 `.part` 目录，校验每张图片大小与 SHA-256 后原子改名，并生成 `manifest.json`（`kind: "review"`、数据集、任务 id、文件哈希）；已有归档不覆盖。
- 新增 `POST /api/review/{name}/export.zip` 与 `POST /api/review/{name}/export`：审核任务只允许导出当前轮次仍保留的图片，视频、已排除、越界路径和其他轮次文件返回明确错误；无任务的数据集原图审核模式同样可导出。目录写入接口仅允许本机访问。
- 新增后端 zip/目录/清单/哈希/不覆盖/轮次校验/原图模式/本机限制测试，以及审核页全选、目录导出和 zip 下载测试。

### 数据集增量并入未同步原图

- `GET /api/datasets/{name}` 新增 `pending_sync: {count, files[]}` 与 `last_sync`：只对比顶层 raw 图片和 `items.json.src` 集合，不打开图片；`_rejected`、`_original`、`_hr`、`_hr_src`、`_norm` 等衍生/回收目录不计入。
- 新增 `POST /api/datasets/{name}/sync-pending`：在数据集写锁内复用 `append_to_dataset`，只追加未登记 `src` 的新 `NNNN.<ext> + .txt`，保留现有编号、caption 和手工编辑；重复/并发调用幂等，返回 `appended`、最新 `counts` 与 `pending_sync`。未打标原图以 `captioned=false` 进入，不编造 caption。
- 「组装与导出」页新增「N 张原图未同步」徽章/警告与「增量并入」按钮；导出弹窗明确提示缺图并保留「仍然下载」，同时展示条目数与最近同步时间。审核页导入提示改为引导增量并入，topup 完成仍自动 append。
- 新增后端 pending/增量/幂等/并发/未打标/衍生目录排除/导出包含新图/全量重建回归测试，以及前端待同步、增量并入和导出警告测试。

### 审核页虚拟文件夹

- 审核页左侧新增虚拟文件夹列表：支持新建、重命名、删除、拖拽分组、多选批量移动、条目计数和按文件夹筛选；默认「未分组 (Unfiled)」桶始终存在。
- 分组只写入 `data/review/<dataset>/folders.json`（`schema`、数据集名、条目文件名、文件夹 id、revision），使用 `.part + fsync + rename` 原子写入和进程内写锁；并发新建/移动不会互相覆盖。文件夹中文名只作为显示字段，不创建同名目录。
- 删除文件夹只移除分组和 assignments，绝不删除图片；损坏/缺失 JSON 降级为空分组且不阻塞审核，损坏文件会以 `folders.corrupt-<timestamp>.json` 保留诊断。读取时自动清理指向已删除/重命名条目的悬空引用。
- 数据集重命名会同步迁移分组元数据；图片 Duplicate（审核项和数据集条目）复制原分组；单图删除移除对应引用；数据集/采集彻底删除时清理审核分组元数据。
- 所有数据集导出（dataset / sources / captions 等现有 zip 路径）保持扁平 `<NNNN>.<ext> + <NNNN>.txt`，不包含 `folders.json` 或虚拟目录层级。
- 新增后端 CRUD、并发、持久化 round-trip、损坏降级、悬空清理、rename/duplicate/delete 同步和 zip 扁平结构测试；前端增加建夹、批量移动、拖拽、筛选与预览 round-trip 测试，以及 Playwright 截图流程。

### 审核页复制图片

- 审核联系表、单图检查器和预览弹窗新增 **Duplicate**（快捷键 `D`）：把当前图片复制成新的 `NNNN.<ext>` 条目，caption 一并保留，副本立即出现在当前审核视图并选中。
- 新增 `POST /api/jobs/{id}/review/{file}/duplicate` 与 `POST /api/datasets/{name}/items/{file}/duplicate`；文件走 `.part` 流式复制后原子发布，序号分配与数据集写操作共用锁，连续或并发复制不会撞名/覆盖。
- 数据集副本同步写入 `items.json` 与 `dataset_info.json`（图片/已打标/未打标计数），并事务式回滚元数据与半文件；手工 Duplicate 不做内容去重。
- 审核轮次若对应已经组装的数据集，副本会立即以 `src=<新 raw 文件>` 追加到 `items.json` / `dataset_info.json`；之后补抓的增量组装会识别该来源，不会重复追加。
- 审核图已裁剪时，副本会同时复制 `crops.json` 记录与 `_original/` 原图，尺寸/恢复原图行为保持一致；i2i 数据集不支持单张复制（返回 409，避免破坏 start/end 配对），caption 文本符号链接也不会被跟随读取。
- 已排除（rejected）条目明确不可复制：前端不提供入口，后端返回 `409` 并提示先恢复；active / pending / accepted 条目均可复制。
- 新增后端序号、caption、双清单同步、并发、拒绝覆盖、非法路径和 rejected 用例，以及审核页按钮/快捷键和 Playwright 流程测试。

### 实验性节点工作流与子代理

- 新增 `LDS_WORKFLOW_AGENTS=1` 实验开关：主 Agent 可用 `studio_workflow_plan` 创建节点 DAG，每个工作节点启动独立 Pi 子会话并由 `workflow_node_result` 返回结构化结果。
- 节点按角色获得工具白名单，支持依赖、并发上限、人工门禁、单节点重试/取消和重启中断标记；子代理不能创建流程、审批门禁、启动未授权 GPU 或递归创建子代理。
- 新增 v2 状态文件 `data/workflows_agents.json`，旧 `data/workflows.json` 流水线继续保留；工作流详情页可查看节点、子代理记录和门禁操作。
- 工作流详情页为 v2 节点按依赖自动分层，使用分支/汇聚曲线、状态图标和耗时展示，视觉结构对齐 GitHub Actions 的 DAG 图；旧 v1 流水线继续使用线性步骤图。

### 打标模型列表从 Base URL 自动获取

- 打标后端实例的「模型」从手动输入改为自动发现：选择辅助 Provider 或填写 Base URL 后，Studio 调用 `/models` 获取可用模型并显示为下拉框。
- 新增 `POST /api/caption/models`；支持 Provider、已保存实例和临时 Base URL/API Key，未知模型仍保留当前值作为下拉项，密钥不返回浏览器。
- `CaptionBackendPanel` 增加模型刷新按钮和发现失败提示，底层使用已有的 OpenAI-compatible 模型发现逻辑。
- 修复选择 Provider 后运行打标仍提示「还没有填写 Base URL」：`CaptionService` 现在在探测/调用模型前解析 Provider 的 `base_url` 与密钥，Agent、MCP、CLI 和 Web 打标共用同一解析结果；Provider 地址不会写回 `caption.json`。
- 打标按模型元数据选择原生 API 和 endpoint：支持 Chat Completions / Responses，自动补 OpenCode Go 的 `x-opencode-session`，并对明确不支持图片的模型提前拒绝并给出视觉模型建议；Provider 设置增加 API 协议字段。推理模型使用低思考强度并预留至少 2048 tokens，避免 reasoning 吃光预算、只返回空 caption。

### Studio 可选择 Pi Agent 模型

- 「设置 → Pi Agent」新增 Studio Agent 模型选择，列出当前 Pi 凭据可用的模型；选择写入 `data/agent_model.json`（`0600`），只影响新建对话，已有对话保持创建时模型。
- 支持「跟随 Pi 默认」清除 Studio 覆盖；保存的模型失效或凭据消失时回退到 Pi 默认模型并提示。
- 新增 `GET /api/agent/models`、`PUT/DELETE /api/agent/model`；Node sidecar 增加 `--models --json` 模型目录探测。
- 修复 Pi Agent 设置页选中 tab 在 hover 时文字与背景同色的问题。

### Agent 悬浮输入框支持 /? 查看 MCP 能力

- 在 Agent 悬浮输入框键入 `/?` 打开本地 MCP 能力面板，列出当前实际注册的 `ldp_*` / `studio_*` 工具、说明和数量；继续输入可筛选，Enter 不会发送给模型。
- 新增 `GET /api/agent/mcp`：按当前 Studio 可达性构建 MCP server 并返回工具目录，结果缓存 30 秒；Studio 不可用时标记仅离线工具。
- 修复 Pi sidecar 把 venv Python 解析成基础解释器、导致 MCP 子进程缺依赖而只加载 `bash` 的问题；MCP 连接失败现在会写入会话 notice。
- 增加后端目录接口、前端面板和 `/?` 不触发模型 turn 的测试。

### i2i 修复工具

- 新增 MCP `studio_i2i_add_pair`：对文件名不同但尺寸匹配的 inbox 文件手动配对，解决裁剪后 `0018_1.png` 无法与 end `0018.png` 配对的问题。
- 新增 `studio_i2i_remove_inbox` 与 `studio_i2i_remove_pair`；旧尺寸图或错误配对可以清理后重配，不必删除整个数据集。
- 更新 Agent 提示与 MCP 说明：遇到重名/裁剪后重配时先查 `studio_i2i_state`，再用显式配对工具，不手写 `pairs.json`。

### Agent 临时会话升级为持久对话

- 侧栏新增 `#/agent`「Agent 对话」与 `#/agent/<id>` 会话详情；页面把底部胶囊产生的快速对话固定为持久对话，支持搜索、重命名、删除、查看历史并继续。
- Agent 对话页不再渲染独立 textarea；同一个悬浮输入框在页面上常驻展开（仅输入模式，隐藏重复的总结/执行过程）。空白路由首次发送自动创建会话并跳转，历史-only 会话禁用输入。
- Agent transcript 将连续命令折叠为一条默认收起的「命令执行 · N 步」摘要，展开后可查看每条命令、状态和退出码。
- Agent transcript 按模型响应分段记录：思考块与工具/命令按发生顺序穿插，每个响应结束后的最终 assistant 文本追加在工具之后，不再把整轮思考合并到开头或被早期流式文本抢占位置。
- 同一轮对话只在该轮第一个活动块（思考 / 工具 / 命令 / assistant）显示 Agent 头像；后续分段保留缩进但不再重复头像。
- 修复 sidecar 没有读取 init 命令里的 `state_file`、导致新对话被误判为「仅历史」的问题；新增会话现在会立即写入 Pi 快照，且无快照的历史会话无法绕过前端继续发送。
- 新增 `PATCH/DELETE /api/agent/sessions/{id}`；运行中的会话不能删除，返回 `409`。
- Pi sidecar 把模型上下文快照写入 `data/agent/pi_sessions/<id>.json`（`0600`），重启 Studio、sidecar 空闲退出或下一轮消息时恢复；恢复时丢弃快照里的旧 system message，改用当前系统提示与工具集。
- 会话保存创建时的 Pi 模型，模型被移除或凭据失效时回退到当前默认模型并给出警告；无快照的旧会话标记「仅历史」，禁止继续发送。
- 新会话首条消息自动用首行文本命名；`AgentPanel` 菜单新增「打开完整对话」，Agent 页面隐藏底部 dock。
- 增加后端 rename/delete/context-availability、Node 快照恢复与前端页面路由/列表/重命名/布局隐藏测试。
- 修复会话列表长标题/长摘要溢出：标题单行省略保留右侧时间戳与状态徽章，摘要固定两行截断并对无空格长串断词，窄屏和收窄侧栏不再产生横向滚动。

### Pi Agent 思考与最终输出隔离

- thinking block 不再拼进 assistant 正文；最终总结只使用 text block。
- 思考内容作为独立折叠卡进入「执行过程」，默认收起、本地持久化，并区分进行中、完成和失败状态。
- Node sidecar 增加 `thinking_delta` 与最终 `thinking` 字段；Python 会话与前端消息类型支持独立的 `thinking` role。

### MCP 增加 i2i 合并能力

- 新增 `studio_i2i_from_collections` / `studio_i2i_add_collections`：把两个已有采集按同名文件配对成 i2i；支持 `source=raw` 或 `_hr` 放大图，并可复用源采集的 caption。
- 新增 `studio_i2i_state`、`studio_i2i_finalize`、`studio_i2i_caption`、`studio_i2i_build`，agent 可以完成配对、写入 start/end、启动 end 打标和组装 `_control`，不再需要手工复制文件或点浏览器。
- HTTP `/api/datasets/i2i/from-collections*` 新增 `source` 与 `reuse_captions`；i2i 源 caption 会按文件名 stem 迁移到配对后的 caption 清单。
- 新增 i2i API、caption 复用、`_hr` 源和 MCP 工具调用测试。

### Web Agent 改为 Pi Agent 纯运行时

- 新增 `pi_runtime/` Node sidecar，锁定 `@earendil-works/pi-agent-core` / `pi-ai` / `pi-mcp`；Web Agent 不再启动 `codex exec`，也不再读取或写入 `~/.codex`。
- Pi 模型与凭据继承 `~/.pi/agent`（或 `PI_CODING_AGENT_DIR`），Studio 只读展示默认 Provider/Model；删除会话级模型切换和 Codex thread resume。
- 每个 Studio 会话使用一个常驻 sidecar，事件映射为现有 assistant/tool/command 卡；停止先发 abort，必要时再结束进程组。
- 保留 workspace-scoped `bash`：macOS `sandbox-exec` 限制为 workspace/TMPDIR 可写、默认禁网；数据集变更仍只走 `latent-forge` MCP。
- 原 Provider & Models 改为「辅助模型」，仅服务打标与 sampling prompt；配置迁移到 `data/model_providers.json` / `data/model_provider_settings.json`，旧配置文件原样保留。
- 新增 Pi Agent 设置页、`/api/model-providers` 与 `/api/model-settings`；`./start.sh setup/status/test` 纳入 `pi_runtime`。
- 后端、前端与 Node runtime 测试同步替换；新增 fake sidecar 事件映射、辅助 Provider 迁移、Pi 协议与系统提示测试。

### Hugging Face 下载改为下拉选择 + 多工具命令

- 训练队列的 HF LoRA 列表由一排按钮改为「LoRA 下拉框 + 工具下拉框（curl / wget / aria2c）+ 复制命令」，不再把几十个 checkpoint 全部铺开；下拉框是自绘菜单，避免原生 select 弹出层与深色 UI 不一致。
- 有 HF 归档时，队列卡片和详情弹窗不再同时展示本机 train_outputs 的 LoRA 按钮；只有未备份的 run 才显示「本机缓存（未备份 HF）」。
- GET /api/hf/download-command 新增 tool 参数，返回对应工具的命令；三种命令都带断点续传（curl 用 -C -，wget / aria2c 用 -c）。
- tests/test_hf_backup.py 增加 wget / aria2c 与非法工具的用例。

### 归档约定与现状审计

- 新增 `AGENTS.md`：约束 LoRA、样例、数据集导出、实验产物、配置备份与 Agent 工作区的命名、位置、manifest 和清理条件；`data/` 与 `artifacts/` 继续不进 Git。
- README 增加通用归档注意事项与 Roadmap，不写入真实数据集名、本机路径或训练产物细节。
- 修正 README 中已移除的「恢复产物」入口说明：正式 LoRA 以 HF 归档为准，`download-outputs` 仅保留兼容/脚本用途。
- 补充目录树中的 `exports/`、`review/`、`train_prepared/`、`train_queue.sqlite3`、`hf_backup.json`、`backups/` 与 `artifacts/`。
- 修正 `jpg + txt` 的过度限定：组装/导出保留 png/webp 原扩展名，文档改为 `0000.<ext> + 0000.txt`。
- 审计时收紧了一个含明文令牌的本地配置权限，并从公开文档移除具体路径与名称；令牌本身仍需轮换。
- 新增 PR 规范：`AGENTS.md` 第 9 节与 `.github/PULL_REQUEST_TEMPLATE.md`，要求写清变更、动机、影响面、验证、风险/回滚、UI 与归档 manifest。

### 审核页也能直接补图（对齐 i2i）

- T2I 审核（curate）在有进行中的审核批次时，同样支持 **⌘V 粘贴 / 拖入 / 「导入图片」按钮**；之前只有「数据集原图」模式能用。
- `POST /api/raw/{name}/import` 在导入后会把新文件名并进正在审核的那一轮（topup 任务的 `review_files` 快照），返回 `review_added`；pipeline 任务本来就是按目录列举，无需处理。
- 导入完成后同时刷新审核会话，新图立即出现在画廊并可参与排除/确认。
- 新增 `tests/test_review_import.py`。

### 私有仓的 LoRA 直链带上一键复制命令

- 新增 `GET /api/hf/download-command?repo=&path=`：返回带 `Authorization: Bearer <本机令牌>` 的 curl 命令（令牌取自 HF_TOKEN 或 ~/.huggingface/token），并校验仓库/路径形态，拒绝 `..`。
- 训练队列卡片里每个 HF 归档的 LoRA 旁多一个「复制命令」按钮，复制后可直接粘贴下载私有仓文件。

### 去掉「恢复产物」，直接给 Hugging Face 下载链接

- 训练队列卡片移除「恢复产物」按钮、`POST /api/train/queue/{id}/recover` 与 Fizgig/Volume 双路恢复的实现；权重统一以 HF 归档为准。
- 备份结果新增 `paths`（仓内路径），卡片在 LoRA 区域直接列出每个 epoch 的 HF 下载链接（`/resolve/main/<path>`），并保留「打开仓库」。
- 保留内部的样例回退（`_recover_job_from_volume`）与 `download-outputs` 的 Volume 兜底，仅删除用户可见的恢复入口。

### HF 备份：一个 LoRA 一个仓

- 仓库模板新增 `{target}`（这次训练所属的 LoRA，例如 `example_subject_v2`），旧模板 `{lora}`（本次 run 名，例如 `example_subject_v2_7`）继续兼容。
- 默认配置迁移为 `repo=<hf-owner>/{target}` + `path={dataset}/{lora}`：同一个 LoRA 的每个版本落在同一个仓的不同子目录，不再每次训练新建一个仓库。
- 训练队列卡片显示备份结果（仓库、文件数、大小、打开链接），state 目录被跳过时给出原因。

### 训练结束后不再空转 Modal

- `GET /api/fizgig/run` 在没有进行中的训练时直接返回空结果，不再去敲 Fizgig 的 `/api/run` + `/api/log`；之前页面开着就会无限轮询，把 Modal 容器一直保活（`/api/log` 每次挂 15 秒再 502）。
- `GET /api/fizgig` 的五连查询（schema/stats/run/datasets/outputs）加了 20 秒进程内缓存，界面刷新不再放大成整片请求。
- 训练页的日志流只在真的有 run 在跑时轮询（4 秒一次），run 结束立即停止；之前只要连上 Fizgig 就一直转。
- Modal 实例默认改成 `min_containers=0`、`scaledown_seconds=300`：空闲 5 分钟容器自己缩容，不再靠 `min_containers=1` 常驻计费；`auto_stop` 仍保持关闭。
- 新增 `tests/test_fizgig_idle.py`。

### Modal 显卡列表与训练前资源预检

- Modal 启动设置里的 GPU 从自由文本改为可勾选列表（显存 + $/h，价格取自 modal.com/pricing 2026-12-01），并新增「自动选择 GPU」开关；默认允许 L4 / A10G / L40S / A100-40GB。
- 每个训练任务在启动前按 family × 精度 × 目标像素估算峰值显存（Fizgig 的实测 train_memory 锚点 × 1.15 余量），选允许列表里最便宜且装得下的卡。
- 预估与当前容器不一致且容器空闲时，自动改 `MODAL_GPU` 重新部署（`ModalRuntime.ensure_gpu`）后再启动；有 run 在跑则保持排队，不打断。
- 新增 `job.resource_plan`（需要多少 GB、选了哪张卡、$/h、从哪张卡切过来），队列卡片直接显示；未知 family 不自动换卡。
- 启动失败不再自动停止 Modal 应用（按请求计费，空闲不扣费），只记录错误。
- 新增 `tests/test_gpu_planning.py`。

### 设置项不再折叠

- 页面内的 `StepSettings` 检查器（如「PACKAGE 训练包控制台」）改为始终展开，不再显示折叠/展开按钮。
- 训练页的「样本提示词（可选）」也不再使用 `<details>` 折叠，直接显示编辑器。
- 日志和 Agent 工具调用仍可折叠；它们不是设置项。
- 「Modal 启动」的启动配置也改为面板内直接编辑：项目目录 / app.py / CLI / GPU / 自动释放 / 令牌开关
  都在同一页，原来的「编辑启动配置」弹窗（`ModalRuntimeModal`）已移除。
  表单按配置内容而不是弹窗开关回填，轮询拿到同样的值时不会覆盖正在输入的内容。

### 后端配置拆分与「后端控制」页

- 工作台设置从单一「训练后端」拆成「Fizgig 训练」「Modal 启动」「放大后端」「打标后端」
  四个配置面板；旧 `backend` Tab 自动映射到 Fizgig。
- 侧边栏「工作流」下新增 `#/runtimes`「后端控制」：集中启停 Fizgig/Modal、检测 ComfyUI
  与打标服务，并展示进程/启动日志。
- 「后端控制」页新增「Provider」卡片：显示 Agent 与「AI 生成 4 条」共用的 Provider 名称、
  Base URL、模型、鉴权和模型数量，可用性分可用 / 缓存可用 / 模型不可用 / 协议不兼容 /
  未配置 / 不可达六种；「检测」按钮会强制刷新模型列表。卡片 30 秒轮询，服务端模型列表缓存 60 秒。
- Fizgig 实例自带本机/SSH 进程启动器：启动命令、停止命令、工作目录、健康 URL 和超时；
  启动后轮询 Fizgig，停止时关闭进程。运行状态与日志仍写在 `data/fizgig_process_state.json`。
- 打标新增「内置 JoyCaption / OpenAI 兼容 LLM」后端（`data/caption.json`）：模型目录、
  llama-server、Base URL、模型、API Key、max tokens/timeout 等；API Key 只写不读。
  `CaptionClient` 支持 Bearer 鉴权，服务端、MCP 与 CLI 共用配置。
- 放大页的 ComfyUI 连接、T4 短边上限和自定义工作流搬到「放大后端」；
  放大页只保留训练底座、强制处理和结果。
- Modal 启动配置不再重复填写 Fizgig URL/代理令牌；启动时发现的值仍自动写回 Fizgig 连接。
- 「Fizgig 训练」和「放大后端」改成实例列表（仿 Provider & Models）：每个实例是一套完整配置，
  Fizgig = Web URL / 代理令牌 / 密码 + 本机或 SSH 启动器，ComfyUI = 地址 / 令牌 / T4 短边上限 /
  自定义工作流；可新增、改名、检测、删除（至少保留一个）并「设为当前」。训练、放大、MCP、CLI
  都读当前实例。
- 配置格式迁移：`data/fizgig.json` 与 `data/comfyui.json` 变成 `{active_id, instances}`；旧的扁平配置、
  `data/fizgig_process.json` 里的启动命令和 `comfyui.json` 里的 `endpoints` 会自动包成实例，
  训练默认值（family / preset / epochs / megapixels / sample prompt）仍留在全局。
- 「后端控制」页的训练后端与放大后端卡片显示当前实例名和实例数量。
- 「Modal 启动」和「打标后端」也改成实例列表：Modal 实例 = 项目目录 / CLI / GPU / 自动释放；
  打标实例 = 内置 JoyCaption 或 OpenAI 兼容 LLM 及其参数。`data/modal.json` 与 `data/caption.json`
  变成 `{active_id, instances}`，旧扁平配置自动包成实例；Modal 启动、打标、MCP 与 CLI 都读当前实例，
  API Key 只写不读。
- 每个实例都能单独「检测」：Modal 检查项目目录 / app.py / Modal CLI，打标检查对应后端是否可达，
  检测不会切换当前实例。「后端控制」页的卡片也显示 Modal 与打标的当前实例名。
- 四个后端实例面板的控件位置与文案对齐「Provider & Models」：头部「刷新实例 + 新增实例」、
  左列「INSTANCES + 新增」、右列「保存修改 + 检测」、底部「CURRENT INSTANCE + 删除 / 设为当前」。
- 打标实例选「OpenAI 兼容 LLM」时可以直接借用「Provider & Models」里的 Provider：实例只存
  `openai.provider_id`，地址与密钥在调用时解析（不写进 `caption.json`，API Key 仍然只写不读）；
  选「手动填写」才用实例自己的 Base URL / API Key。面板、`/api/caption/test`、单个实例检测、
  MCP 状态检查都走同一套解析，Provider 不存在时回退到手动字段。
- 修复打标检测在 Base URL 为空时报 `Invalid URL '/models': No scheme supplied`：现在直接说
  「还没有配置 Base URL（手动填写，或选一个自带地址的 Provider）」，地址缺 `http(s)://` 也会提示；
  并且「检测」会先把面板里未保存的改动（例如刚选的 Provider、刚切的打标方式）落盘再探测，
  不会再检测到旧配置。打标服务的测试也改用显式配置，不再依赖本机 `data/caption.json`。
- 修复选择 Provider 后一点「检测」就回到「手动填写」：PATCH 请求体漏了 `provider_id`（被模型丢掉），
  嵌套块（`launcher` / `local` / `openai`）的补丁也会把同块其它字段重置成默认值。
  现在请求体接受 `provider_id`，且嵌套块按字段合并，只改一项不会再清掉其它的。

### 训练队列改为 SQLite，禁止整表覆盖

队列从 `data/train_queue.json` 换成 `data/train_queue.sqlite3`（WAL + busy_timeout），一行一个任务。
原来会丢数据的路径是：读取失败时把空列表当成队列内容，并且立刻设上「已加载」标记，
于是这一次进程里的第一次保存就把整个文件覆盖成空的。

- 写入只按行执行：新任务 `INSERT`、改动 `UPDATE … WHERE id = ?`、移除 `DELETE`；不再有任何
  「把整份队列写回去」的操作，两个进程同时写也不会互相覆盖或删掉对方的任务。
- 旧 `train_queue.json` 在第一次启动时导入一次，然后改名为 `train_queue.json.imported-<时间戳>`
  留档；读不出来的旧文件会留一份 `.corrupt-<时间戳>`，既不会被删也不会被覆盖。
- 重启后仍在跑的任务标成 `interrupted`，可重试。
- 新增 `tests/test_train_queue_persistence.py`：按行写入互不覆盖、旧 JSON 只导入一次、
  坏旧文件保留、重启标记 `interrupted`。

### 恢复产物不再只认 Modal

「恢复产物」以前只从 Modal Volume 拉文件，训练跑在普通 Fizgig 主机（data/fizgig.json 里的 url）时会报「Modal Volume 里读不到训练输出目录」。现在先用 Fizgig 自己的 /api/download 按 `<output_dir>/<lora>.safetensors`、`<lora>-0000NN.safetensors` 取，取不到才回退 Modal；两处都没有时错误信息会同时说明。新增 tests/test_train_recover.py。

### 训练产物备份到 Hugging Face

- 新增 data/hf_backup.json 与 GET/PUT /api/hf-backup：训练任务完成后，把这次 run 的
  LoRA（每个 epoch）和采样图上传到指定 Hub 仓库（路径 {dataset}/{lora}/loras|samples），
  逐个按大小校验；只有全部校验通过才允许删除本地，避免"传一半就删"。
- 删除走 Fizgig 自己的「删除 run」（checkpoints/states/previews），不碰训练文件夹；
  上传在后台线程，失败只记在任务的 backup 字段，不影响队列。
- 手动入口：./start.sh cli hf-sync --run <lora> [--dry-run] [--delete]。
  token 只从 HF_TOKEN / HUGGINGFACE_TOKEN / ~/.huggingface/token 读取，不写进仓库。

### 从 LoRA 文件反查训练配置

- 新增 `ldp inspect <file.safetensors>`（也可 `./start.sh cli inspect … --json`）：只读
  safetensors 的 JSON 头，不加载 torch，输出 rank/alpha、覆盖的层与模块、dtype、底座，
  以及元数据里的学习率、优化器、调度/预热、epoch/step/batch、种子、分辨率、数据量与触发词。
  支持 kohya `ss_*`、AI Toolkit 与 Fizgig 的 `fizgig_training_config`；元数据被剥掉的文件
  会明确说明只剩结构可推断。

### 训练分辨率补全到 1536

- 训练表单的「正式 MP」以前写死 `0.25–1.0`（队列审批框是 `0.5–2.0`），选不到 1536。
  现在两端都用 Fizgig 的完整档位 `0.25 / 0.37 / 0.5 / 0.75 / 1.0 / 1.05 / 1.5 / 2.0 / 2.4 / 3.0 / 4.2`，
  并按 `launch.py train_side()` 的算法在选项里标出实际边长：`2.4 MP · 1536×1536`、`1.0 MP · 992×992`。

### style 数据集的 caption 只写内容

- 修复 `clean_style_caption()` 只认 `Digital illustration of …` 开头的问题：
  JoyCaption 实际会写 `This is a digital anime-style illustration of …`、
  `This digital drawing features …`、`The image is a CGI-rendered image depicting …`，
  旧正则会残留成 `This is a digital of …`。现在引导句整体去掉，主语从句保留。
- 同时丢弃整句只有媒介的句子（`This is a digital drawing in an anime style.`）和结尾
  的画风评论（`The overall style is clean …, typical of modern anime art.`）。
- style scheme 的 JoyCaption 结果会自动去掉“Digital illustration of / anime-style”
  等媒介开头和水印/UI 句子。
- 新增 `short_style_caption()`：30–45 词、只写内容，体型/皮肤/光影/媒介词全部剔除，
  让风格特征只能由 LoRA 承载。

### 合并数据集：可以顺手清掉源数据集

- 合并弹窗新增「合并后删除源数据集」（默认勾选）：合并成功后把源数据集连同它们的
  原始采集目录一起删掉，源数据集不再在库里占位；覆盖同名数据集时，作为目标的那一个
  会保留。不勾选则维持原来的「源数据集默认保留」。
- 合并 API 新增 `delete_sources` 字段，返回 `deleted_sources`；前端提示会写明删了几个。

### 修复：最后一张图片总是打标失败

- 根因是本地 llama-server 的 KV 缓存由各 slot 共享：默认 4 个 slot 分摊
  `-c 4096`，每条 JoyCaption 请求约 1014 token，长批次尾部请求会被旧 slot 的
  缓存挤掉。内置打标服务改为 `-c 8192 -np 1`（顺序打标，一份完整缓存）。
- 兜底：打标阶段结束仍有缺图时会重启打标服务再补打一轮，并记录失败文件名；
  多个任务复用同一打标进程时各自持有引用，先结束的任务不会把它关掉。
- 空回复不再当作成功（会被重试），单张图片读不出来只算这一张失败，不再中断整批。

### 采样 prompt 上限与样例分组

- 训练过程样例改为按采样提示词分组对比：每条 prompt 一行，行内按 epoch 排列；
  队列卡片只显示每条 prompt 的最新一张并标注 P1/P2…，详情与样例大图沿用同一顺序。
  不再把不同 prompt 的图片混在一个平铺网格里；大图左右切换被限制在当前 prompt 行内。
- 采样 prompt 上限从 320 提高到 2000 字符，长 tag 提示词不再被截断。

### 打标大图与失败反馈

- 打标大图弹窗现在在图下方显示完整 caption。
- 单张打标失败会发出 caption_error 事件并写入日志，同时在一轮结束后自动重试一次，
  不再静默留下“未打标”。

### 新增数据集 scheme

- 新增数据集 scheme：动漫角色、真人、画风、景色。scheme 与训练底座 preset 分开，
  决定 caption 省略策略、触发词是否有效、建议张数、步数公式与起始 rank；
  风格数据集不再自动前置触发词，角色/风格 caption 会在 preflight 中检查外貌或媒介泄露。
  界面新建、数据集配置、采集页与 MCP/CLI 都可指定；旧数据集不传 scheme 时保持原行为。
  设计与参考仓库差异见 [docs/dataset-schemes.md](docs/dataset-schemes.md)。

### 其他改动

- 裁剪阶段对 upscale=false 的任务不再误弹 SeedVR2 门禁。
- 新增 i2i（start/end 配对）数据集模块：数据集库「新建」先选 T2I / I2I 创建空数据集，
  采集与导入不在新建时选择。T2I 的开始页可随时采集或导入；I2I 配对页左右导入，
  或从两个已有采集按同名文件配对。左右面板分别粘贴/拖入/文件夹导入，
  点击两侧图片后配对（Enter 同效），已配对图从面板移除并进入候选栏，可取消配对或移除未配对图；
  完成配对写出 `start/` 与 `end/`，两侧内容打标，组装为 end 训练集 + `_control` 控制集。
  Fizgig 训练过滤 Edit LoRA 系列，上传两个文件夹并把 start 作为 Originals folder。
- Agent 交互改为页面底部悬浮胶囊：hover 从胶囊带动画展开为临时会话输入框，不再加载历史；运行时的
  思考、工具调用和命令折叠在输入框内刷新，最终总结从输入框上方展开。顶栏 Agent 入口移除，
  `⌘J` 仍可展开；`+` 随时开始新的临时会话；输入框 focus 使用中性描边，不再显示绿色边框。
  Agent dock 挂载在应用布局层而非页面内，切换数据集/阶段不会卸载，临时会话、运行中的
  turn 和总结会跨页面保留；只有开始新会话或刷新页面才重新开始。
- Agent dock 胶囊改为真正的形状动画：66×34 按钮在 0.44s 弹性曲线中展开为输入框，宽高
  连续变化，内容由容器裁切；收起时沿反向曲线缩回按钮，并带轻微回弹。开启「减少动态效果」
  时仍保留该形状过渡（全局 reduced-motion reset 会把它压到 0.01ms，因此这里显式覆盖），
  不再退化为淡入淡出。
- 训练队列按数据集分组展示：每个数据集一个区域，显示训练中、待确认、排队、已完成和需处理
  数量；组内继续按状态与创建时间排序，命令栏改为显示队列中实际涉及的数据集数量。
- 新增训练续训能力：`POST /api/train/queue/{id}/continue` 与 MCP
  `studio_train_continue` 从 Fizgig 最新保存的 state 继续到更大的总 epochs；不修改运行中
  任务本身，默认等当前 run 完成后续训，`mode=now` 需明确确认后才停止当前 run。
- 修复 Studio 重启/错过完成轮询后，已完成训练没有样例图和 LoRA 文件的问题：队列会校正
  在 Studio 关闭期间完成的 run，并从 Modal Volume 直接恢复预览图和最终 `.safetensors`；
  队列卡片新增「恢复产物」和 LoRA 下载链接，MCP 的 samples/download 工具也会走 Volume 回退。
- 采样 prompt 入队时自动读取数据集触发词并移到每条 prompt 开头；原本只出现在末尾或缺失的
  prompt 不会再漏掉 trigger。训练页会提示当前数据集的触发词。
- 续训启动后会为运行中的 Fizgig run 应用 live sample override，把当前队列里的采样 prompt
  （含已校正到开头的 trigger）用于后续 epoch；历史已生成样例不重绘。
- 训练运行中会持续拉取 Fizgig 每个 epoch 的样例并显示在队列卡片缩略图中（「实时查看」）；
  第一批样例尚未生成时显示等待提示，不再需要等训练结束才能看到预览。
- 训练队列任务卡现在可点击打开详情：Modal 最近启动耗时/就绪时间、排队等待、Fizgig run
  开始、训练开始与结束时间、训练/总耗时、s/it 与换算后的 it/s、epoch/step/loss/LR/ETA、
  run ID、输出目录和样例/LoRA 产物。
- 训练样例支持点击查看图片详情：队列缩略图、任务详情和样例总览中的图片都能打开大图，
  并显示实际分辨率、epoch、文件名、任务/LoRA、采样 prompt、缓存路径和下载入口。
- 修复续训共用 Fizgig run 时，旧队列任务重新打开样例会把后续 epoch 的新图混入旧任务的
  问题；完成任务现在保留自己的样例快照，Modal Volume 恢复也按任务目标 epoch 截断。
- LoRA 归档文件名现在包含 rank 和 epoch/checkpoint：最终文件如
  `<lora>_r16_e24.safetensors`，epoch checkpoint 如 `<lora>-000024_r16.safetensors`；
  已有旧文件会在启动时自动迁移，下载链接同步更新。
- 新增数据集配置：项目流水线右上角和数据集卡片提供「数据集配置」，可同时修改数据集名称和
  触发词；重命名会移动 dataset/raw 目录并更新引用，触发词会重写已完成数据集的 caption、
  后续采样 prompt、训练队列和工作流配置。运行中的任务会阻止修改。
- 训练页的采样 prompt 从单输入改为多行编辑器：每行一条，Fizgig 会为每条 prompt
  生成预览图；批量入队时按换行传给 `SAMPLE_PROMPT`，旧单条字段仍兼容。
- 新增「AI 生成 4 条」：服务端用设置里选定的 Provider/模型读取数据集 caption、触发词
  与标签，生成多样化预览 prompt；模型不可用时返回 409 和候选模型，凭据不出服务端。
- 训练队列显示每个任务的 prompt 数量；MCP 新增 `studio_train_sample_prompts`，
  `studio_train_enqueue` / `studio_workflow_start` 接受 `sample_prompts` 列表。

## v0.16.0 (2026-11-23)

- 新增 `@xmsthc/studio-ui` 本地 workspace 包：命名空间主题令牌、Provider、基础表单控件、
  Badge/Progress/MetricGrid、Modal/ConfirmDialog/Toast/CommandPalette 和通用 `WorkbenchShell`。
- 当前工作台全量迁移到组件库；页面头、筛选、输入、统计块、检查器分区和命令栏不再保留重复实现。
- 保留暗房结构并完成可读性升级：主题变量统一加 `--studio-` 前缀，正文/控件字号提升，
  弱文字对比度提高，危险/警告/强调色改为语义令牌或 `color-mix()`。
- 新增组件展厅、明暗主题与 1440/390 截图基线、SSR 导入测试、`npm pack` 安装冒烟和
  React 18.3 兼容冒烟；组件库保持无 Router/Zustand/React Query 依赖。
- 前端与流水线版本更新到 v0.16.0。
- 修正打标完成后的下一步入口（进入组装而不是放大）、窄屏顶栏命令入口文字换行、打标检查器
  批量补打按钮与复选框重叠，以及命令面板搜索框的原生 focus ring 溢出。
- 组装页按 `_hr` > `_norm` > 原图显示实际生效的预览尺寸；高清图尚未重建时显示
  「高清待重建」并暂时禁用训练/导出，避免训练包继续使用旧像素。

## v0.15.0 (2026-11-23)

- 流水线改为「审核 → SeedVR2 放大 → 裁剪 → 打标 → 组装 → 训练」。Curate 只负责保留/排除；
  新增独立 Crop 阶段，裁剪 `_hr_src` 放大图写入 `_hr`，raw 原图不变。
- 新增专用 `lora-seedvr2` Modal T4 App：headless ComfyUI、SeedVR2 3B FP8、VAE tiling、
  proxy auth、5 分钟空闲缩容；部署和连接说明见 `docs/seedvr2-modal.md`。
- 内置 SeedVR2 工作流精简为 5 个节点，移除 TTP 分块、SimpleMath、ResizeImageMask、
  FastFilmGrain 和 rgthree 节点。
- 旧 `ui_settings.upscaleWorkflow` 不再自动迁移到新连接器；避免旧 TTP 工作流在
  专用 App 中报 `missing_node_type`。内置工作流不需要额外 node pack。
- Studio 新增 `data/comfyui.json`（0600）保存 ComfyUI URL/代理令牌；`ComfyUIClient` 支持
  Bearer auth、401/404/冷启动可读错误。
- `_hr_src` / `_hr` / `crop_state.json` 新数据模型；旧 `_hr` 懒迁移为 `_hr_src` 并保留
  已完成状态，不删除旧图。Caption 改为描述最终 `_hr` 像素，Caption 启动前检查裁剪门禁。
- 打标输入按 `LDS_CAPTION_MAX_EDGE`（默认 768px）等比降采样后再交给 JoyCaption；训练图仍是
  完整 `_hr`，避免放大图增加本地 8B 模型的显存和耗时。
- 测试样例、Modal 代理绕过、Agent 停止/thread writer 修复一并保留。

## v0.14.0 (2026-11-23)

- 新增 `#/settings` Provider / Models 设置中心：导入 Codex Provider、管理 Studio 本地
  OpenAI Responses Provider、自动发现 `/v1/models`、手工模型、默认模型与连接测试。
- 顶栏新增 Provider/Model 健康胶囊；Agent 面板增加当前会话模型下拉与模型设置入口。
- Studio 默认 Provider/Model 保存在 `data/agent_settings.json`；每个会话可独立覆盖，不重置
  Codex thread，模型失效的旧对话可以切换模型后继续。
- 检测 Codex 的跨 Provider resume 限制：无法 resume 时自动携带最近对话上下文开启新 thread；
  同 Provider 内模型切换继续复用原 thread，并在消息流显示切换提示。
- 发送前校验模型是否在 Provider 模型列表中；无效模型阻止发送并返回候选模型，Codex 403
  `No usable ... account lists the model` 会归一化为简短错误和“切换模型”动作。
- Codex 执行使用 Studio 局部 `-c model/model_provider` 覆盖，不修改 `~/.codex/config.toml`；
  自定义 Provider 密钥通过子进程环境注入，不进入 argv、日志或 API 响应。
- Agent 不再使用 `--approve-for-me`：自动审批固定依赖 `codex-auto-review`，第三方 Provider
  没有该模型时所有 MCP 调用都会失败。Studio MCP 工具改为预授权，Codex 保持在
  `workspace-write` 沙箱；MCP 自身的花费确认与人工审核门禁不变。
- 停止 Agent 时先发 SIGINT 让 Codex 保存中断状态，再升级到 SIGTERM/SIGKILL；`turn.failed`
  不再提前把会话标成 idle，避免进程仍在运行但界面已经隐藏停止按钮。
- `turn.completed` 不再提前释放会话：等 Codex 进程真正退出后才允许下一轮，避免旧进程仍持有
  thread writer lock 时 resume 报 `already has an active writer`。检测到该冲突会等待锁释放并
  自动重试一次；取消时也会等待 worker 收尾。
- 为第三方 Provider 的短模型 ID 生成 catalog 别名（`data/agent/model_catalog.json`），通过
  `model_catalog_json` 注入 Codex，恢复真实上下文窗口与能力元数据，消除 fallback metadata 警告。
- Modal CLI 子进程自动追加 `NO_PROXY=api.modal.com,modal.com,.modal.com,.modal.run`，避免
  本机 Clash/Surge 系统代理卡住 Modal gRPC 后误报 `Could not connect to the Modal server`；
  代理令牌、deploy、app stop 共用这套环境，停止命令也能正常确认结果。
- 测试样例在 run 完成时自动下载到 `data/train_samples/<job>/`，不再依赖仍存活的 Fizgig
  容器；容器已停止时通过 `modal volume get` 从持久 Volume 恢复。样例接口优先返回本地文件，
  打开样例弹窗时会主动刷新一次，避免 GPU 释放后出现破图。
- 新增可交互 Demo `#/preview/settings`，覆盖无效模型、Provider 切换、模型搜索与保存默认。

## v0.13.0 (2026-11-22)

- 新增持久化 Agent 工作流：从新采集或已有数据集依次完成人工审核、数据准备、Modal/Fizgig、
  测试训练、人工确认、正式训练、LoRA 归档与资源释放，状态保存在 `data/workflows.json`。
- 新增 `studio_workflow_*` MCP 工具和 `GET/POST /api/workflows` API；工作流可跨页面刷新和
  Studio 重启恢复，失败步骤可原地重试，不重复入队。
- 新增 `studio_modal_status/start/stop`；Agent 启动付费 GPU 必须传 `confirm_spend=true`，
  没有确认时工作流停在 `waiting_spend`。
- 正式训练完成后先把 `.safetensors` 拉到 `data/train_outputs/<workflow-id>/` 再释放 Modal；
  新增 workflow runtime hold，防止产物归档期间被训练队列自动停止。
- 新增 `studio_train_download_outputs`、`studio_dataset_rebuild`、`studio_dataset_export`。
- 左轨新增「工作流」：全局列表和九节点 SVG 流程图，支持审核跳转、测试样例确认、GPU 授权、
  重试、停止和查看本地产物；新增 `#/preview/workflows` 可点击演示。
- 审核 approve / crop-done 仍不暴露给 Agent；测试通过也必须由用户明确确认。

## v0.12.0 (2026-11-22)

- 新增 Modal 启动配置与生命周期管理：Studio 直接驱动本机 `modal-fizgig` checkout 的
  `modal deploy`，自动准备 Modal 代理令牌、发现 Fizgig URL，并轮询到 Fizgig schema 就绪。
- 训练队列新增 `GET/PUT /api/modal`、`POST /api/modal/start`、`POST /api/modal/stop`；
  启动配置保存在 `data/modal.json`，不返回代理令牌。
- 训练队列与 Modal 就绪状态联动：Modal 未启动时任务保持排队并显示原因，启动就绪后自动继续。
- 队列排空后自动 `modal app stop` 释放 GPU；待确认测试、暂停/中断项会保活以避免误杀或丢失
  样例，Modal Volume 中的模型、数据集和 LoRA 不删除。
- 训练队列与项目训练页新增「Modal 运行时」卡片和启动配置弹窗，可查看部署阶段、Fizgig 状态、
  启动日志、GPU 配置和手动停止状态。
- 新增 `tests/test_modal_runtime.py` 与 `ModalRuntimeCard` / `ModalRuntimeModal` 前端测试，
  覆盖部署命令、令牌生成、Fizgig 唤醒、自动释放门禁和配置表单。

## v0.11.0 (2026-11-21)

- 前端新增 Agent 任务面板（`Agent` / `⌘J`）：通过 Codex CLI + 项目 MCP 工具执行数据集任务，
  流式显示工具调用，支持停止、历史会话与本地持久化。
- Agent 回复支持完整 Markdown（GFM：标题、列表、代码块、表格、引用和链接），原始 HTML 不执行。
- `ldp_contact_sheet(inline=True)` 可把联系表 JPEG 作为 MCP image content 返回；Agent 的视觉判断
  必须先看图，不得只凭 booru 标签下结论。
- 新增单步 `ldp_reject` / `ldp_restore` 与 `studio_reject_review` / `studio_restore_review`；
  误删撤回不再需要 agent 读源码或手拼 shell 命令。
- Agent 采集默认走 Studio 人工审核门：MCP 不再向 agent 暴露 approve / crop-done；
  只有用户明确要求全自动时才允许 `ldp_fetch` 绕过审核。
- 打标页对「已采集但未组装、也未经人工审核」的项目提供「返回人工审核」；
  数据集库打开这类项目时直接进入审核工作区，不再只藏在「恢复组装」里。
- 审核联系表支持直接点卡片左上角圆点累加多选（不再必须按 Shift / ⌘），
  保留 Shift 连选与 ⌘/Ctrl 点选，并在底部加入「清空选择」。
- 打标页在数据集尚未组装或审核批次仍在 review 时禁用「开始打标」，
  引导回审核/组装；服务端对未组装数据集的 caption 阶段返回可读的 409 而不是裸 404。
- 审核预览、组装图片编辑器和打标检查器在图片下方直接显示 `宽 × 高 px`；
  元数据缺失时从图片解码后读取，视频从 `loadedmetadata` 读取。
- 新增亮/暗主题切换（顶栏太阳/月亮按钮、`⌘K` 命令），偏好写入本地并在刷新后保持；
  亮色主题使用独立语义令牌，图像画布、日志和代码块保留低对比背景。
- 新增全局训练队列（`#/train`）：所有数据集共享一个 GPU 队列，项目页只负责入队；
  默认先跑 0.25 MP / 2 epochs 测试，样例确认后才由人工/agent 排正式高分辨率训练。
- 左轨收敛为数据集库 / 采集 / 训练队列三项；在数据集库打开数据集后，右侧数据集页
  内部显示该项目的审核、打标、放大、组装和训练流水线。
- 图像密集页面改用缩略图：新增 `/api/thumb`（WebP、磁盘缓存、按 mtime/宽度失效），
  数据集库封面、审核联系表、打标网格和组装网格不再加载原图；配合 `loading=lazy`、
  `decoding=async` 与 `content-visibility`，80 张数据集滚动明显更轻。
- 新增 `studio_train_*` MCP 工具与 `/api/train/queue*` 接口；队列持久化到
  `data/train_queue.json`，支持停止、重试、移除、样例代理和测试通过后的正式入队。
- 新增「训练」阶段：连接 Modal 上部署的 Fizgig，上传已组装数据集、选择模型系列/预设/
  epochs/MP、启动与停止训练、读取进度与日志，并代理下载 LoRA/epoch checkpoint。
- 新增 `POST/GET /api/fizgig/*` 与 `studio_fizgig_*` MCP 工具；Agent 可检查连接、上传、
  训练、轮询和停止。Modal 代理令牌只保存在本机 `data/fizgig.json`，工具不返回秘密。
  Fizgig 不再使用单独的 Web 密码，认证完全由 Modal proxy auth 负责。
- Agent API 仅允许本机访问；每个 Codex 会话使用 `data/agent/workspaces/<id>` 作为独立工作目录，
  后续消息 resume 同一 thread。

## v0.10.0 (2026-11-21)

- 新前端：React 19 + TypeScript + Vite，暗色数字暗房工作台、左流水线轨道、右侧检查器与上下文命令栏。
- 审核与裁剪合并为 Curate 工作区；批量排除/恢复、乐观更新、`J/K/X/C/Space` 快捷键、直接解锁打标。
- 采集、打标、放大、组装/导出改为连续项目流程；素材到位不再强制跳页。
- 新增 `#/preview/library` 可点击设计预览（fixture，不写真实数据）。
- API：审核批次新增 `rejected`，新增 `review/reject` 与 `review/restore`；数据集明细补 `built` / `mtime`。
- `start.sh` 新增 `dev`，`setup`/`web`/`test` 接入前端构建与测试；移除原 `web/` 原生前端。

## v0.9.4 (2026-10-22)

- **新增训练底座预设 `krea2-1536`**：Krea 2 的 **1536 桶档**
  （resolution 1536 / 桶 768–3072/64 / 放大目标短边 2048），别名 `krea-1536`。
  原来的 `krea2` 预设是 1024 桶，要按 1536 桶训练只能另开一档 —— 照
  `moss-image-1536` 的先例加的，测试 `tests/test_curate.py::test_krea2_1536_preset_uses_the_wider_bucket_grid`
- **修 `ldp/cli.py` 的模型目录查找**：`_models_dir()` 只看 `./models` 和项目根，
  漏掉同级 checkout `../lora-dataset-pipeline/models`，于是 `./start.sh caption`
  直接 `FileNotFoundError: no .gguf model`。现在统一走 `ldp.serve.models_dir()`
  —— 那才是 web 后端 / MCP / 打标服务共用的那一份规则
- 附带产出：一个风格 LoRA 训练集验证；真实数据与训练记录只保留在本机，不写入公开文档。

## v0.9.3 (2026-10-18)

- **导出 .zip 可选「每行 caption 前置触发词」**：点「导出 .zip」先弹输入框（预填该数据集
  当前的触发词，留空＝按现状导出），确认后走
  `GET /api/datasets/{name}/export?trigger=…`。包里每行统一是**「触发词, 描述」**
  ——英文逗号 + 一个空格，和组装阶段 `ldp.build.compose_txt` 写出的行完全同款：
  行首已有该词（大小写不敏感，`,`/`，`/`;`/`：`/空格分隔符都认）只挪不重复，
  `miku,sunset`、`miku，sunset`、`miku;  sunset` 一律归一到 `miku, sunset`（分隔符规则
  提取成 `ldp.ingest.TRIGGER_SEPARATORS`，导入去重与导出前置共用一套）；触发词自带逗号
  （输入 `miku,`）不会变成 `miku,, sunset`；描述里出现的同名 tag（如结尾的
  `hatsune miku`）原样保留；没有描述可跟时只写触发词本身，不留悬空的 `miku, `
- **只改 zip 里的副本**：`data/dataset/<名>/` 的 txt 一个字节不动，导出前后本地数据集
  完全一致；没配 `.txt` 的图片也不会被凭空补出 caption（导出仍是图片 + 同名 txt 成对集合）
- 新增测试 5 例（前置、行首不重复 + 磁盘不变、空白触发词等价于不传、逗号/空格归一与
  无描述只剩触发词、缺 txt 不发明 caption），全套 317 通过

## v0.9.2 (2026-10-18)

- **处理步能接上「不是这个页面开的任务」**：`#/upscale` 与 `#/caption` 以前只在点「开始」时才挂
  日志流，于是刷新页面、换个标签页，或用 API / MCP / 命令行起的任务在页面上永远停在「等待开始…」。
  现在选数据集时会顺带找该数据集最近的任务：**进行中的直接接上**（逐张日志、状态、完成摘要都在
  同一页），已结束的把它的日志回放出来并注明再按「开始」会另起一个新任务
- **放大页有持久状态**：新增 `GET /api/datasets/{name}/stages/upscale`，直接读
  `_hr/manifest.json`——任务记录随进程消失，`_hr/` 不会。没有可接的任务时页面按它打印
  「最近一次放大：<预设> · 完成 <时间> / 新生成 / 复用 / 失败 / 工作流 / `_hr/` 现有张数
  （该档还差几张）/ 产物路径」，失败的图逐条列出

## v0.9.1 (2026-10-18)

- **放大可以换成你自己的 ComfyUI 工作流**：新增 `ldp/upscale.py:WorkflowTemplate`——
  传一条 API 格式导出的 `.json`（路径或 dict）就替换内置 SeedVR2 图，只把其中**唯一**的
  `LoadImage` 输入换成上传后的图名、`SaveImage` 换成 `lds_<文件>` 前缀，其余节点原样提交
  （分块放大、自定模型/采样器/显卡布局都能用）。导出不合格时在提交前就报清楚：没有
  LoadImage、有多个 LoadImage（会点出是哪几个节点）、没有 SaveImage/PreviewImage 输出节点、
  JSON 坏了、文件不存在。**门控（哪些图值得放大）仍按训练底座**，输出尺寸由工作流自己决定；
  manifest 顶层与逐图记录 `workflow`，内置图仍记 `dit_model` / `color_correction`
- **上传目录按数据集隔离**：`upload_image(subfolder="lds_<数据集>")`——两个数据集都从 `01.png`
  开始是常态，同一子目录里并发跑会互相覆盖输入（queue 后到执行前文件名可能已被换掉）
- 三个入口都接上了：CLI `ldp upscale --workflow PATH`（默认空 = 内置图）、MCP
  `ldp_upscale(workflow=…)`、Studio `POST /api/datasets/{n}/stages/upscale` 的 `{workflow}`；
  「放大」页新增「放大工作流」输入框（`ui_settings.json:upscaleWorkflow` 持久化，与 ComfyUI 地址
  同一套设置），流水线自动放大步（`_upscale_before_build`）也读它——工作流坏了只记日志跳过、照常组装
- **`moss-image` 训练底座预设**：1024 / 桶 512–2048 / 步长 64 / 放大目标 1536，
  标签写明「Flux2 潜空间 + Qwen3.5 文本编码」；`resolve`/`is_known` 认 `moss` 别名。
  UI 预设仍从 `/api/presets` 动态取
- **`moss-image-1536` 高清档预设**：1536 / 桶 768–3072 / 步长 64 / 放大目标 2048——
  门控跟着训练分辨率走，短边 1024–1528 的图在 1024 档被跳过、在这一档才送放大，
  想做高清 LoRA 时不用改代码（别名 `moss-1536`）
- 新增测试 16 例（模板校验与深层拷贝、自定义图走完 `/upload → /prompt → /history → /view`、
  阶段接口与设置回退、坏工作流 400、上传子目录隔离、moss-image 与 1536 档预设及门控差异、
  放大状态的持久读取），全套 312 通过

## v0.9.0 (2026-10-18)

- **导入数据集（别人做好的 kohya 成对目录）**：新增 `ldp/ingest.py:import_dataset`、
  MCP `ldp_import_dataset` 与 `POST /api/datasets/import[/upload]`——把 `01.jpg` + `01.txt`
  整份收进来：原目录只读，图片与 txt 复制进 `data/raw/<名>/`（`meta.jsonl` 增记 origin 溯源、
  txt 进 `captions.json`）并**立刻组装**出 `data/dataset/<名>/`，导入后与本站数据集完全一样：
  裁剪 / 等比放大 / 重打标 / 几何整理 / 训练包 / 导出 zip / 补抓 / 重建全部可用。
  网页端「数据集画廊 → ＋导入数据集」用**选文件夹 / 选 .zip**（也吃本站导出的 zip），
  不要用户填服务端路径；同名 409、md5 完全重复跳过、dhash 近重复只提示不丢；
  触发词已在 caption 行首时自动挪进触发词字段，组装时加回（不会写两遍）
- **裁剪工作台不再只认审核任务**：`GET /api/raw/<名>` 列出任意采集的原图（尺寸 / 是否已裁剪 /
  记录的底座），`POST|DELETE /api/raw/<名>/<文件>/crop` 在没有审核任务时就地裁剪
  （`_original/` 备份、`crops.json` 记账、失效 `_norm`/`_hr`）；`#/crop` 空闲时变成「选数据集」模式
  （`#/crop/<名>` 直接进入），画廊详情新增「✂ 裁剪 →」；裁完回画廊「重建」新像素才进数据集
- 修一个交互：停在审核门的任务不再把「某个数据集的裁剪页」(`#/crop/<名>`) 拽回审核页
- 新增测试 21 例（导入引擎 / 上传接口 / 数据集级裁剪 / MCP 工具）

## v0.8.0 (2026-10-17)

- **本地视频路线（动画截图）**：新增 `ldp/frames.py` + `ldp_frames`——从本地正片抽帧，
  场景切分（`scene>0.28`）+ 长镜头每 8s 补采、黑屏/纯色帧剔除、dhash 近重复合并、
  每集帧数上限、`_frames/provenance.jsonl` 溯源、`skip_start/skip_end` 跳过 OP/ED/预告，
  并且**幂等可续跑**（边下边抽）；`probe_only` 出每集 12 帧探测条，先确认烧录字幕、
  台标与 OP/ED 区间再正式抽。抽出的帧写真实 `width/height/dhash`（旧的 job 内截帧写 0）
- **逐张审核 + 配额挑选**：新增 `ldp/labels.py`（`labels.json`，字段校验）与
  `ldp/curate.py` + `ldp_curate`——构图/角度/背景三套配额，**稀缺桶优先**（全身/背面不会被
  一堆特写挤掉），尺寸/比例/标签黑白名单/审核结论四道硬门，废图进 `_rejected/`、
  落选的合法图进 `_reserve/`（可捞回，且不进数据集），报告写 `curate_report.md/json`
- **审图通道**：`ldp/sheet.py` + `ldp_contact_sheet`——12 张一屏的带序号联系表，
  同时写 JPG 与 HTML（`/data/review/<名>/`），客户端不渲染图也能在浏览器里看；
  `ldp_import` 导入本地截图/官方版权绘（md5 + dhash 去重、写溯源）
- **`krea2` 训练底座预设**：1024 / 桶 512–2048 / 步长 64 / 放大目标 1536，标签写清
  「RAW 训练 / Turbo 推理」；UI 从 `/api/presets` 动态取，前端无需改动
- **抽帧改为跨全片均匀取样**：`ldp_frames` 原先按时间顺序取满 `per_episode` 就停，
  实测一整集 20 帧全部落在开头 90 秒的同一个场景里——等于每套数据集只采片头。
  现在先按 `max_frames × 8` 裁一个候选池，再把最终入选均匀撒到整集（`_spread`）
- **`ldp_crop`**：按比例裁掉烧录字幕（`bottom=0.11` 实测正好去掉中英两行字幕条）或指定
  裁剪框；复用 `ldp/crop.py`——原图备份进 `_original/`、记账到 `crops.json`、失效的
  `_norm`/`_hr` 缓存自动清掉，`restore=True` 还原；只动显式列出的文件
- **修 `preflight` 的触发词误报**：`items.json` 存的是不带触发词的裸描述，预检却优先读它，
  于是用 `ldp_build` 组装的数据集一律报「0% 的 caption 以触发词开头」。改读训练器真正
  吃到的 `.txt` 后消失
- 新增测试 22 例（抽帧/幂等/探测条/导入去重/标注校验/配额/联系表/MCP 工具往返）

## v0.7.0 (2026-10-16)

- **新增 MCP server（`ldp/mcp_server.py`，stdio）**：agent 现在能直接调用项目的采集 / 打标 /
  几何整理 / 放大 / 组装 / 训练包，以及 web 后端的审核队列——不用再手敲 CLI 或点界面。
  入口 `.venv/bin/python -m ldp.mcp_server`，项目内 `.mcp.json` 已配好（Claude Code 项目级），
  Codex / Cursor / Claude Desktop 的片段与环境变量表见 [docs/mcp.md](docs/mcp.md)
- **两层工具，按「有没有 web 服务」自动选**：`ldp_*` 直调库、只看 `data/`，不依赖常驻进程
  （全自动路线，无审核环节）；`studio_*` 驱动正在运行的 web 后端，保留「审核 → 裁剪 → 打标」
  门禁与画廊实时进度。启动时探测一次 Studio：**不可达就只注册 `ldp_*`**（另留一个
  `studio_status` 说明原因和启动命令），绝不把用不了的工具交给 agent
- **`ldp_*`（12 个）**：`ldp_list_datasets` / `ldp_dataset_detail` / `ldp_presets` /
  `ldp_caption_status` / `ldp_caption_service`（预热 / 释放）/ `ldp_comfyui_status` /
  `ldp_fetch`（多源并行、单源关键词、断点续抓）/ `ldp_caption`（断点续打、`overwrite` 重跑）/ 
  `ldp_normalize` / `ldp_build` / `ldp_pack` / `ldp_upscale`（`plan_only` 只出计划、不连 ComfyUI）
- **打标服务按「项目内置」复用**（用户指出：本地已有 JoyCaption 模型、项目本就内置了打标服务）：
  新增 `ldp/caption_service.py`，把 web 后端 `JobManager.ensure_server` 的行为做成可复用对象
  （显式 `base_url` / `$LDP_CAPTION_URL` 优先且不可达就报错、不偷偷加载模型；否则复用 8765 上
  已有的服务；再否则自己拉起 llama-server 并在**同一 MCP 会话内保留**，首次 ≈20s / ≈6GB，
  与任务跑完释放的行为一致）；模型目录规则收进 `ldp/serve.py:models_dir()`，`server.py` 改为复用
  同一份（此前两处各写一遍）；`start.sh` 帮助与 `docs/mcp.md` 里「要自己准备打标服务」的说法改正
- **`studio_*`（9 个）**：`studio_status` / `studio_list_datasets` / `studio_create_job` /
  `studio_list_jobs` / `studio_job_status` / `studio_review` / `studio_mark_crop_done` /
  `studio_submit_review`（approve / refetch）/ `studio_rerun_stage`（fetch/caption/normalize/pack/upscale）
- **预期内的失败带原因回到 agent**：`ToolError` 包装（否则 SDK 只回一句
  「Error executing tool …」）——非法数据集名、未知数据源、打标服务不可达、ComfyUI 不可达、
  Studio 的裁剪门 400（「approve 前必须标记裁剪完成」）都会原样读到
- **修掉一个只在真客户端下暴露的协议缺陷**（端到端跑真模型时被抓到）：引擎各阶段用普通
  `print()` 打进度（CLI 靠它可读），而 stdio 下 stdout 就是协议通道——真客户端会把这些行
  当成坏帧（`Failed to parse JSONRPC message from server`，随后可能错位）。现在每个工具调用
  期间把 `sys.stdout` 重定向到 stderr（SDK 自己持有捕获的写入流，不受影响），进度照样在
  MCP 日志面板可见；测试侧同时把「stdout 上出现非 JSON-RPC 行」变成硬失败（此前它只会在
  下一次读取时才爆，因而漏过了）
- 三个新模块各司其职：`ldp/workspace.py`（离线只读清单：阶段/张数/打标数/衍生图/触发词/底座，
  数据集名先过校验，路径不出 `data/raw` 与 `data/dataset`）、`ldp/studio.py`（Studio HTTP 客户端，
  非 2xx 一律转成可读错误）、`ldp/mcp_server.py`（工具与 stdio 入口）
- **新增 `./start.sh`：一个命令记住所有事**（用户反馈「命令不好记」）——`./start.sh` 起 Web 界面、
  `caption` 预热本地打标服务（内置会自己拉起）、`mcp` 跑一次真 MCP 握手自检、
  `cli` 透传给 ldp 命令行、`test` 跑测试、
  `status` 看现在什么在跑（Web / 打标服务 / ComfyUI / 模型目录 / 数据集）、`setup` 建 venv 装依赖；
  端口被占时提示「已在运行」而不是报错，`PORT=8001` / `HOST=0.0.0.0` 可覆盖；
  **环境里那种 `PORT=0` 占位值按未设置处理**（否则 uvicorn 会跑去随机端口），非数字则明确报错
- 依赖新增 `mcp>=2.3,<3`（SDK 2.x：`MCPServer`，不再是 `FastMCP`）；版本升到 0.7.0，
  页面缓存串同步
- 测试：新增 `tests/test_mcp.py`（28 例）、`tests/test_caption_service.py`（11 例：探测/复用/
  自己拉起/失败提示/停止/幂等/子进程死后重启，全部用替身工厂不加载真模型）与
  `tests/test_start_script.py`（9 例：真跑脚本——帮助、未知命令、忙端口提示、`PORT=0` 回退 8000、
  坏端口报错、真起一次 Web 并请求页面、MCP 自检握手），全套 **246 passed**；`tests/test_mcp.py`
  覆盖 workspace 清单与路径校验、studio 客户端的错误映射、打标服务状态与自动拉起/显式端点的区别、
  **真 stdio 子进程**上的 initialize + tools/list + tools/call（离线工具集、只读数据集、
  `ldp_build` 真组装出 `0000.jpg` + `0000.txt`、坏名字/坏数据源的报错文本、`plan_only` 不写盘）、
  Studio 可达/不可达两种情况下的工具注册与请求体，以及 `.mcp.json` 与 `docs/mcp.md` 的接线
  （配置指向真模块、文档只提已注册的工具）

## v0.6.0 (2026-10-03)

- **审核 → 裁剪 → 打标 变成硬门禁**（用户反馈「人工审核里为什么直接就确认开始打标了，
  得等裁剪完毕之后才可以打标」）：审核页的「**确认，开始打标**」在裁剪步完成之前不可点，
  审核栏新增「**✂ 去裁剪**」入口和「裁剪未完成 / 裁剪已完成 ✓」状态徽标；
  裁剪页原来的「返回人工审核确认」改为「**✂ 裁剪完成，返回审核**」——点它才表示本批过完裁剪
- **服务端同样拦截**（前端禁用只是提示，规则由服务端保证）：`POST /api/jobs/{id}/review` 的
  `approve` 在没有裁剪标记时返回 400（可读中文提示），`refetch` / 暂存 / 放弃不受影响；
  新增 `POST /api/jobs/{id}/crop-done`（仅审核阶段、幂等）把标记落在 `Job.crop_done` 上
- **每批新图重新上锁**：补抓替换/重抓产生的新一批图会清掉标记，要求重新过一遍裁剪；
  同一批内暂存、刷新、服务重启恢复都会**保留**标记（随 `job.json` 落盘）
- **「跳过」仍然有效**：标记的含义是「这一轮我看过了」，不要求逐张都裁；
  本批没有可裁的图（例如只剩未截帧的视频）时裁剪页保留「裁剪完成」按钮，门禁不会把人锁死
- 测试：新增 `tests/test_crop_gate.py`（approve 前必须标记、标记后解锁并跑完流水线、
  refetch 新一批重新上锁、暂存与重启恢复保留标记、非审核阶段拒绝、重复标记幂等），
  现有测试统一走「先标记再 approve」的辅助函数——全套 **198 passed**

## v0.5.5 (2026-10-02)

- **审核阶段新增「暂存，稍后处理」**（用户反馈：只想先采集一轮时，退出当前任务必须点「放弃任务」，
  像是把抓取结果丢了）：暂存保留本次抓取的全部结果与审核进度（预设、轮次、已删除清单、裁剪），
  **采集表单立刻解锁**去跑下一轮；画廊卡片显示「**已暂存 · 待审核**」+「继续审核」，
  点一下回到上次的审核现场（`dormant` + `skip_fetch` 恢复路径），确认后照常进入打标/组装
- 服务端：`POST /api/jobs/{id}/park`（仅审核阶段可暂存；置 `parked` 并唤醒 gate 线程，
  **不触碰任何文件**，线程从新分支干净退出、状态仍是 `review` 且 `dormant=True`）；
  `parked` 随 `job.json` 持久化，`load_orphans` 重启后还原；`/api/jobs` 与画廊卡片都带该字段；
  同名任务冲突的报错区分「已暂存」（提示去画廊继续或先丢弃）
- **前端按钮解锁**（按用户选择，不自动暂存）：暂存后关掉该任务的 WebSocket、清空当前任务、
  `setFormDisabled(false)`、面板回到空状态并回到采集页；启动自动接线与 `adoptReviewJob` 都
  **跳过已暂存任务**（不再自动把你拽回审核页、不计入导航徽标）；画廊卡片按钮改为按名字定位自己的
  任务（多任务并存时不靠"最新一个"猜）；审核页空状态会提示去画廊继续已暂存的采集
- **顺手修掉两个让「结果像丢了」的既有缺陷**：
  1. 给 `dormant`（暂存/重启恢复）任务提交审核决定只 set 事件、没有线程消费，下次恢复会被**陈旧
     决定**直接放行——现在提交前会重新武装线程，让活着的 gate 消费这次决定（有回归测试）
  2. `list_datasets` 的 `covered` 把**非活跃 job 也计入**，放弃/出错的原始目录在进程存活期间被画廊
     隐藏（要重启才出现）——现在只覆盖活跃 job，「已放弃 · 可恢复」卡片立刻可见
- 「放弃任务」的确认文案改为说明原图会保留、可在画廊「恢复组装」（不再让人以为丢了）
- 测试：新增 `tests/test_park.py`（守卫、暂存不动文件且状态落盘、恢复后 approve 走完流程、
  dormant 决定被消费、重启还原 parked、放弃后画廊立即可见、同名占用但其他名字可开新采集）——
  全套 **190 passed**

## v0.5.4 (2026-10-02)

- **前端排版修复**（用户反馈「很多地方排版存在错行」）：逐页审查（采集/审核/裁剪/打标/放大/画廊
  列表/数据集详情，外加裁剪与标注弹窗）后确认并修掉 5 处真实缺陷
- **「前往审核」按钮内部折成两行**（末行只剩一个「核」字）：按钮基类加 `white-space: nowrap`，
  按钮不再被挤断；`#review-cta` 允许换行、换行时按钮靠右，不再出现半个字的残行
- **数据源 chip 第二行只剩一个孤儿**（4+1）：chip 标签去掉 `· key/Chrome` 后缀（改为五个纯名，
  一行放得下）、`white-space: nowrap` 保证 chip 内部不断行；key / 本机 Chrome 免 key 的说明
  移到「数据源」字段的提示行里（信息不丢，只是不再挤占 chip）
- **弹窗与裁剪页的提示文字被源码缩进污染**：`pre-wrap` 的段落里源码换了行还带缩进，于是渲染出
  「半句换行 + 前导空格」（crop / frame 两个弹窗）与「。 保存」这类多余空格（裁剪页）——
  三处文本合并成单行
- **「审核通过后自动等比放大」的复选框跑到文字上方**：两条原因叠加——裸的 `input, select`
  规则把复选框也拉伸成 573px 宽（勾选框被画在巨框中央），且 `.form-grid label` 的
  `flex-direction: column` 特异性压过 `.check-inline`。补 `input[type="checkbox"]` 基线
  （宽 auto、去边框内边距、accent-color 跟随主题）并把选择器提权为 `label.check-inline`
- **阶段页顶栏控件换行后靠左悬空**：`.review-bar-right` 加 `margin-left: auto`（换行时右对齐）、
  计数/状态文本 `nowrap`（长文件名不再从中间断开）
- **静态资源带版本查询串**（`/style.css?v=`、`/dialog.js?v=`、`/app.js?v=`）：此前浏览器会一直
  拿缓存里的旧 CSS/JS，改完前端刷新页面看不到变化（本次排查时就撞上）——同步测试
  `test_page_and_backend_versions_stay_in_sync` 现在同时校验这三个 URL 与 `APP_VERSION` 一致
- 有意保留：画廊卡片 caption 的单行省略号（预览设计）；裁剪框手柄在图像边缘被裁掉 7px
  （纯装饰，改它要动裁剪几何，收益不足）
- 测试：全套 **182 passed**（含版本/资源 URL 同步断言）

## v0.5.1 (2026-10-02)

- **`gelbooru` / `rule34xxx` 也有了免 key 路线：走 Chrome 中继**（与 google 的 chrome 后端同一机制，
  界面 chip 改为「key/Chrome」）。两站的 JSON API 要账号，但在真实浏览器里打开网页是匿名可用的；
  中继读列表页拿帖子链接，再**逐帖导航**进帖子页读原图链接、分级（Rating: → g/s/q/e，
  分级过滤照常生效）和标签（每帖约 3–4 秒，日志实时显示进度，窗口结束后自动关闭）
- **踩过的坑都在这**：列表页只有缩略图和帖子链接，原图在帖子页；rule34.xxx 的**页面内 fetch()
  第二个请求起就被 Cloudflare 验证码拦**（真实导航放行，已实测）——所以逐帖导航而不是批量 fetch；
  `#image` 元素在大图时给的是 850px **sample**，先取「Original image」的 `/images/` 锚点才拿到原图
  （实测 gelbooru 2048x1536 / 3508x2480，rule34 1344x2016 原图 + mp4 视频）；gelbooru 的图片 CDN
  **拒绝无 Referer 的热链**（直连下到的是 HTML 页）——下载时带站点 Referer，
  `WEB_REFERERS` 因此扩展到 gelbooru 家族
- 中继改为 **Python 逐步编排**（一次 osascript 开/导航/读一页，JSON 全在 Python 侧解析）：
  逐页翻页（pid += 42）、重复页自动停、CAPTCHA 页跳过（全部被拦时报「先在 Chrome 里过一次
  验证码」）、窗口按 tab URL 前缀复用（并发源不冲突）、finally 里必关窗
- 共享中继抽成 `ldp/sources/chrome.py`（google.py 同步瘦身）；测试 conftest 加全局
  `no_chrome_relay` 开关（默认全禁，防任何测试误开真实浏览器），中继测试显式重开
- `rule34world` 站点不可用（API 404，中继也取不到结果），README 改为如实说明
- 测试：新增 `tests/test_gelbooru_relay.py`（编排顺序/翻页推进/Post 形状/标签清洗/重复页停止/
  CAPTCHA 跳过与报错/视频帖/失败关窗），全套 **181 passed**

## v0.5.0 (2026-10-02)

- **新增 `google` 图片搜索源**（界面 chip「Google · key/Chrome」）：Google 已不向浏览器以外的
  客户端提供图片搜索——`google.com/search?tbm=isch` 对普通 HTTP 客户端只返回零结果的 JS 空壳
  （`udm=2`、`gbv=1`、旧 `images/async` XHR 实测同样如此），而用 DevTools 驱动的浏览器
  （无头**或有头**，连拿用户自己 Chrome profile 的副本、有头窗口跑也是一样）一律被送进
  `/sorry` 机器人验证页（`navigator.webdriver` 就是破绽）。于是做了三条路线，按「有什么用什么」自动选：
  **`customsearch`**（API key + CX，走 Google 官方 Custom Search JSON API；**官方已停止对新用户
  开放、2027-01-01 下线**，只有存量 Programmable Search 引擎可用，单查询最多 100 个结果）、
  **`serper`**（只需一个 key，走 serper.dev 的 Google 图片代理——现在还能申请到 key 的路线）
  与 **`chrome`**（macOS 上无 key 时的兜底：**借用用户自己的 Chrome**——AppleScript 开窗口、
  读结果、必要时翻页、关窗口；带真实 profile、无 CDP 指纹，因此不会被判定为机器人，
  只需在 Chrome 菜单「视图 > 开发者 > 允许 Apple 事件中的 JavaScript」开一次开关）
- 凭据取 `GOOGLE_API_KEY` + `GOOGLE_CX` 或 `SERPER_API_KEY` 环境变量，CLI 另有
  `--api-key` / `--cx`；CX 在 → 官方 API，只有 key → Serper，都没有 → 本机 Chrome（macOS），
  全都没有则报错并说明要设哪个变量
- **`chrome` 后端的提取方式（这一版踩过的坑都在这）**：Google 现在的图片结果页
  **几乎不再用 `/imgres?imgurl=` 锚点**（实测一页 652 张 `<img>`、504 个 `<a>`，只有 3 个带
  `imgurl=`；旧的按锚点提取因此只捞到 1 张图），原图 URL 改藏在页面内联的**结果数据**里，
  形如 `["https://…/x.png",1024,768]`（JSON 转义 `\u0026`），所以提取器改为扫这段载荷
  （扩展名判定放在反转义之后，顺带把原图宽高一起带回来），锚点只作兜底；**滚动无用**
  （它只渲染缩略图、不产生新载荷，实测滚 4 次载荷仍是 86 条），加深靠跟页面自己的
  **「更多结果」链接**（手拼 `&start=` 会被回一个空结果页；hook XHR 也拿不到——加载器在
  注入前就绑好了引用）。一次查询实测产出 **86–173 个原图候选**（随 Google 每次下发的载荷浮动），
  limit=100 时 9.3 秒取满；载荷可能还在填充，所以首页读两次取更长的那个，且至少尝试翻一页
- **已实测**：CSE 与 Serper 的请求形状用假 key 对真实服务跑通（分别返回 `400 API key not valid` /
  `403 Unauthorized`）；`chrome` 后端由用户开好开关后真实抓取跑通——CLI 端到端 `--limit 25`
  落地 **18 张**（尺寸最大 2926x4096，跳过 5 张小图与 2 个防盗链 403），窗口每次用完自动关闭
  （实测窗口数 1 → 1）；提取器另有 node 回归测试（按真实载荷形状：转义 URL、重复项、
  gstatic 缩略图、非图片链接、`/imgres` 锚点兜底）
- **`post_id` 用图片 URL 的 sha1 前缀，不用位置序号**：Google 不提供帖子 id，而 bing 那种
  「第 N 个结果」会在结果重排后漂移，让 `meta.jsonl` 的断点续抓误判（漏抓新图、或把旧图当新图
  重下一遍）；URL 不会漂移；翻页取回的多批候选也让「补抓替换」能真正拿到新图（同一查询重跑
  只会返回同一批，去重后本来是空的）
- **web 搜索源的共同处理集中到一张表**：`WEB_KEYWORD_SOURCES` / `WEB_REFERERS`——bing 与 google
  统一剔除 `rating:` 等 booru 元标签、下划线转空格，下载图片时带上与浏览器一致的 Referer
  （原先两处硬编码 `"bing"` 字符串）
- `Http` 支持 POST（`post`/`post_json`），且 **4xx（429 除外）不再重试**：坏 key、无权限、
  配额用尽不会自愈，重试纯属浪费，且响应体现在会带进错误消息（配额/密钥类问题一眼可读）；
  5xx 与 429 仍按原样重试
- `server.py` 的 `create_job` 原本内联了一份 `VALID_SOURCES` 副本，改为复用同一常量
- 测试：新增 `tests/test_google_source.py`（三后端解析/分页/去重/凭据与后端选择/端到端 fetch/
  Chrome 中继的报错映射与行解析/node 跑真实载荷形状的提取器回归）与
  `tests/test_sources_registry.py`（注册表 ⊆ `/api/jobs` 白名单、界面 chip ↔ 后端源一致性，
  防「加了源忘了接线」）—— 全套 **171 passed**

## v0.4.5 (2026-09-25)

- **搜索标签/关键词不再写入 caption**（用户规则：`不要把搜索标签和关键词加入caption`）：
  `.txt` 统一为「**触发词 + 打标描述**」——搜索关键词是用来*找图*的查询词，不是对画面的
  描述，混进 caption 会把触发词训练成噪声；需要标签风格的数据集请用「打标模式 = Booru 标签」
  （由打标模型生成标签描述）。抓回的 booru 标签仍记录在 `items.json` 作溯源标签
  （画廊标注面板的标签芯片），但**永不进入 .txt**
- 由此移除已无意义的 `with_tags` 开关（`JobConfig`/`RebuildBody`/`build_dataset`/
  `append_to_dataset`/CLI `--no-tags`）；旧数据集记录的 `cfg.with_tags` 读取时自动忽略。
  组装 / 补抓 / 编辑保存 / 恢复组装 / 重建 五条路径的 .txt 组成一致（v0.4.4 的触发词去重
  随之不再是必需项，仍保持触发词只写一次）
- **已生成的数据集在画廊「重建」（或逐张保存标注）即可让 .txt 换成新格式**，再「导出 .zip」
- 回归测试：caption 不含搜索标签、items.json 保留溯源标签（垃圾标签过滤不变）、
  编辑/重建路径一致、`compose_txt` 单元 —— 全套 **144 passed**

## v0.4.4 (2026-09-25)

- **修复 `.txt` 开头触发词重复两遍**（导出 .zip 后暴露）：搜索关键词通常就是触发词本身
  （如触发词 `hatsune miku`、抓回的标签里也有 `hatsune_miku`），而组装/补抓/编辑保存三处
  拼接都是「触发词 + 标签列表 + 描述」直接相连，于是开头写成 `hatsune miku, hatsune miku, …`。
  新增 `ldp.build.compose_parts()`：触发词只写一次，标签里与触发词同词的项自动跳过
  （大小写与下划线/空格不敏感），标签之间也去重；三处拼接（`build_dataset` /
  `append_to_dataset` / `_compose_txt`）统一走它。
  **已导出的数据集在画廊「重建」（或保存一次标注）即可修复 txt 后重新导出**
- 回归测试：触发词==标签时 txt 只出现一次、`Hatsune_Miku`/`hatsune miku` 变体归一去重、
  编辑保存路径同样不重复 —— 全套 **146 passed**

## v0.4.3 (2026-09-25)

- **新增「导出 .zip」**：数据集详情页「生成训练包」旁新增导出按钮，
  `GET /api/datasets/{name}/export` 把**已组装的 jpg + txt 成对文件**打包下载
  （可直接作为 kohya 的 `image_dir` 使用）；清单类文件（items.json /
  dataset_info.json / train_network.toml）不入包——其中的路径是本机绝对路径，
  出包即失效；未组装的采集明确报「尚未组装」（先「重建」），空数据集拒绝导出
- **澄清「生成训练包」的语义**（此前易误解为"打包图片"）：它是**训练配置生成器**，
  产出 kohya `train_network.toml`（含 `enable_bucket` 全部桶参数）+ 训练前自检
  `preflight.md/json`，**不含图片**；jpg + txt 成对文件由「组装数据集/重建」产出，
  需要打包带走用新的「导出 .zip」。README / 界面提示同步改写
- 回归测试：导出内容为成对 jpg/txt（与磁盘字节一致）、未组装/空数据集拒绝、
  路径穿越防护 —— 全套 **142 passed**

## v0.4.2 (2026-09-25)

- **路由列表补齐「打标」并按流水线排序**（此前导航是「裁剪 → 放大」，缺打标一步、顺序误导）：
  新增「打标」路由页（`#/caption`，**排在裁剪与放大之间**），顶部导航为
  采集 / 人工审核 / 裁剪 / 打标 / 放大 / 数据集画廊，顺序即流水线。页面提供数据集下拉
  （显示已打标 N/M）、打标模式（默认沿用数据集记录）、「开始打标」默认只补未打标 /
  「全部重跑」覆盖已有描述、实时进度日志；与「放大」页共用一套阶段日志与状态轮询器
- **等比放大接入流水线**（此前只能手动在数据集页/「放大」页单独触发，与自动流水线无关）：
  采集表单新增「审核通过后自动等比放大」开关（`JobConfig.upscale`，选择随控件持久化），
  开启的任务在审核通过 → 几何整理 → 打标之后、组装之前自动跑 SeedVR2/ComfyUI 放大步，
  放大图落 `raw/<n>/_hr/` 并在组装时自动优先选用；运行进度步骤条出现「等比放大」环节
  （按任务动态显隐，进度区间 caption 0.3–0.7 / upscale 0.7–0.9 / build 0.9–1.0 单调推进）。
  **该步骤是尽力而为**：未选训练底座（不知道目标分辨率）或 ComfyUI 不可达时只记日志说明原因、
  流水线继续组装（审核成果不丢），稍后可在「放大」页补跑再「重建」；
  topup 只放大本轮新增图，recover/补抓沿用记录的开关
- **放大的输入改为几何整理后的像素**：`plan_upscale`/`upscale_dir` 以 `_norm/<同名>` 优先
  为输入（没有才用原始图，`_hr` 永不作为输入），manifest 记录 `src_variant`/`src_size`——
  否则组装优先 `_hr` 会把几何整理（去边框/限长边）的成果丢掉
- **几何整理重做自动失效旧放大图**：`normalize_one` 重写 `_norm/<同名>` 时删除对应 `_hr/<同名>`
  （记 `dropped_hr`），避免组装用上旧像素派生的放大图
- **裁剪确认语义修正**：允许「裁剪框 = 整张图」的保存确认（此前报「无需裁剪」导致无法确认
  进入下一张，1:1 图上必现）；裁剪工作台顶栏改为「跳过 / 下一张 →」（亦可用键盘 ← →）
- 接口：`POST /api/jobs` 接受 `upscale`；`review_needed` 事件与 `GET /api/jobs/{id}/review`
  返回 `upscale`（前端据此显隐步骤条）；`UiSettings` 持久化 `upscale`
- 回归测试：`tests/test_pipeline_upscale.py`（流水线放大步在组装前跑通并选用 `_hr`、
  ComfyUI 不可达/未选预设时记日志跳过且任务照常完成、普通任务不受影响、`_norm` 优先输入与
  manifest 记录、几何整理失效旧 `_hr`）+ 裁剪整图确认测试修正 —— 全套 **139 passed**

## v0.4.1 (2026-09-25)

- **采集表单解耦「训练底座」**：训练底座不需要在采集阶段就填写，采集表单移除训练底座下拉；
  统一在后续处理步骤（人工审核/裁剪工作台 `#/crop` 的 `crop-preset`/`review-preset` 或数据集页）按需选择与修改
- **导航路由新增「裁剪」处理步（`#/crop`）**：
  顶部导航新增「裁剪」路由页，提供独立整页裁剪工作台（大图裁剪区、四角缩放/拖动、比例锁、进桶估算、
  「保存裁剪」与「保存并下一张」连裁、「恢复原图」），底部胶卷缩略图展示已裁进度并支持键盘 ← → 快速切图；
  原审核页卡片「✂ 裁剪」弹窗与该工作台复用同一套交互引擎
- **导航路由新增「放大」处理步（`#/upscale`）**：
  顶部导航新增「放大」路由页，整合 ComfyUI 连接状态检测、数据集选择（自动感知该数据集记录的训练底座并支持覆盖）、
  等比放大任务触发与实时进度日志流，画廊详情工具栏提供一键跳转；画廊工具栏精简，不再堆叠 ComfyUI 地址与状态
- **明细接口补充预设字段**：`GET /api/datasets/{name}` 返回已记录的 `preset` 与 `cfg`，便于放大页与前端各处理步回显
- 回归测试：新增明细接口预设回显测试，前端语法校验与全套 132 个测试全部通过

## v0.4.0 (2026-09-25)

- **审核阶段新增「✂ 裁剪」桶裁剪入口**（此前审核完直接进打标，没有任何裁剪环节）：
  图片卡片点「✂ 裁剪」打开裁剪弹窗——拖拽裁剪框、四角缩放，比例可锁 1:1 / 4:5 / 5:4 /
  3:4 / 4:3 / 2:3 / 3:2 / 9:16 / 16:9（默认取最接近图片的比例），实时显示
  「裁剪后 WxH · 进桶约 WxH · 训练时预计再裁 x%」（镜像 `ldp.trainpack.bucket_fit` 的估算，
  保存时以服务端为准）。保存后**原图就地裁剪**——打标描述的就是训练看到的像素，kohya
  进桶时不会再中心裁掉主体——预裁原图备份在 `raw/<n>/_original/<同名>`，弹窗里可
  **「恢复原图」**；每次裁剪记 `raw/<n>/crops.json`（框、前后尺寸），审核列表显示
  「已裁剪」与裁剪后尺寸
- **裁剪自动失效衍生图**：裁剪会删掉由旧像素派生的 `_norm/` 与 `_hr/` 副本
  （`dropped_variants` 记进日志），几何整理/放大随后按新像素重新派生，绝不复用旧画面
- **训练底座预设在审核阶段可改**（此前任务一开就被 `setFormDisabled` 锁死在采集表单里，
  审核期间没有任何修改入口）：审核页操作栏新增「训练底座」下拉，`POST /api/jobs/{id}/preset`
  即时改（含 recover 类任务，落 `job.params.preset`）；它决定裁剪弹窗的进桶预估、打标前的
  几何整理和生成的 kohya 配置，未知预设 400、`""` = 不启用
- **recover / topup 流程贯通预设**：恢复组装的任务在打标前也做几何整理并在
  `dataset_info.json` 顶层记 `preset`（沿用 v0.3.9「不伪造半截 cfg」的约定）+ 生成训练包；
  补抓任务只对新增图做几何整理（老图的打标不变），并把审核门改过的预设同步进
  记录的采集配置 `cfg.preset`
- 接口：`POST/DELETE /api/jobs/{id}/review/{file}/crop`（比例框裁剪 / 恢复原图，
  含路径穿越、视频、非审核态防护）、`POST /api/jobs/{id}/preset`；审核列表返回
  `preset` 与每张图的 `cropped`/`src_size`
- 回归测试：`tests/test_crop.py`（裁剪落盘与备份、`crops.json`、`_norm`/`_hr` 失效、
  恢复原图、非法框/越界路径/视频/非审核态、裁剪像素进打标与组装、预设在审核门修改后
  流入 normalize+trainpack+dataset_info）；另加页面/服务端版本同步断言 —— 共 **131 passed**
- 文案修正：审核页提示去掉已废弃的「单击图片切换采用/排除」，改为实际操作
  （🔍 放大 / ✕ 删除 / ✂ 裁剪 / 视频 ✂ 截帧）；README 移除过时的「`GET /api/presets` 已移除」
- **启动方式收敛为 uvicorn 单入口，不再使用 launchd 托管**：`com.lora-dataset-studio` 服务
  已从 launchd 注销、`~/Library/LaunchAgents` 下的 plist 移到 `docs/com.lora-dataset-studio.plist`
  （仅作可选常驻配置留存，不再随登录自启）。此前「`killport 8000` 提示 freed、手动 uvicorn 仍
  address already in use」的根因就是该服务 `KeepAlive=true`——杀掉即被毫秒级重新拉起抢回端口；
  现在杀掉旧进程后直接 `.venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8000`
  即可（曾注册过 launchd 的机器先 `launchctl bootout gui/$(id -u)/com.lora-dataset-studio`）。
  README「启动 / 故障排查」同步改写

## v0.3.9 (2026-09-25)

- **补齐阶段①/④的元数据回写**：`build` 现在把**实际入集文件的像素尺寸**写进 `items.json`
  （`width`/`height`）。几何整理/放大之后 `meta.jsonl` 里仍是抓取时的原始尺寸，清单此前描述的是
  旧值；`normalize.json` 与 `_hr/manifest.json` 继续记录每次变换的前后尺寸
- **不再伪造半截的采集配置**：放大阶段原来用 `info.setdefault("cfg", {})["preset"] = …` 记录预设，
  对一个没有采集配置的数据集就会写出 `cfg = {"preset": …}`，之后补抓时 `JobConfig` 校验必然失败
  （提示「原始采集配置已失效」）。现在只有存在原始采集配置时才写进 `cfg.preset`，否则写顶层
  `preset`；normalize / pack / upscale 三个阶段统一用 `_recorded_preset()` 读取
- 回归测试：入集尺寸取自衍生图、无采集配置时预设写顶层且不产生 `cfg`、pack 阶段能读到顶层预设
  —— 共 **118 passed**

## v0.3.8 (2026-09-25)

- **修复「采集还没组装成数据集时点删除 → 404」**：画廊卡片原来只按 live/orphan 分两种按钮，
  一个**有任务但还没组装**的采集（抓取完成停在审核、或服务重启后恢复的任务）被当成数据集卡片，
  给了「重建 / 删除数据集」——但 `data/dataset/<name>` 并不存在，两个按钮都只能拿到 404
  （实际点到的就是 `DELETE /api/datasets/run_mugr8v2g?raw=1` → `{"error":"not found"}`）。
  现在后端给每张卡片返回 `built`（磁盘上是否真有数据集），界面据此分三类：
  已组装 → 打开 / 重建 / 删除数据集；有任务未组装 → 打开 / **前往审核** / **丢弃采集**；
  孤儿采集 → 打开 / 恢复组装 / 丢弃采集。该名称只有原始采集时，`DELETE /api/datasets/{name}`
  返回可读提示（「请用『丢弃采集』」）而不是裸 404
- **修复：取消「重启恢复的任务」不生效**。这类 dormant 任务没有线程在审核门等待，`cancel` 只设了
  标志位，状态永远停在 `review` → 之后所有删除/丢弃都被「该采集有进行中的任务」挡成 400。
  现在 `cancel` 直接落状态（含保存与日志），运行中的任务取消也不再和随后的删除抢时序
- 数据集页的「未组装」视图新增**丢弃采集**按钮（此前那个页面除了「打开」没有任何删除入口）
- 回归测试：卡片 `built` 标志、只有原始采集时的 404 文案、dormant 任务取消后立即可丢弃、
  取消写入日志与状态 —— 共 **115 passed**

## v0.3.7 (2026-09-25)

- **修复「删除 / 丢弃点了没反应」**——三个问题叠在一起：
  1. 破坏性操作依赖 `window.confirm/alert/prompt`。浏览器可以把后续对话框静默屏蔽
     （Firefox/Zen 的「阻止此页面创建更多对话框」），被屏蔽的 `confirm()` 直接返回 false，
     于是整个动作提前 return：**既没有弹框，也没有任何提示**。现在全部改为**页内对话框**
     （新增 `web/dialog.js` + `#dlg`，支持复选框和文本输入），在页面里渲染、不可能被屏蔽；
     失败信息也显示在页内，不再依赖 `alert`。删除数据集从"两次串行 confirm"合并成
     **一个对话框**（见下）
  2. 删除数据集原来只删 `data/dataset/<name>`，抓取目录 `data/raw/<name>` 还在——画廊立刻
     用同名渲染一张「未登记 · 可恢复」卡片，看起来就像没删掉。现在对话框里带一个默认勾选的
     「同时删除原始采集记录 `data/raw/<name>`（已抓取的图片，不可恢复）」；
     接口 `DELETE /api/datasets/{name}?raw=1` 支持一并删除（**只删规范路径，绝不碰
     `dataset_info.json.from` 指向的外部目录**）
  3. 数据集/采集有进行中任务时接口返回 400，界面上没有任何出路。现在对话框会说明任务所处阶段：
     停在**审核阶段**的任务提供「放弃任务并删除 / 丢弃」（先 cancel 再删）；**正在运行**的任务
     明确告知无法中途放弃、请等它结束。删除成功但保留原始采集时也会说明该卡片仍在画廊
- 处理函数接线改为容错（`on(id, fn)` / `setHandler`：元素不存在就跳过），并把破坏性操作的接线
  排在新增控件之前——任何一个控件缺失（例如新旧静态文件被缓存错配）不会再让后面的按钮全部失效
- `GET /api/datasets` 列表卡片与 `GET /api/datasets/{name}` 明细都返回 `has_raw`，界面据此决定
  要不要把「同时删除原始采集」这一点摆出来
- **版本号提升到 0.3.7**：这一轮 `server.py` 有改动，不涨版本号则「服务端落后」横幅不会出现。
  实际就踩到了这一点：8000 端口被一个手工启动的旧进程占着，launchd 服务一直 bind 失败
  crash-loop，页面连的是旧代码；README 故障排查已补上排查方法
- 回归测试：`TestDeleteDatasetRegression`（纯删保留原始记录 / `?raw=1` 彻底清空画廊 /
  `has_raw` 标志 / 绝不动外部目录 / 404）、`TestDatasetDeleteGuards`（任务在跑时 400，
  取消后可删）——共 **111 passed**

## v0.3.6 (2026-09-25)

- **等比放大阶段（外部 SeedVR2 / ComfyUI）**：studio 不加载任何扩散权重，只驱动一台
  ComfyUI（本机或 GPU 机器）——`POST /upload/image` → `POST /prompt`（API 格式工作流：
  LoadImage → `SeedVR2LoadDiTModel`/`SeedVR2LoadVAEModel` → `SeedVR2VideoUpscaler`
  （`resolution` = 目标短边、`batch_size=1`）→ **`SaveImage`**，刻意不用 `PreviewImage`，
  否则产物只进 ComfyUI 临时缓存）→ `GET /history/{id}` 轮询 → `GET /view` 取图，
  再按源格式回写（jpg/webp 重新编码，png 原样）到 `raw/<任务>/_hr/<同名文件>`，并记
  `_hr/manifest.json`（模型、目标短边、耗时、prompt_id、单张错误）
- **按预设分档门控**：只有短边 < 训练分辨率的图才排队，目标短边取预设的
  `upscale_short_edge`（SD1.5 768 / SDXL 1280 / Flux 1536）；**原图永不覆盖**，已有
  `_hr` 的图跳过（`force` 才重做），单张失败只记错不影响其它图，可断点续跑
- **入口**：`ldp upscale`（`--plan-only` 只列清单）、`POST /api/datasets/{n}/stages/upscale`
  （任务型，WS 逐张推送进度）、`GET /api/comfyui/status`（可达性 + 设备显存）、数据集页
  「等比放大」按钮 + ComfyUI 地址输入（随 UI 设置持久化）；组装仍按 `_hr` > `_norm` >
  源文件 取像素，完成后提示「重建后生效」
- 测试：新增 `tests/test_upscale.py`，用本地 stub ComfyUI 覆盖上传/排队/轮询/取图全链路、
  门控、幂等与 `force`、失败隔离、不可达报错（共 104 passed）
- **修复「删除数据集」看起来没生效**：`DELETE /api/datasets/{name}` 只删 `data/dataset/<name>`，
  而抓取目录 `data/raw/<name>` 还在——画廊随即用同一名字渲染成一张「未登记 · 可恢复」卡片，
  看上去就像删除失败。现在接口支持 `?raw=1` 一并删除原始采集记录（**只删规范路径
  `data/raw/<name>`，绝不碰 `dataset_info.json.from` 指向的外部目录**），数据集页删除时
  弹第二个确认问「是否同时删除原始采集记录」：确定 = 连图一起删（不可恢复），取消 = 只删
  数据集、保留原始采集（仍是「未登记」卡片，可「恢复组装」或「丢弃」）。另外数据集有进行中
  任务时删除会被拒绝（400，提示先结束或放弃任务），`GET /api/datasets/{name}` 新增
  `has_raw` 供界面判断是否需要问第二个确认
- 回归测试：`TestDeleteDatasetRegression`（纯删保留原始记录 / `?raw=1` 后画廊里彻底消失 /
  `has_raw` 标志 / 绝不动外部目录 / 404）与 `TestDatasetDeleteGuards`（有任务在跑时 400，
  任务取消后可删）——共 **110 passed**

## v0.3.5 (2026-09-25)

- **训练底座预设（可选）**：采集表单新增「训练底座」下拉——`SD 1.5`(512 / 桶 256–1024)、
  `SDXL·Illustrious`(1024 / 桶 512–1536)、`Flux·Qwen-Image`(1024 / 桶 512–2048，VAE 16 对齐)，
  选「不启用」保持旧行为（只出图 + `.txt`）。预设决定 kohya 的 `resolution` /
  `min|max_bucket_reso` / `bucket_reso_steps`，以及等比放大的目标短边；随 UI 设置持久化，
  后端拒绝未知预设（`GET /api/presets`）
- **几何整理阶段（桶化准备）**：`ldp normalize`、`POST /api/datasets/{n}/stages/normalize`、
  数据集页「几何整理」。去均匀边框（四角同色才算边框；不透明图最多裁 40%、透明边最多 90% 作
  保险）、长边限制到 `max_bucket_reso`、透明合成白底，**永不放大**；产物写
  `raw/<任务>/_norm/`，决策写 `normalize.json`，幂等（已有派生图直接复用，`force` 才重做）；
  选了预设的任务会在打标之前自动执行这一步
- **训练包 + 训练前自检**：`ldp pack`、`POST /api/datasets/{n}/stages/pack`、数据集页
  「生成训练包」，产出 `train_network.toml`（`enable_bucket`/`bucket_no_upscale`/
  `min|max_bucket_reso`/`bucket_reso_steps`/`num_repeats`/`batch_size`/`shuffle_caption`/
  `keep_tokens`/`caption_tag_dropout_rate`，镜像 kohya `docs/config_README-en.md` 的键位）与
  `preflight.json`/`preflight.md`（尺寸分布、桶内裁剪估计、caption 覆盖率、触发词首位率、
  md5 重复、打不开的文件、标签长尾；结论 `ok`/`warn`/`fail`）
- **组装自动选用衍生素材**：`build` 按 `_hr`（放大）> `_norm`（几何整理）> 源文件 取像素，
  `items.json` 记录 `variant`，`src` 始终保留原始文件名（补抓/重建不会错位），
  `dataset_info.json` 增加素材版本计数
- 方案文档 `docs/dataset-pipeline-plan.md`：阶段图、每步验收线、SeedVR2 放大 worker 的
  任务清单（studio 直连 ComfyUI，待确认地址）

## v0.3.4 (2026-09-25)

- **审核卡片的「✕」点了就删**：原先只是把卡片标成红色（排除态），要等「排除并补抓」
  才真正移走——现在新增 `DELETE /api/jobs/{id}/review/{file}`，点 ✕ 立刻把该媒体移入
  `<raw>/_rejected/` 并从网格消失，不留红色/灰化状态（卡片上的红色蒙层、边框、灰度
  和 ✕ 按钮的红色 hover 一并去掉），计数行显示「共 N 张 · 已删除 M 张」；
  误删仍可在磁盘 `_rejected/` 找回。删除数记在任务的 `deleted` 上（随 job.json 落盘），
  「补抓替换」（按钮由「排除并补抓」改名）按删除数量精确补回，刷新/重开页面也不会复活
- **审核页视频卡片不再加载不出来**：网格原先给每个视频开一个
  `<video preload="metadata">`，一次 22 个视频 / 467MB 抢浏览器每主机约 6 条连接，
  大多数视频永远拿不到数据（Firefox 最严格，表现为「视频播放不了」）——改为服务端
  ffmpeg 抓一帧存成封面 `GET /api/jobs/{id}/review/{file}/thumb`（缓存在
  `<raw>/.thumbs/`，无 ffmpeg 时降级为占位卡片），真正的视频只在截帧面板按需加载
- **WebSocket 不再反复重连**：落在 `#/review` 时同一个任务会被宣告两次，第二次
  `connectJob` 拆掉刚建的 socket，被丢弃的 socket 随后每 3 秒触发一次重连——Firefox
  报「无法建立到 ws://… 的连接 / 加载页面时连接中断」即出于此。现在同一任务已在连接
  中就不再重连，只有当前 socket 能触发重连，服务端重启期间的重试不会提前放弃；关闭
  截帧面板时 Firefox 的媒体中止异常也不再刷控制台
- **后端进程落后于前端时会有可见提示**：静态文件每次从磁盘读取（总是最新），但
  Python 进程必须重启才会加载新路由——`/api/version` 与页面版本不一致时顶部横幅提示
  「服务端版本落后，请重启服务端后刷新本页」（0.3.3 的两个修复没有提升版本号，导致
  旧进程静默 404 掉 `/thumb`，视频卡片只剩空白）
- **launchd 服务补 `PATH`**：plist 没有 `EnvironmentVariables`，launchd 启动的进程
  看不到 `/opt/homebrew/bin/ffmpeg`——新视频既不会做 `+faststart` 重排（moov 在文件
  尾部时 Firefox 必须下完整个文件才能播放），也生不出封面；现在显式传入 PATH

## v0.3.3 (2026-09-24)

- **视频帖支持（截帧入集）**：抓取阶段接受 webm/mp4/mov/m4v（danbooru 等图源的动画帖
  不再被扩展名过滤直接丢弃；修复 `Post.ext` 把未知扩展名一律改写为 jpg 的问题）——
  - 视频免图片校验/尺寸检查/dhash，md5 去重照常；meta 标记 `media: video`
  - 审核网格内嵌可播放的视频卡片：「✂ 截帧」打开截帧面板，拖动进度条点「截取此帧」
    （浏览器 canvas 抓帧，无需 ffmpeg），可截多张；完成后截出的帧作为普通图片进入
    审核，视频本体自动移入 `_rejected/`
  - 不截帧的视频在确认审核时自动移入 `_rejected/`（有日志提示）
  - 截出的帧走正常打标/组装流程；新增 `POST /api/jobs/{id}/review/{file}/frames`
  - `Deduper.is_duplicate` 兼容空 dhash（视频仅按 md5 去重）
- **视频播放修复**：danbooru 视频常见「moov atom 在文件尾部」的封装，浏览器必须
  下载完整个文件才能播放（截帧面板一直转圈、时长 0:00）——抓取保存后自动用
  ffmpeg `-c copy -movflags +faststart` 无损重排（秒级，无 ffmpeg 时跳过）；
  截帧面板播放器改为固定高度居中容器（不再撑爆弹窗），并显示加载状态/时长/分辨率、
  加载失败有明确提示
- **WS 断线自愈**：服务重启会重新签发任务 id，旧页面的 WebSocket 从此连不上且无法
  自行恢复——现在断线后自动按任务名重新解析新 id 并重连（3 秒退避，最多 200 次），
  重连后审核网格自动刷新并唤醒休眠任务，页面无需手动刷新
- **服务进程托管（launchd）**：Web 服务注册为 macOS 用户服务
  `~/Library/LaunchAgents/com.lora-dataset-studio.plist`（端口 8000）——崩溃/误杀
  自动拉起（实测 kill -9 后 4 秒恢复）、开机自启；日志在 /tmp/lds_8000.log，
  卸载：`launchctl bootout gui/$(id -u)/com.lora-dataset-studio` + 删除该 plist

## v0.3.2 (2026-09-24)

- **采集记录持久化**：只要完成抓取，图片集就永久进入画廊记录，服务重启不再丢失——
  - 任务生命周期状态落盘 `data/raw/<任务名>/job.json`（配置/阶段/轮次/审核基线），
    每个阶段节点即时写入
  - 重启时未完成任务自动恢复为「待人工审核（中断恢复）」休眠状态；打开审核页即续上
    （不重抓，直接进审核门），确认后继续打标/组装；有配置的任务可继续补抓
  - 历史无记录采集（旧版本运行、进程被杀）扫描 `data/raw/` 后以「未登记 · 可恢复」
    卡片进画廊：可打开浏览原图、「恢复组装」（审核 → 本地打标 → kohya 组装，
    触发词可选）或「丢弃」删除；新增 `POST /api/datasets/{name}/recover` 与
    `DELETE /api/raw/{name}`
- **抓取产出可见性**：修复「某数据源零产出却毫无提示」的问题——
  - `fetch_done` 事件附带过滤原因分布（分级不符 / 尺寸不足 / 重复 / 下载失败等），
    日志显示如「新增 0，过滤 3（分级不符 3）」
  - 新增 `fetch_sources_summary` 事件：每轮抓取后显示「各源产出：danbooru 0 · bing 2」
  - 审核门消息自带各源产出分布：「抓取完成，N 张待人工审核（bing 2）」
  - 前端补上 `fetch_source_error` 处理，单源失败不再静默（此前只在服务端 stderr 打印）
- 说明：部分角色标签的结果大多为 e/q 分级，在 SFW/SFW+ 过滤下
  几乎必然零产出——这是过滤逻辑的正确行为，现在界面上能直接看到原因
- **修复**：「前往审核」引导条（`#review-cta`）样式未生效——CSS 写成了类选择器而
  元素用的是 id；版本过期横幅按方向区分提示：页面旧于服务端 → 提示刷新页面，
  服务端旧于页面（改完代码未重启进程）→ 提示重启服务端
- **修复**：未登记记录的原始视图里「删除数据集 / 上传图片」按钮未隐藏，点击后对
  不存在的数据集目录发请求必然 404 且前端不检查响应，表现为"删除失败"——原始视图
  现在只显示「恢复组装」，未登记记录的删除走卡片上的「丢弃」；所有删除操作开始
  校验响应并弹窗提示失败原因

## v0.3.1 (2026-09-24)

- **界面重构为三页面**：顶部导航「采集 / 人工审核 / 数据集画廊」+ hash 路由
  （`#/collect`、`#/review`、`#/gallery/{name}`），刷新后停留在当前页面，
  审核暂停中的任务刷新后直接回到审核页
- **人工审核独立整页**：从右栏 430px 小网格改为整页大图网格（缩略图 150→200px 起），
  操作栏（任务名/轮次/采用计数 + 三键）吸顶不随滚动消失；审核就绪时导航出现
  计数徽标、采集页出现「前往审核」引导，不打断当前操作
- **画廊独立整页**：列表与详情都在画廊页内切换（`#/gallery` ⇄ `#/gallery/{name}`），
  卡片与缩略图加大（230→260px / 170→200px 起）
- 运行进度保留在采集页，审核就绪时显示「前往审核」横幅
- **修复**：审核页切换页签后排除勾选丢失——排除状态按「任务+轮次」记忆，
  同轮回访自动恢复，新一轮补抓才重置；提交补抓后离开再回来不再误显示
  「没有待审核任务」，而是提示任务补抓进行中
- **修复**：「排除并补抓」在原始目录图片数不低于目标数时（如复用同名旧任务目录、
  排除文件名失效）会被静默降级为「确认开始打标」，跳过补抓直接打标——现在补抓
  动作始终被尊重：替换数 = max(目标缺口, 实际排除张数)，无图可抓时回到审核页
  并明确提示，绝不自动进入打标
- **控件状态持久化（服务端）**：数据源勾选、各源标签、目标数量、内容分级、打标模式、
  触发词、任务名、补抓数量默认值——变更防抖自动保存 + 页面关闭 sendBeacon 兜底，
  存于 `data/ui_settings.json`（不使用 localStorage，跨浏览器/设备生效）；
  新增 `GET/PUT/POST /api/settings`（Pydantic 校验、来源白名单、合并写入）
- **页面版本过期提示**：长期开着的旧标签页在服务端升级后继续运行旧版界面（无新功能
  且不保存设置），页面加载时对比前端内置版本与服务端 `/api/version`，不一致时顶部
  显示醒目横幅并提供一键刷新
- **测试**：pytest 套件扩至 62 例（新增设置持久化 API 往返/校验/合并/白名单过滤）

## v0.3.0 (2026-09-24)

- **阶段化数据集生命周期**：数据集（任务）显式分为抓取/打标/组装三个阶段，
  **处于任意阶段都会出现在画廊**——进行中任务以「阶段徽标 + 进度」的 live 卡片展示，
  未组装的数据集可打开查看原图（打标状态实时标记），画廊有 live 卡片时自动轮询
- **审核补抓循环**：审核时可「排除并补抓」——被排除图片移入 `_rejected/` 并
  **重新抓取等量替换**，再进入下一轮审核，可多轮循环直到满意；抓取不足目标数时
  也可零排除补抓；补抓轮次的 Deduper 用 meta.jsonl 预置指纹，不会重下已保留图的近邻重复
- **任意阶段可重跑**：
  - `POST /api/datasets/{name}/stages/fetch` 补抓图片（走审核门，确认后**增量并入**
    数据集，`append_to_dataset` 只追加新条目，手工编辑/上传不丢失）
  - `POST /api/datasets/{name}/stages/caption` 重跑打标（默认只补未打标，
    `force=true` 覆盖全部；打标任务后台运行，前端 WS 实时进度）
  - `POST /api/datasets/{name}/rebuild` 重跑组装（保留记录的采集配置，重建后仍可补抓）
- 构建/补抓后的 `dataset_info.json` 记录原始采集配置 `cfg`，作为补抓参数来源
- 同名数据集同时只允许一个进行中任务；`GET /api/jobs`、`GET /api/jobs/{id}` 增加
  kind/stage/progress 字段
- 修复：审核阶段取消任务后流水线仍会继续执行打标和组装的问题
- **测试**：pytest 套件扩至 54 例（补抓循环/阶段重跑/画廊 live 卡片/增量并入/守卫）

## v0.2.0 (2026-09-24)

- **数据集画廊 CRUD**：编辑标注（PATCH）、单张重新打标（本地模型）、上传图片（含校验）、
  删除图片、删除/重建数据集；新增 `items.json` 清单（旧数据集自动降级兼容）；
  未完成打标的图像也进入数据集并在画廊标记「未打标」
- **多源并行抓取**：`fetch_multi` 每源一个线程（数量均分），共享 Deduper 加锁跨源去重，
  meta.jsonl 写入加锁；单源失败不影响其他源（事件上报）
- **Bing 修复**：补充 Accept-Language 头 + 切换 images/async 端点，解决部分查询返回
  无关内容的问题
- **测试**：pytest 套件 38 例（去重/校验/并行抓取/数据集组装/画廊 API），`requirements-dev.txt`
- 修复重启后发现的 `/api/jobs` 500（残留 cfg.tags 引用）

## v0.1.0 (2026-09-24)

- 首个版本：多源采集（danbooru/gelbooru/rule34xxx/bing，每源独立关键词）、
  人工审核环节、JoyCaption 本地打标（llama.cpp GGUF）、kohya 格式输出、
  Web 界面（进度/审核/画廊）
