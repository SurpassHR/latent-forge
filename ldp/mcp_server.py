"""MCP server: drive the LoRA dataset pipeline from an agent (stdio transport).

    .venv/bin/python -m ldp.mcp_server

Two layers of tools:

* ``ldp_*``  — the offline engine the CLI uses (采集 fetch / 打标 caption /
  几何整理 normalize / 组装 build / 训练包 pack / 放大 upscale) plus read-only
  views of ``data/``. Needs nothing but this project's venv, and has no review
  step: it is the right layer for unattended, full-auto runs.
* ``studio_*`` — the running web backend's job API: the same review-gated
  pipeline the browser drives (create a job, watch live progress, inspect the
  review batch, refetch replacements, re-run one stage). The final approve and
  the crop-done mark stay human-only in the browser; they are deliberately not
  exposed as agent tools. Registered at startup only when the API answers, so
  an agent is never handed tools that cannot work.

The transport is stdio, so stdout carries protocol frames only; progress and
diagnostics go to stderr.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import os
import sys

from pathlib import Path
from urllib.parse import urlparse

from PIL import Image

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.utilities.types import Image as MCPImage

from . import __version__, i2i as i2i_store, labels as labels_mod, workspace
from .build import build_dataset
from .caption import caption_dir
from .caption_backend import load_config as load_caption_config
from .caption_backend import resolve_openai as resolve_caption_openai
from .caption_service import CaptionService, service_up
from .crop import (aspect_crop_plan, crop_aspect, crop_fractions,
                   restore_image)
from .curate import curate
from .fetch import count_images, fetch_multi
from .flow_automation import (
    DEFAULT_FLOW_DATASET as FLOW_DEFAULT_DATASET,
    DEFAULT_SOURCE_DATASET as FLOW_DEFAULT_SOURCE_DATASET,
    ChromeAppleScriptDriver,
    FlowConverter,
)
from .frames import extract as extract_frames, probe_dir
from .ingest import import_dataset, import_dir
from .normalize import normalize_dir
from .presets import DEFAULT_PRESET, is_known, preset_list, resolve as resolve_preset
from .schemes import (DEFAULT_SCHEME, is_known as scheme_is_known,
                      normalize as normalize_scheme, scheme_list)
from .restore import reject_files, restore_files
from .sheet import build as build_sheet
from .sources import SOURCES
from .studio import DEFAULT_STUDIO_URL, StudioClient, StudioError
from .trainpack import write_pack
from .upscale import (DEFAULT_COMFYUI_URL, ComfyUIClient, UpscaleOptions,
                      WorkflowTemplate, plan_upscale, upscale_dir)

ROOT = Path(__file__).resolve().parent.parent
START_STUDIO_HINT = (".venv/bin/python -m uvicorn server:app --host 127.0.0.1 "
                     "--port 8000")

INSTRUCTIONS = (
    "本地 LoRA 训练集工具链。两种用法：\n"
    "1) 全自动（无需 web 服务）：ldp_fetch 采集 → ldp_caption 本地打标 → "
    "ldp_normalize 几何整理 → ldp_upscale 放大到 _hr_src → 用户在 Crop 页裁剪到 _hr → "
    "ldp_build 组装 → ldp_pack 生成 kohya 配置。"
    "每个工具都返回受影响数据集的当前状态（stage/images/captioned）。\n"
    "1a) 先选数据集 scheme：anime_character / real_person / style / scenery。"
    "它决定 caption 省略什么、触发词是否有效、建议张数和步数；ldp_schemes 可看完整定义。\n"
    "1b) 本地视频路线（动画截图）：ldp_frames 抽帧 → ldp_label 逐张审核标注 → "
    "ldp_curate 按配额挑选 → ldp_normalize → ldp_caption → ldp_build → ldp_pack；"
    "ldp_contact_sheet 出 12 张/屏的联系表（JPG + HTML）供审图，ldp_import 导入本地截图，"
    "ldp_import_dataset 导入别处做好的 jpg+txt 成对数据集（导入即可继续裁剪/放大/打标/打包）。\n"
    "1c) 视觉筛选：booru tag 命中不等于画面对题。需要判断表情/构图/是否分镜时，"
    "必须调用 ldp_contact_sheet(inline=True) 查看实际图像，再用 ldp_label 标记 keep/reject，"
    "最后 ldp_curate 落盘；不要只凭 meta.jsonl 的标签下结论。这条只用于离线全自动路线；"
    "Studio 采集的最终保留/排除由用户在审核页完成，agent 不要代替人工审核。\n"
    "1d) 误删撤回：离线数据集直接 ldp_restore；Web 审核批次用 studio_restore_review。"
    "不要为恢复文件读源码、拼 shell mv；工具已经处理冲突、幂等与 labels verdict。\n"
    "1e) i2i 配对：从两个已有采集建 i2i 用 studio_i2i_from_collections（source=raw|hr，"
    "reuse_captions=True），再按需 studio_i2i_finalize、studio_i2i_caption(side=end)、"
    "studio_i2i_build。编辑训练集用 studio_i2i_caption(mode=instruction) 写逐对指令，"
    "先 analyze+dry_run 检查退化/超尺寸/拟写文本，再正式写入；不要用内容描述 caption。"
    "如果裁剪后文件名冲突变成 0018_1.png，可用 studio_i2i_state 查看 "
    "available，再 studio_i2i_add_pair 手动配对；不要手工复制 start/end 或绕过 MCP。\n"
    "2) 带人工审核（需 Studio 在 127.0.0.1:8000 运行）：用户说采集/抓取/收集/补图时，"
    "默认用 studio_create_job 建任务并停在审核门；人工在浏览器完成裁剪和最终确认。"
    "只有用户明确说「全自动 / 跳过人工审核 / 无人值守」时才用 ldp_fetch 全流程；"
    "agent 不得 approve、不得标记 crop-done，也不得自行改用 ldp_fetch 绕过审核。\n"
    "3) 训练：连接 Fizgig 后用 studio_fizgig_* / studio_train_* 控制。"
    "Fizgig 实例可用 studio_fizgig_instance_list / activate / update 直接查看、切换和改 URL；"
    "Modal 的 GPU/auto_stop/min_containers 用 studio_modal_config_update，不必进设置页。"
    "默认先入全局队列做低分辨率 test（0.25MP / 2 epochs）；test 完成停在 waiting_approval，"
    "agent 必须把生成样例交给用户看，用户明确同意后才能 studio_train_approve 排正式训练。"
    "开始训练会产生 GPU 费用；连接地址和代理令牌可用 studio_fizgig_instance_update 修改，不要向用户索要密码；"
    "Fizgig 没有单独的登录密码。Modal 启动配置在「Modal 启动」，启停在侧边栏「后端控制」。\n"
    "4) 全流程：多步任务优先用 studio_workflow_plan 创建节点 DAG（可选 dataset_pipeline 模板），"
    "每个节点由独立子代理执行；旧环境才用 studio_workflow_start。"
    "studio_modal_start 和 workflow 的 Modal 启动节点必须传 confirm_spend=true，"
    "因为会启动付费 GPU。人工审核、裁剪仍必须由用户在 Web 完成；测试训练完成后的"
    "人工确认也不可跳过，只有用户明确同意后才能 studio_workflow_node_gate、"
    "studio_workflow_approve_test 或 "
    "studio_train_approve。\n"
    "数据集名只允许字母数字下划线连字符与中文；数据落在 data/raw/<名> 与 data/dataset/<名>。"
)


def _comfy_config() -> dict:
    """The active ComfyUI instance (``comfyui.json`` holds named instances)."""
    data_dir = Path(os.environ.get("LDP_DATA_DIR") or (ROOT / "data"))
    try:
        data = json.loads((data_dir / "comfyui.json").read_text())
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    instances = data.get("instances")
    if isinstance(instances, list):
        active_id = str(data.get("active_id") or "")
        rows = [item for item in instances if isinstance(item, dict)]
        return next((item for item in rows if str(item.get("id") or "") == active_id),
                    rows[0] if rows else {})
    return data


# --------------------------------------------------------------- settings

def data_dir() -> Path:
    """``$LDP_DATA_DIR`` or this project's ``data/``."""
    return Path(os.environ.get("LDP_DATA_DIR") or ROOT / "data")


def studio_url() -> str:
    return os.environ.get("LDP_STUDIO_URL") or DEFAULT_STUDIO_URL


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _tags(text: str) -> list[str]:
    return [t for t in (text or "").replace(",", " ").split() if t]


def _is_local_url(url: str) -> bool:
    try:
        host = (urlparse(str(url or "")).hostname or "").lower()
    except ValueError:
        return False
    return (host in {"127.0.0.1", "localhost", "0.0.0.0", "::1"}
            or host.endswith(".local") or host.endswith(".localhost"))


def _device_from_detail(detail: str) -> str:
    text = str(detail or "")
    return text.split("·", 1)[1].strip() if "·" in text else ""


def _log(event: dict) -> None:
    """Progress to stderr — stdout is the protocol channel."""
    kind = event.get("type", "?")
    detail = {k: v for k, v in event.items() if k != "type"}
    print(f"[mcp] {kind} {json.dumps(detail, ensure_ascii=False)}",
          file=sys.stderr, flush=True)


def _guard(fn):
    """Tool wrapper: readable failures, and stdout off the protocol wire.

    * Anticipated failures become ``ToolError``. The SDK masks anything else as a
      bare "Error executing tool <name>", which would throw away exactly the
      guidance the agent needs (bad name, unknown source, unreachable ComfyUI, a
      studio refusing to leave the review gate).
    * The engine's stages print their progress with plain ``print()`` (that is
      what makes the CLI readable). On a stdio server stdout *is* the protocol
      channel — a real client reads those lines as broken frames — so they are
      sent to stderr for the duration of every call. The SDK serves the wire
      through its own captured buffer, so swapping ``sys.stdout`` is safe.
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with contextlib.redirect_stdout(sys.stderr):
            try:
                return fn(*args, **kwargs)
            except ToolError:
                raise
            except (ValueError, StudioError, RuntimeError) as exc:
                raise ToolError(str(exc)) from exc

    return wrapper


def _check_sources(sources: list[str]) -> list[str]:
    names = [s.strip() for s in (sources or []) if s and s.strip()]
    if not names:
        raise ValueError("必须至少指定一个数据源")
    unknown = [n for n in names if n not in SOURCES]
    if unknown:
        raise ValueError(f"未知数据源 {unknown}；可用：{', '.join(sorted(SOURCES))}")
    return names


# ------------------------------------------------------- the stdio server

def build_server(*, data: Path | None = None, studio: str | None = None,
                 flow_driver_factory=None,
                 flow_source_dir: Path | None = None) -> MCPServer:
    """Build the MCP server; ``studio`` is probed to decide which tools to expose.

    ``data`` / ``studio`` are injectable so tests (and future hosts) can point
    the tools somewhere else without touching the environment.
    """
    data_root = Path(data) if data is not None else data_dir()
    flow_source_root = (
        Path(flow_source_dir) if flow_source_dir is not None else
        Path(os.environ.get("LDP_FLOW_SOURCE_DIR")
             or (data_root / "raw" / FLOW_DEFAULT_SOURCE_DATASET))
    )
    # studio="" means "don't even ask": no probe, no connection error at startup
    probe = studio_url() if studio is None else studio
    client = StudioClient(probe or DEFAULT_STUDIO_URL)
    studio_up = False
    studio_detail = "未探测（--no-studio）"
    if probe:
        studio_up, studio_detail = client.reachable()
    if not studio_up:
        print(f"[mcp] 只注册 ldp_* 工具：{studio_detail}", file=sys.stderr, flush=True)

    server = MCPServer(
        name="latent-forge",
        title="Latent Forge",
        version=__version__,
        instructions=INSTRUCTIONS,
    )

    def tool(description: str):
        """Register a tool; its expected failures come back to the agent."""
        def register(fn):
            server.tool(description=description)(_guard(fn))
            return fn

        return register

    def raw_of(name: str, *, create: bool = False) -> Path:
        path = workspace.raw_dir(data_root, name)
        if create:
            path.mkdir(parents=True, exist_ok=True)
        elif not path.is_dir():
            raise ValueError(f"没有采集目录 {path}（先用 ldp_fetch 采集）")
        return path

    def ds_of(name: str) -> Path:
        path = workspace.dataset_dir(data_root, name)
        if not path.is_dir():
            raise ValueError(f"没有数据集目录 {path}（先用 ldp_build 组装）")
        return path

    captions = CaptionService(
        config_loader=lambda: load_caption_config(data_root),
        openai_resolver=lambda config: resolve_caption_openai(data_root, config),
    )

    def preset_of(name: str, preset: str):
        """Preset argument, else whatever the dataset recorded, else the default."""
        if preset:
            if not is_known(preset):
                raise ValueError(
                    f"未知训练底座 {preset!r}；可用：{', '.join(sorted(p['id'] for p in preset_list()))}")
            return resolve_preset(preset)
        return resolve_preset(workspace.overview(data_root, name)["preset"])

    def scheme_of(name: str, scheme: str = "") -> str:
        """Explicit scheme, else the dataset's recorded one."""
        if scheme:
            if not scheme_is_known(scheme):
                raise ValueError(
                    f"未知数据集 scheme {scheme!r}；可用："
                    f"{', '.join(p['id'] for p in scheme_list())}")
            return normalize_scheme(scheme)
        return normalize_scheme(workspace.overview(data_root, name).get("scheme", ""))

    def remember_scheme(raw: Path, scheme: str) -> None:
        """Persist an explicit scheme so the later build/pack steps agree."""
        if not scheme:
            return
        if i2i_store.is_i2i(raw):
            i2i_store.write_marker(raw, scheme=scheme)
            return
        path = raw / "t2i.json"
        data = {}
        if path.is_file():
            try:
                data = json.loads(path.read_text())
            except (OSError, ValueError):
                data = {}
        if not isinstance(data, dict):
            data = {}
        data.update({"type": "t2i", "scheme": scheme})
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    def card(name: str) -> dict:
        return workspace.overview(data_root, name)

    # -- workspace views -------------------------------------------------
    @tool("列出 data/ 下的采集与数据集：名称、阶段（已采集/待审核/已打标/已组装）、"
                             "张数、已打标数、_norm/_hr_src/_hr 衍生图数、记录的训练底座与触发词。只读，不需要 Studio。")
    def ldp_list_datasets() -> dict:
        return {"data_dir": str(data_root), "datasets": workspace.overview_all(data_root)}

    @tool("单个数据集/采集的明细：逐张文件的打标与衍生图状态、裁剪丢弃数、"
                             "job.json 里的任务状态（含是否停在审核门、裁剪是否完成）、已有的 dataset_info.json。")
    def ldp_dataset_detail(name: str) -> dict:
        return workspace.detail(data_root, name)

    @tool("训练底座预设列表（resolution / 桶范围 / 桶步长 / 放大目标短边）与默认值。"
                             "preset 参数在其它工具里都接受这里列出的 id。")
    def ldp_presets() -> dict:
        return {"default": DEFAULT_PRESET, "presets": preset_list()}

    @tool("数据集 scheme 列表：动漫角色 / 真人 / 画风 / 景色。每个 scheme 给出 "
                             "caption 策略、触发词是否有效、建议图片数、步数公式与起始 rank。"
                             "captions / build / pack 的 scheme 参数都接受这里列出的 id。")
    def ldp_schemes() -> dict:
        return {"default": DEFAULT_SCHEME, "schemes": scheme_list()}

    @tool("打标服务现在能不能用：服务地址与是否可达、模型名、本地 JoyCaption 模型在哪个目录、"
                             "llama-server 有没有装、当前这个服务是不是本会话拉起的。只报告，不起服务。"
                             "base_url 为空时看 $LDP_CAPTION_URL，再退回内置的 http://127.0.0.1:8765/v1。")
    def ldp_caption_status(base_url: str = "") -> dict:
        status = captions.status()
        cfg = load_caption_config(data_root)
        endpoint = resolve_caption_openai(data_root, cfg) if cfg["backend"] == "openai" else {}
        url = (base_url or os.environ.get("LDP_CAPTION_URL") or "").strip() \
            or str(endpoint.get("base_url") or "") or status.get("url") or captions.default_url
        api_key = str(endpoint.get("api_key") or "") if cfg["backend"] == "openai" else ""
        ok, detail = service_up(url, api_key=api_key)
        return {
            **status,                     # 本地模型目录 / llama-server / 是否本会话拉起
            "reachable": ok, "url": url,  # 被探测的那个地址
            "model": detail if ok else None, "error": None if ok else detail,
            "hint": "" if ok else "直接调 ldp_caption 即可：没有外部服务时它会用内置的本地 JoyCaption "
                                 "自己拉起（首次约 20s、约 6GB 内存，之后同一会话复用）",
        }

    @tool("打标服务的开关：action=\"start\" 预热（没有可用服务时用本地 JoyCaption 拉起，"
                             "首次约 20s），\"stop\" 释放本会话拉起的服务（省内存），\"status\" 看当前状态。")
    def ldp_caption_service(action: str = "status") -> dict:
        if action == "status":
            return captions.status()
        if action == "start":
            url = captions.ensure()
            return {"started": True, "url": url, "model": service_up(url)[1],
                    **captions.status()}
        if action == "stop":
            stopped = captions.stop()
            return {"stopped": stopped, **captions.status(),
                    "note": "只停由本会话拉起的服务；别人起的（如 ./start.sh caption）不动"}
        raise ValueError('action 只能是 "status" / "start" / "stop"')

    @tool("放大用的 ComfyUI 是否可达（url 为空时用 $COMFYUI_BASE_URL 或 "
                             "http://127.0.0.1:8188），以及会用到的 SeedVR2 模型名。")
    def ldp_comfyui_status(url: str = "") -> dict:
        comfy = ComfyUIClient(url or DEFAULT_COMFYUI_URL, timeout=4.0)
        ok, detail = comfy.reachable()
        return {"reachable": ok, "url": comfy.base_url, "detail": detail,
                "dit_model": UpscaleOptions.dit_model, "vae_model": UpscaleOptions.vae_model}

    # -- offline pipeline stages -----------------------------------------
    @tool("采集：把数据源的图片下载到 data/raw/<name>。多源并行、数量均分不足互补、"
                             "跨源去重（dhash），断点续抓（已抓过的帖子跳过）。"
                             "sources 取 danbooru/gelbooru/rule34xxx/bing/google/x，tags 为搜索标签或关键词"
                             "（booru 元标签如 rating:general 写在 tags 里即可做 SFW 过滤；搜索词不会进 caption）。"
                             "tags_by_source 可给某个源单独的关键词。返回本轮新增张数与目录现状。")
    def ldp_fetch(sources: list[str], tags: str, name: str, limit: int = 30,
                  ratings: str = "g,s", min_size: int = 512,
                  full_res: bool = False,
                  tags_by_source: dict[str, str] | None = None) -> dict:
        names = _check_sources(sources)
        if limit < 1:
            raise ValueError("limit 至少为 1")
        raw = raw_of(name, create=True)
        before = count_images(raw)
        print(f"[mcp] fetch {names} limit={limit} -> {raw}", file=sys.stderr, flush=True)
        fetch_multi(names, _tags(tags), limit, raw,
                    tags_map={k: _tags(v) for k, v in (tags_by_source or {}).items()},
                    ratings=ratings, min_size=min_size, full_res=full_res,
                    progress=_log)
        return {"ok": True, "name": name, "raw_dir": str(raw),
                "kept": count_images(raw) - before, "total": count_images(raw),
                "dataset": card(name)}

    @tool("本地打标：用 JoyCaption 给 data/raw/<name> 里的图片生成描述，写入 "
                             "captions.json（断点续打，已打标的跳过；overwrite=True 全部重跑）。"
                             "打标服务是内置的：没有可用服务时会用本地 JoyCaption 自己拉起"
                             "（首次约 20s、约 6GB 内存，同一会话内保持），每张约 10s，图多时留足超时。"
                             "base_url 指向外部服务（如 LM Studio http://127.0.0.1:1234/v1）时只用它。"
                             "mode 取 long（长描述，默认）/ casual / booru（标签风格）/ sd。"
                             "scheme 决定省略身份、画风还是地点；不传则用数据集已记录的 scheme。")
    def ldp_caption(name: str, mode: str = "long", base_url: str = "",
                    overwrite: bool = False, max_tokens: int = 512,
                    scheme: str = "") -> dict:
        raw = raw_of(name)
        target = captions.ensure_target(base_url)
        url = str(target["url"])
        scheme = scheme_of(name, scheme)
        remember_scheme(raw, scheme)
        if not workspace.image_names(raw):
            raise ValueError(f"{raw} 里没有图片，没什么可打标的（先 ldp_fetch 采集）")
        print(f"[mcp] 打标服务 {url}", file=sys.stderr, flush=True)
        caption_dir(raw, url, mode=mode, max_tokens=max_tokens, overwrite=overwrite,
                    scheme=scheme,
                    model=str(target.get("model") or ""),
                    api_key=str(target.get("api_key") or ""),
                    wire_api=str(target.get("wire_api") or "chat-completions"),
                    request_headers=target.get("request_headers") or {},
                    reasoning_effort=str(target.get("reasoning_effort") or ""),
                    progress=_log)
        return {"ok": True, "name": name, "raw_dir": str(raw), "captions_file": str(raw / "captions.json"),
                "scheme": scheme, "dataset": card(name)}

    @tool("几何整理：去均匀边框、限制长边（永不放大），产物落 raw/<name>/_norm/，"
                             "组装与放大都会优先用它。preset 决定长边上限（不传则用数据集记录的底座）。"
                             "幂等：已整理过的复用缓存，force=True 重做。")
    def ldp_normalize(name: str, preset: str = "", no_trim: bool = False,
                      force: bool = False) -> dict:
        raw = raw_of(name)
        base = preset_of(name, preset)
        summary = normalize_dir(raw, base, trim=not no_trim, overwrite=force,
                                progress=_log)
        return {"ok": True, "name": name, "preset": base.id,
                "long_edge_cap": base.bucket_max, **summary, "dataset": card(name)}

    @tool("组装 kohya 数据集：把 data/raw/<name> 的图片按 _hr > _norm > 原图 取用，"
                             "复制成 data/dataset/<name>/0000.jpg + 0000.txt 成对文件（.txt = 触发词 + 描述，"
                             "搜索标签不会写入）。trigger 为空则不加触发词；已存在同名数据集会被覆盖重排编号。"
                             "style scheme 不把触发词写进训练行。")
    def ldp_build(name: str, trigger: str = "", keep_underscores: bool = False,
                  scheme: str = "") -> dict:
        raw = raw_of(name)
        if not workspace.image_names(raw):
            raise ValueError(f"{raw} 里没有图片（先 ldp_fetch 采集）")
        ds = workspace.dataset_dir(data_root, name)
        scheme = scheme_of(name, scheme)
        build_dataset(raw, ds, trigger=trigger, keep_underscores=keep_underscores,
                      scheme=scheme,
                      progress=_log)
        info = json.loads((ds / "dataset_info.json").read_text())
        return {"ok": True, "name": name, "dataset_dir": str(ds),
                "images": info["images"], "captioned": info["captioned"],
                "uncaptioned": info["uncaptioned"], "trigger": info["trigger"],
                "scheme": info.get("scheme", ""),
                "dataset": card(name)}

    @tool("生成 kohya 训练配置：train_network.toml（含 enable_bucket 全部桶参数）"
                             "与训练前自检 preflight.md/json（尺寸分布、桶内裁剪、caption 覆盖率、重复文件）。"
                             "不含图片；要打包带走用 Studio 的「导出 .zip」。preset 决定分辨率与桶参数，"
                             "scheme 决定建议步数、rank 与 caption 泄露检查。")
    def ldp_pack(name: str, preset: str = "", repeats: int = 10, batch_size: int = 1,
                 tag_dropout: float = 0.0, no_shuffle: bool = False) -> dict:
        ds = ds_of(name)
        base = preset_of(name, preset)
        raw = workspace.raw_dir(data_root, name)
        scheme = scheme_of(name)
        report = write_pack(
            ds, base, raw_dir=raw if raw.is_dir() else None,
            trigger=card(name)["trigger"],
            scheme=scheme,
            train_kwargs={"num_repeats": repeats, "batch_size": batch_size,
                          "tag_dropout": tag_dropout, "shuffle_caption": not no_shuffle})
        return {"ok": True, "name": name, "preset": base.id,
                "scheme": report.get("scheme", {}).get("id", ""),
                "train_config": report["train_config"], "status": report["status"],
                "warnings": report["warnings"], "dataset": card(name)}

    @tool("等比放大：把短边低于训练分辨率的图提交给 ComfyUI（SeedVR2）放大，产物落 "
                             "raw/<name>/_hr_src/，等待人工裁剪到 _hr/；组装时使用 _hr。需要一台可达的 ComfyUI（comfy_url 为空时用 "
                             "$COMFYUI_BASE_URL 或 http://127.0.0.1:8188）；workflow 可以是一条 API 格式的 "
                             "ComfyUI 工作流 .json（导出的自定义图谱，只有 LoadImage 会被替换成待处理的图，"
                             "其余原样提交，用于内置图跑不动/要换放大器的场景）；plan_only=True 只报告哪些图"
                             "需要放大、不连 ComfyUI 也不写盘。已放大的图会复用，force=True 重做。")
    def ldp_upscale(name: str, preset: str = "", comfy_url: str = "",
                    workflow: str = "", force: bool = False,
                    plan_only: bool = False) -> dict:
        raw = raw_of(name)
        base = preset_of(name, preset)
        plan = plan_upscale(raw, base)
        if plan_only or not plan["needed"]:
            return {"ok": True, "name": name, "preset": base.id,
                    "target_short_edge": base.upscale_short_edge,
                    "planned": plan["needed"], "plan": plan}
        template = WorkflowTemplate.load(workflow) if workflow else None
        config = _comfy_config()
        comfy = ComfyUIClient(comfy_url or config.get("url") or DEFAULT_COMFYUI_URL,
                              proxy_token=str(config.get("proxy_token") or ""))
        ok, detail = comfy.reachable()
        if not ok:
            raise ValueError(
                f"ComfyUI 不可达（{comfy.base_url}）：{detail}。启动 ComfyUI，或用 comfy_url / "
                "$COMFYUI_BASE_URL 指向运行中的实例（需要在 ComfyUI 里装好 SeedVR2 节点与模型）")
        summary = upscale_dir(
            raw, base, client=comfy, force=force,
            options=UpscaleOptions(
                color_correction=str(config.get("color_correction") or "wavelet"),
                max_short_edge=int(config.get("max_short_edge") or 1280),
                max_resolution=int(config.get("max_resolution") or 2048),
            ),
            workflow=template, progress=_log,
        )
        failures = [e for e in summary.get("entries", []) if e.get("status") == "failed"]
        return {"ok": True, "name": name, "preset": base.id,
                "target_short_edge": base.upscale_short_edge,
                "workflow": template.describe() if template else "builtin",
                "total": summary["total"], "upscaled": summary["upscaled"],
                "skipped": summary["skipped"], "failed": summary["failed"],
                "manifest": summary.get("manifest"), "failures": failures[:20],
                "plan": plan, "dataset": card(name)}

    # -- local video route (anime frames: no booru tags) -----------------
    @tool("本地视频抽帧（动画截图路线）：从本地正片文件/目录抽出候选帧写入 data/raw/<name>。"
                             "场景切分 + 长镜头补采 + 黑屏/纯色剔除 + dhash 近重复合并；"
                             "每个视频最多 per_episode 帧；已抽过的视频自动跳过（force=True 重抽）。"
                             "probe_only=True 只出探测条（每集 12 帧，写入 _probe/），"
                             "用来先确认烧录字幕/台标与 OP/ED 区间，再决定 skip_start/skip_end。")
    def ldp_frames(name: str, videos: list[str] | None = None, probe_only: bool = False,
                   skip_start: float = 90.0, skip_end: float = 90.0,
                   scene: float = 0.28, interval: float = 8.0,
                   per_episode: int = 40, min_short: int = 0,
                   force: bool = False) -> dict:
        raw = raw_of(name, create=True)
        paths = [str(p) for p in (videos or [])]
        if not paths:
            env = os.environ.get("LDP_VIDEO_DIR", "")
            if env:
                paths = [env]
            else:
                raise ValueError("videos 为空：传入本地视频文件/目录，或设 $LDP_VIDEO_DIR")
        if probe_only:
            probe = probe_dir(raw, paths, count=12)
            return {"ok": True, "name": name, "probe": probe,
                    "hint": '用 ldp_contact_sheet(source="probe", video="<文件名前缀>") 看图'}
        summary = extract_frames(raw, paths, skip_start=skip_start, skip_end=skip_end,
                                 scene=scene, interval=interval, max_frames=per_episode,
                                 min_short=min_short, force=force)
        return {"ok": True, "name": name, **summary, "dataset": card(name)}

    @tool("导入本地图片目录（官方动画版权绘 / 手工截图）：md5 + dhash 去重后复制进 "
                             "data/raw/<name> 并写 meta.jsonl（尺寸、哈希、来源路径）。"
                             "include_txt=true 只把实际接受图片的同名 .txt 原样复制过去，"
                             "供多参考图采样读取；孤立 txt 和不接受的图片不会带入，"
                             "已有同名 txt 不覆盖（冲突时图片与 txt 一起改用 _1 后缀）；"
                             "之前漏掉 txt 的同 basename 图片可在重导时补齐。")
    def ldp_import(name: str, source_dir: str, recursive: bool = True,
                   min_short: int = 0, include_txt: bool = False) -> dict:
        raw = raw_of(name, create=True)
        summary = import_dir(Path(source_dir), raw, recursive=recursive,
                             min_short=min_short, include_txt=include_txt)
        return {"ok": True, "name": name, **summary, "dataset": card(name)}

    @tool("导入现成的 kohya 成对数据集目录（01.jpg + 01.txt 成对，txt 就是 caption）："
                             "复制进 data/raw/<name>/（meta.jsonl + captions.json）并立刻组装出 "
                             "data/dataset/<name>/，导入后与本站采集的数据集完全一样——可以裁剪、"
                             "等比放大、重打标、生成训练包、导出，不必再跑 ldp_build。"
                             "trigger 已在 caption 行首时挪进触发词字段（组装时加回，不会写两遍）；"
                             "md5 完全相同的文件跳过、dhash 近重复只报告不丢；同名采集或数据集已存在则拒绝。")
    def ldp_import_dataset(name: str, source_dir: str, trigger: str = "",
                           min_short: int = 0) -> dict:
        raw = raw_of(name, create=True)
        summary = import_dataset(Path(source_dir), raw,
                                 workspace.dataset_dir(data_root, name),
                                 trigger=trigger, min_short=min_short)
        return {"ok": True, "name": name, **summary, "dataset": card(name)}

    @tool("Google Flow 自动转换：只需传源图片文件名 image 与 Flow 规范宽高比 aspect"
          "（8:1/4:1/21:9/16:9/3:2/4:3/5:4/1:8/1:4/9:16/2:3/3:4/4:5/1:1，不支持 2:1/1:2）。"
          "在固定 Flow 项目内按文件名查找已有素材，缺失时才从源目录上传；设置并核对"
          "图片模式 / Nano Banana 3 / 1K / x2 / 默认思考等级（中）与目标比例，使用固定"
          "提示词生成并下载两张 1K 原始大小，落盘到新 raw 数据集。已成功且有完整两张输出"
          "的源图会幂等跳过；失败可重试，绝不覆盖已有文件。需要已登录 Chrome 中的 Flow 项目"
          "标签页，以及 macOS「辅助功能」与 Chrome「允许来自 Apple 事件的 JavaScript」权限。")
    def ldp_flow_convert(image: str, aspect: str, dataset: str = "",
                         dry_run: bool = False) -> dict:
        chosen = dataset.strip() or os.environ.get("LDP_FLOW_DATASET") or FLOW_DEFAULT_DATASET
        converter = FlowConverter(
            data_dir=data_root,
            source_dir=flow_source_root,
            dataset=chosen,
            source_dataset=FLOW_DEFAULT_SOURCE_DATASET,
            driver_factory=flow_driver_factory or ChromeAppleScriptDriver,
            generation_timeout=_env_float("LDP_FLOW_TIMEOUT", 600.0),
            download_timeout=_env_float("LDP_FLOW_DOWNLOAD_TIMEOUT", 180.0),
            poll_interval=_env_float("LDP_FLOW_POLL_INTERVAL", 2.0),
        )
        return converter.convert(image, aspect, dry_run=dry_run)

    @tool("写入逐张审核标注（动画帧没有 booru 标签，构图只能靠这一步）："
                             "labels 是 {文件名: {framing, angle, background, outfit, expression, verdict, note}}；"
                             "framing 取 full_body/upper_body/close_up/back，angle 取 front/three_quarter/profile/back，"
                             "background 取 scene/sky/simple，verdict 取 keep/reject/unsure。"
                             "不带 labels 时只回当前覆盖率与未标列表。")
    def ldp_label(name: str, labels: dict[str, dict] | None = None) -> dict:
        raw = raw_of(name)
        if not labels:
            return {"ok": True, "name": name, **labels_mod.coverage(raw)}
        merged = labels_mod.merge(raw, labels)
        return {"ok": True, "name": name, **merged}

    @tool("裁掉烧录字幕或按比例居中裁图：把 files 里列出的每张图按 bottom 比例"
                             "切掉底部一条（0.11 = 去掉底部 11%），传 box=[x, y, w, h] "
                             "用 0..1 比例指一个裁剪框，或传 aspect='auto' 为每张图自动"
                             "匹配最接近的完整比例表（8:1、4:1、21:9、2:1、16:9、3:2、4:3、5:4、"
                             "1:1、1:8、1:4、1:2、9:16、2:3、3:4、4:5），也可传规范比例如 '2:1' "
                             "按该比例最大居中裁剪。aspect 与 box / bottom 互斥。"
                             "原图先备份进 _original/、每次裁剪记账到 crops.json（含比例匹配结果）、"
                             "失效的 _norm/_hr 缓存自动删掉；restore=True 还原；dry_run=True "
                             "不改盘并返回原尺寸、匹配比例、裁剪后尺寸与 box。"
                             "只动 files 里点名的文件——空列表会报错，免得手一抖裁了整批。")
    def ldp_crop(name: str, files: list[str], bottom: float = 0.0,
                 box: list[float] | None = None, restore: bool = False,
                 dry_run: bool = False, aspect: str | None = None) -> dict:
        raw = raw_of(name)
        if not files:
            raise ValueError("files 不能为空：只裁显式列出的文件，避免误伤整批图")
        if restore:
            return {"ok": True, "name": name,
                    "restored": [restore_image(raw, f) for f in files],
                    "dataset": card(name)}
        if aspect is not None:
            if box is not None:
                raise ValueError("aspect 与 box 不能同时使用：比例裁剪和自定义框互斥")
            if bottom != 0:
                raise ValueError("aspect 与 bottom 不能同时使用：比例裁剪和字幕条裁剪互斥")
            plans = [aspect_crop_plan(raw, f, aspect) for f in files]
            if dry_run:
                return {"ok": True, "name": name, "dry_run": True,
                        "crops": plans}
            return {"ok": True, "name": name,
                    "crops": [crop_aspect(raw, f, aspect, plan=plan)
                              for f, plan in zip(files, plans)],
                    "dataset": card(name)}
        if box is not None:
            if len(box) != 4:
                raise ValueError("box 必须是 [x, y, w, h] 四个 0..1 的比例")
            x, y, w, h = (float(v) for v in box)
        else:
            if not 0 < bottom < 0.5:
                raise ValueError("bottom 要在 0 与 0.5 之间，例如 0.11")
            x, y, w, h = 0.0, 0.0, 1.0, 1.0 - bottom
        if dry_run:
            previews = []
            for f in files:
                with Image.open(raw / f) as im:
                    width, height = im.size
                previews.append({"file": f, "from_size": [width, height],
                                 "size": [int(round(width * w)), int(round(height * h))]})
            return {"ok": True, "name": name, "dry_run": True, "crops": previews}
        return {"ok": True, "name": name,
                "crops": [crop_fractions(raw, f, x, y, w, h) for f in files],
                "dataset": card(name)}

    @tool("把明确列出的原图移入 _rejected/（单步撤销用 ldp_restore，不需要自己 shell mv）。"
                             "files 必须是文件名，不会覆盖已有 _rejected/ 同名文件。")
    def ldp_reject(name: str, files: list[str], dry_run: bool = False) -> dict:
        raw = raw_of(name)
        return {**reject_files(raw, files, dry_run=dry_run), "dataset": card(name)}

    @tool("单步撤回误删：把 _rejected/（或 _reserve/）里的图片移回 data/raw/<name>/。"
                             "files 省略或空列表=恢复整个 side 目录；不会覆盖已存在的活动图。"
                             "source 取 rejected/reserve。恢复 rejected 时把已有 review label 的 verdict 改回 keep；"
                             "dry_run=True 只报告。")
    def ldp_restore(name: str, files: list[str] | None = None,
                    source: str = "rejected", dry_run: bool = False) -> dict:
        raw = raw_of(name)
        return {**restore_files(raw, files, source=source, dry_run=dry_run),
                "dataset": card(name)}

    @tool("联系表：把 raw / _probe / _rejected / _reserve 里的图拼成 12 张一屏的带序号网格，"
                             "写 data/review/<name>/sheet-*.jpg + .html，返回图与同序文件名。"
                             "inline=True 时还会把 JPEG 作为 image content 返回；视觉筛选时用这个模式，"
                             "不要只凭 booru 标签判断画面。")
    def ldp_contact_sheet(name: str, source: str = "raw", video: str = "",
                          page: int = 1, per_page: int = 12,
                          inline: bool = False):
        raw = raw_of(name)
        sheet = build_sheet(raw, data_root, name, source=source, video=video,
                            page=page, per_page=per_page)
        result = {"ok": True, "name": name, **sheet}
        if inline:
            return [result, MCPImage(path=sheet["sheet"])]
        return result

    @tool("按配额挑选：读 meta.jsonl 的标签与 labels.json 的审核结论，"
                             "按构图/角度/背景配额挑到 target 张；尺寸过小、比例极端、标签命中 "
                             "reject_tags、审核结论为 reject 的移入 _rejected/，落选的合法图移入 _reserve/。"
                             "dry_run=True 只看报告不动盘；报告写 curate_report.md/json。")
    def ldp_curate(name: str, target: int = 40,
                   reject_tags: list[str] | None = None,
                   require_tags: list[str] | None = None,
                   rejected: list[str] | None = None,
                   min_short_edge: int = 768, max_aspect: float = 2.2,
                   max_per_episode: int = 0, dry_run: bool = False) -> dict:
        raw = raw_of(name)
        report = curate(raw, target=target, reject_tags=reject_tags or [],
                        require_tags=require_tags or [], rejected=rejected or [],
                        min_short_edge=min_short_edge, max_aspect=max_aspect,
                        max_per_episode=max_per_episode, dry_run=dry_run)
        return {"ok": True, "name": name, **report, "dataset": card(name)}

    # -- studio (only when the web backend answers) ----------------------
    @tool("Studio（web 后端）是否可用，以及 studio_* 工具当前有没有注册。"
                             "Studio 没跑时只有 ldp_* 工具可用。")
    def studio_status() -> dict:
        ok, detail = client.reachable() if probe else (False, studio_detail)
        return {
            "reachable": ok, "url": client.base_url, "detail": detail,
            "tools_registered": studio_up,
            "hint": (f"Studio 未运行：在项目根目录执行 {START_STUDIO_HINT}，"
                     "然后重启 MCP 客户端以加载 studio_* 工具")
            if not studio_up else
            "Studio 可用：任务会停在审核门，裁剪与最终确认只能由人工在浏览器完成；"
            "agent 不提供 approve / crop-done 工具",
        }

    if studio_up:
        @tool("画廊视图：数据集与进行中的任务（含阶段、进度、是否停在审核/已暂存）。")
        def studio_list_datasets() -> list[dict]:
            return client.list_datasets()

        @tool("从两个已有采集创建 i2i 数据集：按同名文件自动配对，支持 raw 顶层或 _hr 放大图；"
                         "reuse_captions=True 会复用源采集的 start/end caption。"
                         "finalize=True 写入 start/end，build=True 同时组装 _control；"
                         "build 需要 end caption 完整。")
        def studio_i2i_from_collections(
            name: str, start: str, end: str, trigger: str = "", scheme: str = "",
            edit_instruction: str = "", caption_mode: str = "long",
            source: str = "raw", reuse_captions: bool = True,
            finalize: bool = False, build: bool = False,
        ) -> dict:
            if not name.strip() or name.strip() in {"start", "end"}:
                raise ValueError("i2i 数据集名不能为空，也不能使用 start/end")
            if source not in {"raw", "hr"}:
                raise ValueError("source 只能是 raw 或 hr")
            initial = client.create_i2i_from_collections({
                "name": name.strip(), "start": start.strip(), "end": end.strip(),
                "trigger": trigger, "scheme": scheme,
                "edit_instruction": edit_instruction, "caption_mode": caption_mode,
                "source": source, "reuse_captions": reuse_captions,
            })
            warnings = list(initial.get("warnings") or [])
            created_pairs = len(initial.get("pairs") or [])
            result = initial
            finalized = bool(finalize or build)
            if finalized:
                result = {**initial, **client.finalize_i2i(name.strip())}
            if build:
                result = {**result, **client.build_i2i(name.strip())}
            return {
                **result, "name": name.strip(), "source": source,
                "warnings": warnings, "created_pairs": created_pairs,
                "finalized": finalized, "built": bool(build),
                "next": ("已组装 i2i；可在队列中上传/训练" if build else
                         "已写入 start/end；先补齐 end caption，再 studio_i2i_build"
                         if finalized else
                         "已自动配对；检查 warnings 后 studio_i2i_finalize，或重新调用并传 finalize=true"),
            }

        @tool("把两个已有采集追加到已有 i2i 数据集（按同名文件配对）。"
                         "source=raw|hr；reuse_captions=True 复用源 caption。"
                         "如果裁剪后的文件因重名被导入为 0018_1.png，先看 studio_i2i_state，"
                         "再用 studio_i2i_add_pair 手动配对，不要重建数据集。")
        def studio_i2i_add_collections(
            name: str, start: str, end: str, source: str = "raw",
            reuse_captions: bool = True, finalize: bool = False,
        ) -> dict:
            if source not in {"raw", "hr"}:
                raise ValueError("source 只能是 raw 或 hr")
            initial = client.add_i2i_collections(name, {
                "start": start.strip(), "end": end.strip(), "source": source,
                "reuse_captions": reuse_captions,
            })
            warnings = list(initial.get("warnings") or [])
            created_pairs = len(initial.get("pairs") or [])
            result = initial
            if finalize:
                result = {**initial, **client.finalize_i2i(name)}
            return {**result, "name": name, "warnings": warnings,
                    "created_pairs": created_pairs, "finalized": bool(finalize)}

        @tool("手动添加一对 i2i：start/end 是 inbox 里的文件名，可以不同名（例如裁剪后"
                         "的 0018_1.png 与 end/0018.png），但长宽比必须一致。"
                         "finalize=True 会立即写入 start/end；否则之后再调用 studio_i2i_finalize。")
        def studio_i2i_add_pair(name: str, start: str, end: str,
                                finalize: bool = False) -> dict:
            if not start.strip() or not end.strip():
                raise ValueError("start/end 不能为空")
            result = client.add_i2i_pair(name, start.strip(), end.strip())
            if finalize:
                result = {**result, **client.finalize_i2i(name)}
            return {**result, "name": name, "finalized": bool(finalize),
                    "next": "已写入 start/end；补齐 end caption 后 studio_i2i_build"
                    if finalize else "检查配对后再 studio_i2i_finalize"}

        @tool("从 i2i 的 start/end inbox 删除一个未配对文件；用于清理裁剪前的旧图"
                         "（例如换掉尺寸错误的 0018.png）。已配对的文件用 studio_i2i_remove_pair。")
        def studio_i2i_remove_inbox(name: str, side: str, file: str) -> dict:
            if side not in {"start", "end"}:
                raise ValueError("side 只能是 start 或 end")
            return client.remove_i2i_inbox(name, side, file)

        @tool("解除一个 i2i 配对（pair_id 形如 0001），随后可重新 import 或 add_pair。")
        def studio_i2i_remove_pair(name: str, pair_id: str) -> dict:
            return client.remove_i2i_pair(name, pair_id)

        @tool("读取 i2i 配对状态：start/end 可用数、已配对数、finalize 与 caption 状态、warnings。")
        def studio_i2i_state(name: str) -> dict:
            return client.i2i_state(name)

        @tool("把 i2i 配对写入 start/end（完成配对）。")
        def studio_i2i_finalize(name: str) -> dict:
            return client.finalize_i2i(name)

        @tool("处理 i2i caption：普通模式启动 JoyCaption 任务（side=both|start|end）；"
              "mode=instruction 时同步写入逐对编辑指令，不走模型，可 analyze/dry_run。")
        def studio_i2i_caption(name: str, side: str = "end", mode: str = "long",
                               force: bool = False,
                               instructions: dict[str, str] | None = None,
                               template_pool: list[str] | None = None,
                               per_template: dict[str, list[str]] | None = None,
                               assignment: dict[str, str] | None = None,
                               keep_clause_prob: float = 0.6,
                               seed: int = 42,
                               max_words: int = 20,
                               language: str = "en",
                               banned_words: list[str] | None = None,
                               analyze: bool = False,
                               dry_run: bool = False,
                               skip_degenerate: bool = False,
                               preview_pairs: list[str] | None = None) -> dict:
            if side not in {"both", "start", "end"}:
                raise ValueError("side 只能是 both/start/end")
            if mode == "instruction":
                return client.caption_i2i(name, {
                    "side": side, "mode": mode, "force": force,
                    "instructions": instructions or {},
                    "template_pool": template_pool or [],
                    "per_template": per_template or {},
                    "assignment": assignment or {},
                    "keep_clause_prob": keep_clause_prob,
                    "seed": seed, "max_words": max_words,
                    "language": language, "banned_words": banned_words or [],
                    "analyze": analyze, "dry_run": dry_run,
                    "skip_degenerate": skip_degenerate,
                    "preview_pairs": preview_pairs or [],
                })
            return client.caption_i2i(name, {"side": side, "mode": mode, "force": force})

        @tool("回滚最近一次 mode=instruction 写入的 i2i 逐对指令（读取 _i2i/instruction.prev.json）。")
        def studio_i2i_instruction_rollback(name: str) -> dict:
            return client.request("POST", f"/api/datasets/{name}/i2i/instruction/rollback")

        @tool("组装 i2i 数据集：end 写到 image_dir，start 写到 _control，并生成 txt/清单。")
        def studio_i2i_build(name: str) -> dict:
            return client.build_i2i(name)

        @tool("创建采集+流水线任务（带人工审核）。sources 是数据源名列表，tags 是共享关键词，"
                                 "tags_by_source 可给单个源单独关键词。preset 选训练底座（决定几何整理与桶参数），"
                                 "upscale=True 则在打标后自动跑放大步。任务会停在审核门，返回 job_id 供轮询。")
        def studio_create_job(name: str, sources: list[str], tags: str, limit: int = 10,
                              ratings: str = "g,s", mode: str = "long", trigger: str = "",
                              preset: str = "", scheme: str = "",
                              upscale: bool = False, min_size: int = 512,
                              tags_by_source: dict[str, str] | None = None) -> dict:
            specs = [{"name": n, "tags": (tags_by_source or {}).get(n) or tags}
                     for n in _check_sources(sources)]
            result = client.create_job({
                "name": name, "sources": specs, "limit": limit, "ratings": ratings,
                "mode": mode, "trigger": trigger, "preset": preset, "scheme": scheme,
                "upscale": upscale, "min_size": min_size,
            })
            return {**result, "name": name,
                    "next": "轮询 studio_job_status；状态到 review 后调用 studio_review "
                            "把清单交给用户，并在浏览器里完成裁剪与最终确认；"
                            "agent 不要 approve 或标记 crop-done"}

        @tool("进行中的任务列表（id / 名称 / 阶段 / 状态）。")
        def studio_list_jobs() -> list[dict]:
            return client.list_jobs()

        @tool("单个任务状态：status（queued/running/review/done/error/canceled）、stage、"
                                 "progress、crop_done、以及 since 之后的事件日志（进度、错误原因）。")
        def studio_job_status(job_id: str, since: int = 0) -> dict:
            return client.job(job_id, since=since)

        @tool("审核门当前这一轮的图片清单：文件名、尺寸、是否已裁剪、分级与标签，"
                                 "以及裁剪门状态（crop_done）和 rejected。人工在浏览器里看图、裁剪并"
                                 "最终确认；agent 可以辅助 studio_reject_review / studio_restore_review，"
                                 "但不能 approve 或跳过裁剪门。")
        def studio_review(job_id: str) -> dict:
            return {"job_id": job_id, **client.review(job_id)}

        @tool("批量排除当前审核轮次的图片：files 为文件名列表。服务端会校验整批后移入 "
                                 "_rejected/；需要撤回时直接调 studio_restore_review。")
        def studio_reject_review(job_id: str, files: list[str]) -> dict:
            if not files:
                raise ValueError("files 不能为空")
            return {"job_id": job_id, **client.reject_review(job_id, files)}

        @tool("撤回当前审核轮次误删的图片。files 省略/空=恢复该轮全部 rejected；"
                                 "只允许恢复 job.deleted 中记录的文件，不会覆盖活动文件。")
        def studio_restore_review(job_id: str, files: list[str] | None = None) -> dict:
            review = client.review(job_id)
            target = files or review.get("rejected") or []
            result = client.restore_review(job_id, target)
            return {"job_id": job_id, "requested": target, **result}

        @tool("补齐当前审核批次：保留已审核文件，按已排除数量重新抓取替换并再次停在审核门。"
                                 "不提供 approve / crop-done；最终确认必须由人工在 Web 界面完成。")
        def studio_refetch_review(job_id: str) -> dict:
            return {"job_id": job_id,
                    **client.submit_review(job_id, action="refetch")}

        @tool("检查 Modal Fizgig 训练连接：是否已连接、GPU、当前 run、远端训练文件夹与输出。"
                                 "连接信息可用 studio_fizgig_instance_update 修改；此工具不会返回代理令牌。")
        def studio_fizgig_status() -> dict:
            return client.fizgig()

        @tool("只读列出全部 Fizgig 实例：当前实例、URL、是否有代理令牌、是否本地、"
              "在线状态、GPU 设备与失败原因。永不返回明文 token。")
        def studio_fizgig_instance_list() -> dict:
            payload = client.fizgig_instances()
            rows = []
            for item in payload.get("instances") or []:
                url = str(item.get("url") or "")
                if not url:
                    probe = {"reachable": False, "detail": "未填写 URL", "device": ""}
                else:
                    try:
                        probe = client.test_fizgig_instance(str(item.get("id") or ""),
                                                            timeout=15.0)
                    except StudioError as exc:
                        probe = {"reachable": False, "detail": str(exc), "device": ""}
                reachable = bool(probe.get("reachable"))
                rows.append({
                    "id": str(item.get("id") or ""),
                    "name": str(item.get("name") or ""),
                    "url": url,
                    "has_proxy_token": bool(item.get("has_proxy_token")),
                    "is_local": _is_local_url(url),
                    "reachable": reachable,
                    "device": str(probe.get("device") or _device_from_detail(probe.get("detail") or "")),
                    "error": "" if reachable else str(probe.get("detail") or ""),
                })
            return {"ok": True, "active_id": str(payload.get("active_id") or ""),
                    "instances": rows}

        @tool("切换当前 Fizgig 实例。先探测目标；失败时返回 instance_unreachable，"
              "active_id 保持原值。成功后返回设备名。")
        def studio_fizgig_instance_activate(instance_id: str) -> dict:
            payload = client.fizgig_instances()
            active_id = str(payload.get("active_id") or "")
            target = next((item for item in payload.get("instances") or []
                           if str(item.get("id") or "") == instance_id), None)
            if target is None:
                return {"ok": False, "error": "instance_not_found",
                        "detail": f"实例 {instance_id} 不存在", "active_id": active_id}
            try:
                probe = client.test_fizgig_instance(instance_id, timeout=15.0)
            except StudioError as exc:
                return {"ok": False, "error": "instance_unreachable",
                        "detail": str(exc), "active_id": active_id}
            if not probe.get("reachable"):
                return {"ok": False, "error": "instance_unreachable",
                        "detail": str(probe.get("detail") or "实例不可达"),
                        "active_id": active_id}
            client.select_fizgig_instance(instance_id)
            try:
                after = client.test_fizgig_instance(instance_id, timeout=15.0)
            except StudioError as exc:
                after = {"reachable": False, "detail": str(exc)}
            if not after.get("reachable"):
                if active_id:
                    try:
                        client.select_fizgig_instance(active_id)
                    except StudioError:
                        pass
                return {"ok": False, "error": "instance_unreachable",
                        "detail": str(after.get("detail") or "切换后探测失败"),
                        "active_id": active_id}
            return {"ok": True, "active_id": instance_id, "reachable": True,
                    "device": str(after.get("device")
                                  or _device_from_detail(after.get("detail") or ""))}

        @tool("更新一个 Fizgig 实例的 URL 或代理令牌，写后立即探测并返回结果。"
              "clear_proxy_token=true 清除令牌；token 只回布尔。")
        def studio_fizgig_instance_update(instance_id: str, url: str | None = None,
                                          proxy_token: str | None = None,
                                          clear_proxy_token: bool = False) -> dict:
            payload = client.fizgig_instances()
            target = next((item for item in payload.get("instances") or []
                           if str(item.get("id") or "") == instance_id), None)
            if target is None:
                return {"ok": False, "error": "instance_not_found",
                        "detail": f"实例 {instance_id} 不存在"}
            if url is not None and str(url).lower().startswith("https://") and _is_local_url(url):
                return {"ok": False, "error": "invalid_url",
                        "detail": "本地/隧道地址应使用 http://，不要用 https://127.0.0.1"}
            body: dict = {}
            if url is not None:
                body["url"] = url
            if clear_proxy_token:
                body["proxy_token"] = ""
            elif proxy_token is not None:
                body["proxy_token"] = proxy_token
            if body:
                try:
                    payload = client.update_fizgig_instance(instance_id, body)
                except StudioError as exc:
                    return {"ok": False, "error": "instance_update_failed",
                            "detail": str(exc)}
                target = next((item for item in payload.get("instances") or []
                               if str(item.get("id") or "") == instance_id), target)
            try:
                probe = client.test_fizgig_instance(instance_id, timeout=15.0)
            except StudioError as exc:
                probe = {"reachable": False, "detail": str(exc), "device": ""}
            return {
                "ok": True,
                "instance_id": instance_id,
                "url": str(target.get("url") or ""),
                "has_proxy_token": bool(target.get("has_proxy_token")),
                "probe": {
                    "reachable": bool(probe.get("reachable")),
                    "device": str(probe.get("device")
                                  or _device_from_detail(probe.get("detail") or "")),
                    "detail": str(probe.get("detail") or ""),
                },
            }

        @tool("把已组装的 Studio 数据集打包上传到已连接的 Fizgig。name 是本地数据集名。")
        def studio_fizgig_upload(name: str) -> dict:
            return client.upload_fizgig_dataset(name)

        @tool("读取 Fizgig 当前训练 run 的状态和增量日志（since 传上次返回的 next）。")
        def studio_fizgig_run(since: int = 0) -> dict:
            return client.fizgig_run(since)

        @tool("读取 Fizgig 当前训练 run 的状态和增量日志（studio_fizgig_run 的同义名）。")
        def studio_fizgig_run_logs(since: int = 0) -> dict:
            return client.fizgig_run(since)

        @tool("停止 Fizgig 当前训练 run（已保存的 epoch/state 保留）。")
        def studio_fizgig_stop() -> dict:
            return client.stop_fizgig()

        @tool("列出 Fizgig 输出目录中的 LoRA 与 epoch checkpoint（含下载 URL）。")
        def studio_fizgig_outputs() -> dict:
            return client.fizgig_outputs()

        @tool("查看 Modal/Fizgig 运行时：配置是否完整、部署阶段、Fizgig 就绪状态、自动释放与 workflow hold。")
        def studio_modal_status() -> dict:
            return client.modal_status()

        @tool("更新 Modal 启动配置：GPU、auto_stop、min_containers、scaledown_seconds。"
              "GPU 必须在白名单内；常驻计费场景会返回 cost_note。")
        def studio_modal_config_update(gpu: str | None = None,
                                       auto_stop: bool | None = None,
                                       min_containers: int | None = None,
                                       scaledown_seconds: int | None = None) -> dict:
            body = {key: value for key, value in {
                "gpu": gpu, "auto_stop": auto_stop,
                "min_containers": min_containers,
                "scaledown_seconds": scaledown_seconds,
            }.items() if value is not None}
            return client.update_modal_config(body)

        @tool("启动 Modal 部署并唤醒 Fizgig。会占用付费 GPU，必须由用户明确要求且 "
              "confirm_spend=true；缺少确认时拒绝启动。")
        def studio_modal_start(confirm_spend: bool = False) -> dict:
            if not confirm_spend:
                raise ValueError("启动 Modal 会产生 GPU 费用；用户明确同意后传 confirm_spend=true")
            return client.start_modal()

        @tool("停止 Modal 应用并释放 GPU；Modal Volume 中的模型、数据集和输出保留。")
        def studio_modal_stop() -> dict:
            return client.stop_modal()

        @tool("查看全局训练队列：所有数据集共享一个队列，一次只跑一个 GPU run。"
                                 "测试 run 完成后停在 waiting_approval，需用户看样例后确认。")
        def studio_train_queue() -> dict:
            return client.train_queue()

        @tool("用 Studio 设置里选择的 Provider/模型，根据数据集内容线索（显式 trigger、"
              "tags、非 instruction caption）生成多条 Fizgig 采样 prompt；i2i 编辑指令"
              "不会当作 caption。返回 prompts 列表；不会启动 GPU 训练。")
        def studio_train_sample_prompts(dataset: str, count: int = 4,
                                        trigger: str = "", mode: str = "test",
                                        direction: str = "") -> dict:
            return client.generate_sample_prompts({
                "dataset": dataset, "count": count, "trigger": trigger,
                "mode": mode, "direction": direction,
            })

        @tool("把数据集加入全局训练队列。默认 strategy=test（低分辨率 0.25MP / 2 epochs，"
                                 "完成后等待用户确认）；strategy=formal 直接排正式高分辨率训练。"
                                 "train_mode=auto 按 dataset_info 的 type/control_dir 解析；"
                                 "i2i 可用 control_dataset 指定远端控制集。"
                                 "sample_reference_dataset / sample_reference_dir / sample_references "
                                 "可指定多张采样参考图，sample_pairing=one_to_one|matrix|first_only，"
                                 "sample_use_ref_captions=true 时优先读同名 .txt；dry_run=true "
                                 "只返回解析结果/估算/plan，不创建 job、不上传参考图。"
                                 "on_conflict=fail|suffix|overwrite（默认 fail）：同名输出已存在时"
                                 "fail 拒绝、suffix 自动加 _2/_3 后缀、overwrite 仅在显式选择时"
                                 "覆盖同名输出；返回值带 resolved_lora_name 与 conflict_resolution。")
        def studio_train_enqueue(name: str, strategy: str = "test",
                                 family: str = "", lora_name: str = "",
                                 epochs: int = 0, megapixels: str = "",
                                 test_epochs: int = 0, test_megapixels: str = "",
                                 preset: str = "", sample_prompt: str = "",
                                 sample_prompts: list[str] | None = None,
                                 formal_epochs: int = 0,
                                 formal_megapixels: str = "",
                                 train_mode: str = "auto",
                                 control_dataset: str = "",
                                 edit_instruction: str = "",
                                 sample_reference_dataset: str | None = None,
                                 sample_reference_dir: str | None = None,
                                 sample_references: list[str] | None = None,
                                 sample_pairing: str = "one_to_one",
                                 sample_use_ref_captions: bool = False,
                                 sample_max_outputs: int = 12,
                                 dry_run: bool = False,
                                 on_conflict: str = "fail",
                                 overrides: dict | None = None) -> dict:
            body = {"name": name, "strategy": strategy, "family": family,
                    "lora_name": lora_name, "megapixels": megapixels,
                    "test_megapixels": test_megapixels,
                    "preset": preset, "sample_prompt": sample_prompt,
                    "sample_prompts": sample_prompts,
                    "formal_megapixels": formal_megapixels,
                    "train_mode": train_mode,
                    "control_dataset": control_dataset,
                    "edit_instruction": edit_instruction,
                    "sample_pairing": sample_pairing,
                    "sample_use_ref_captions": sample_use_ref_captions,
                    "sample_max_outputs": sample_max_outputs,
                    "on_conflict": on_conflict,
                    "dry_run": dry_run}
            if sample_reference_dataset is not None:
                body["sample_reference_dataset"] = sample_reference_dataset
            if sample_reference_dir is not None:
                body["sample_reference_dir"] = sample_reference_dir
            if sample_references is not None:
                body["sample_references"] = sample_references
            if overrides is not None:
                body["overrides"] = overrides
            if epochs:
                body["epochs"] = epochs
            if test_epochs:
                body["test_epochs"] = test_epochs
            if formal_epochs:
                body["formal_epochs"] = formal_epochs
            return client.enqueue_training(body)

        @tool("通过一个 waiting_approval 的测试 run，安排正式高分辨率训练。"
                                 "只有用户看过测试生成结果并明确同意后，传 "
                                 "confirm_user_approval=true 才能调用。on_conflict=fail|suffix|overwrite "
                                 "决定正式输出名已存在时拒绝、自动加后缀还是显式覆盖。")
        def studio_train_approve(job_id: str, epochs: int = 0,
                                 megapixels: str = "",
                                 on_conflict: str = "fail",
                                 confirm_user_approval: bool = False) -> dict:
            if not confirm_user_approval:
                raise ValueError("测试通过必须由用户明确确认；传 confirm_user_approval=true")
            body = {"megapixels": megapixels, "on_conflict": on_conflict}
            if epochs:
                body["epochs"] = epochs
            return client.approve_training(job_id, body)

        @tool("续训一个正式训练 run：target_epochs 是续训后的总 epochs（不是新增量），"
              "从 Fizgig 最新保存的 checkpoint 继续。mode=after_current 等当前 run 完成后再开始；"
              "mode=now 会先停止当前 run，必须由用户明确确认并传 confirm_stop=true。"
              "不会原地修改正在运行任务的 epochs，而是新增一个 continue 队列项。"
              "不传 sample_* 时完整继承 parent job 的参考图、pairing、prompt 与采样频率；"
              "传 sample_reference_dataset / sample_reference_dir / sample_references / "
              "sample_pairing / sample_use_ref_captions / sample_max_outputs / "
              "sample_prompts_exact / sample_every_n_epochs 时按新值重新解析本次采样。")
        def studio_train_continue(job_id: str, target_epochs: int,
                                  mode: str = "after_current",
                                  confirm_stop: bool = False,
                                  sample_reference_dataset: str | None = None,
                                  sample_reference_dir: str | None = None,
                                  sample_references: list[str] | None = None,
                                  sample_pairing: str | None = None,
                                  sample_use_ref_captions: bool | None = None,
                                  sample_max_outputs: int | None = None,
                                  sample_prompts: list[str] | None = None,
                                  sample_prompts_exact: list[str] | None = None,
                                  sample_every_n_epochs: int | None = None) -> dict:
            if mode not in ("after_current", "now"):
                raise ValueError("mode 只能是 after_current 或 now")
            if mode == "now" and not confirm_stop:
                raise ValueError("立即续训会中止当前 run；用户明确确认后传 confirm_stop=true")
            body = {
                "target_epochs": target_epochs,
                "mode": mode,
                "confirm_stop": confirm_stop,
            }
            for key, value in (
                ("sample_reference_dataset", sample_reference_dataset),
                ("sample_reference_dir", sample_reference_dir),
                ("sample_references", sample_references),
                ("sample_pairing", sample_pairing),
                ("sample_use_ref_captions", sample_use_ref_captions),
                ("sample_max_outputs", sample_max_outputs),
                ("sample_prompts", sample_prompts),
                ("sample_prompts_exact", sample_prompts_exact),
                ("sample_every_n_epochs", sample_every_n_epochs),
            ):
                if value is not None:
                    body[key] = value
            return client.continue_training(job_id, body)

        @tool("停止全局队列中的某个训练 run（已保存的 epoch/state 保留）。")
        def studio_train_stop(job_id: str) -> dict:
            return client.stop_training(job_id)

        @tool("重试队列中失败/中断/被停止的 run（会带 force 重新检查并启动）。")
        def studio_train_retry(job_id: str) -> dict:
            return client.retry_training(job_id)

        @tool("读取测试/正式 run 的生成样例（Fizgig sample 图片 URL）。")
        def studio_train_samples(job_id: str) -> dict:
            return client.training_samples(job_id)

        @tool("把已完成正式训练的 .safetensors 下载到本机 data/train_outputs/<job_id>/，"
              "返回本地路径和下载 URL。")
        def studio_train_download_outputs(job_id: str) -> dict:
            return client.download_training_outputs(job_id)

        @tool("重建已组装数据集的图片与 caption 配对（从记录的 raw 目录重新组装）。")
        def studio_dataset_rebuild(name: str, trigger: str = "") -> dict:
            return client.rebuild(name, {"trigger": trigger})

        @tool("把已组装数据集导出为 zip 到本机 data/exports/，返回路径。")
        def studio_dataset_export(name: str, trigger: str = "") -> dict:
            filename = f"{workspace.safe_name(name)}.zip"
            destination = data_root / "exports" / filename
            path = client.download_dataset_export(name, trigger, destination)
            return {"ok": True, "name": name, "path": str(path),
                    "url": f"/data/exports/{filename}"}

        @tool("列出 Agent 工作流：全局、跨数据集的状态、当前步骤、人工等待点和训练队列关联。")
        def studio_workflow_list() -> list[dict]:
            return client.list_workflows()

        @tool("创建工作流 DAG：把多步任务拆成带依赖的工作节点。template=dataset_pipeline "
              "可直接生成采集→审核→数据→训练→验证的模板；custom 需要传 nodes。"
              "每个工作节点会启动独立子代理。role 取 inspect / collect / review / caption / "
              "upscale / build / dataset / train / verify / custom_readonly；工具由服务端白名单决定。"
              "多步或会修改数据集的用户任务应先调用本工具，而不是连续手工调用底层工具。")
        def studio_workflow_plan(
            goal: str, name: str = "", template: str = "custom",
            mode: str = "existing", nodes: list[dict] | None = None,
            config: dict | None = None,
        ) -> dict:
            return client.create_workflow_plan({
                "goal": goal,
                "name": name,
                "template": template,
                "mode": mode,
                "nodes": nodes or [],
                "config": config or {},
            })

        @tool("启动端到端工作流。mode=collect 从采集开始并停在人工审核；mode=existing "
              "使用已有数据集。confirm_spend=true 才允许在需要时启动 Modal GPU。")
        def studio_workflow_start(
            name: str, mode: str = "existing",
            sources: list[str] | None = None, tags: str = "",
            tags_by_source: dict[str, str] | None = None,
            limit: int = 30, ratings: str = "g,s", min_size: int = 512,
            caption_mode: str = "long", trigger: str = "", scheme: str = "",
            preset: str = "",
            normalize: bool = False, upscale: bool = False,
            family: str = "krea2", lora_name: str = "", sample_prompt: str = "",
            sample_prompts: list[str] | None = None,
            test_epochs: int = 2, test_megapixels: str = "0.25",
            formal_epochs: int = 12, formal_megapixels: str = "1.0",
            on_conflict: str = "fail",
            repeats: int = 10, batch_size: int = 1, tag_dropout: float = 0.0,
            no_shuffle: bool = False, download_artifacts: bool = True,
            confirm_spend: bool = False,
        ) -> dict:
            specs = [{"name": item, "tags": (tags_by_source or {}).get(item) or tags}
                     for item in (sources or [])]
            return client.create_workflow({
                "name": name, "mode": mode, "sources": specs, "limit": limit,
                "ratings": ratings, "min_size": min_size, "caption_mode": caption_mode,
                "trigger": trigger, "scheme": scheme, "preset": preset,
                "normalize": normalize,
                "upscale": upscale, "family": family, "lora_name": lora_name,
                "sample_prompt": sample_prompt, "sample_prompts": sample_prompts,
                "test_epochs": test_epochs,
                "test_megapixels": test_megapixels, "formal_epochs": formal_epochs,
                "formal_megapixels": formal_megapixels, "on_conflict": on_conflict,
                "repeats": repeats,
                "batch_size": batch_size, "tag_dropout": tag_dropout,
                "no_shuffle": no_shuffle, "download_artifacts": download_artifacts,
                "confirm_spend": confirm_spend,
            })

        @tool("读取单个工作流的完整步骤、事件、队列关联、人工等待原因和产物。")
        def studio_workflow_status(workflow_id: str) -> dict:
            return client.workflow(workflow_id)

        @tool("立即推进并恢复工作流；卡在 Modal 费用门时可传 confirm_spend=true（仅用户明确同意后）。")
        def studio_workflow_resume(workflow_id: str, confirm_spend: bool = False) -> dict:
            return client.resume_workflow(workflow_id, confirm_spend=confirm_spend)

        @tool("用户查看测试样例并明确同意后，通过工作流测试并安排正式训练。"
              "必须由用户当轮明确确认并传 confirm_user_approval=true，不得自动调用。")
        def studio_workflow_approve_test(workflow_id: str, epochs: int = 0,
                                         megapixels: str = "",
                                         on_conflict: str = "fail",
                                         confirm_user_approval: bool = False) -> dict:
            if not confirm_user_approval:
                raise ValueError("测试通过必须由用户明确确认；传 confirm_user_approval=true")
            body = {"megapixels": megapixels, "on_conflict": on_conflict}
            if epochs:
                body["epochs"] = epochs
            return client.approve_workflow_test(workflow_id, body)

        @tool("停止工作流：停止其活动训练、释放 workflow hold，并在由流程启动时停止 Modal。")
        def studio_workflow_cancel(workflow_id: str) -> dict:
            return client.cancel_workflow(workflow_id)

        @tool("重试工作流失败步骤；训练失败项走队列 retry，不会重复入队。")
        def studio_workflow_retry(workflow_id: str) -> dict:
            return client.retry_workflow(workflow_id)

        @tool("打开或关闭 v2 工作流节点的人工门禁。只有用户在本轮明确批准/拒绝时才调用。")
        def studio_workflow_node_gate(workflow_id: str, node_id: str,
                                      decision: str = "approve") -> dict:
            return client.release_workflow_gate(workflow_id, node_id, decision)

        @tool("重试 v2 工作流中失败或取消的单个节点。")
        def studio_workflow_node_retry(workflow_id: str, node_id: str) -> dict:
            return client.retry_workflow_node(workflow_id, node_id)

        @tool("对已存在的数据集重跑单个阶段：stage 取 fetch（补抓 count 张，走审核）/ "
                                 "caption（补打标或 force 全部重跑）/ normalize（几何整理）/ pack（生成训练配置）/ "
                                 "upscale（等比放大）。需要 Studio 里没有该数据集的进行中任务。")
        def studio_rerun_stage(name: str, stage: str, count: int | None = None,
                               mode: str = "", force: bool = False, preset: str = "",
                               no_trim: bool = False, repeats: int = 10,
                               batch_size: int = 1, tag_dropout: float = 0.0,
                               no_shuffle: bool = False, base_url: str = "") -> dict:
            body = {"count": count, "mode": mode or None, "force": force,
                    "preset": preset, "no_trim": no_trim, "repeats": repeats,
                    "batch_size": batch_size, "tag_dropout": tag_dropout,
                    "no_shuffle": no_shuffle, "base_url": base_url}
            return {"name": name, "stage": stage, **client.stage(name, stage, body)}

    return server


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="ldp.mcp_server",
        description="Latent Forge MCP server (stdio transport)")
    parser.add_argument("--studio-url", default="",
                        help=f"Studio base url (default: $LDP_STUDIO_URL or {DEFAULT_STUDIO_URL})")
    parser.add_argument("--data-dir", default="",
                        help="data directory (default: $LDP_DATA_DIR or ./data)")
    parser.add_argument("--no-studio", action="store_true",
                        help="register only the offline ldp_* tools")
    args = parser.parse_args(argv)

    server = build_server(
        data=Path(args.data_dir) if args.data_dir else None,
        studio="" if args.no_studio else (args.studio_url or None))
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
