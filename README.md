# Latent Forge · 潜像工坊

**中文** | [English](README.en.md)

本地图像数据集与 LoRA 训练编排工作台：**采集 / 导入 → 人工审核 → SeedVR2 放大 → 裁剪 → 本地打标 → 组装导出 → 训练后端与队列**。
支持 T2I 与 I2I 数据集、批量筛选与合并、Fizgig / Modal 训练调度，以及由 Agent 驱动的可审计工作流。
本地打标由 JoyCaption（llama.cpp GGUF + Metal）完成，不依赖云端多模态 LLM API。

## 界面

前端是 **React 19 + TypeScript + Vite** 的暗色“数字暗房”工作台：左侧固定导航、中央数据集与阶段工作区、
底部上下文命令栏；全局设置集中在侧栏式弹窗，各阶段设置留在对应步骤内。图像是主视觉，危险操作都有明确门禁。
可复用 UI 已提取到 `@xmsthc/studio-ui`（`frontend/packages/studio-ui`）：主题令牌、基础控件、
弹层与提示、页面结构和工作台外壳独立于数据集业务，其他 React 18.3+/19 项目可以直接复用；
使用方式与兼容性见 [docs/studio-ui.md](docs/studio-ui.md)。

- **导航与项目页**：左轨为 `#/library` 数据集库 · `#/collect` 采集 · `#/train` 训练队列 ·
  `#/workflows` Agent 工作流。
  从数据集库打开 `#/project/<名>/curate` 后，数据集页内部显示该项目自己的流水线
  （审核 / 放大 / 裁剪 / 打标 / 组装与导出 / 训练）。旧 `#/gallery/<名>`、`#/review`、
  `#/crop` 入口自动重定向。刷新回到同一项目与阶段。
- **设计预览**：开发构建里的 `#/preview/library` 用本地 fixture 提供可点击的全流程演示，
  覆盖空状态、运行中、审核、裁剪、打标、放大和打包；不写真实数据。
- **数据集库**：项目卡展示封面、阶段、打标覆盖率、更新时间和下一步；支持搜索、状态筛选、
  导入 kohya 成对目录或 `.zip`、继续审核、恢复组装与删除。
  每个项目和数据集卡片都有「数据集配置」，可修改名称与触发词；重命名会同步移动原始/组装目录，
  修改触发词会重写训练 caption，并更新训练队列与工作流里的采样 prompt。
  T2I 采样验证已改为训练配置里的纯文本提示词，不再提供 `t2i_val` 数据集类型或入口；
  旧 `t2i_val` 记录保留只读，不会被当作 T2I 验证集。
  每个数据集还可选 **scheme**：动漫角色 / 真人 / 画风 / 景色。它不改变分辨率，
  而是决定 caption 省略什么、触发词是否有效、建议张数、步数公式与起始 rank；
  preflight.md 会检查角色 caption 的外貌泄露与风格 caption 的媒介泄露。
  设计说明与参考来源见 [docs/dataset-schemes.md](docs/dataset-schemes.md)。
  合并数据集时名字若与已有数据集相同，需要显式勾选「覆盖已有数据集」才会替换它的组装结果
  （参与合并的源数据集不会被覆盖，原始采集目录也保留）。
- **标注数据集**：隐私检测结果可保存为独立 `datasetType: "annotation"` 集合（显示为「标注数据集」），
  每张图可保存多条 `bbox`/`seg` 归一化坐标标注、置信度、模型与来源 run、人工确认状态。
  没有检测、检测结果为空或用户删除全部误检的图片也可以通过 `assetIds` 保存为零标注成员，
  在详情与编辑器中显示并随时手动补标。
  Studio 内置标注编辑器：打开图片可查看全部 overlay，拖动 `seg` 顶点或 `bbox` 四角/边控制点、
  精确输入坐标、选择/添加/删除标注（`Delete`/`Backspace`，输入框聚焦时不拦截），保存时以
  归一化坐标写入标注文件并刷新；未保存切换会确认，冲突/网络错误保留草稿，源图不可用时只读并
  保留已有标注。
  标注数据集只保存自己的标注文件/元数据（`<data_dir>/annotations/<collection_id>/`），通过
  `annotation_assets` 链接源资产，不新建 `assets` 记录、不复制或硬链接图片；不参与 T2I/I2I
  训练，也不能作为合并来源；UI 会禁用训练入口并明确提示。源图被回收、缺失或删除时 API 返回
  `unavailable` 状态并保留标注。导出默认只含标注文件与源图引用/哈希，显式
  `includeImages: true` 才携带源图；旧版克隆资产数据集只读兼容并支持 dry-run 迁移。详见
  [docs/annotation-datasets.md](docs/annotation-datasets.md)。
- **遮一下（本地打码台）**：工作区级侧栏入口「遮一下」，以及素材/集合右键直接打开。
  支持马赛克、高斯模糊、心形贴纸、直线条带，涂抹/框选/直线创建与选中后的移动、缩放、旋转；
  预设/自定义/随机颜色、每图撤销重做、原尺寸 PNG/JPG 与 ZIP 导出；IndexedDB 按工作区本机恢复，
  仅确认清空时删除。可从当前工作区集合只读导入原图，单图导回已有集合或未归类，全部导回新建
  `normal`/`t2i` 集合；始终作为新资产上传、不覆盖来源，拒绝标注/合并只读/回收站集合。
  后端提供同语义 `/api/mask-desk/*` 引擎与 MCP `studio_mask_desk_*` 工具，详见
  [docs/mask-desk.md](docs/mask-desk.md)。
- **采集**：按“采集什么 / 质量与数量 / 产出方式”组织表单，支持多源独立关键词、跨源去重、
  本地打标模式、触发词和自动放大。开始后同页切换为实时工作台，显示阶段轨道、进度和日志；
  素材到位时只提示，不会未经点击强行换页。
- **审核 / 放大 / 裁剪分离**：Curate 做保留、排除与手动 Duplicate（复制图片和 caption，
  按下一个 `NNNN` 分配，已排除项需先恢复）；Upscale 调用 Modal T4 上的 headless
  SeedVR2；Crop 只裁剪 `_hr_src` 放大图并写 `_hr`，raw 原图永远保留。裁剪遍完成前服务端
  拒绝开始打标。每张可显式「跳过裁剪」（原样复制到 `_hr`）；完成裁剪遍时未裁项也按跳过处理。
  审核页支持**虚拟文件夹**：可新建/重命名/删除、拖拽或多选移动、按文件夹筛选；默认
  「未分组 (Unfiled)」桶，删除文件夹只解除分组。分组只写入
  `data/review/<dataset>/folders.json`，不会创建真实目录，数据集导出 zip 仍是扁平
  `0000.<ext> + 0000.txt`。审核联系表支持**全选图片**，选中后可下载扁平图片 zip，
  或导出到本机指定目录；目录导出会新建带时间戳的子目录、校验 SHA-256 并写
  `manifest.json`，已有导出不会被覆盖。
- **打标**：联系表里选中的图就是检查器正在编辑的对象（标题带 `001 · 文件名`），切换图片会先把
  未保存的编辑落盘。批量运行时正在推理的那张图会出现放大步骤同款绿色极光，完成后渐隐露出原图，
  描述和「已打标」标记随事件即时回填，不用等整批跑完。运行日志折叠在底部，不占用主视觉。
  打标只把最终 `_hr` 像素缩小到 768px 再交给 JoyCaption（`LDS_CAPTION_MAX_EDGE` 可调），
  训练图本身保持原始放大尺寸，避免大图拖慢本地 8B 模型。
  OpenAI 兼容实例的模型从 Provider 或 Base URL 的 `/models` 自动获取，不再需要手填模型 ID。
- **放大**：显示门控数量、已有 `_hr_src/` 产物、失败项和 Modal ComfyUI 连接状态；
  支持代理令牌、冷启动提示、T4 1280 短边上限和内置 SeedVR2 工作流。产物不覆盖原图。
- **组装与导出**：集中几何整理、kohya `train_network.toml`、`preflight.md`、重建、上传、
  补抓、删除和 `.zip` 导出。新增原图会显示「待同步」，可**增量并入**而不重编号；
  导出可临时前置触发词，只修改 zip 副本。
- **训练（Fizgig / Modal）**：可选阶段。工作台设置拆成「Fizgig 训练」和「Modal 启动」：
  Fizgig 面板保存连接、代理令牌和本机/SSH 进程启动器；Modal 面板保存 `modal-fizgig`
  项目、CLI、profile 和 GPU，供 Agent 唤醒托管在 Modal 上的 Fizgig。
  「后端控制」页集中启动/停止 Fizgig 进程或 Modal、检测 ComfyUI 与打标服务；
  存在多个实例时逐项显示在线状态，并可一键重新检测。
  项目页把数据集加入
  全局队列；直接按正式参数训练。
  采样 prompt 支持每行一条，并可用设置里的 Provider/模型按数据集 caption 自动生成多条；
  Fizgig 会为每条 prompt 生成预览图。入队只给采样 prompt 加显式声明的 trigger
  （`dataset_info.json` / `job.json` / `t2i.json` / `i2i.json`），没有显式 trigger 时
  保留调用方给的 prompt，不会把数据集第一条 caption 或 `.txt` 追加进去。
  T2I 训练配置直接填写多行纯文本采样提示词（`samplePrompts`，每行一条），不需要创建或选择
  图像验证集；留空时按训练集图片打标自动采样。I2I 继续使用 `i2i_val` 图像验证集，
  每张参考图配置编辑指令，训练采样时一一对应。
  入队可用 `train_mode=auto|t2i|i2i` 与 `control_dataset` 明确训练类型；`auto` 会读取
  `dataset_info.json` 的 `type: i2i` / `control_dir`，i2i 控制集优先用已记录的
  `control_dataset`，其次才用 `<name>_start`。
  多参考图采样用 `sample_reference_dataset` / `sample_reference_dir` / `sample_references`
  指定来源，`sample_pairing=one_to_one|matrix|first_only` 控制配对；
  `sample_use_ref_captions=true` 时优先读参考图同名 `.txt`。
  训练过程中每个 epoch 的预览图会实时出现在队列卡片里，可随时打开查看。
  点击队列任务可查看详情：Modal 启动耗时、排队/训练开始/结束时间、训练速度（s/it 与 it/s）、
  loss、LR、ETA、Fizgig run ID、输出目录和产物。
  训练步数不足时可在队列卡片「续训」或调用 MCP `studio_train_continue`，从最新 checkpoint
  继续到更大的总 epochs；不会原地修改正在运行的任务。
  完成后的样例图会缓存到 `data/train_samples/<queue-id>/`；正式 LoRA 以 Hugging Face 归档为准，
  队列卡片直接给出下载链接。界面不再提供「恢复产物」按钮；`download-outputs` 接口仍保留
  Volume 兜底，仅供脚本/兼容使用。
  `#/train` 可跨数据集查看/停止/重试所有队列项并下载 LoRA。
  队列没有运行中、排队中或待确认的测试后，自动执行 `modal app stop` 释放 GPU；
  Volume 中的模型、数据和 LoRA 保留。
  连接地址和 Modal 代理令牌只保存在本机（Modal 代理负责 header 验证，Fizgig
  没有单独的登录密码）；Agent 可通过 `studio_fizgig_*` / `studio_train_*` 查看状态、切换/修改实例、
  调整 Modal GPU 与自动释放、上传、入队、读日志和停止，不必进设置页。连接和接口细节见
  [docs/fizgig-training.md](docs/fizgig-training.md)。
- **交互状态**：toast、行内错误、乐观更新、撤销排除、`⌘K` 命令面板、检查器固定/收起、
  紧凑/舒适密度、亮/暗主题切换；采集配置仍保存到服务端 `data/ui_settings.json`，
  纯视图偏好（含主题）保存在浏览器本地。
- **数据集页**：打开数据集后，右主区顶部显示「数据集流水线」（审核 / 放大 / 裁剪 /
  打标 / 组装与导出 / 训练），阶段状态和待处理数量直接标在流水线标签上。
- **大图集性能**：网格使用 `/api/thumb` 生成的缓存 WebP 缩略图，配合懒加载、异步解码和
  `content-visibility`；原图只在预览/编辑器/裁剪画布中加载。
- **Agent 任务助手**：页面底部悬浮 sparkle 胶囊，hover 即展开输入框（`⌘J` 也可展开）。
  胶囊是「快速对话」入口：`+` 会新建一条会话，但不加载旧记录；所有会话都会自动保存，
  侧栏 `#/agent` 的「Agent 对话」页可搜索、重命名、删除并继续任意一条。Pi 运行时快照随会话
  落盘，重启 Studio 或 sidecar 空闲退出后仍能恢复模型上下文。思考块、工具调用和命令分开展示
  并折叠在执行过程里，最终总结只显示模型正文。Agent dock 在应用布局层常驻；进入 Agent
  对话页时会常驻展开为页面唯一的输入框，页面本身不再有独立 textarea。
- **Pi Agent Runtime**：内置 Node sidecar 使用项目锁定版本的 `@earendil-works/pi-agent-core`；
  运行时拥有独立配置目录 `data/agent/runtime/`，不再直接读取 `~/.pi/agent` 的认证或默认模型。
  首次只复制非秘密模型目录；Studio 设置页可按 Provider 选择 API Key / OAuth 导入，
  并选择 Agent 模型。Agent 工具只包含 `latent-forge` MCP 和 workspace 沙箱内的 `bash`；
  不加载 Pi 的 coding tools、技能或扩展。
- **辅助模型**：`#/settings` 的「辅助模型」管理 OpenAI-compatible 端点，仅供打标后端和
  sampling prompt 生成使用。Studio 不再读取 `~/.codex`；密钥只保存在本机 `0600` 文件，
  不进入 UI 响应、日志或命令行参数。
- **Agent 工作流**：MCP 可以从新采集或已有数据集启动持久工作流，依次完成审核门、数据准备、
  Modal/Fizgig、低分辨率测试、人工确认、正式训练、LoRA 归档和资源释放。`#/workflows` 用
  自绘流程图展示所有运行，人工等待节点可直接跳转审核、查看测试样例或授权 GPU；人工门禁不会
  被 Agent 绕过。详见 [docs/workflows.md](docs/workflows.md)。
- **实验性节点工作流**：设置 `LDS_WORKFLOW_AGENTS=1` 后，Agent 可用 `studio_workflow_plan`
  创建 DAG 节点；每个工作节点启动独立 Pi 子代理，详情页按依赖绘制 GitHub Actions 风格的分支/汇聚图，
  节点详情可查看子代理记录与门禁操作。
- 图像侧数据遵循 `_hr`（裁剪后的放大图）> `_norm` > 原图；`_hr_src` 保存未裁放大图；
  视频保留预览和服务器匀速取帧；所有生成、裁剪、
  打标、放大逻辑继续由原 FastAPI 流水线承担。

## 测试

```bash
./start.sh test          # 后端 pytest + 前端/UI 组件 Vitest
./start.sh test-full     # 再跑视觉回归、打包/React 18 冒烟和 Playwright E2E
```

按改动文件跑聚焦校验（不跑全量）：

```bash
npm run verify:affected                    # 从 git 改动推导要跑的检查
npm run verify:affected -- --files frontend/src/App.tsx
npm run verify:affected -- --plan          # 只打印将要执行的命令
```

`scripts/verify-affected.mjs` 把每个改动路径映射到一个具名检查：`frontend/src/**` 走 `tsc -b` 与
`vite build`（后端在 8000 端口托管 `frontend/dist`，不重新构建就看不到改动），
`tests/test_frontend_selection.mjs` / `frontend/src/utils/selection.ts` 走 node test，
`backend/`、`ldp/`、`tests/` 走 `pytest --collect-only`。遇到未映射路径直接失败，不会静默退化成全量测试。

后端测试覆盖去重/校验/并行抓取/组装/数据集 API/阶段生命周期/审核裁剪/裁剪门禁/批量排除撤销/
导入数据集/设置持久化/MCP 工具/内置打标服务/启动脚本/Modal 启动与自动释放/Agent 工作流状态机；
前端测试覆盖项目阶段、工作流图、检查器、裁剪几何、选择范围和关键组件，Playwright 覆盖
`#/preview` 的完整点击流程（含工作流确认与 Modal 停止/重启）。
需要浏览器时先运行
`npm --prefix frontend exec playwright install chromium`。

组件库展厅：

```bash
npm --prefix frontend run dev:gallery --workspace @xmsthc/studio-ui
npm --prefix frontend run test:ui:visual
```

## 提交 PR

- 从最新 `main` 开 `codex/<short-kebab-slug>` 分支；一个 PR 只做一件事，不直接 push `main`。
- 标题用英文祈使句（≤72 字符）；正文至少写清：变更内容、为什么、影响面、验证命令与结果、风险与回滚、UI 截图（如有）、归档 manifest（如有）、关联 issue。
- 模板见 [.github/PULL_REQUEST_TEMPLATE.md](.github/PULL_REQUEST_TEMPLATE.md)，完整规范见 [AGENTS.md](AGENTS.md) 第 9 节。
- 合并前至少跑与改动相关的测试和 `git diff --check`；纯文档 PR 也要做链接/表格检查。

## 启动

```bash
# 首次：安装依赖 + 下载模型（约 5.8GB，详见下方"模型"）
./start.sh setup

# 平时：一个命令记所有事
./start.sh            # 起 Web 界面 → http://127.0.0.1:8000（Ctrl-C 停止）
./start.sh web --reload   # 开发用：改 server.py / ldp/*.py 自动重启，不用 kill 进程
./start.sh web --restart  # 已有进程时先停掉，再以热重载启动（有任务会拒绝，--force 确认中断）
./start.sh restart    # 已经开着但代码是旧的：停掉再起；有任务在跑会拒绝，确认中断加 --force
./start.sh dev        # Vite 热更新（5173）+ API（8000）
./start.sh help       # 全部命令（dev / caption / mcp / cli / test / status）
./start.sh status     # 看现在什么在跑（Web / 打标服务 / ComfyUI / 模型目录 / 数据集）
```

`setup` 会安装 Python、前端和 `pi_runtime/` 的 npm 依赖并构建 `frontend/dist`；
之后 `web` 只在源码比产物新时重建。Pi Agent 需要 Node.js 22.19+。

`web` 发现端口已被占用时不会重复启动，而是报出**正在服务的那个进程**（pid / 版本 / 已运行时长），
如果源码比进程新还会提示 `restart`。界面右上角也有同样的指示：绿点「服务运行中 · 12 分钟」，
代码改过但没重启时变成黄点「代码已更新 · 需重启」；悬停可看到 pid、版本和项目路径。

## Agent 任务助手

页面底部的 sparkle 胶囊不是营销占位：它会在本机启动 Pi Agent sidecar，并为本次「快速对话」显式注入
项目自带的 `latent-forge` MCP server。agent 可以自己读取数据集状态、创建采集、补打标、
放大、组装和打包。胶囊本身不展示历史；`data/agent/sessions/` 保存 Studio 对话记录，
`data/agent/pi_sessions/` 保存 Pi 模型上下文快照（`0600`），`#/agent` 页面据此恢复并继续
任意一条持久对话。Agent 页面复用同一个悬浮输入框：在空白路由输入首条消息会自动创建会话并
跳转到 `#/agent/<id>`，页面只负责列表、transcript 和标题操作。
在悬浮输入框键入 `/?` 会显示当前 MCP 工具清单并支持继续输入筛选；这是本地能力面板，不会发送给模型。

- 需要 Node.js 22.19+；`./start.sh setup` 会安装锁定版本的 `pi_runtime/` 依赖。
  Studio 在 `data/agent/runtime/` 维护自己的 `settings.json`、`models.json`、
  `models-store.json` 与 `auth.json`；认证不读写 `~/.pi/agent`，API Key 只在
  「设置 → Pi Agent」写入，接口不会回传旧 Key。该页也支持添加 Custom Provider：
  填写 http/https Base URL 和可选 API Key，保存时读取兼容端点的 `/models` 并写入
  Studio 自己的 Pi 模型目录；空 Key 按无 Key 端点处理。
- Studio 模型选择写入 `data/agent_model.json`，只影响新建对话；已有对话保持创建时保存的模型。
  「跟随 Pi 默认」使用 Studio 运行时自己的默认模型。模型或鉴权错误会在
  Agent 面板提示，可在设置页直接修正认证。
- 视觉相关判断要求 agent 使用 `ldp_contact_sheet(inline=True)` 实际查看 contact sheet；
  标签共现只能用于候选召回，不能当作“画面符合”的结论。
- Agent 的工作目录是 `data/agent/workspaces/<session>/`，提示词禁止修改仓库代码或执行 git；
  数据集变更必须通过 MCP 工具。`bash` 工具经 macOS `sandbox-exec` 运行：workspace 可写、
  项目其余位置只读、默认禁网；沙箱不可用时 shell 禁用而不是无保护执行。危险操作仍由
  MCP 的 `confirm_spend` / 人工确认门禁拦截。
- API 只接受本机回环地址请求。若确实要从局域网访问，需显式设置
  `LDS_AGENT_ALLOW_REMOTE=1`，并自行承担本地工具执行权限风险。
- 运行中可点「停止」，后端会发送 abort 并在必要时结束整个进程组；一次会话只允许一个 turn，
  后续消息复用同一 Pi Agent sidecar。
- 旧对话没有 Pi 运行时快照时在 `#/agent` 标记为「仅历史」，可查看/重命名/删除，但不能继续；
  新建对话会从当前系统提示和工具集重新建立上下文。
- 采集/打标等长任务不会阻塞 HTTP：消息接口立即返回，结果通过 `WS /ws/agent/{id}` 推送。

`start.sh` 只是把下面这些原命令包了一层：

```bash
# Web 界面（改了 server.py 需重启；前端变更会在启动时自动构建）
.venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8000
# 前端热更新（另开终端启动后端即可；Vite 代理 /api、/ws、/data）
npm --prefix frontend run dev
# 本地打标服务（不用手动起：跑任务时后端会自己拉起）
.venv/bin/python -m ldp.cli serve
```

换端口/监听地址：`PORT=8001 ./start.sh`、`HOST=0.0.0.0 ./start.sh`。

模型目录解析顺序：`./models` → `../lora-dataset-pipeline/models`（已有模型则无需重复下载）。
没有 ffmpeg 时视频封面（`/thumb`）与抓取后的 `+faststart` 重排会静默跳过：在有 ffmpeg 的
shell 里启动即可（`shutil.which("ffmpeg")` 按当前 PATH 查找）。
需要开机常驻时可选用 [docs/com.latent-forge.plist](docs/com.latent-forge.plist)
注册 launchd 服务——**当前未启用**（不随登录自启）；注意 `KeepAlive` 会和手动启动抢
8000 端口，两种方式二选一。

## 模型（JoyCaption Beta One，本地推理）

```bash
mkdir -p models && cd models
BASE="https://huggingface.co/concedo/llama-joycaption-beta-one-hf-llava-mmproj-gguf/resolve/main"
curl -L -C - -o llama-joycaption-beta-one-mmproj-f16.gguf "$BASE/llama-joycaption-beta-one-llava-mmproj-model-f16.gguf"
curl -L -C - -o llama-joycaption-beta-one-Q4_K.gguf       "$BASE/Llama-Joycaption-Beta-One-Hf-Llava-Q4_K.gguf"
cd ..
```

需要 `brew install llama.cpp`（Metal 推理）。16GB Mac 上打标约 10s/张。

模型目录解析顺序：`$LDS_MODELS_DIR` → `./models` → `../lora-dataset-pipeline/models`。
模型比代码目录活得久（换机器、挪工程、共用一份 11GB 权重）时，最稳的是显式指定：

```bash
export LDS_MODELS_DIR=~/Models/joycaption   # 或者 ln -s <已有模型目录> ./models
```

## 隐私部位检测（批量后端）

后端提供批量图像隐私部位检测任务：优先使用本地实例分割权重（mask → polygon，`kind=seg`），
模型不支持实例分割或没有 polygon 结果时回退到两个固定 commit 的 bbox 模型
（`ashllay/YOLO_Models@e07b01219ff1807e1885015f439d788b038f49bd` 的
`bbox/vagina-v2.6.pt` 与 `bbox/penis.pt`）。权重缓存在 `models/privacy_detection/`
（可用 `LATENT_FORGE_PRIVACY_MODEL_DIR` 覆盖），不会写入 `data/` 归档或 git；下载使用
`.part` + 大小/SHA-256 校验 + 原子替换，可重复执行。

推理依赖 `ultralytics` 为可选安装并懒加载（`pip install "ultralytics>=8.3"`）。
任务在后台线程执行，支持素材 / 集合 / 文件列表来源、进度查询、取消与重启后标记中断；
完整配置、设备选择、API 与输出格式见 [docs/privacy-detection.md](docs/privacy-detection.md)。
agent 侧同样可以驱动这条链路（Studio 可达时注册）：`studio_privacy_models` 确认模型可用 →
`studio_privacy_detect` 发起异步检测 → 轮询 `studio_privacy_job_status` 到结束 →
审核后 `studio_privacy_save_annotations` 写入标注数据集，`studio_privacy_list_jobs` 查看历史任务。

### Studio 独立页面

左侧栏底部的「隐私检测」是独立工具入口（不属于插件系统，也不参与 `sidebarOrder` 拖拽排序），
与素材库 / 配对 / 训练 / 服务四个主导航项视觉分离。使用步骤：

1. 选择来源：从素材库或某个集合（可选包含子集合）批量检测，或把本地图像拖入页面 / 点击选择；
   页面会显示待处理图片数量。
2. 按需调整置信度阈值与设备，点击「开始检测」；运行中显示实时进度，可随时取消。
3. 在结果画布查看叠加层：优先绘制实例分割 polygon（`seg`），没有 polygon 时回退到 bbox；
   每条叠加显示 label 与 confidence，可点选检测框/多边形。
4. 人工复核：选中后可点击删除，或按 `Delete` / `Backspace` 删除所选标注（焦点在输入框、
   textarea、select 或 contenteditable 时不会拦截按键）；可逐条切换「已复核」或整图标记。
5. 在保存面板确认目标数据集（新建或追加到已有标注数据集）与图片/标注数量后保存；摘要会显示
   「N 条标注 / M 张图」，即使当前是 `0 条标注`，只要有成功处理的图片即可保存。名称冲突会明确
   提示且不会覆盖现有内容；保存成功后左侧栏出现新的「标注数据集」，其训练入口保持禁用。
6. 在「检测模型」卡片点击「管理模型」打开模型管理弹窗：查看内置与自定义本地模型的名称、类型
   （`seg`/`bbox`）、来源链接、文件大小、SHA-256/校验状态、激活与缺失状态；输入名称、http/https
   链接、类型与可选 SHA-256 下载模型并显示下载中/成功/校验失败/URL 非法/模型已存在等状态；可
   激活或停用 seg 与 bbox 回退模型（保持 seg 优先、bbox 回退策略），删除本地模型前需行内确认，
   缺失的内置模型提供重新下载入口。若模型正被活跃检测任务使用，弹窗展示后端 409 的可读提示；
   下载/删除/激活期间禁止重复提交，失败后可修改重试，不影响页面已有任务与模型摘要。

刷新页面后会通过本地存储恢复最近任务与已保存标注数据集。页面不会把图片内容、检测结果或
绝对路径写入日志/遥测。限制：实例分割模型能力取决于本地是否提供 seg 权重（未提供时仅能使用
bbox 回退模型）；bbox 模型缺失时页面会给出下载入口与依赖提示；取消或服务重启导致的中断任务
保留已完成结果并支持重新检测；标注数据集仅用于保存人工确认结果，不能加入训练队列或作为合并来源。
来源选择会自动排除标注数据集中的引用副本，避免对已保存标注的图片重复检测。

## 遮一下（Mask Desk 本地打码）

工作区侧栏的 **遮一下** 页面把原 `fast-censoring` 的本地打码体验接入 Latent Forge：
图片只在浏览器画布中处理，打码记录按工作区保存在本机 IndexedDB；工作区集合只读导入，
导回时始终新建资产（`<stem>-masked.png|jpg`，保持原图像素尺寸），不覆盖原资产或来源集合。

- 导入：本地图片 / 文件夹 / 拖拽 / 剪贴板粘贴 / 示例图；或从当前工作区的未回收非标注集合读取原图。
- 工具：马赛克、高斯模糊、心形贴纸、直线条带；支持笔刷范围环、粗细（条带最小 1px）、力度、
  颜色预设/自定义/每次随机；仿 Photoshop 的「画笔 / 光标」模式切换（`B` 画笔打码、`V` 光标调整），
  光标模式可选中并移动/缩放/旋转打码区域（`Shift` 等比或 15° 步进）；支持 `Alt` + 滚轮缩放画笔大小，逐图撤销/重做。
- 导出：当前图片 PNG/JPG、全部打包 ZIP（`masked-YYYY-MM-DD.zip`）；导回工作区时单图可进已有集合
  或未归类，全部导回先创建新集合（`normal`/`t2i`），失败重试复用已创建集合；导回的新资产会保留
  可编辑 mask 数据与底图，在数据集图像编辑器（AssetEditor）中点击「修改」即可直接继续调整并应用。
- 入口：左侧栏「遮一下」、资产右键「用遮一下打码」、多选右键「用遮一下打码」、集合右键
  「用遮一下打开集合」。
- 后端 / Agent：FastAPI `/api/mask-desk/*` 提供同一语义的打码会话、预览与工作区导出；
  MCP 注册 9 个 `studio_mask_desk_*` 工具（见 [docs/mcp.md](docs/mcp.md)）。
- 完整说明与 API 见 [docs/mask-desk.md](docs/mask-desk.md)。

## 命令行（同一引擎）

```bash
.venv/bin/python -m ldp.cli run --source danbooru,bing --tags "example_character rating:general" \
  --name example_dataset --limit 50 --ratings g --trigger example_character --mode long
```

子命令：`fetch` / `caption` / `build` / `serve` / `run`。`--source` 支持逗号分隔多源
（`fetch_multi`：数量均分、不足补齐、跨源去重）。CLI 模式没有审核环节，适合全自动场景；
Web 界面默认带人工审核。

## 给 agent 用（MCP）

`ldp/mcp_server.py` 把整条流水线做成 MCP 工具（stdio），agent 自己就能跑
「采集 → 审核 → 放大 → 裁剪 → 打标 → 组装 → 生成训练配置」：

```bash
.venv/bin/python -m ldp.mcp_server          # 被 MCP 客户端拉起（.mcp.json 已随仓库提供）
```

- **`ldp_*`**：库直调，只看 `data/`，不依赖 web 服务。采集 `ldp_fetch`、打标 `ldp_caption`、
  几何整理 `ldp_normalize`、放大 `ldp_upscale`、组装 `ldp_build`、训练包 `ldp_pack`，
  单步排除/撤回误删 `ldp_reject` / `ldp_restore`，
  外加 `ldp_list_datasets` / `ldp_dataset_detail` / `ldp_presets` / `ldp_schemes` /
  `ldp_caption_status` /
  `ldp_caption_service`（预热/释放打标服务）等视图与开关——打标服务是内置的，
  不可用时 `ldp_caption` 会用本地 JoyCaption 自己拉起，不用你先准备
- **本地视频路线（动画截图）**：`ldp_frames` 从本地正片抽帧（场景切分 + 长镜头补采 +
  黑屏剔除 + 近重复合并，`probe_only` 先出每集 12 帧探测条看字幕/台标/OP-ED）、
  `ldp_label` 逐张写审核结论、`ldp_contact_sheet` 12 张一屏审图、`ldp_curate` 按
  构图/角度/背景配额挑选（废图 `_rejected/`、落选 `_reserve/`）、`ldp_import` 导入
  本地截图或官方版权绘（`include_txt=true` 连同已接受图片的同名 txt，不覆盖已有 txt）、
  `ldp_import_dataset` 导入现成的 jpg + txt 成对数据集
  （导入即组装，可继续裁剪/放大/重打标/打包）——动漫角色的训练集不必再依赖 booru 标签
- **`studio_*`**：驱动正在运行的 web 后端（`studio_create_job`、`studio_job_status`、
  `studio_review`、`studio_reject_review`、`studio_restore_review`、`studio_refetch_review`、
  `studio_rerun_stage`、`studio_i2i_*`、`studio_fizgig_*`、`studio_train_*`、`studio_modal_*`、
  `studio_workflow_*`），保留「人工审核 → 裁剪 → 打标」门禁；最终 approve 与
  crop-done 只在浏览器里完成，不暴露给 agent。后端没跑时这些工具不会被注册，
  agent 只会拿到可用的 `ldp_*`
- **遮一下（Mask Desk）**：`studio_mask_desk_collections` 列出可用集合 → `studio_mask_desk_open_collection` /
  `studio_mask_desk_open_asset` / `studio_mask_desk_open_image` 创建会话 → `studio_mask_desk_apply_masks`
  叠加区域（`inline=True` 返回预览图）→ `studio_mask_desk_preview` 视觉核对 → `studio_mask_desk_export_workspace`
  导回工作区（`operation_id` 幂等、`force_new` 另建新集合）或 `studio_mask_desk_export_image` 导出本地文件 →
  `studio_mask_desk_close`。始终上传为新资产，不覆盖来源资产。
- **采集默认走人工审核**：用户说「采集 / 抓取 / 收集 / 补图」时，agent 使用
  `studio_create_job` 并停在审核门；只有明确要求「全自动 / 跳过人工审核 / 无人值守」
  时才走 `ldp_fetch` 离线全流程。

配置（Claude Code / Codex / Cursor / Claude Desktop）、环境变量、全部工具与典型流程见
[docs/mcp.md](docs/mcp.md)。

## 数据源

| source | 认证 | 说明 |
|---|---|---|
| `danbooru` | 匿名 ≤2 tag | `rating:general` 写进标签即可 SFW；webm/mp4 视频帖会被抓取，审核时可截帧 |
| `gelbooru` | API key，或 macOS 本机 Chrome（免 key） | key 走 JSON API；无 key 借 Chrome 走网页（见下「Chrome 中继」） |
| `rule34xxx` | API key，或 macOS 本机 Chrome（免 key） | NSFW 为主，仅限合法合规用途；中继路线同样可用 |
| `rule34world` | — | 站点不可用（API 404，中继也取不到结果；界面上没有这个源） |
| `bing` | 无需 | 默认严格安全搜索；小图被 512px 过滤属正常 |
| `google` | key，或 macOS 本机 Chrome（免 key） | Google 图片搜索；单查询最多取 100 张（CSE 上限） |
| `x` | 本机 Chrome 的 x.com 登录 cookie（免配置），或公开 syndication 快照 | 按作者采集：`tags` 填 `example_creator` / `@example_creator` / `https://x.com/example_creator`。默认读 Chrome 里已登录的 x.com 会话，纯 HTTP 调 X GraphQL，取**实时时间线**（含 2026 最新作品）；Chrome 只读、不弹窗。没登录时退回公开快照（只到 2025）。也接受 `.../status/<id>` 只取单帖。转推、视频/GIF 跳过 |

### Chrome 中继（`google` / `gelbooru` / `rule34xxx` 的浏览器路线）

Google 不再给浏览器以外的客户端提供图片搜索，gelbooru 家族的 JSON API 要账号，
但**在真实浏览器里打开网页是匿名可用的**。这条路线借用你自己正在用的 Chrome
（AppleScript 驱动，带真实 profile、无 CDP/webdriver 指纹，不会被当机器人）：

- `google`：开新窗口打开结果页、从页面内联结果数据里读出原图链接、不够就沿「更多结果」翻页、关窗。
  一次查询通常拿到 80–170 个候选。
- `gelbooru` / `rule34xxx`：读列表页拿到帖子链接，然后**逐帖导航**进帖子页读原图链接、分级和标签
  （每帖约 3–4 秒，日志实时显示进度；rule34.xxx 的页面内 fetch 会被 Cloudflare 验证码拦，
  真实导航不会——已实测）。视频帖给 mp4，图片帖给**原图**（不是 850px sample）。

选择优先级：有 key 走 API/官方接口，没 key 且 macOS 有 Chrome 走中继，都没有则报错说明该设什么。
Google 源的 key 路线细分为：CX 在 → 官方 Custom Search API（**已停止对新用户开放，2027-01-01 下线**）；
只有 key → [serper.dev](https://serper.dev)（第三方 Google 图片代理，现在还能申请）。
凭据取 `GOOGLE_API_KEY` + `GOOGLE_CX` / `SERPER_API_KEY` 环境变量（启动 studio 前 export），
CLI 另有 `--api-key` / `--cx`。

**中继的一次性设置**：Chrome 菜单 **视图 > 开发者 > 允许 Apple 事件中的 JavaScript**
（View > Developer > Allow JavaScript from Apple Events）。没开时任务日志会直接提示这一句。
另外两点要知道：抓取时会**短暂弹出一个 Chrome 窗口**（结束自动关闭，不会动你现有标签页），
以及 macOS 首次使用会弹「允许控制 Google Chrome」的授权（已授权过一次就不用再点）。

### X 源：借登录会话，但不碰浏览器

X 的实时时间线要登录。`x` 源不打开、不切换、不滚动 Chrome，而是：

1. 从 `~/Library/Application Support/Google/Chrome/*/Cookies` 里读 x.com 的 `auth_token` / `ct0`；
2. 用 macOS Keychain 里的 `Chrome Safe Storage` 密钥解密（Chrome 127+ 的 32 字节 host 前缀会校验后剥掉）；
3. 生成 `x-client-transaction-id`，带着 cookie 调 `https://x.com/i/api/graphql/...` 的 `UserByScreenName` + `UserTweets`；
4. 按 cursor 翻页，过滤转推与视频，取 `pbs.twimg.com` 原图。

这些 cookie 只发给 x.com，不写回 Chrome，也不落盘到本工具。想完全禁用登录会话、只用公开快照：
启动前 `export LDP_X_NO_SESSION=1`。GraphQL 有独立限流（429 会说明重试时间）。

## i2i 配对数据集（Fizgig Edit LoRA）

i2i 与 t2i 是两套独立流水线。数据集创建时选择 i2i，之后类型只读：

1. 数据集库「新建」→ 先选 T2I 或 I2I，创建空数据集（采集/导入不在新建时决定）：
   - T2I 进入「开始」页，采集与导入随时自由选择；
   - I2I 进入配对页，左右两侧导入，或用「从已有采集」按同名文件配对；
2. 配对页左右两侧分别导入 start / end，支持 Ctrl+V、拖入文件/图片、选择文件夹；
3. 左右各点一张，点「配对 ⏎」或按 Enter；两张图从面板移除并进入候选栏；
4. 未配对图可用缩略图右下角 × 移除；配对长宽比相差 > 2% 会被拒绝；
5. 「完成配对」写出 `data/raw/<name>/start`、`end`；普通模式两侧打标（内容描述），编辑数据集选择
   `instruction` 模式逐对写英文祈使句；指令模式可先 `analyze + dry_run` 查看 diff、退化 pair、
   打码类型建议和超尺寸提示，再正式写入；
6. 「组装」把 end 写成 `data/dataset/<name>/0000.jpg + .txt`，start 写成 `_control/0000.jpg`；
7. Fizgig 训练只显示支持 Edit LoRA 的系列，上传两个文件夹并把 `_control` 作为 Originals folder。

打标页会按 pair 显示 start/end 缩略图、两侧 caption / instruction、分辨率和已打标状态；
可按「缺少 caption / 指令」或「已有编辑指令」筛选。

i2i 的 start caption 只存档；Fizgig 训练使用 end caption。编辑数据集用 instruction 模式把
同一 pair 的指令写进 start/end 的 `.txt`，不修改 `captions.json`；写入前旧值保存在
`_i2i/instruction.prev.json`，可一次性回滚。`studio_i2i_build` 优先复制逐对 `.txt` 到
image_dir 与 `_control/`。
本期 i2i 不做裁剪/几何整理/放大，要求配对图已同裁剪、同比例。
如果裁剪后的 start 图因 inbox 已有同名文件而变成 `0018_1.png`，在配对页手动选择 `0018_1.png`
与 end `0018.png`；MCP 对应 `studio_i2i_add_pair`，旧尺寸图可用 `studio_i2i_remove_inbox` 清理。

## 目录结构

```
latent-forge/
├── AGENTS.md            # 归档/产物命名与位置约定
├── server.py            # FastAPI 后端（任务/进度/数据集 API）
├── frontend/            # React 19 + TS + Vite 前端（CSS Modules，构建到 dist/）
│   └── packages/studio-ui/  # 可复用主题、控件、弹层与工作台外壳
├── ldp/                 # 流水线引擎（fetch/caption/build/serve）
│   ├── agent.py         # Pi Agent sidecar 的会话与事件桥
│   ├── cli.py           # 命令行入口
│   ├── modal_runtime.py # Modal deploy / app stop / Fizgig 唤醒与自动释放
│   └── mcp_server.py    # MCP 工具（stdio，见 docs/mcp.md）
├── pi_runtime/          # 项目锁定的 Pi Agent Node sidecar（pi-agent-core/pi-mcp）
├── docs/                # 设计、接口、工作流与任务记录
├── data/
│   ├── raw/<任务名>/     # 原图 + meta.jsonl + captions.json（可换参数重新 build）
│   ├── dataset/<任务名>/ # kohya 格式：0000.<ext> + 0000.txt（保留 png/webp 原扩展名）
│   ├── review/<任务名>/  # 联系表/审核记录；folders.json 是纯审核侧虚拟分组
│   ├── raw/<任务名>/_hr_src/  # SeedVR2 未裁放大图
│   ├── raw/<任务名>/_hr/      # 最终裁剪放大图（训练使用）
│   ├── raw/<任务名>/crop_state.json  # 裁剪记录与批次完成状态
│   ├── exports/         # 导出 zip + sidecar manifest（dataset/sources/curate/captions…）
│   ├── train_outputs/<archive-id>/ # LoRA 本机缓存（普通 tq_*，工作流 wf_*；最终以 HF 为准）
│   ├── train_samples/<queue-id>/  # 测试/正式训练样例的本地缓存
│   ├── train_prepared/  # 训练前请求/规划快照
│   ├── train_queue.sqlite3 # 全局训练队列（WAL/SHM 为运行时文件）
│   ├── .thumbs/         # 缩略图缓存（可丢弃，随时重建）
│   ├── modal.json       # 本机 Modal 启动配置（不含代理令牌）
│   ├── modal_state.json # 启动阶段、日志和自动释放状态
│   ├── fizgig.json      # Fizgig 实例（URL/令牌 + 启动器）与训练默认值（0600）
│   ├── comfyui.json     # ComfyUI 实例（地址/令牌/门控/工作流）（0600）
│   ├── fizgig_process_state.json # Fizgig 启动器运行状态与日志
│   ├── caption.json     # 打标后端与 LLM API Key（0600）
│   ├── hf_backup.json   # Hugging Face 归档配置
│   ├── workflows.json   # Agent 工作流状态、步骤、日志和人工等待点
│   ├── agent_model.json # Studio 选择的 Pi Agent 模型（只影响新建对话，0600）
│   ├── model_provider_settings.json # 辅助模型默认 Provider/Model
│   ├── model_providers.json  # 辅助模型 Provider 与本地密钥（0600）
│   ├── backups/         # 配置备份（含密钥时 0600）
│   ├── migrations/      # 旧 JSON/SQLite 迁移墓碑
│   └── agent/           # Agent 会话、Pi 快照、workspace，以及 runtime/ 独立 Pi 配置（auth 0600）
├── artifacts/           # 实验产物（gitignored；可丢弃，需 manifest）
└── models/              # JoyCaption GGUF 与 privacy_detection/ 模型缓存（gitignored）
```

> 命名说明：产品名、仓库目录、GitHub repo、launchd 标签（`com.latent-forge`）和
> MCP server id（`latent-forge`）统一为 **Latent Forge**。唯一例外是 Modal 上已经部署的
> Fizgig app（`modal-fizgig`）与它所在的工作区资源：那属于远程基础设施名，改名要重新
> `modal deploy`，与本地目录无关。
>
> 从旧目录 `lora-dataset-studio` 迁移过来的机器：`data/dataset_info.json` 与
> `train_network.toml` 里的绝对路径已随迁移重写；如果还有别的脚本硬编码了旧路径，
> 用 `rg 'lora-dataset-studio' ~/Projects` 找出来改掉即可。

> 归档文件（LoRA、样例、导出 zip、实验产物、配置备份）的命名与位置以
> [AGENTS.md](AGENTS.md) 为准；`data/` 与 `artifacts/` 都已被 Git 忽略，禁止 `git add -f`。

## 隐私与本地数据

公开文档只描述通用能力，不列出真实数据集名、触发词、队列 ID、训练产物、目录大小、服务器地址或凭据。

- `data/` 与 `artifacts/` 已被 Git 忽略；真实溯源信息保留在本机 manifest、`dataset_info.json` 和 `items.json`。
- 不要提交 API Key、令牌、Cookie、审核联系表、训练样例、LoRA 权重或私有服务器地址。
- 含凭据的配置必须使用 `0600` 权限；任何曾经暴露过的令牌都应轮换。
- 发布前请用 `rg` 检查 diff 与文档中的私有名称/路径，并按 [AGENTS.md](AGENTS.md) 的归档审计流程检查 manifest 与权限。

## 已知限制

- 真实 ComfyUI + SeedVR2 端到端验证依赖本地 GPU/后端，不在 CI 中运行。
- 视频「先放大再抽帧」尚未实现；当前仍使用审核页截帧。
- 训练配置在本地目标机器验证，不在 CI 中验证。
- i2i 目前要求预裁剪、同比例配对图。
- 自动归档孤儿/重复审计尚未实现。

## Roadmap

- 增加 `scripts/archive_audit.py --dry-run`：报告孤儿输出、重复数据集、缺失 manifest 与过宽权限。
- 为已有导出、训练产物补齐 manifest。
- 统一导出与 checkpoint 命名，并提供 dry-run 迁移方案。
- 增加 raw → curate → upscale → assemble → LoRA → Hugging Face 的 lineage。
- 在 UI/API 中增加归档清单视图。

## API

- **标注数据集**：`POST/GET /api/annotation-datasets` · `GET /api/annotation-datasets/{id}` ·
  `GET/POST /api/annotation-datasets/{id}/annotations` ·
  `PATCH/DELETE /api/annotation-datasets/{id}/annotations/{annotation_id}`（`PATCH` 支持
  `expectedUpdatedAt`，过期修改或源图不可用返回 `409`） ·
  `POST /api/annotation-datasets/{id}/export`（`POST /api/collections/{id}/export` 同样支持）。
  从检测结果创建独立集合，仅保存源资产链接与标注文件，不复制源图；拒绝加入训练队列或作为
  T2I/I2I 合并来源。导出默认仅含标注文件与源图引用/哈希，`includeImages: true` 才携带源图；
  ASCII 时间戳 ZIP + sidecar manifest，先 `.part` 校验后 rename，不覆盖同名文件。
  旧克隆资产数据集可通过 `POST /api/annotation-datasets/migrate?dryRun=true|false` 迁移。
- `GET /api/server` 打标服务状态 · `GET /api/version` 版本
- `GET /api/thumb?path=dataset/<名>/<file>&w=360` 缓存 WebP 缩略图（也支持 `raw/<名>/<file>`；
  网格专用，原图仍走 `/data/...`）
- **Agent**：`GET /api/agent/status` · `GET/POST /api/agent/sessions` ·
  `GET/PATCH/DELETE /api/agent/sessions/{id}` · `POST .../messages` · `POST .../cancel` ·
  `GET /api/agent/mcp` ·
  `GET /api/agent/models` · `PUT/DELETE /api/agent/model` ·
  `GET/PUT /api/agent/auth` · `DELETE /api/agent/auth/{provider_id}`（独立运行时认证；
  `PUT` 带 `base_url` 时保存 Custom Provider，Key 只写不读、可留空表示无 Key） ·
  `WS /ws/agent/{id}`（仅本机；消息与工具事件持久化在 `data/agent/`）
  · **辅助模型**：`GET/PUT /api/model-settings` · `GET/POST /api/model-providers` ·
  `PUT/DELETE /api/model-providers/{id}` · `GET .../models?refresh=` · `POST .../test`
- `GET/PUT /api/settings` 界面控件状态持久化（`PUT` 保存，`POST` 等价供 sendBeacon 使用）
- `POST /api/jobs` 创建任务（`sources: [{name, tags}]` 每源独立标签，多源并行抓取；
  `upscale: true` 开启流水线自动放大步，`preset` 可选；同名数据集进行中时拒绝）
- `GET/POST /api/jobs/{id}/review` 审核列表/提交（`action: "approve" | "refetch"`，
  refetch 把已删除/已排除的数量重新抓取替换并循环审核；
  **approve 需先过裁剪门禁**：没有本轮的 `crop_done` 标记时返回 400，
  「确认，开始打标」在界面上同样是禁用的）；响应含 `rejected` 当前批次已排除文件名，
  列表始终展示 raw 中全部活动媒体（`review_files` 仅是历史快照提示，不作为图片操作白名单） ·
  `POST /api/jobs/{id}/review/reject` 批量排除 `{files: string[]}` ·
  `POST /api/jobs/{id}/review/restore` 批量恢复已排除文件名 ·
  `POST /api/jobs/{id}/review/{file}/duplicate` 复制本轮图片为新的 `NNNN.<ext>` 条目
  （caption 一并复制，副本立即加入当前审核视图；若数据集已组装，也会同步追加
  `items.json` / `dataset_info.json`。已排除项不可复制，需先恢复）·
  `POST /api/jobs/{id}/crop-done` 标记本轮裁剪完成（仅审核阶段；补抓的新一批会重置）·
  `DELETE /api/jobs/{id}/review/{file}` 删除单个媒体（立刻移入 `_rejected/`）·
  `POST /api/jobs/{id}/review/{file}/crop` 桶裁剪（`{x,y,w,h}` 取当前图的比例框，
  就地裁剪、原图备份 `_original/`、失效 `_norm`/`_hr` 衍生图，返回新尺寸与进桶估计）·
  `DELETE /api/jobs/{id}/review/{file}/crop` 恢复原图 ·
  `POST /api/jobs/{id}/preset` 审核阶段改训练底座（`{preset}`，`""` = 不启用）·
  `POST /api/jobs/{id}/cancel` 取消（仅审核阶段）
- `GET/POST /api/review/{name}/folders` 读取/新建虚拟文件夹；
  `PATCH/DELETE /api/review/{name}/folders/{folder_id}` 重命名/删除（删除只解除分组）·
  `POST /api/review/{name}/folders/move` 批量移动 `{files: string[], folder_id}`；
  `folder_id: null` 或 `"unfiled"` 表示移出文件夹。元数据原子写入
  `data/review/<name>/folders.json`，损坏时降级为空分组并保留坏文件供诊断；这些内容
  不进入任何数据集导出 zip。
  · `POST /api/review/{name}/export.zip` 下载所选审核图片的扁平 zip；
  `POST /api/review/{name}/export` 把所选图片写入本机目录（新建时间戳子目录 + `manifest.json`，
  仅限本机调用）。视频和已排除项不会导出；活动原图不受 `review_files` 快照限制；
  不传 `job_id` 时可导出数据集原图审核模式中的图片。`POST /api/jobs/{id}/review/export[.zip]`
  是同一能力的任务路径别名。
- `WS /ws/jobs/{id}` 实时事件
- `GET /api/datasets` 列表（合并进行中/中断恢复/未登记任务，live 卡片含 stage/progress）
  · `GET /api/datasets/{name}` 明细（已组装返回 `built: true`、`mtime`、`last_sync` 和
  `pending_sync: {count, files[]}`；`pending_sync` 只列顶层 raw 图片与 `items.json.src` 的差集，
  不打开图片，也不包含 `_rejected` / `_original` / `_hr` / `_hr_src` / `_norm`；未组装时返回原始抓取视图，
  `has_raw` = 是否还有原始采集目录。已组装明细还返回 `needs_rebuild` / `stale` /
  `stale_reason` / `missing_from_raw` / `rejected_raw`，原图增删改后提示重建但不阻止继续操作）
- `PATCH /api/datasets/{name}/items/{file}` 编辑标注 · `DELETE` 删除单图 ·
  （若存在 raw 源图，会将其移入 `_rejected/` 可恢复，并标记数据集待重建）
  `POST .../items/{file}/duplicate` 复制为下一个空闲 `NNNN.<ext>`（流式 `.part` 写入，
  同步更新 `items.json` / `dataset_info.json`，不覆盖已有文件；裁剪状态与 `_original/` 一并复制，
  i2i 单张会返回 409，需复制整个 start/end 配对）
- `POST /api/datasets/{name}/items` 上传 · `POST .../items/{file}/recaption` 重打标
- **i2i 指令**：`POST /api/datasets/{name}/i2i/caption` 在普通 caption 任务之外支持
  `{mode:"instruction", analyze?, dry_run?, skip_degenerate?, instructions?, template_pool?,
  per_template?, assignment?, keep_clause_prob?, seed?, max_words?, language?, banned_words?,
  preview_pairs?}`。instruction 同步完成、不创建 job，返回逐对 diff / censoring_type /
  退化与超尺寸提示；写入 start/end 的 `.txt`，旧值存 `_i2i/instruction.prev.json`。
  `POST /api/datasets/{name}/i2i/instruction/rollback` 一次性恢复旧值。
- `POST /api/datasets/import` 导入 kohya 成对目录（`{source_dir, name?, trigger?}`；
  复制进 `data/raw/<名>` 并立刻组装，返回导入/跳过/近重复统计；同名已有 409，目录不存在 400）
- `POST /api/datasets/import/upload` 浏览器导入（multipart `files` + `name` + `trigger`）：
  选中的文件夹（相对路径当文件名传）或单个 `.zip` 会先落到临时目录再走同一条导入路径，
  zip 里的目录层级与 `__MACOSX` 会被忽略、同名文件计入 `skipped`
- `GET /api/raw/{name}` 某个采集的原图清单（裁剪工作台用：顶层 `preset`，`items` 带媒体/尺寸/
  是否已裁剪；处理后 URL 可用 `cropV` 失效缓存；另返回 `rejected` / `rejected_count`）
  · `POST /api/raw/{name}/reject` 批量排除 `{files}`（移入 `_rejected/`，不覆盖、失效
  `_norm`/`_hr`/`_hr_src` 衍生、标签 verdict 更新为 reject）·
  `POST /api/raw/{name}/restore` 批量恢复已排除图片（不覆盖活动文件，恢复标签 verdict 为 keep）
  · `POST /api/raw/{name}/{file}/crop` 数据集级裁剪（无需审核任务，就地裁 + `_original/` 备份 +
  失效 `_norm`/`_hr`；`{x,y,w,h}` 取当前图比例框）· `DELETE .../crop` 恢复原图
- `GET /api/datasets/{name}/crop` 放大图裁剪清单（`_hr_src` 为源、`_hr` 为最终）·
  `POST/DELETE /api/datasets/{name}/{file}/crop` 裁剪/恢复放大图 ·
  `POST /api/datasets/{name}/crop-done` 完成本轮裁剪
- `POST /api/datasets/{name}/stages/fetch` 补抓（`{count}`，走审核后增量并入）
  · `POST /api/datasets/{name}/sync-pending` 把 `pending_sync` 中的原图增量并入已组装数据集
  （复用 `append_to_dataset`，只追加 `src` 不存在的新条目并保留现有编号/caption；重复调用幂等，
  返回 `appended`、`counts` 与最新 `pending_sync`）
  · `POST /api/datasets/{name}/stages/caption` 重跑打标（`{mode?, force?}`；上游裁剪/放大未完成时
  在响应的 `warnings` 中提醒，仍允许执行）
  · `POST .../stages/normalize` 几何整理（`{preset, no_trim?, force?}`）
  · `POST .../stages/pack` 生成训练包（`{preset, repeats?, batch_size?, tag_dropout?}`）
  · `POST .../stages/upscale` 等比放大（`{preset, base_url?, workflow?, force?}`，返回 job_id；
  产物写 `_hr_src`，`workflow` 留空用内置精简 SeedVR2 图）
- `GET /api/presets` 训练底座预设列表（`resolution` / `bucket_min|max` / `bucket_reso_steps` /
  `upscale_short_edge`）；`POST /api/jobs` 与阶段接口都接受 `preset`（`""` = 不启用）
- `GET/PUT /api/comfyui` ComfyUI URL/代理令牌（令牌不回传）· `POST /api/comfyui/test` 测试/唤醒 ·
  `GET /api/comfyui/status` 兼容旧客户端
- **打标后端**：`GET/PUT /api/caption` 选择内置 JoyCaption 或 OpenAI 兼容 LLM（API Key 不回传）
  · `POST /api/caption/models` 按 Provider / Base URL 发现模型
  · `POST /api/caption/test` 检测 · `POST /api/caption/start|stop` 启停本地服务
- **隐私部位检测**：`POST /api/privacy-detection/jobs` 创建批量检测任务
  （`assetIds` / `collectionIds` / `files`，可选 `confidence` / `device`）·
  `GET /api/privacy-detection/jobs` 列表 · `GET /api/privacy-detection/jobs/{id}` 状态、进度与逐图结果 ·
  `POST /api/privacy-detection/jobs/{id}/cancel` 取消 ·
  `POST /api/privacy-detection/save` 与 `POST /api/privacy-detection/jobs/{id}/save` 将人工确认后的
  `detections` 与显式 `assetIds`（支持零标注图片）保存为新建（`name`）或已有（`datasetId`）
  标注数据集，已有链接幂等跳过，响应返回 `addedAssets` / `addedAnnotations` / `totalAssets` /
  `totalAnnotations`，名称冲突返回 409 且不覆盖 ·
  `GET /api/privacy-detection/models` 模型缓存状态 · `POST /api/privacy-detection/models/download`
  幂等下载并校验固定 commit 的 bbox 回退权重（无 body 兼容旧行为；带 `name`/`url`/`kind` 时按
  http/https 链接下载并校验）· `PATCH /api/privacy-detection/models/{id}` 激活/停用 seg 或 bbox
  模型 · `POST /api/privacy-detection/models/{id}/download` 重新下载修复 · `DELETE /api/privacy-detection/models/{id}`
  删除本地模型（活跃任务占用返回 409）；检测计划优先使用激活 seg 与 bbox，未激活时兼容内置 bbox
  与 seg 缓存（详见 [docs/privacy-detection.md](docs/privacy-detection.md)）
- **遮一下（Mask Desk）**：`GET /api/mask-desk/collections` · `POST /api/mask-desk/sessions/open-collection|open-asset|open-image` ·
  `POST /api/mask-desk/sessions/{id}/masks`（追加/替换马赛克、模糊、条带、心形区域）· `GET /api/mask-desk/sessions/{id}/preview` ·
  `POST /api/mask-desk/sessions/{id}/export-image`（导出原尺寸本地文件）· `POST /api/mask-desk/export`
  （工作区新资产导出：单图目标集合或新建集合、`operationId` 幂等重试、`forceNew` 另建）·
  `DELETE /api/mask-desk/sessions/{id}`。区域使用预览像素坐标；拒绝覆盖原资产、标注与合并只读集合。
- **Fizgig 进程启动器**：`GET/PUT /api/fizgig/process` · `POST /api/fizgig/process/start|stop`
  本机/SSH 命令、健康检查、日志与超时
- **Fizgig 训练**：`GET/PUT /api/fizgig` 连接状态/保存 URL 与代理令牌
  · **Modal 生命周期**：`GET/PUT /api/modal` 启动配置 · `POST /api/modal/start` 部署并唤醒 Fizgig
  · `POST /api/modal/stop` 停止应用、释放 GPU
  · `POST /api/fizgig/upload` 上传已组装数据集 · `POST /api/fizgig/train` 规划并启动训练
  · `GET /api/fizgig/run?since=` run 状态与增量日志 · `POST /api/fizgig/stop` 停止
  · `GET /api/fizgig/outputs` 输出 LoRA/checkpoint · `GET /api/fizgig/download?path=` 代理下载
  · **全局队列**：`GET/POST /api/train/queue` · `POST /api/train/queue/{id}/approve|stop|retry`
  · `POST /api/train/queue/{id}/continue` 从最新 checkpoint 续训到更大的总 epochs
  · `POST /api/train/sample-prompts` 用已配置模型生成多条采样 prompt
  · `GET /api/train/queue/{id}/samples` 与 `.../sample?path=`
  · `POST /api/train/queue/{id}/download-outputs` 兼容接口：把正式训练 safetensors
    拉到本机缓存（界面主路径是 HF 归档链接）
- **Agent 工作流**：`GET/POST /api/workflows` · `GET /api/workflows/{id}`
  · `POST /api/workflows/{id}/resume|approve-test|cancel|retry`
- `POST /api/datasets/{name}/recover` 恢复未登记采集（审核 → 打标 → 组装）
  · `DELETE /api/raw/{name}` 丢弃未登记采集记录
- `DELETE /api/datasets/{name}` 删除数据集（`?raw=1` 同时删除 `data/raw/<name>` 原始采集，
  否则数据集库会留一张「未登记」卡片）· `POST /api/datasets/{name}/rebuild` 重建
  · `GET /api/datasets/{name}/export` 导出 .zip（已组装的图片 + txt 成对文件，
  `filename*` 支持中文名；未组装报 400）· 可选 `?trigger=` 给包里每行 caption 前置触发词，
  统一为 `触发词, 描述`（英文逗号 + 空格），行首已有该词不重复，磁盘上的数据集不变

## 故障排查

- 页面打不开：确认 uvicorn 进程存活；端口占用换 `--port`
- **改完后端没生效**：先 `./start.sh status`（或看界面右上角），显示「代码已更新 · 需重启」时
  用 `./start.sh restart` 或 `./start.sh web --restart`；开发期建议 `./start.sh web --reload`，改 `server.py` / `ldp/*.py`
  会自动重启，不需要手动 kill。`restart` 发现还有任务在跑会拒绝执行（避免打断打标/采集），
  确实要中断再加 `--force`
- **`killport 8000` 提示 freed，再启动还是 "address already in use"**：
  先查谁占着：`lsof -nP -iTCP:8000 -sTCP:LISTEN`。本项目**只有一个启动入口（uvicorn）**，
  杀掉旧进程再启动即可；若机器上曾经注册过 launchd 服务 `com.latent-forge`
  （`KeepAlive=true`，杀掉后毫秒级重新拉起抢回端口），先彻底卸载再手动启动：

  ```bash
  launchctl bootout gui/$(id -u)/com.latent-forge   # 已卸载过会报 "No such process"，无妨
  rm -f ~/Library/LaunchAgents/com.latent-forge.plist
  ```

  同理，**手动 uvicorn 还在运行时不要再注册 launchd**，否则两边抢端口（bind 失败的那边
  crash-loop，页面可能连的是旧进程）。改了 `server.py` 必须重启 uvicorn；前端源码修改由
  `./start.sh dev` 热更新，或重新运行 `./start.sh` 自动构建。
- 打标卡住：首次启动 llama-server 需 ~20s Metal 编译；看日志里的「打标服务就绪」
- danbooru 403：本工具已用诚实 UA 处理；仍失败多为代理/网络问题
- 想复用 LM Studio：先加载 JoyCaption GGUF，任务运行时它会自动探测 8765/1234 端口，
  或手动 `ldp caption --base-url http://localhost:1234/v1`
