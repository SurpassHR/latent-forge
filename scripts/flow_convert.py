#!/usr/bin/env python3
"""CLI for the Google Flow image conversion workflow.

Single image::

    .venv/bin/python scripts/flow_convert.py \
        --image google_07370d19bb947346.jpeg --aspect 3:2

Batch JSON manifest (list, or {"items": [...]})::

    .venv/bin/python scripts/flow_convert.py --batch flow_jobs.json --concurrency 2

Each batch item is exactly ``{"image": "filename", "aspect": "3:2"}``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ldp.flow_automation import (  # noqa: E402
    DEFAULT_FLOW_DATASET,
    DEFAULT_SOURCE_DATASET,
    MAX_CONCURRENCY,
    SUPPORTED_ASPECTS,
    FlowConverter,
    FlowError,
)


def _float_env(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _load_batch(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FlowError(f"无法读取批量清单 {path}：{exc}", code="invalid_batch") from exc
    if isinstance(data, dict) and "items" in data:
        data = data["items"]
    if not isinstance(data, list):
        raise FlowError('批量清单必须是列表，或 {"items": [...]} 对象。', code="invalid_batch")
    for idx, item in enumerate(data, start=1):
        if (not isinstance(item, dict) or not isinstance(item.get("image"), str)
                or not isinstance(item.get("aspect"), str)):
            raise FlowError(
                f"批量清单第 {idx} 项必须是 {{\"image\": \"filename\", \"aspect\": \"3:2\"}}。",
                code="invalid_batch",
            )
    return data


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="通过已登录 Chrome 中的 Google Flow 项目把源图转换为 2 张 1K 结果。",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--image", help="Flow 资源库中已有的源图片文件名（只传文件名）")
    source.add_argument("--batch", type=Path,
                        help="批量 JSON 清单：列表或 {\"items\": [...]}，每项含 image 与 aspect")
    parser.add_argument("--aspect", help=f"Flow 支持的比例：{' / '.join(SUPPORTED_ASPECTS)}")
    parser.add_argument("--dataset", default=os.environ.get("LDP_FLOW_DATASET") or DEFAULT_FLOW_DATASET,
                        help=f"新 raw 数据集名（默认 {DEFAULT_FLOW_DATASET}）")
    parser.add_argument("--source-dataset", default=DEFAULT_SOURCE_DATASET,
                        help=f"源采集名（默认 {DEFAULT_SOURCE_DATASET}）")
    parser.add_argument("--source-dir", type=Path, default=None,
                        help="源图目录（默认 <data-dir>/raw/<source-dataset> 或 $LDP_FLOW_SOURCE_DIR）")
    parser.add_argument("--data-dir", type=Path,
                        default=Path(os.environ.get("LDP_DATA_DIR") or (ROOT / "data")),
                        help="latent-forge data 目录（默认 $LDP_DATA_DIR 或仓库 data/）")
    parser.add_argument("--concurrency", type=int, default=1,
                        help=f"最多同时转换的任务数，默认 1，硬上限 {MAX_CONCURRENCY}；真实 Chrome 单标签页会串行使用界面")
    parser.add_argument("--dry-run", action="store_true", help="只校验并返回计划，不连接浏览器、不写盘")
    parser.add_argument("--timeout", type=float, default=_float_env("LDP_FLOW_TIMEOUT", 600.0),
                        help="单次生成等待上限秒数（默认 600）")
    parser.add_argument("--download-timeout", type=float,
                        default=_float_env("LDP_FLOW_DOWNLOAD_TIMEOUT", 180.0),
                        help="单张 1K 下载等待上限秒数（默认 180）")
    parser.add_argument("--poll-interval", type=float,
                        default=_float_env("LDP_FLOW_POLL_INTERVAL", 2.0),
                        help="内部状态检查间隔秒数（默认 2，有上限等待）")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.image is not None:
            if not args.aspect:
                parser.error("--image 需要同时传 --aspect")
            items = [{"image": args.image, "aspect": args.aspect}]
            batched = False
        else:
            if args.aspect:
                parser.error("--aspect 只随 --image 使用；--batch 每项自带 aspect")
            items = _load_batch(args.batch)
            batched = True
        source_dir = args.source_dir or Path(os.environ.get("LDP_FLOW_SOURCE_DIR")
                                             or (args.data_dir / "raw" / args.source_dataset))
        converter = FlowConverter(
            data_dir=args.data_dir,
            source_dir=source_dir,
            dataset=args.dataset,
            source_dataset=args.source_dataset,
            generation_timeout=args.timeout,
            download_timeout=args.download_timeout,
            poll_interval=args.poll_interval,
        )
        results = converter.convert_batch(items, concurrency=args.concurrency, dry_run=args.dry_run)
    except FlowError as exc:
        print(json.dumps({"ok": False, "status": "error", "error": exc.as_dict()},
                         ensure_ascii=False, indent=2), file=sys.stderr)
        return 2

    if not batched and len(results) == 1:
        print(json.dumps(results[0], ensure_ascii=False, indent=2))
        return 0 if results[0].get("ok") else 1
    summary = {
        "total": len(results),
        "succeeded": sum(1 for r in results if r.get("ok") and not r.get("skipped")),
        "skipped": sum(1 for r in results if r.get("skipped")),
        "failed": sum(1 for r in results if not r.get("ok")),
    }
    output = {
        "ok": all(r.get("ok") for r in results),
        "dataset": args.dataset,
        "raw_dir": str(Path(args.data_dir).expanduser().resolve() / "raw" / args.dataset),
        "results": results,
        "summary": summary,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0 if output["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
