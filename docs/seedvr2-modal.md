# SeedVR2 Modal 放大服务

Studio 的放大阶段默认调用 `modal/seedvr2/app.py`：一个只跑 headless ComfyUI
后端的 Modal L4/A10G App（24GB，CUDA 13.x）。Studio 不使用 ComfyUI 前端，只调用 REST API。

## 部署

```bash
modal deploy modal/seedvr2/app.py
modal workspace proxy-tokens create --name lora-seedvr2
```

部署输出会给出 `*.modal.run` URL。把 URL 和代理令牌填进 Studio「工作台设置 → 放大后端」的
一个 ComfyUI 实例（可保存多套，放大用「设为当前」的那一套）；令牌保存在
`data/comfyui.json`（`0600`），不会回传浏览器。

## 资源与成本

- 优先使用 `L4`（Ada，sm_89，24GB），不可用时按序回退到 `A10G`（Ampere，sm_86，24GB）；单容器，`max_containers=1`。
- 固定运行时为 `torch==2.14.1+cu130` + `torchvision==0.29.1+cu130`，来自 PyTorch 官方 `cu130` wheel 索引。ComfyUI 与 SeedVR2 节点安装依赖时都带同一份 constraints 文件，镜像构建末尾还会断言最终版本和 CUDA 主版本为 13，防止被依赖替换成其他 PyTorch/CUDA 构建。
- `scaledown_window=300`，空闲 5 分钟后缩容；请求以及这 5 分钟空闲窗口都计入 GPU 费用。
- Modal 列表价约为 L4 US$0.74/小时、A10G US$0.99/小时，未计区域倍率、CPU 与内存费用；实际单张成本取决于部署后的放大耗时。
- 模型缓存在 Modal Volume `lora-seedvr2-models`：3B FP8 DiT + FP16 VAE；VAE tiling 保持 1024/128。
- 默认短边上限 1280；1536 需要显式开启。24GB 比原低显存配置余量更大，但极端长宽比或自定义工作流仍可能 OOM。
- 首次请求/检测会触发容器冷启动，通常约 1–3 分钟；首次镜像构建或模型缓存未命中时会更久。启动超时为 900 秒，冷启动期间同样产生 GPU 费用。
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
- 连接超时：容器正在冷启动或镜像仍在构建；Studio 会显示提示，等待后重试。可在 Modal 日志中查看 `SeedVR2 runtime:` 行。
- 版本告警：正常日志应显示 `torch=2.14.1+cu130`、CUDA 13.x、L4 或 A10G（compute capability 不是 7.5），且不再出现 `WARNING: PYTORCH CUDA VERSION BELOW 13.0`。
- OOM：降低短边上限到 1024/1280，减少并发，或换用更大显存的 GPU。
