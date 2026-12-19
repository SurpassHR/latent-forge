# Latent Forge Web UI

桌面级 LoRA 数据集制作、图像处理与训练工作台界面（React 19 + TypeScript + Vite）。

## 核心功能

- **桌面资产工作台**：支持空白画布框选、批量操作、上下文右键菜单、嵌套集合树、拖拽分类与回收站管理。
- **图像与数据集处理**：支持本地上传、SeedVR2 / Lanczos 高清放大、非破坏性 Pillow 裁切与原图还原、JoyCaption AI 打标及 ZIP + Manifest 数据集导出。
- **服务状态与训练队列**：独立的「服务状态」页面管理 Fizgig / Modal / ComfyUI / 打标节点；「训练队列」支持 0.25 MP 先行测试确认、采样预览与 checkpoint 续训。
- **Pi 全局 Agent**：支持工作区 MCP 工具调度与多会话持久化。

## 本地运行

```bash
npm install
npm run dev
```

## 生产构建

```bash
npm run build
```
