# 训练阶段：Fizgig 与 Modal

Studio 的「训练」页可以连接本机、SSH 主机或 Modal 上的
[`modal-fizgig`](https://github.com/shootthesound/Fizgig)
（默认探测 `~/Projects/Code/jupyter-nbs/modal/modal-fizgig`），把已经审核、打标、组装好的
`jpg + txt` 数据集交给 Fizgig 训练 LoRA。工作台设置拆成「Fizgig 训练」和「Modal 启动」：
前者按实例管理 Fizgig 连接与进程启动器（可存多套，训练用「设为当前」的那一套），
后者管 Agent 唤醒 Modal 的部署参数；启停集中在「后端控制」页。

## 连接 Fizgig

「工作台设置 → Fizgig 训练」里每个实例保存下面这些字段，左列切换实例，底部可新增或删除：

| 字段 | 作用 |
|---|---|
| `Fizgig Web URL` | 例如 `https://…modal.run` 或 `http://127.0.0.1:18081` |
| `代理令牌` | Modal 代理令牌 / 后端鉴权令牌；只保存在本机 `data/fizgig.json` |
| `SSH host` | 留空=本机；例如 `myhost` 时通过 SSH 执行启动/停止命令 |
| `工作目录` | 本机或远端执行命令前的 `cd` 目录 |
| `启动命令 / 停止命令` | 启动 Fizgig 进程或隧道；停止命令负责关闭进程 |
| `健康检查 URL` | 留空时使用 Fizgig Web URL |
| `启动 / 停止超时` | 等待进程就绪或退出的秒数 |

一个实例的启动器配置跟着它保存到 `data/fizgig.json` 的 `instances[].launcher`，
运行状态和日志保存到 `data/fizgig_process_state.json`（均为 `0600`）。

## 一键启动 Modal + Fizgig

「工作台设置 → Modal 启动」保存一套本机 Modal 启动配置：

| 字段 | 作用 |
|---|---|
| `modal-fizgig 目录` | 包含 `app.py`、`deployment_config.py` 的本地 checkout |
| `Modal CLI` | 留空时优先用项目 `.venv/bin/modal`，再找 `PATH` 里的 `modal` |
| `App 名 / profile / environment` | 传给 `modal deploy`，并用于 `modal app stop` |
| `GPU` | 写入 `MODAL_GPU`，默认 `L4->A10G` |
| `保活容器` | 写入 `FIZGIG_MIN_CONTAINERS`；训练期间建议 1 |
| `训练完成后自动释放` | 队列没有运行中、排队中或待确认测试后执行 `modal app stop` |

配置保存到本机 `data/modal.json`，运行状态和启动日志保存到
`data/modal_state.json`（均为 `0600`）。Fizgig URL 和代理令牌只在「Fizgig 训练」面板维护；
Modal 启动时发现的新 URL/令牌会自动写回 `data/fizgig.json`，不会进入浏览器返回体、
启动日志或 agent 工具结果。

点一次「启动 Modal + Fizgig」会依次：

1. 检查项目目录、`app.py` 和 Modal CLI。
2. 没有代理令牌时执行 `modal workspace proxy-tokens create --json` 并保存 Authorization。
3. 在 modal-fizgig 目录执行 `modal deploy app.py`，带上 profile / environment 和资源环境变量。
4. 更新 Fizgig URL，轮询 `GET /` 与 `/api/schema`，直到 Fizgig 的 GPU 容器真正接受请求。
5. 状态变为 `ready` 后，全局训练队列才会开始上传和训练。

如果 deploy 已成功但 Fizgig 在超时内没有就绪，Studio 会自动执行一次 `modal app stop` 回收
刚部署的应用，避免启动失败后继续空耗 GPU；回收也失败时卡片会保留「停止并释放」供手动重试。

这不是模拟任务；启动后会占用 Modal GPU 并按 Modal 规则计费。首次部署如果开启
「部署时预取模型」，镜像构建下载约 140 GB，可能持续很久；已经有 Volume 缓存时保持关闭。

启动流程、失败原因和最后 240 行日志可以在训练队列右侧检查器的「启动日志」里查看。
部署或唤醒过程中也可以点「取消启动」；Studio 会终止本机 Modal CLI 并执行一次 `modal app stop`。

如果日志停在 `Could not connect to the Modal server`，优先检查本机是否开启了 Clash/Surge
一类的系统代理。Modal CLI 使用 HTTP/2 gRPC，部分本地代理能转发普通 HTTPS，却会卡住
`api.modal.com` 的 gRPC 连接。Studio 会为 Modal 子进程自动追加
`NO_PROXY=api.modal.com,modal.com,.modal.com,.modal.run`，不需要手动改全局代理；如果仍然失败，
再检查代理的 TUN/增强模式或 Modal 服务状态。

## 连接

Modal 上的 Fizgig 只有一层认证：**Modal proxy auth**。`requires_proxy_auth=True`
的 Web endpoint 在请求到达容器前校验 `Modal-Key` / `Modal-Secret`（或等价的
`Authorization: Bearer wk-…ws-…` header）；Fizgig 本身不再设置第二道登录密码。
页面里的 `fizgig-token` 只是防跨站请求的进程级令牌，不是登录凭据。

打开 `工作台设置 → Fizgig 训练`（只想连接已有部署时，保存 URL 和令牌即可，不必点启动），填写：

- Fizgig Web URL：`modal deploy` 输出的 `https://…modal.run`
- Modal 代理令牌：

```bash
modal workspace proxy-tokens create --name latent-forge
```

把输出的 `wk-…` 与 `ws-…` 拼成 `wk-…ws-…` 填入，或直接填
`Authorization: Bearer wk-…ws-…`。连接配置只保存在本机 `data/fizgig.json`
（权限 `0600`），不会出现在浏览器响应或 MCP 工具结果里。不需要再创建
`fizgig-web-password` Secret，也不需要填写 `FIZGIG_PASSWORD`。旧配置里的
`password` 字段会被忽略，并在下次保存连接时移除。

如果勾选「缺少令牌时自动生成」，Studio 会在启动前创建 token。已有 token 被撤销或
workspace 开启 RBAC 导致 403 时，仍然可以手动生成并在配置里覆盖。

## 自动释放

训练队列持有 Modal 的生命周期，而不是单个数据集页面：

- run 处于 `uploading / starting / running`，或有排队项时，GPU 保持运行。
- `interrupted / paused` 项也会阻止自动停止，避免在 Studio 重启后误杀仍可能存在的远端 run。
- 队列排空后等待 `stop_grace_seconds`（默认 90 秒，给 Volume 最终提交留时间），然后执行
  `modal app stop <app_name> -y`。
- 停止只释放 app/GPU，不删除 Modal Volume；模型、数据集和 LoRA 仍可在下次启动后读取。
- 手动「停止并释放」会先确认；训练中的停止会中断当前 run，已提交的 epoch 保留。

## 训练流程

1. 「组装与导出」确认 `built=true`、caption 全覆盖。
2. 「训练」选择 Fizgig 模型系列（Krea 2 / MOSS-Image / MiniMax H3 / …）。
3. 点「加入训练队列」。Studio 把数据集打成 zip，上传到 Fizgig 的训练文件夹，
   调用 `/api/plan` 做启动检查，再调用 `/api/start`。
4. 进度来自 `/api/run`，日志来自 `/api/log` 的 SSE 增量；停止用 `/api/stop`，
   已保存的 epoch 不会删除。
5. 输出来自 `/api/outputs`；下载链接经本机后端代理，不把 Modal/Fizgig
   凭据交给浏览器。

训练队列是**全局的**：`#/train`（顶栏「训练队列」）列出所有数据集的训练 run，
一次只跑一个 GPU run；项目页只负责把数据集加入队列。
训练结束（`completed`）后，LoRA 下载入口统一来自
Hugging Face 归档：备份完成后用下拉框选择 `.safetensors`。备份验证成功后会自动删除本机
`data/train_outputs/<job>` 缓存和对应 Fizgig run，不再自动复制到本机；需要本地副本时再显式调用
`studio_train_download_outputs`。
启动时如果备份状态停在 `running` / `error` / `queued`，会直接从已有 Hugging Face 仓库读取
LoRA 文件列表，恢复下拉框，不会重新上传。

Colab Fizgig 训练期间每保存一个 epoch checkpoint 就会自动直传 Hugging Face；上传完成后会
立即合并进任务的 `hfBackup` 状态并推送到训练卡片，因此训练进行中也能在卡片上打开 HF 面板、
选择/下载最新已归档的 LoRA（不需要等整个训练结束）。

Agent 也可以创建持久工作流，把数据准备、Modal 启动、训练、产物下载和资源释放串起来；
状态与人工确认入口在 `#/workflows`，详见 [workflows.md](workflows.md)。

Modal 未就绪时，加入队列的任务会保持 `queued` 并显示原因，不会直接失败；启动完成后
队列自动继续。

训练会占用 Modal GPU 并按分钟计费；页面会明确提示，Agent 也只有在用户明确要求时才会
调用 `studio_train_enqueue`。

## 数据集内容缓存

远端同名文件夹不代表内容仍是当前版本：本地 rebuild 会保留 `data/dataset/<name>/`，
但 `image_35` 的 `.txt` 可能已经改过。Studio 因此给每次上传保存一份内容收据：

- 指纹算法 `sha256-tree-v1`：对数据集根目录下 Fizgig 会打包的图片与 `.txt` 按相对路径排序，
  逐项写入 `relative_path\0size\0sha256(content)`，再取整体 SHA-256。图片字节也参与哈希，
  所以同大小的图片替换同样会失效；mtime 不参与计算。
- 收据持久化在 `data/dataset_uploads.json`，按远端数据集名记录 `fingerprint`、`remote_name`、
  `remote_path`、`files`、`content_bytes`、`upload_bytes` 与 `uploaded_at`；队列 job 同时保存
  `dataset_fingerprint` / `dataset_cached` / `dataset_uploaded` / `dataset_remote`。
- `POST /api/train/queue` 与 `POST /api/train/queue/{id}/continue` 在复用远端数据集前重新计算
  本地指纹，并同时确认收据和远端 folder 路径；任一不匹配就重新上传。旧队列项缺少这些字段时
  按当前内容重算，不会因为远端路径相同而误用旧缓存。
- 返回 `dataset_cached: true|false`。需要上传时返回
  `dataset_uploaded: {files, bytes, dataset_files, dataset_bytes, control_files, control_bytes}`；
  `files`/`bytes` 是本次实际打包的图片数与 zip 字节数。内容未变时 `dataset_uploaded` 为 `null`。

## T2I 与 I2I 验证采样

- **T2I**：Studio 训练配置直接填写多行纯文本提示词，每行一条，写入 `samplePrompts`；
  不需要创建或选择图像验证集。留空时沿用训练集图片打标自动生成采样提示词。
  T2I 后端只解析 `samplePrompts` 或自动采样，不读取验证集图片，也不因 `valCollectionId` 缺失报错；
  即使旧调用方仍传入 `valCollectionId`，T2I 也会忽略它。
- **I2I**：继续使用 `i2i_val` 集合；每张参考图的 caption/编辑指令与参考图一一对应，
  通过 `valCollectionId` 关联后进入训练采样。
- `dataset_type="t2i_val"` 已从可创建/可编辑类型中移除；旧记录保留只读，仍可读取和导出，
  但不会出现在新建入口，也不会被 UI 或训练流程当作 T2I 验证集。若旧调用方把旧 `t2i_val`
  记录传给 I2I 的 `valCollectionId`，也会被忽略并回退到训练对指令/默认采样。

## 多参考图采样

`studio_train_enqueue` 可以把多张参考图各自配一条 prompt 送入 Fizgig：

```python
studio_train_enqueue(
    name="decensor_moss_edit", strategy="formal", family="moss_image",
    sample_reference_dataset="decensor_sample_refs",
    sample_pairing="one_to_one", sample_use_ref_captions=True,
    overrides={"SAMPLE_EVERY_N_EPOCHS": 3},
)
```

- `sample_reference_dataset` 指向 `data/raw/<name>` 或 `data/dataset/<name>`；
  `sample_reference_dir` 接受本地目录；`sample_references` 接受显式文件列表。
- `one_to_one` 按第 i 张图配第 i 条 prompt；`matrix` 做笛卡尔积并受 `sample_max_outputs` 限制；
  `first_only` 保持旧行为。
- `sample_use_ref_captions=true` 时优先读同名 `.txt`，缺失会回退到对应 prompt 并给 warning。
- 本地参考图先用 `ldp_import(name="decensor_sample_refs", source_dir=..., include_txt=true)`
  导入，才会把已接受图片的同名 `.txt` 一起带进 `data/raw/<name>/`；孤立 txt 不导入。
- 参考图（含同名 `.txt`）上传到 `/mnt/fizgig/datasets/sample_refs/<dataset>/`；同一内容哈希
  第二次入队跳过上传并返回 `cached: true`。
- 返回 `resolved_sample_references`、`sample_outputs_per_epoch`、`sample_warnings`；
  训练端按 `--sample_reference_dir` / `--sample_pairing` 配对，采样图文件名带 `_r{ref_idx}`。
- 多参考 plan 的文件名必须与 Fizgig 的参数契约一致：`--sample_reference_dir <remote>`、
  `--sample_pairing one_to_one|matrix|first_only`、`--sample_max_outputs <N>`，
  `--sample_prompts <本次 run 的 prompt 文件>`。prompt 文件按 `LORA_NAME` 生成（例如
  `sample/<LORA_NAME>_prompts.txt`），不得复用全局共享的
  `output_loras/sample/moss_image_edit_prompt.txt`。
- 本地参考图按 basename 排序后再写入 `resolved_sample_references`，与 Fizgig 的
  `sorted(os.listdir(--sample_reference_dir))` 一致；`one_to_one` 的 prompt 会跟随自己的
  参考图移动，避免远端把第 i 张图配到另一条 prompt。显式 `sample_references` 的输入顺序
  因此会被规范化，和上传目录的顺序相同。
- 没有显式参考图时仍沿用旧行为：不发送上述四个多参考参数，单参考 / 默认采样路径不变。

## 训练 overrides

`overrides` 以当前 family 的 Fizgig form schema 为准，支持 `FAMILY_PRECISION`、`OPTIMIZER_TYPE`、
`LEARNING_RATE`、`NETWORK_DIM` / `NETWORK_ALPHA`、`SAVE_EVERY_N_EPOCHS`、`COMPILE_BLOCKS`、
`BLOCKS_SWAP`、`GRADIENT_ACCUMULATION`、`STAGE_MP`、`MASKED_TRAINING` 和原有的
`SAMPLE_EVERY_N_EPOCHS`。值会按 form row 规范化：`check` 接受 `true`/`false`/`1`/`0`（字符串
`"false"` 不会当成真），整数/浮点转成数值，枚举转成 Fizgig 的 choice 标签；`FAMILY_PRECISION`
还接受 `bf16` / `int8` / `nf4` / `hqq` / `auto` 别名。该 family 没有的 key、非法枚举和非法数值
进入 `overrides_ignored` 并出现在 `warnings` 中。`dry_run` 返回的 `plan.train_cmd` 是训练阶段的
实际命令行，可直接核对 `--precision bf16` 等覆盖值。

## Agent 工具

| 工具 | 作用 |
|---|---|
| `studio_fizgig_status` | 连接、GPU、当前 run、远端数据集与输出 |
| `studio_fizgig_instance_list` | 全部 Fizgig 实例、在线状态、设备与错误原因 |
| `studio_fizgig_instance_activate` | 切换当前实例；失败不改 `active_id` |
| `studio_fizgig_instance_update` | 修改实例 URL/令牌并立即探测 |
| `studio_fizgig_upload` | 上传当前 Studio 数据集 |
| `studio_fizgig_run` | run 状态与增量日志 |
| `studio_fizgig_run_logs` | `studio_fizgig_run` 的同义名 |
| `studio_fizgig_stop` | 停止当前 run |
| `studio_fizgig_outputs` | LoRA 与 epoch checkpoint |
| `studio_train_queue` | 跨数据集的全局队列 |
| `studio_modal_config_update` | 修改 GPU / auto_stop / min_containers / scaledown_seconds |
| `studio_train_enqueue` | 加入 test/formal 队列；`train_mode` 取 auto / t2i / i2i，`control_dataset` 指定远端控制集，`on_conflict=fail\|suffix\|overwrite` 处理同名输出，`overrides` 回显实际生效项；`sample_reference_dataset` / `sample_reference_dir` / `sample_references` + `sample_pairing` 指定多参考图采样 |
| `studio_train_approve` | 看样例后确认正式训练 |
| `studio_train_stop` / `studio_train_retry` | 停止 / 重试队列项 |
| `studio_train_samples` | 测试/正式 run 的样例图片 |

## 接口

- `GET /api/modal`：启动配置、解析后的 CLI/项目路径、阶段、日志、Fizgig 就绪与队列状态。
- `PUT /api/modal`：保存启动配置；可同时提交 `fizgig_url` 和 `proxy_token`。
- `POST /api/modal/config`：agent 用的 Modal 配置更新；校验 GPU 白名单并返回常驻计费提示。
- `POST /api/modal/start`：后台执行 deploy、令牌准备和 Fizgig 唤醒；立即返回当前阶段。
- `POST /api/modal/stop`：后台执行 `modal app stop`；也用于取消正在进行的启动。
- `GET/PUT /api/fizgig`：读取/保存连接与训练默认值；返回体不含代理令牌。
- `GET /api/fizgig/instances`、`PATCH /api/fizgig/instances/{id}`、`POST .../select`、`POST .../test`：实例列表、更新、切换与探测；切换失败不改当前实例。
- `GET/PUT /api/fizgig/process`：读取/保存本机或 SSH 进程启动器。
- `POST /api/fizgig/process/start|stop`：启动/停止 Fizgig 进程并轮询健康 URL。
- `POST /api/fizgig/upload`：`{name}`，把 `data/dataset/<name>` 上传为 Fizgig 训练文件夹。
- `POST /api/fizgig/train`：`{name, family, lora_name, epochs, megapixels, preset, sample_prompt, upload, force}`。
- `GET /api/fizgig/run?since=`：`{run, logs, next}`。
- `POST /api/fizgig/stop`：停止当前 run。
- `GET /api/fizgig/outputs`：输出 run 与文件（带 `download` URL）。
- `GET /api/fizgig/download?path=`：仅允许输出目录中的 `.safetensors`。
- `GET /api/train/queue`：全局队列、计数与当前 run。
- `POST /api/train/queue`：`{name, strategy: "test"|"formal", family, lora_name, epochs, megapixels, preset, sample_prompt, train_mode: "auto"|"t2i"|"i2i", control_dataset, on_conflict}` 入队。`train_mode=auto` 由服务端读取 `data/dataset/<name>/dataset_info.json`：`type: i2i` 或非空 `control_dir` 判为 i2i；i2i 未传 `control_dataset` 时复用已记录的 `control_dataset`，其次在 `_control/` 存在时用 `<name>_start`。解析后的实际控制集写入队列 job，后续 tick/approve/continue 不再按数据集名猜。返回 `dataset_cached`、`dataset_uploaded`、`dataset_fingerprint` 与 `dataset_remote`；`dry_run=true` 只做只读指纹判断，不上传。`on_conflict` 默认 `fail`，同名输出存在时返回 409 和 `conflict_details`；`suffix` 自动选下一个 `<name>_N` 并把实际 `resolved_lora_name` 写入 job；`overwrite` 只有显式选择时才保留原名并使用 Fizgig 的覆盖路径，不会由 Studio 删除文件。
- `POST /api/train/queue/{id}/continue`：`{target_epochs, mode: "after_current"|"now", confirm_stop}` 新增续训队列项。可选 `sample_reference_dataset` / `sample_reference_dir` / `sample_references` / `sample_pairing` / `sample_use_ref_captions` / `sample_max_outputs` / `sample_prompts` / `sample_prompts_exact` / `sample_every_n_epochs` 覆盖父 job；未传的 `sample_*`、`resolved_sample_references`、`sample_warnings` 与 `sample_refs_remote_dir` 从父 job 继承。续训前同样重新校验数据集指纹，返回 `dataset_cached` / `dataset_uploaded`；父 run 仍在跑时只读预检，真正上传在继续训练前完成。显式覆盖会重新解析参考图、prompt 配对与远端路径；续训调度（等待当前 run / `mode=now` 停止）不变。
- `POST /api/train/queue/{id}/approve`：`{epochs?, megapixels?, on_conflict?}`，测试通过后创建正式队列项；`on_conflict` 使用同一套 fail / suffix / overwrite 语义。`continue` 直接续接原 Fizgig run，不分配新的输出名，因此不接收 `on_conflict`。
- `POST /api/train/queue/{id}/stop` / `retry` / `DELETE`：停止、重试或移除。
- `GET /api/train/queue/{id}/samples` 与 `.../sample?path=`：样例清单与图片代理。

### Fizgig 运行中采样热更新（`POST /api/run/sample_override`）

Fizgig 运行中可以直接改下一轮预览的采样设置，无需重启训练；Studio 客户端封装为 `FizgigClient.set_sample_override(prompts, **options)`：

- 请求字段：`on`、`prompts`（换行拼接）、`seed`、`width`、`height`、`steps`、`cfg`、`turbo`（Turbo strength）、`every`（每 N epoch 采样）、`until` / `after`（可选的后段 cadence）、`look`、`checkpoint`。
- `on: false` 只是撤销 override，让当前 run 回到它启动时的 prompt/cadence，**不会关闭采样**。
- 要取消当前 run 后续采样：保持 `on: true`，把 `every` 设成大于剩余 epoch 的值（例如 `9999`）；剩余 epoch 不再触发预览。
- 返回 `{"ok": true, "on": true}`；Fizgig 日志会出现 `[sample override] active - ...`。
