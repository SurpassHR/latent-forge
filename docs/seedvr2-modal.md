# SeedVR2 Modal 放大服务

Studio 的放大阶段默认调用 `modal/seedvr2/app.py`：一个只跑 headless ComfyUI
后端的 Modal T4 App。Studio 不使用 ComfyUI 前端，只调用 REST API。

## 部署

```bash
modal deploy modal/seedvr2/app.py
modal workspace proxy-tokens create --name lora-seedvr2
```

部署输出会给出 `*.modal.run` URL。把 URL 和代理令牌填进 Studio「工作台设置 → 放大后端」的
一个 ComfyUI 实例（可保存多套，放大用「设为当前」的那一套）；令牌保存在
`data/comfyui.json`（`0600`），不会回传浏览器。

## 资源与成本

- T4 16GB，单容器；`scaledown_window=300`，空闲 5 分钟后缩容。
- 模型缓存在 Modal Volume `lora-seedvr2-models`：3B FP8 DiT + FP16 VAE。
- 默认短边上限 1280；1536 需要显式开启，T4 可能 OOM。
- 首次请求/检测会唤醒容器，约 1–3 分钟，并产生 GPU 费用。
- 放大任务每完成一张就通过 WebSocket 推送 `_hr_src` URL、尺寸和耗时；放大页会实时显示结果缩略图，不需要等整批结束。

## 工作流

Studio 内置图只包含：

`LoadImage → SeedVR2LoadDiTModel → SeedVR2LoadVAEModel → SeedVR2VideoUpscaler → SaveImage`

不再使用 TTP 分块、`SimpleMath+`、`ResizeImageMaskNode`、`FastFilmGrain` 或
rgthree 节点；大图内存由 SeedVR2 的 VAE tiling 处理。

如果 Studio 的「自定义工作流」仍填着旧的 `SeedVR2-API.json`，它引用的
`TTP_Image_Tile_Batch` 等节点不会在专用 App 中安装，会返回 HTTP 400
`missing_node_type`。把该字段清空后重跑即可；不需要额外安装 node pack。

## 排错

- `401/403`：代理令牌缺失或错误。
- `404`：App 未部署或 URL 过期。
- 连接超时：T4 正在冷启动；Studio 会显示提示，等待后重试。
- OOM：降低短边上限到 1024/1280，或换更大显存 GPU。
