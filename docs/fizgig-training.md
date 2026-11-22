# 训练阶段：Modal Fizgig

Studio 的「训练」页连接已部署的 [`modal-fizgig`](https://github.com/shootthesound/Fizgig)
（`~/Projects/Code/jupyter-nbs/modal/modal-fizgig`），把已经审核、打标、组装好的
`jpg + txt` 数据集交给 Fizgig，在 Modal GPU 上训练 LoRA。

## 连接

Modal 上的 Fizgig 有两层认证：

1. **Modal proxy auth**：`requires_proxy_auth=True` 的 Web endpoint 需要工作区代理令牌。
2. **Fizgig 密码**：页面里的 `fizgig-token` 换成 `/api/login` 的会话 cookie。

打开 `训练 → 连接设置`，填写：

- Fizgig Web URL：`modal deploy` 输出的 `https://…modal.run`
- Fizgig 密码：即部署时的 `FIZGIG_PASSWORD`
- Modal 代理令牌：

```bash
modal workspace proxy-tokens create --name lora-dataset-studio
```

把输出的 `wk-…` 与 `ws-…` 拼成 `wk-…ws-…` 填入，或直接填
`Authorization: Bearer wk-…ws-…`。连接配置只保存在本机 `data/fizgig.json`
（权限 `0600`），不会出现在浏览器响应或 MCP 工具结果里。

## 训练流程

1. 「组装与导出」确认 `built=true`、caption 全覆盖。
2. 「训练」选择 Fizgig 模型系列（Krea 2 / MOSS-Image / MiniMax H3 / …）。
3. 设置 LoRA 名、epochs、目标 MP、预览 prompt；点「上传并开始训练」。
4. Studio 把数据集打成 zip，上传到 Fizgig 的训练文件夹，调用 `/api/plan`
   做启动检查，再调用 `/api/start`。
5. 进度来自 `/api/run`，日志来自 `/api/log` 的 SSE 增量；停止用 `/api/stop`，
   已保存的 epoch 不会删除。
6. 输出来自 `/api/outputs`；Studio 的下载链接经本机后端代理，不把 Modal/Fizgig
   凭据交给浏览器。

训练会占用 Modal GPU 并按分钟计费；页面会明确提示，Agent 也只有在用户明确要求时才会
调用 `studio_fizgig_train`。

## Agent 工具

| 工具 | 作用 |
|---|---|
| `studio_fizgig_status` | 连接、GPU、当前 run、远端数据集与输出 |
| `studio_fizgig_upload` | 上传当前 Studio 数据集 |
| `studio_fizgig_train` | 启动训练（`force` 才忽略启动警告） |
| `studio_fizgig_run` | run 状态与增量日志 |
| `studio_fizgig_stop` | 停止当前 run |
| `studio_fizgig_outputs` | LoRA 与 epoch checkpoint |

## 接口

- `GET/PUT /api/fizgig`：读取/保存连接与训练默认值；返回体不含密码和代理令牌。
- `POST /api/fizgig/upload`：`{name}`，把 `data/dataset/<name>` 上传为 Fizgig 训练文件夹。
- `POST /api/fizgig/train`：`{name, family, lora_name, epochs, megapixels, preset, sample_prompt, upload, force}`。
- `GET /api/fizgig/run?since=`：`{run, logs, next}`。
- `POST /api/fizgig/stop`：停止当前 run。
- `GET /api/fizgig/outputs`：输出 run 与文件（带 `download` URL）。
- `GET /api/fizgig/download?path=`：仅允许输出目录中的 `.safetensors`。
