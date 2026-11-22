# 训练阶段：Modal Fizgig

Studio 的「训练」页连接已部署的 [`modal-fizgig`](https://github.com/shootthesound/Fizgig)
（`~/Projects/Code/jupyter-nbs/modal/modal-fizgig`），把已经审核、打标、组装好的
`jpg + txt` 数据集交给 Fizgig，在 Modal GPU 上训练 LoRA。

## 连接

Modal 上的 Fizgig 只有一层认证：**Modal proxy auth**。`requires_proxy_auth=True`
的 Web endpoint 在请求到达容器前校验 `Modal-Key` / `Modal-Secret`（或等价的
`Authorization: Bearer wk-…ws-…` header）；Fizgig 本身不再设置第二道登录密码。
页面里的 `fizgig-token` 只是防跨站请求的进程级令牌，不是登录凭据。

打开 `训练 → 连接设置`，填写：

- Fizgig Web URL：`modal deploy` 输出的 `https://…modal.run`
- Modal 代理令牌：

```bash
modal workspace proxy-tokens create --name lora-dataset-studio
```

把输出的 `wk-…` 与 `ws-…` 拼成 `wk-…ws-…` 填入，或直接填
`Authorization: Bearer wk-…ws-…`。连接配置只保存在本机 `data/fizgig.json`
（权限 `0600`），不会出现在浏览器响应或 MCP 工具结果里。不需要再创建
`fizgig-web-password` Secret，也不需要填写 `FIZGIG_PASSWORD`。旧配置里的
`password` 字段会被忽略，并在下次保存连接时移除。

## 训练流程

1. 「组装与导出」确认 `built=true`、caption 全覆盖。
2. 「训练」选择 Fizgig 模型系列（Krea 2 / MOSS-Image / MiniMax H3 / …）。
3. 默认策略是「先测试」：队列先跑 **0.25 MP / 2 epochs** 的低分辨率测试；
   也可以明确选「直接正式」跳到高分辨率。
4. 点「加入测试队列」。Studio 把数据集打成 zip，上传到 Fizgig 的训练文件夹，
   调用 `/api/plan` 做启动检查，再调用 `/api/start`。
5. 测试完成后队列项停在 `waiting_approval`，样例图从 Fizgig 的
   `/api/samples` 读取并通过本机后端代理；用户查看后点
   「通过测试，排正式训练」，正式训练才进入队列。
6. 进度来自 `/api/run`，日志来自 `/api/log` 的 SSE 增量；停止用 `/api/stop`，
   已保存的 epoch 不会删除。
7. 输出来自 `/api/outputs`；下载链接经本机后端代理，不把 Modal/Fizgig
   凭据交给浏览器。

训练队列是**全局的**：`#/train`（顶栏「训练队列」）列出所有数据集的测试/正式 run，
一次只跑一个 GPU run；项目页只负责把数据集加入队列。

训练会占用 Modal GPU 并按分钟计费；页面会明确提示，Agent 也只有在用户明确要求时才会
调用 `studio_train_enqueue`。

## Agent 工具

| 工具 | 作用 |
|---|---|
| `studio_fizgig_status` | 连接、GPU、当前 run、远端数据集与输出 |
| `studio_fizgig_upload` | 上传当前 Studio 数据集 |
| `studio_fizgig_run` | run 状态与增量日志 |
| `studio_fizgig_stop` | 停止当前 run |
| `studio_fizgig_outputs` | LoRA 与 epoch checkpoint |
| `studio_train_queue` | 跨数据集的全局队列 |
| `studio_train_enqueue` | 加入 test/formal 队列 |
| `studio_train_approve` | 看样例后确认正式训练 |
| `studio_train_stop` / `studio_train_retry` | 停止 / 重试队列项 |
| `studio_train_samples` | 测试/正式 run 的样例图片 |

## 接口

- `GET/PUT /api/fizgig`：读取/保存连接与训练默认值；返回体不含代理令牌。
- `POST /api/fizgig/upload`：`{name}`，把 `data/dataset/<name>` 上传为 Fizgig 训练文件夹。
- `POST /api/fizgig/train`：`{name, family, lora_name, epochs, megapixels, preset, sample_prompt, upload, force}`。
- `GET /api/fizgig/run?since=`：`{run, logs, next}`。
- `POST /api/fizgig/stop`：停止当前 run。
- `GET /api/fizgig/outputs`：输出 run 与文件（带 `download` URL）。
- `GET /api/fizgig/download?path=`：仅允许输出目录中的 `.safetensors`。
- `GET /api/train/queue`：全局队列、计数与当前 run。
- `POST /api/train/queue`：`{name, strategy: "test"|"formal", family, lora_name, epochs, megapixels, preset, sample_prompt}` 入队。
- `POST /api/train/queue/{id}/approve`：`{epochs?, megapixels?}`，测试通过后创建正式队列项。
- `POST /api/train/queue/{id}/stop` / `retry` / `DELETE`：停止、重试或移除。
- `GET /api/train/queue/{id}/samples` 与 `.../sample?path=`：样例清单与图片代理。
