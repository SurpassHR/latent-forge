# Changelog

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
