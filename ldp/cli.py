"""CLI entry point: ldp fetch|caption|build|serve|normalize|pack|upscale|run"""

from __future__ import annotations

import argparse
import json
import sys
import time

from pathlib import Path

from . import __version__
from .presets import DEFAULT_PRESET, PRESETS, resolve as resolve_preset
from .upscale import DEFAULT_COMFYUI_URL


def _models_dir() -> Path:
    """Where the GGUFs live: ``./models``, else the project root, else the
    sibling ``lora-dataset-pipeline/models`` checkout.

    The rule lives in :func:`ldp.serve.models_dir` — the web backend, the MCP
    server and the caption service all use it, so the CLI must not keep a
    second, shorter copy of it (that one stopped at the project root and
    missed the sibling checkout where the models actually were).
    """
    from .serve import models_dir
    return models_dir(Path(__file__).resolve().parent.parent)


def _tags_arg(value: str) -> list[str]:
    return [t for t in value.replace(",", " ").split() if t]


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="ldp", description="Local LoRA dataset pipeline (fetch -> caption -> build)"
    )
    parser.add_argument("--version", action="version", version=f"ldp {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("fetch", help="fetch images from a source")
    p.add_argument("--source", required=True,
                   help="one or more of danbooru/gelbooru/rule34xxx/rule34world/bing/google "
                        "(comma separated)")
    p.add_argument("--tags", required=True, help="search tags/keywords (comma or space separated)")
    p.add_argument("--limit", type=int, default=50,
                   help="total target across sources when multiple given")
    p.add_argument("--out", required=True, help="raw directory for this run, e.g. data/raw/miku")
    p.add_argument("--ratings", default="", help="keep only these ratings, e.g. 'g,s' (SFW: 'g,s')")
    p.add_argument("--min-size", type=int, default=512)
    p.add_argument("--full-res", action="store_true", help="prefer original over 850px sample")
    p.add_argument("--api-key", default="",
                   help="source API key (danbooru/gelbooru/serper/google; $SERPER_API_KEY, $GOOGLE_API_KEY)")
    p.add_argument("--user-id", default="", help="source user id (danbooru/gelbooru)")
    p.add_argument("--cx", default="",
                   help="Google Programmable Search engine id (--source google; also $GOOGLE_CX)")
    p.add_argument("--safe", default="strict", choices=["strict", "moderate", "off"],
                   help="bing safe search level")

    p = sub.add_parser("caption", help="caption images with a local VLM server")
    p.add_argument("--in-dir", required=True, help="raw directory produced by fetch")
    p.add_argument("--base-url", default="http://127.0.0.1:8765/v1",
                   help="OpenAI-compatible server (ldp serve: :8765, LM Studio: :1234)")
    p.add_argument("--model", default="", help="model id (default: first model on server)")
    p.add_argument("--mode", default="long", choices=["long", "casual", "booru", "sd"])
    p.add_argument("--scheme", default="", help="dataset scheme (anime_character/real_person/style/scenery)")
    p.add_argument("--max-tokens", type=int, default=512)
    p.add_argument("--overwrite", action="store_true", help="re-caption already captioned images")

    p = sub.add_parser("build", help="assemble kohya-style dataset (image + .txt pairs)")
    p.add_argument("--in-dir", required=True, help="raw directory with meta.jsonl/captions.json")
    p.add_argument("--out", required=True, help="dataset directory, e.g. data/dataset/miku")
    p.add_argument("--trigger", default="", help="trigger word prepended to every caption")
    p.add_argument("--scheme", default="", help="dataset scheme")
    p.add_argument("--keep-underscores", action="store_true")

    p = sub.add_parser("serve", help="run llama-server with local JoyCaption GGUFs")
    p.add_argument("--models-dir", default=None, help="dir with *.gguf (default: ./models)")
    p.add_argument("--model", default="", help="specific gguf filename")
    p.add_argument("--port", type=int, default=8765)

    p = sub.add_parser("normalize", help="geometry stage: trim borders, cap the long edge (no upscale)")
    p.add_argument("--in-dir", required=True, help="raw directory")
    p.add_argument("--preset", default=DEFAULT_PRESET,
                   help="training base preset: " + "/".join(PRESETS))
    p.add_argument("--no-trim", action="store_true", help="keep uniform borders")
    p.add_argument("--overwrite", action="store_true", help="redo existing derivatives")

    p = sub.add_parser("pack", help="write train_network.toml + preflight report")
    p.add_argument("--dataset-dir", required=True, help="data/dataset/<name>")
    p.add_argument("--raw-dir", default="", help="raw dir (for material-variant stats)")
    p.add_argument("--preset", default=DEFAULT_PRESET)
    p.add_argument("--trigger", default="")
    p.add_argument("--scheme", default="")
    p.add_argument("--repeats", type=int, default=10)
    p.add_argument("--batch-size", type=int, default=1)
    p.add_argument("--tag-dropout", type=float, default=0.0)
    p.add_argument("--no-shuffle", action="store_true")

    p = sub.add_parser("upscale", help="aspect-preserving upscale via a remote ComfyUI (SeedVR2)")
    p.add_argument("--in-dir", required=True, help="raw directory")
    p.add_argument("--preset", default=DEFAULT_PRESET, help="gating + target short edge")
    p.add_argument("--comfy-url", default="", help="ComfyUI base url (default: $COMFYUI_BASE_URL)")
    p.add_argument("--dit-model", default="", help="SeedVR2 DiT safetensors/gguf filename")
    p.add_argument("--vae-model", default="", help="SeedVR2 VAE filename")
    p.add_argument("--device", default="", help="torch device on the ComfyUI host, e.g. cuda:0")
    p.add_argument("--workflow", default="", metavar="PATH",
                   help="use your own API-format ComfyUI workflow (LoadImage is patched per image) "
                        "instead of the built-in SeedVR2 graph")
    p.add_argument("--force", action="store_true", help="redo images that already have an _hr file")
    p.add_argument("--plan-only", action="store_true", help="only print what would be upscaled")

    p = sub.add_parser("inspect", help="read a LoRA .safetensors and report how it was trained")
    p.add_argument("path", help="path to a LoRA .safetensors file")
    p.add_argument("--json", action="store_true", help="print the collected facts as JSON")

    p = sub.add_parser("hf-sync", help="upload a finished Fizgig run to Hugging Face")
    p.add_argument("--run", required=True, help="run / LoRA name, e.g. example_subject_v2_3")
    p.add_argument("--dataset", default="", help="dataset name used in the repo path")
    p.add_argument("--history-id", default="", help="Fizgig history id (needed to delete after upload)")
    p.add_argument("--repo", default="", help="owner/name; defaults to data/hf_backup.json")
    p.add_argument("--delete", action="store_true",
                   help="delete the run on Fizgig once every file verified")
    p.add_argument("--dry-run", action="store_true", help="only list what would be uploaded")

    p = sub.add_parser("run", help="one-shot: fetch -> caption -> build")
    p.add_argument("--source", required=True)
    p.add_argument("--tags", required=True)
    p.add_argument("--name", required=True, help="run name; uses data/raw/<name> and data/dataset/<name>")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--ratings", default="", help="e.g. 'g,s' for SFW sources")
    p.add_argument("--trigger", default="", help="trigger word for the dataset")
    p.add_argument("--scheme", default="", help="dataset scheme")
    p.add_argument("--mode", default="long", choices=["long", "casual", "booru", "sd"])
    p.add_argument("--base-url", default="", help="reuse an external server instead of starting one")
    p.add_argument("--min-size", type=int, default=512)
    p.add_argument("--api-key", default="")
    p.add_argument("--user-id", default="")
    p.add_argument("--cx", default="", help="Google Programmable Search engine id ($GOOGLE_CX)")
    p.add_argument("--safe", default="strict", choices=["strict", "moderate", "off"])

    args = parser.parse_args(argv)

    if args.cmd == "inspect":
        from .lora_inspect import inspect_lora, report
        info = inspect_lora(Path(args.path))
        print(json.dumps(info, ensure_ascii=False, indent=1) if args.json else report(info))
        return 0

    if args.cmd == "hf-sync":
        from . import hf_backup
        from .fizgig import FizgigClient, load_config
        data_dir = Path(__file__).resolve().parent.parent / "data"
        cfg = hf_backup.load(data_dir)
        if args.repo:
            cfg["repo"] = args.repo
        client = FizgigClient(load_config(data_dir)["url"])
        if args.dry_run:
            files = hf_backup.collect(client, args.run, cfg)
            total = sum(int(f.get("size") or 0) for f in files)
            print(f"{args.run}: {len(files)} 个文件 · {total / 1e6:.1f} MB -> "
                  f"{cfg.get('repo') or '(未配置 repo)'}")
            for item in files:
                print(f"  {item['kind']:6s} {item['name']}")
            return 0
        result = hf_backup.upload_run(
            client, args.run, cfg, dataset=args.dataset,
            history_id=args.history_id,
            delete=True if args.delete else None,
            progress=lambda ev: print(f"[{ev['done']}/{ev['total']}] {ev['file']}"),
        )
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 0 if result.get("ok") else 1

    if args.cmd == "fetch":
        from .fetch import fetch, fetch_multi
        sources = [s.strip() for s in args.source.split(",") if s.strip()]
        fn = fetch if len(sources) == 1 else fetch_multi
        fn(
            sources[0] if len(sources) == 1 else sources,
            _tags_arg(args.tags), args.limit, Path(args.out),
            ratings=args.ratings, min_size=args.min_size, full_res=args.full_res,
            api_key=args.api_key, user_id=args.cx or args.user_id,
        )
        return 0

    if args.cmd == "caption":
        from .caption import caption_dir
        from .caption_backend import load_config as load_caption_config
        from .caption_backend import resolve_openai as resolve_caption_openai
        from .caption_service import CaptionService
        data_dir = Path("data")
        service = CaptionService(
            config_loader=lambda: load_caption_config(data_dir),
            openai_resolver=lambda config: resolve_caption_openai(data_dir, config),
        )
        target = service.ensure_target(args.base_url)
        caption_dir(Path(args.in_dir), str(target["url"]), model=args.model or str(target.get("model") or ""),
                    api_key=str(target.get("api_key") or ""),
                    wire_api=str(target.get("wire_api") or "chat-completions"),
                    request_headers=target.get("request_headers") or {},
                    reasoning_effort=str(target.get("reasoning_effort") or ""),
                    mode=args.mode, max_tokens=args.max_tokens, overwrite=args.overwrite,
                    scheme=args.scheme)
        return 0

    if args.cmd == "build":
        from .build import build_dataset
        build_dataset(Path(args.in_dir), Path(args.out), trigger=args.trigger,
                      keep_underscores=args.keep_underscores, scheme=args.scheme)
        return 0

    if args.cmd == "normalize":
        from .normalize import normalize_dir
        preset = resolve_preset(args.preset)
        print(f"[normalize] preset={preset.label} (long edge cap {preset.bucket_max}px)")
        summary = normalize_dir(Path(args.in_dir), preset, trim=not args.no_trim,
                                overwrite=args.overwrite)
        print(f"[normalize] {summary['total']} 张 -> 归一化 {summary['normalized']} · "
              f"无需处理 {summary['unchanged']} · 复用缓存 {summary['cached']} · "
              f"失败 {summary['failed']} -> {Path(args.in_dir) / 'normalize.json'}")
        return 0

    if args.cmd == "pack":
        from .trainpack import write_pack
        preset = resolve_preset(args.preset)
        dataset_dir = Path(args.dataset_dir)
        raw_dir = Path(args.raw_dir) if args.raw_dir else None
        report = write_pack(
            dataset_dir, preset, raw_dir=raw_dir, trigger=args.trigger,
            scheme=args.scheme,
            train_kwargs={"num_repeats": args.repeats, "batch_size": args.batch_size,
                          "tag_dropout": args.tag_dropout,
                          "shuffle_caption": not args.no_shuffle})
        print(f"[pack] {dataset_dir / report['train_config']} · "
              f"preflight={report['status']}（{len(report['warnings'])} 条提示）")
        for w in report["warnings"]:
            print(f"  {w}")
        return 0

    if args.cmd == "upscale":
        from .upscale import (ComfyUIClient, UpscaleOptions, plan_upscale,
                              upscale_dir, WorkflowTemplate)
        preset = resolve_preset(args.preset)
        raw_dir = Path(args.in_dir)
        try:
            workflow = WorkflowTemplate.load(args.workflow) if args.workflow else None
        except ValueError as exc:
            print(f"[upscale] {exc}")
            return 2
        plan = plan_upscale(raw_dir, preset)
        print(f"[upscale] 预设 {preset.label} · 目标短边 {preset.upscale_short_edge}px · "
              f"需处理 {plan['needed']}/{plan['total']} 张")
        print(f"[upscale] 工作流 {workflow.describe() if workflow else '内置 SeedVR2 图'}"
              + ("（输出尺寸由它自己决定，上面的目标短边只用于门控）" if workflow else ""))
        for entry in plan["entries"]:
            flag = "→" if entry["needed"] else " "
            print(f"  {flag} {entry['file']:32s} {entry.get('size') or '-'}  {entry['reason']}")
        if args.plan_only or not plan["needed"]:
            return 0
        options = UpscaleOptions(**{k: v for k, v in {
            "dit_model": args.dit_model, "vae_model": args.vae_model,
            "device": args.device}.items() if v})
        comfy = ComfyUIClient(args.comfy_url or DEFAULT_COMFYUI_URL)

        def on_event(ev):
            if ev["type"] == "upscale_image":
                print(f"  [{ev['done']}/{ev['total']}] {ev['file']} · {ev['status']}"
                      + (f" -> {ev.get('size')} ({ev.get('seconds')}s)" if ev.get("status") == "ok" else "")
                      + (f" · {ev.get('error')}" if ev.get("error") else ""))

        summary = upscale_dir(raw_dir, preset, client=comfy, force=args.force,
                              options=options, workflow=workflow, progress=on_event)
        print(f"[upscale] 新生成 {summary['upscaled']} · 复用 {summary['skipped']} · "
              f"失败 {summary['failed']} -> {raw_dir / '_hr'}")
        return 1 if summary["failed"] else 0

    if args.cmd == "serve":
        from .serve import find_models, LlamaServer
        model, mmproj = find_models(_models_dir(), args.model)
        print(f"[serve] model={model.name} mmproj={mmproj.name}")
        server = LlamaServer(model, mmproj, port=args.port)
        try:
            server.wait_ready()
            print(f"[serve] ready at {server.url} (Ctrl-C to stop)")
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        finally:
            server.stop()
        return 0

    if args.cmd == "run":
        from .build import build_dataset
        from .caption import caption_dir
        from .fetch import fetch, fetch_multi
        from .serve import find_models, LlamaServer

        raw_dir = Path("data/raw") / args.name
        ds_dir = Path("data/dataset") / args.name
        sources = [s.strip() for s in args.source.split(",") if s.strip()]
        if len(sources) == 1:
            fetch(sources[0], _tags_arg(args.tags), args.limit, raw_dir,
                  ratings=args.ratings, min_size=args.min_size,
                  api_key=args.api_key, user_id=args.cx or args.user_id)
        else:
            fetch_multi(sources, _tags_arg(args.tags), args.limit, raw_dir,
                        ratings=args.ratings, min_size=args.min_size,
                        api_key=args.api_key, user_id=args.cx or args.user_id)

        server = None
        base_url = args.base_url
        if not base_url:
            model, mmproj = find_models(_models_dir())
            print(f"[run] starting local llama-server: {model.name}")
            server = LlamaServer(model, mmproj)
            server.wait_ready()
            base_url = server.url
        try:
            caption_dir(raw_dir, base_url, mode=args.mode, scheme=args.scheme)
            build_dataset(raw_dir, ds_dir, trigger=args.trigger, scheme=args.scheme)
        finally:
            if server:
                server.stop()
        return 0
    return 1


import time  # noqa: E402  (used by serve cmd loop)

if __name__ == "__main__":
    sys.exit(main())
