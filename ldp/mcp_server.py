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
import base64
import contextlib
import functools
import json
import os
import re
import sys

from pathlib import Path
from typing import Any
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
START_STUDIO_HINT = (".venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 "
                     "--port 8000（或执行 ./start.sh）")

INSTRUCTIONS = (
    "Latent Forge 数据集流水线与 v2 工作区 MCP 工具。两层分工如下：\n"
    "1) 离线引擎层（ldp_*，直接读写 data/raw/<名> 与 data/dataset/<名>，无需 web 后端）：\n"
    "   - 自动采集流水线：ldp_fetch 采集 → ldp_caption 本地打标 → ldp_normalize 几何整理 → "
    "ldp_upscale 放大到 _hr_src → ldp_build 组装 → ldp_pack 生成 kohya 配置；"
    "ldp_schemes / ldp_presets 查看策略与底座预设。\n"
    "   - 视频抽帧与精筛：ldp_frames 抽帧 → ldp_contact_sheet(inline=True) 视觉看图 → "
    "ldp_label 逐张标注 → ldp_curate 按配额精选；误删用 ldp_restore，裁剪用 ldp_crop，"
    "导入本地目录用 ldp_import / ldp_import_dataset，Google Flow 转换用 ldp_flow_convert。\n"
    "   - 若要将离线产出的 data/raw/* 或 data/dataset/* 同步进新版 Web 工作区，"
    "在 Studio 可达时调用 studio_import_scan 浏览并调用 studio_import_execute 导入。\n"
    "2) Studio v2 工作区层（studio_*，需 FastAPI 后端运行于 http://127.0.0.1:8000）：\n"
    "   - 工作区与集合：studio_workspace_summary 查看总览；studio_list_collections / "
    "studio_create_collection / studio_update_collection / studio_delete_collection / "
    "studio_transfer_collection 管理 T2I 与 I2I 集合 tree，studio_export_collection 导出 zip + manifest。\n"
    "   - 素材与批量处理：studio_list_assets / studio_upload_assets / studio_update_asset / "
    "studio_move_assets / studio_trash_assets / studio_crop_asset 管理资产；"
    "studio_ops_upscale / studio_ops_caption / studio_ops_auto_crop 执行批量放大、打标与居中裁切。\n"
    "   - I2I 图像配对：studio_pairing_list / studio_pairing_state 查看配对项目；"
    "studio_pairing_add_pool / studio_pairing_remove_pool 管理 start/end 目标池；"
    "studio_pairing_create_pair / studio_pairing_update_pair / studio_pairing_delete_pair "
    "维护配对与编辑指令，完成后用 studio_export_collection 导出 start/ + end/ 结构包。\n"
    "studio_i2i_caption_pairs 按 {pairId: 指令} 批量写入配对编辑指令（不依赖打标模型）。\n"
    "   - 隐私部位检测：studio_privacy_models 确认模型可用 → studio_privacy_detect 发起检测"
    "（异步，立即返回 job_id）→ 反复 studio_privacy_job_status 轮询到 completed / partial / "
    "canceled / failed → 审核后 studio_privacy_save_annotations 写入标注数据集；"
    "studio_privacy_list_jobs 查看历史任务。\n"
    "   - 遮一下（Mask Desk）：studio_mask_desk_collections 列出可用集合 → "
    "studio_mask_desk_open_collection / studio_mask_desk_open_asset / studio_mask_desk_open_image "
    "打开只读打码会话（返回 sessionId、原图/预览尺寸与 session 坐标）→ "
    "studio_mask_desk_apply_masks 按预览像素坐标叠加马赛克/模糊/条带/心形区域（inline=True 可看图）→ "
    "studio_mask_desk_preview 随时生成最新预览 → studio_mask_desk_export_workspace "
    "作为新资产导回已有集合（单会话 + target_collection_id）或新建集合（可传 operation_id 幂等重试、force_new 强制另建），"
    "或 studio_mask_desk_export_image 导出到本地文件；结束调用 studio_mask_desk_close。\n"
    "   - 服务节点与训练队列：studio_servers_list / studio_server_create / studio_server_update / "
    "studio_server_test / studio_server_select 管理 Fizgig / Modal / ComfyUI / Caption 节点；"
    "唤醒离线 Modal GPU 节点会产生按分钟计费，必须经用户明确同意后在 studio_server_power 传 confirm_spend=true。"
    "studio_train_queue / studio_train_job / studio_train_enqueue / studio_train_continue / studio_train_resume / studio_train_control 管理训练队列；"
    "需要参考历史任务参数时先用 studio_train_job 读取，再用 studio_train_enqueue 的 template_job_id 复用；"
    "需要保存常用参数时用 studio_train_save_template 将任务存为训练模板；"
    "开始训练会占用 GPU 并产生费用，只有用户明确要求时才启动。\n"
    "3) 安全边界：破坏性的工作区全库重置与清空回收站仅保留在浏览器界面，不向 agent 暴露。"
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


def _versioned_lora_name(name: str) -> tuple[str, int]:
    """Split ``base_v2`` / ``base-v2`` into (base, version); version 0 = none."""
    clean = str(name or "").strip()
    match = re.match(r"^(.*?)[_-]v(\d+)$", clean, re.I)
    if match:
        return match.group(1).strip(), int(match.group(2))
    return clean, 0


def _latest_training_job(
    jobs: list[dict[str, Any]], *, job_id: str = "", dataset_name: str = ""
) -> dict[str, Any] | None:
    jid = str(job_id or "").strip()
    if jid:
        return next((j for j in jobs if str(j.get("id") or "") == jid), None)
    dname = str(dataset_name or "").strip().casefold()
    if not dname:
        return None
    matches = [
        j for j in jobs
        if str(j.get("datasetName") or "").strip().casefold() == dname
    ]

    def _created(job: dict[str, Any]) -> float:
        try:
            return float(job.get("createdAt") or 0)
        except (TypeError, ValueError):
            return 0.0

    matches.sort(key=_created, reverse=True)
    return matches[0] if matches else None


def _job_epoch_summary(job: dict[str, Any]) -> dict[str, Any]:
    """Distinguish configured epochs from the epochs actually produced by a job."""
    phase = str(job.get("phase") or "").strip()
    try:
        configured = int(job.get("epochs") or 0)
    except (TypeError, ValueError):
        configured = 0
    try:
        current = int(job.get("currentEpoch") or 0)
    except (TypeError, ValueError):
        current = 0
    filename = str(job.get("loraFilename") or "")
    match = re.search(r"_e(\d+)\.safetensors$", filename, re.I)
    actual: int | None = int(match.group(1)) if match else None
    if actual is None:
        if phase == "completed":
            actual = configured or current or None
        elif phase == "stopped":
            actual = (max(0, current - 1) if current > 1 else current) or None
        elif current > 0:
            actual = current
    completed = phase == "completed"
    warning = ""
    if phase and not completed:
        if actual is not None:
            warning = (
                f"模板任务未完成（phase={phase}）：实际完成 {actual} epoch，"
                f"配置目标 {configured} epoch；默认按实际完成 epoch 复用，"
                "如需其他值请显式传 epochs"
            )
        else:
            warning = (
                f"模板任务未完成（phase={phase}），尚无完整 epoch 记录（配置目标 "
                f"{configured} epoch）；复用前请确认实际训练轮数"
            )
    elif actual is not None and configured and actual != configured:
        warning = (
            f"模板任务实际完成 {actual} epoch（配置目标 {configured}）；"
            "默认按实际完成 epoch 复用，如需其他值请显式传 epochs"
        )
    return {
        "phase": phase,
        "configuredEpochs": configured,
        "actualEpochs": actual,
        "currentEpoch": current,
        "completed": completed,
        "warning": warning,
    }


def _template_effective_epochs(
    summary: dict[str, Any] | None, explicit: int | None, default: int = 20
) -> int:
    if explicit is not None:
        return int(explicit)
    if not summary:
        return default
    actual = summary.get("actualEpochs")
    if actual:
        return int(actual)
    configured = summary.get("configuredEpochs")
    return int(configured) if configured else default


def _next_lora_identity(
    client: StudioClient,
    dataset_id: str,
    jobs: list[dict[str, Any]],
    *,
    fallback_base: str = "",
) -> tuple[str, str]:
    """Derive the next ``<dataset>_vN`` LoRA name and target repo for a dataset."""
    col_name = ""
    try:
        cols = client.list_collections()
        col = next((c for c in cols if str(c.get("id") or "") == dataset_id), None)
        if col:
            col_name = str(col.get("name") or "").strip()
    except StudioError:
        col_name = ""
    base, start_ver = _versioned_lora_name(col_name) if col_name else ("", 0)
    if not base:
        base, _ = _versioned_lora_name(fallback_base)
    if not base:
        base = dataset_id
    start_ver = max(1, start_ver)
    max_ver = start_ver - 1
    pattern = re.compile(rf"^{re.escape(base)}[_-]v(\d+)$", re.I)
    for job in jobs:
        match = pattern.match(str(job.get("loraName") or "").strip())
        if match:
            max_ver = max(max_ver, int(match.group(1)))
    return f"{base}_v{max(start_ver, max_ver + 1)}", base


# ------------------------------------------------------- the stdio server

def build_server(*, data: Path | None = None, studio: str | None = None,
                 studio_up_override: bool | None = None,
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
    if studio_up_override is not None:
        studio_up = bool(studio_up_override)
        studio_detail = "in-process"
    else:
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

    # -- studio v2 (only when FastAPI backend answers) ------------------
    def _compact_asset(asset: dict) -> dict:
        keys = (
            "id", "title", "kind", "origin", "collectionId", "dimensions",
            "aspectRatio", "numericRatio", "resolution", "upscaled",
            "upscaleScale", "captionStatus", "caption", "cropBox",
            "cropSkipped", "favorite", "trashed", "createdAt",
        )
        return {k: asset.get(k) for k in keys if k in asset}

    def _descendant_collection_ids(
        collections: list[dict],
        root_id: str,
        *,
        include_sources: bool = True,
    ) -> list[str]:
        children_map: dict[str, list[str]] = {}
        sources_map: dict[str, list[str]] = {}
        known_ids: set[str] = set()
        for col in collections:
            cid = str(col.get("id") or "")
            if col.get("trashed") or not cid:
                continue
            known_ids.add(cid)
            pid = col.get("parentId")
            if pid:
                children_map.setdefault(str(pid), []).append(cid)
            if include_sources:
                for sid in col.get("sourceCollectionIds") or []:
                    if sid:
                        sources_map.setdefault(cid, []).append(str(sid))
        if root_id not in known_ids:
            raise ValueError(f"未找到集合：{root_id}")
        result: list[str] = []
        queue = [root_id]
        seen: set[str] = set()
        while queue:
            cur = queue.pop(0)
            if cur in seen:
                continue
            seen.add(cur)
            result.append(cur)
            queue.extend(children_map.get(cur, []))
            if include_sources:
                for sid in sources_map.get(cur, []):
                    if sid in known_ids and sid not in seen:
                        queue.append(sid)
        return result

    def _resolved_collection_counts(
        collections: list[dict],
        assets: list[dict],
        pairs: list[dict],
    ) -> tuple[dict[str, int], dict[str, int]]:
        col_by_id = {str(c.get("id") or ""): c for c in collections if c.get("id")}
        direct_assets: dict[str, set[str]] = {}
        for a in assets:
            if a.get("trashed"):
                continue
            cid = a.get("collectionId")
            aid = a.get("id")
            if cid and aid:
                direct_assets.setdefault(str(cid), set()).add(str(aid))
        direct_pairs: dict[str, list[tuple[str, str]]] = {}
        for p in pairs:
            cid = p.get("collectionId")
            sid = str(p.get("startAssetId") or "")
            eid = str(p.get("endAssetId") or "")
            if cid and sid and eid:
                direct_pairs.setdefault(str(cid), []).append((sid, eid))

        asset_counts: dict[str, int] = {}
        pair_counts: dict[str, int] = {}
        for cid, col in col_by_id.items():
            if col.get("trashed"):
                continue
            src_ids = [str(s) for s in (col.get("sourceCollectionIds") or []) if s]
            if not src_ids:
                asset_counts[cid] = len(direct_assets.get(cid, set()))
                pair_counts[cid] = len(direct_pairs.get(cid, []))
                continue
            chain = _descendant_collection_ids(collections, cid, include_sources=True)
            merged_assets: set[str] = set()
            merged_pairs: set[tuple[str, str]] = set()
            for member_id in chain:
                merged_assets.update(direct_assets.get(member_id, set()))
                merged_pairs.update(direct_pairs.get(member_id, []))
            asset_counts[cid] = len(merged_assets)
            pair_counts[cid] = len(merged_pairs)
        return asset_counts, pair_counts

    def _resolve_target_asset_ids(
        asset_ids: list[str] | None,
        collection_id: str | None,
        *,
        only_uncaptioned: bool = False,
        only_unupscaled: bool = False,
    ) -> list[str]:
        if asset_ids:
            return [str(aid) for aid in asset_ids if str(aid).strip()]
        if not collection_id:
            raise ValueError("必须提供 asset_ids 或 collection_id")
        ws = client.workspace()
        collections = ws.get("collections") or []
        target_cols = set(_descendant_collection_ids(collections, collection_id))
        paired_ids: set[str] = set()
        for pair in ws.get("i2iPairs") or []:
            if pair.get("collectionId") in target_cols:
                for key in ("startAssetId", "endAssetId"):
                    if pair.get(key):
                        paired_ids.add(str(pair[key]))
        resolved: list[str] = []
        for asset in ws.get("assets") or []:
            if asset.get("trashed") or asset.get("kind") != "image":
                continue
            aid = str(asset.get("id") or "")
            if asset.get("collectionId") not in target_cols and aid not in paired_ids:
                continue
            if only_unupscaled and asset.get("upscaled"):
                continue
            if only_uncaptioned and asset.get("captionStatus") == "done":
                continue
            resolved.append(aid)
        return resolved

    @tool("Studio（FastAPI v2 后端）是否可用，以及 studio_* 工具当前有没有注册。"
          "Studio 没跑时只有 ldp_* 工具可用。")
    def studio_status() -> dict:
        ok, detail = client.reachable() if probe else (False, studio_detail)
        return {
            "reachable": ok,
            "url": client.base_url,
            "detail": detail,
            "tools_registered": studio_up,
            "hint": (
                f"Studio 未运行：在项目根目录执行 {START_STUDIO_HINT}，"
                "然后重启 MCP 客户端以加载 studio_* 工具"
            ) if not studio_up else (
                "Studio v2 可用：支持集合/素材/批量处理/I2I配对/服务节点/训练队列与离线导入桥接；"
                "唤醒 Modal GPU 需 confirm_spend=true，正式训练批准需 confirm_user_approval=true"
            ),
        }

    if studio_up:
        @tool("读取 Studio v2 工作区实时总览：项目标题、侧栏顺序、资产统计、"
              "非回收站集合列表（含资产数与 I2I 配对数）、服务节点与训练队列摘要。")
        def studio_workspace_summary() -> dict:
            ws = client.workspace()
            assets = ws.get("assets") or []
            collections = ws.get("collections") or []
            pairs = ws.get("i2iPairs") or []
            servers = ws.get("servers") or []
            jobs = ws.get("trainingJobs") or []

            asset_counts_by_col, pair_counts_by_col = _resolved_collection_counts(
                collections, assets, pairs
            )
            active_assets = [a for a in assets if not a.get("trashed")]

            return {
                "projectTitle": ws.get("projectTitle"),
                "sidebarOrder": ws.get("sidebarOrder"),
                "assetCounts": {
                    "total": len(assets),
                    "active": len(active_assets),
                    "trashed": len(assets) - len(active_assets),
                    "upscaled": sum(1 for a in active_assets if a.get("upscaled")),
                    "captioned": sum(1 for a in active_assets if a.get("captionStatus") == "done"),
                },
                "collections": [
                    {
                        "id": c.get("id"),
                        "name": c.get("name"),
                        "parentId": c.get("parentId"),
                        "datasetType": c.get("datasetType"),
                        "triggerWord": c.get("triggerWord"),
                        "scheme": c.get("scheme"),
                        "captionMode": c.get("captionMode"),
                        "assetCount": asset_counts_by_col.get(c.get("id"), 0),
                        "pairCount": pair_counts_by_col.get(c.get("id"), 0),
                    }
                    for c in collections
                    if not c.get("trashed")
                ],
                "servers": [
                    {
                        "id": s.get("id"),
                        "kind": s.get("kind"),
                        "name": s.get("name"),
                        "status": s.get("status"),
                        "active": s.get("active"),
                        "gpu": s.get("gpu"),
                        "url": s.get("url"),
                    }
                    for s in servers
                ],
                "trainingJobs": [
                    {
                        "id": j.get("id"),
                        "datasetId": j.get("datasetId"),
                        "datasetName": j.get("datasetName"),
                        "trainMode": j.get("trainMode"),
                        "phase": j.get("phase"),
                        "rank": j.get("rank"),
                        "epochs": j.get("epochs"),
                        "currentEpoch": j.get("currentEpoch"),
                    }
                    for j in jobs
                ],
            }

        @tool("列出工作区集合（含资产数、I2I 配对数、trigger/scheme/captionMode）；"
              "可按 include_trashed 与 dataset_type (normal|t2i|i2i|i2i_val|annotation) 过滤；"
              "只读遗留 t2i_val 记录会在未过滤列表中返回，但不能按 t2i_val 过滤或新建。")
        def studio_list_collections(
            include_trashed: bool = False, dataset_type: str = ""
        ) -> dict:
            valid_types = {"normal", "t2i", "i2i", "i2i_val", "annotation"}
            if dataset_type and dataset_type not in valid_types:
                raise ValueError(
                    "dataset_type 只能是 normal / t2i / i2i / i2i_val / annotation；"
                    "t2i_val 已移除，不能再过滤或新建"
                )
            ws = client.workspace()
            collections = ws.get("collections") or []
            assets = ws.get("assets") or []
            pairs = ws.get("i2iPairs") or []
            asset_counts, pair_counts = _resolved_collection_counts(collections, assets, pairs)
            items = []
            for c in collections:
                if not include_trashed and c.get("trashed"):
                    continue
                if dataset_type and c.get("datasetType") != dataset_type:
                    continue
                items.append({
                    **c,
                    "assetCount": asset_counts.get(c.get("id"), 0),
                    "pairCount": pair_counts.get(c.get("id"), 0),
                })
            return {"count": len(items), "collections": items}

        @tool("创建集合（支持 dataset_type=normal|t2i|i2i|i2i_val|annotation 与 parent_id）；"
              "非 i2i 训练集可同时传 asset_ids 直接从选中资产建集。"
              "t2i_val 已移除；T2I 采样验证使用训练配置里的纯文本 sample_prompts。"
              "标注数据集不能通过 asset_ids 创建，需由标注数据集接口从检测结果创建。")
        def studio_create_collection(
            name: str,
            dataset_type: str = "normal",
            parent_id: str | None = None,
            asset_ids: list[str] | None = None,
        ) -> dict:
            if dataset_type not in {
                "normal", "t2i", "i2i", "i2i_val", "annotation"
            }:
                raise ValueError(
                    "dataset_type 只能是 normal / t2i / i2i / i2i_val / annotation；"
                    "t2i_val 已移除，T2I 采样请使用 sample_prompts 纯文本提示词"
                )
            if asset_ids:
                if dataset_type == "annotation":
                    raise ValueError(
                        "标注数据集不能通过 asset_ids 直接建集，请通过标注数据集接口从检测结果创建"
                    )
                if dataset_type == "i2i":
                    raise ValueError(
                        "I2I 集合请先创建集合再用 studio_pairing_add_pool 装入 start/end 池"
                    )
                return client.create_collection_from_selection({
                    "name": name,
                    "assetIds": list(asset_ids),
                    "parentId": parent_id,
                    "datasetType": dataset_type,
                })
            return client.create_collection({
                "name": name,
                "parentId": parent_id,
                "datasetType": dataset_type,
            })

        @tool("更新集合名称、父集合、dataset_type (t2i|i2i|i2i_val|annotation)、trigger_word、scheme、"
              "caption_mode (long|short|tags) 或 favorite。")
        def studio_update_collection(
            collection_id: str,
            name: str | None = None,
            parent_id: str | None = None,
            dataset_type: str | None = None,
            trigger_word: str | None = None,
            scheme: str | None = None,
            caption_mode: str | None = None,
            favorite: bool | None = None,
        ) -> dict:
            if dataset_type is not None and dataset_type not in {
                "t2i", "i2i", "i2i_val", "annotation"
            }:
                raise ValueError(
                    "dataset_type 只能是 t2i / i2i / i2i_val / annotation；"
                    "t2i_val 已移除，不能再更新为该类型"
                )
            if scheme is not None and scheme not in {
                "anime_character", "real_person", "style", "scenery"
            }:
                raise ValueError(
                    "scheme 只能是 anime_character / real_person / style / scenery"
                )
            if caption_mode is not None and caption_mode not in {"long", "short", "tags"}:
                raise ValueError("caption_mode 只能是 long / short / tags")
            body = {
                key: value
                for key, value in (
                    ("name", name),
                    ("parentId", parent_id),
                    ("datasetType", dataset_type),
                    ("triggerWord", trigger_word),
                    ("scheme", scheme),
                    ("captionMode", caption_mode),
                    ("favorite", favorite),
                )
                if value is not None
            }
            if not body:
                raise ValueError("至少提供一个要更新的字段")
            return client.patch_collection(collection_id, body)

        @tool("软删除集合（含子集合标记 trashed=1，资产保留在未分组库中）。")
        def studio_delete_collection(collection_id: str) -> dict:
            return client.delete_collection(collection_id)

        @tool("在集合之间批量复制或移动全部素材（mode=copy|move；支持 include_subcollections）。"
              "target_collection_id 省略/None 表示移回未归类库（仅 move）。")
        def studio_transfer_collection(
            source_collection_id: str,
            target_collection_id: str | None = None,
            mode: str = "copy",
            include_subcollections: bool = True,
        ) -> dict:
            if mode not in {"copy", "move"}:
                raise ValueError("mode 只能是 copy 或 move")
            return client.transfer_collection(
                source_collection_id,
                {
                    "targetCollectionId": target_collection_id,
                    "mode": mode,
                    "includeSubcollections": bool(include_subcollections),
                },
            )

        @tool("按 AGENTS.md 规范导出集合 ZIP 与 SHA-256 sidecar manifest；"
              "T2I 导出扁平 0000.<ext> + 0000.txt，I2I 导出 start/ + end/ 结构。")
        def studio_export_collection(
            collection_id: str, prepend_trigger: bool = True
        ) -> dict:
            return client.export_collection(
                collection_id, prepend_trigger=prepend_trigger
            )

        @tool("查询并分页过滤工作区媒体资产（支持按 collection_id、未打标、未放大、收藏、回收站过滤）。")
        def studio_list_assets(
            collection_id: str | None = None,
            include_trashed: bool = False,
            only_uncaptioned: bool = False,
            only_unupscaled: bool = False,
            favorite_only: bool = False,
            limit: int = 100,
            offset: int = 0,
        ) -> dict:
            rows = client.list_assets()
            filtered = []
            for asset in rows:
                if not include_trashed and asset.get("trashed"):
                    continue
                if collection_id is not None and asset.get("collectionId") != collection_id:
                    continue
                if only_uncaptioned and asset.get("captionStatus") == "done":
                    continue
                if only_unupscaled and asset.get("upscaled"):
                    continue
                if favorite_only and not asset.get("favorite"):
                    continue
                filtered.append(asset)
            safe_offset = max(0, int(offset))
            safe_limit = max(1, min(500, int(limit)))
            page = [_compact_asset(a) for a in filtered[safe_offset:safe_offset + safe_limit]]
            return {
                "total": len(filtered),
                "offset": safe_offset,
                "limit": safe_limit,
                "assets": page,
            }

        @tool("上传本机图片/视频文件到 Studio 工作区（可选指定 collection_id）。")
        def studio_upload_assets(
            files: list[str], collection_id: str | None = None
        ) -> dict:
            if not files:
                raise ValueError("files 不能为空")
            resolved_paths: list[Path] = []
            for raw_path in files:
                p = Path(raw_path).expanduser().resolve()
                if not p.is_file():
                    raise ValueError(f"文件不存在：{raw_path}")
                resolved_paths.append(p)
            return client.upload_assets(resolved_paths, collection_id=collection_id)

        @tool("更新单个资产的 title、caption、favorite 或 collection_id。")
        def studio_update_asset(
            asset_id: str,
            title: str | None = None,
            caption: str | None = None,
            favorite: bool | None = None,
            collection_id: str | None = None,
        ) -> dict:
            body = {
                key: value
                for key, value in (
                    ("title", title),
                    ("caption", caption),
                    ("favorite", favorite),
                    ("collectionId", collection_id),
                )
                if value is not None
            }
            if not body:
                raise ValueError("至少提供一个要更新的字段")
            return client.patch_asset(asset_id, body)

        @tool("将一组资产移动（mode=move）或复制（mode=copy，带 SHA-256 去重）到目标集合。")
        def studio_move_assets(
            asset_ids: list[str],
            collection_id: str | None = None,
            mode: str = "move",
        ) -> dict:
            if not asset_ids:
                raise ValueError("asset_ids 不能为空")
            if mode not in {"move", "copy"}:
                raise ValueError("mode 只能是 move 或 copy")
            if mode == "copy":
                return client.copy_assets(asset_ids, collection_id)
            return client.move_assets(asset_ids, collection_id)

        @tool("将资产批量移入回收站（restore=False）或从回收站恢复（restore=True）。")
        def studio_trash_assets(
            asset_ids: list[str], restore: bool = False
        ) -> dict:
            if not asset_ids:
                raise ValueError("asset_ids 不能为空")
            if restore:
                return client.restore_assets(asset_ids)
            return client.trash_assets(asset_ids)

        @tool("对单个资产执行百分比裁切（action=crop, x/y/w/h 为 0~100）、"
              "跳过裁切（action=skip）或还原裁切前原图（action=restore）。")
        def studio_crop_asset(
            asset_id: str,
            action: str = "crop",
            x: float | None = None,
            y: float | None = None,
            w: float | None = None,
            h: float | None = None,
        ) -> dict:
            if action not in {"crop", "skip", "restore"}:
                raise ValueError("action 只能是 crop / skip / restore")
            if action == "skip":
                return client.skip_crop_asset(asset_id)
            if action == "restore":
                return client.restore_crop_asset(asset_id)
            if x is None or y is None or w is None or h is None:
                raise ValueError("action=crop 时必须提供 x, y, w, h（0~100 百分比）")
            return client.crop_asset(asset_id, float(x), float(y), float(w), float(h))

        @tool("批量放大资产（优先 ComfyUI SeedVR2，allow_local_fallback=True 时回退本地高质量重采样）；"
              "可传 asset_ids 或传 collection_id 自动解析待放大图片。")
        def studio_ops_upscale(
            asset_ids: list[str] | None = None,
            collection_id: str | None = None,
            scale: str = "2x",
            allow_local_fallback: bool = True,
            only_unupscaled: bool = True,
        ) -> dict:
            if scale not in {"2x", "4x"}:
                raise ValueError("scale 只能是 2x 或 4x")
            targets = _resolve_target_asset_ids(
                asset_ids, collection_id, only_unupscaled=only_unupscaled
            )
            if not targets:
                return {"updated": [], "engine": "none", "message": "没有符合条件的待放大图片"}
            return client.upscale_assets(
                targets, scale=scale, allow_local_fallback=allow_local_fallback
            )

        @tool("批量 AI 打标（支持 mode=long|short|tags）；可指定 asset_ids 或 collection_id。")
        def studio_ops_caption(
            asset_ids: list[str] | None = None,
            collection_id: str | None = None,
            mode: str = "long",
            model_name: str = "",
            only_uncaptioned: bool = True,
        ) -> dict:
            if mode not in {"long", "short", "tags"}:
                raise ValueError("mode 只能是 long / short / tags")
            targets = _resolve_target_asset_ids(
                asset_ids, collection_id, only_uncaptioned=only_uncaptioned
            )
            if not targets:
                return {"updated": [], "engine": "none", "message": "没有符合条件的待打标图片"}
            return client.caption_assets(
                targets, model_name=model_name or None, mode=mode
            )

        @tool("按最接近的标准训练长宽比自动居中裁切一批图片；可指定 asset_ids 或 collection_id。")
        def studio_ops_auto_crop(
            asset_ids: list[str] | None = None,
            collection_id: str | None = None,
        ) -> dict:
            targets = _resolve_target_asset_ids(asset_ids, collection_id)
            if not targets:
                return {"updated": [], "presets": {}, "message": "没有符合条件的待裁切图片"}
            return client.auto_crop_assets(targets)

        @tool("查看隐私部位检测模型状态：本地已缓存/已校验的 seg 与 bbox 模型、当前生效模型、"
              "模型缓存目录与推理设备、依赖是否就绪。发起检测前先调用它确认模型可用。")
        def studio_privacy_models() -> dict:
            return client.privacy_models()

        @tool("对素材/集合发起隐私部位检测任务（bbox 与 seg 模型批量推理）。"
              "检测是异步的：本工具立刻返回 queued 的 job_id，之后必须反复调用 "
              "studio_privacy_job_status 轮询，直到 status 为 completed / partial / "
              "canceled / failed。asset_ids 与 collection_id 至少提供一个。"
              "confidence 留空使用后端默认阈值；device 留空自动选择（cuda → mps → cpu）。")
        def studio_privacy_detect(
            asset_ids: list[str] | None = None,
            collection_id: str = "",
            confidence: float | None = None,
            device: str = "",
            include_subcollections: bool = True,
        ) -> dict:
            targets = [str(a).strip() for a in (asset_ids or []) if str(a).strip()]
            if not targets and not str(collection_id or "").strip():
                raise ValueError("必须提供 asset_ids 或 collection_id")
            if confidence is not None:
                if not 0.0 <= float(confidence) <= 1.0:
                    raise ValueError("confidence 必须在 0 到 1 之间")
            return client.create_privacy_job(
                asset_ids=targets,
                collection_ids=[str(collection_id).strip()]
                if str(collection_id or "").strip() else [],
                confidence=float(confidence) if confidence is not None else None,
                device=str(device or "").strip(),
                include_subcollections=bool(include_subcollections),
            )

        @tool("查询隐私检测任务状态与结果（status/stage/percent/completed/failed 与逐图 detections）。"
              "status 为 queued / running / canceling 时任务还在跑，需要继续轮询；"
              "completed / partial / canceled / failed 表示已结束。"
              "include_items=False 可省略待检清单只保留结果，减小返回体积。")
        def studio_privacy_job_status(
            job_id: str, include_items: bool = True
        ) -> dict:
            job = client.privacy_job(str(job_id).strip())
            if not include_items:
                job.pop("items", None)
            return {"job": job}

        @tool("列出最近的隐私检测任务摘要（不含逐图结果，附带 resultCount 与 lastResult）。")
        def studio_privacy_list_jobs(limit: int = 20) -> dict:
            safe_limit = max(1, min(200, int(limit)))
            return client.privacy_jobs(safe_limit)

        @tool("保存审核后的隐私检测标注到标注数据集。annotations 每项为 "
              "{assetId, label, geometry:{kind:'bbox',x,y,w,h} 或 {kind:'seg',points:[[x,y],...]}, "
              "confidence?, reviewed?}，坐标归一化到 0~1，通常直接取自 "
              "studio_privacy_job_status 的 detections。asset_id 与 collection_id 用于补充数据集成员；"
              "name 新建标注数据集（同名冲突返回 409，不覆盖），dataset_id 追加到已有数据集。"
              "job_id 用于记录来源批次。返回 addedAssets / addedAnnotations / totalAssets / "
              "totalAnnotations / dataset / target。")
        def studio_privacy_save_annotations(
            annotations: list[dict],
            asset_id: str = "",
            collection_id: str = "",
            name: str = "",
            dataset_id: str = "",
            job_id: str = "",
            model: str = "",
            reviewed: bool = True,
        ) -> dict:
            asset_ids = [str(asset_id).strip()] if str(asset_id).strip() else []
            normalized: list[dict] = []
            for item in annotations or []:
                if not isinstance(item, dict):
                    raise ValueError("annotations 每一项必须是对象")
                entry = dict(item)
                if not str(entry.get("assetId") or "").strip():
                    entry["assetId"] = str(asset_id).strip()
                if not str(entry.get("assetId") or "").strip():
                    raise ValueError("每条标注都要有 assetId（或提供 asset_id 参数）")
                entry.setdefault("reviewed", bool(reviewed))
                geometry = entry.get("geometry")
                if isinstance(geometry, dict):
                    kind = str(geometry.get("kind") or "").strip().lower()
                    if kind == "bbox" and not geometry.get("points"):
                        for src, dst in (("width", "w"), ("height", "h")):
                            if dst not in geometry and src in geometry:
                                geometry[dst] = geometry.pop(src)
                normalized.append(entry)
            if not normalized and not asset_ids:
                raise ValueError("至少提供一条标注或一个 asset_id")
            body: dict[str, Any] = {
                "assetIds": asset_ids,
                "detections": normalized,
            }
            for key, value in (
                ("name", str(name).strip()),
                ("datasetId", str(dataset_id).strip()),
                ("sourceCollectionId", str(collection_id).strip()),
                ("jobId", str(job_id).strip()),
                ("model", str(model).strip()),
            ):
                if value:
                    body[key] = value
            return client.privacy_save(body)

        # -- Mask Desk (遮一下) -------------------------------------------
        def _strip_mask_previews(result: Any) -> Any:
            if not isinstance(result, dict):
                return result
            clean = {k: v for k, v in result.items() if k != "previewBase64"}
            images = clean.get("images")
            if isinstance(images, list):
                clean["images"] = [
                    {k: v for k, v in image.items() if k != "previewBase64"}
                    if isinstance(image, dict) else image
                    for image in images
                ]
            return clean

        def _mask_result_with_preview(
            result: dict, *, inline: bool = False, preview_b64: str = ""
        ):
            clean = _strip_mask_previews(result)
            if inline and preview_b64:
                return [clean, MCPImage(data=base64.b64decode(preview_b64), format="png")]
            return clean

        @tool("遮一下（Mask Desk）列出当前活动工作区可用于只读导入的集合：id、路径 path、"
              "直接图片数 imageCount 与解析后总数 resolvedImageCount（已过滤回收站与标注数据集）。")
        def studio_mask_desk_collections() -> dict:
            payload = client.mask_desk_collections()
            rows = payload.get("collections") or []
            return {"count": len(rows), **payload}

        @tool("遮一下：只读打开工作区集合中的图片并创建打码会话（最多 max_images 张，默认 50）。"
              "max_dimension 控制预览长边（默认 1600）；include_subcollections 默认包含子集合与合并来源。"
              "返回集合信息与 images 数组（每项含 sessionId、assetId、title、original/preview 尺寸和 session 信息）。"
              "区域坐标一律使用预览像素坐标（preview.width × preview.height，左上角原点）。"
              "inline=True 时把第一张预览图作为 image content 一并返回。来源集合与资产不会被修改。")
        def studio_mask_desk_open_collection(
            collection_id: str,
            max_dimension: int = 1600,
            max_images: int = 50,
            include_subcollections: bool = True,
            variant: str = "current",
            inline: bool = False,
        ):
            safe_images = max(1, min(100, int(max_images or 50)))
            result = client.mask_desk_open_collection(
                str(collection_id).strip(),
                max_dimension=max(128, min(4096, int(max_dimension or 1600))),
                max_images=safe_images,
                include_subcollections=bool(include_subcollections),
                variant=str(variant or "current").strip().lower(),
            )
            images = result.get("images") or []
            first_preview = next(
                (str(image.get("previewBase64") or "") for image in images
                 if isinstance(image, dict) and image.get("previewBase64")),
                "",
            )
            return _mask_result_with_preview(
                result, inline=bool(inline), preview_b64=first_preview
            )

        @tool("遮一下：只读打开单张工作区素材并创建打码会话。variant 取 current（默认，当前裁剪/编辑图）或 orig（原图）。"
              "返回 sessionId、original/preview 尺寸、source 信息；区域坐标使用预览像素坐标。"
              "inline=True 时返回预览图。")
        def studio_mask_desk_open_asset(
            asset_id: str,
            max_dimension: int = 1600,
            variant: str = "current",
            inline: bool = False,
        ):
            result = client.mask_desk_open_asset(
                str(asset_id).strip(),
                max_dimension=max(128, min(4096, int(max_dimension or 1600))),
                variant=str(variant or "current").strip().lower(),
            )
            return _mask_result_with_preview(
                result, inline=bool(inline),
                preview_b64=str(result.get("previewBase64") or ""),
            )

        @tool("遮一下：只读打开本地图片路径并创建打码会话（本地路径，不依赖工作区）。"
              "返回 sessionId、original/preview 尺寸；区域坐标使用预览像素坐标。inline=True 时返回预览图。")
        def studio_mask_desk_open_image(
            path: str,
            max_dimension: int = 1600,
            inline: bool = False,
        ):
            result = client.mask_desk_open_image(
                str(path),
                max_dimension=max(128, min(4096, int(max_dimension or 1600))),
            )
            return _mask_result_with_preview(
                result, inline=bool(inline),
                preview_b64=str(result.get("previewBase64") or ""),
            )

        @tool("遮一下：向会话叠加打码区域（replace=True 先清空旧区域）。regions 每项为："
              "{mode:'mosaic'|'blur'|'bar'|'heart', shape:'rect'|'ellipse'|'polygon'（heart 固定 rect）, "
              "x,y,width,height（polygon 改用 points:[[x,y],...] 至少 3 点）, "
              "pixelSize（mosaic，预览像素 2..512，默认 10）, blurRadius（blur，0.5..512，默认 10）, "
              "color（bar/heart，hex 如 #000000 / #ff0000）, label?}。"
              "所有坐标都是预览像素坐标（左上角原点）。返回新增 maskId、完整 session 信息与预览；"
              "inline=True 时返回预览图。可在导出前多次调用叠加区域。")
        def studio_mask_desk_apply_masks(
            session_id: str,
            regions: list[dict],
            replace: bool = False,
            inline: bool = False,
        ):
            if not isinstance(regions, list) or not regions:
                raise ValueError("regions 不能为空：至少提供一个打码区域")
            result = client.mask_desk_apply_masks(
                str(session_id).strip(), regions, replace=bool(replace)
            )
            return _mask_result_with_preview(
                result, inline=bool(inline),
                preview_b64=str(result.get("previewBase64") or ""),
            )

        @tool("遮一下：生成会话当前预览（包含全部已应用区域）。inline=True（默认）会把 PNG 预览图作为 image content 返回，"
              "适合视觉核对打码效果；返回 maskCount 与当前 masks 列表。")
        def studio_mask_desk_preview(session_id: str, inline: bool = True):
            result = client.mask_desk_preview(str(session_id).strip())
            return _mask_result_with_preview(
                result, inline=bool(inline),
                preview_b64=str(result.get("previewBase64") or ""),
            )

        @tool("遮一下：把会话导出为工作区新资产并验证落点，绝不覆盖原资产。"
              "target_collection_id 非空时仅支持单会话（session_ids 一个），直接上传到该已有集合/未归类语义；"
              "否则在 parent_id（或 parent_path，如 根/训练集）下新建集合（collection_name 留空自动生成 <来源>_masked_时间戳），"
              "dataset_type 取 normal（默认）或 t2i，format 取 png/jpeg（或 png/jpg）。"
              "可传 operation_id 做幂等重试：失败后用同一 operation_id 再次调用会复用已创建集合并只补传失败项；"
              "force_new=True 且此前已全部成功时会另建新集合。返回 complete / collection / uploaded / failed / operationKey。")
        def studio_mask_desk_export_workspace(
            session_ids: list[str] | None = None,
            session_id: str = "",
            target_collection_id: str = "",
            parent_id: str = "",
            parent_path: str = "",
            collection_name: str = "",
            dataset_type: str = "normal",
            format: str = "png",
            quality: int = 90,
            operation_id: str = "",
            force_new: bool = False,
        ) -> dict:
            ids = [str(s).strip() for s in (session_ids or []) if str(s).strip()]
            if str(session_id).strip():
                ids.append(str(session_id).strip())
            if not ids:
                raise ValueError("必须提供 session_ids 或 session_id")
            return client.mask_desk_export_workspace(
                session_ids=list(dict.fromkeys(ids)),
                target_collection_id=str(target_collection_id or "").strip(),
                parent_id=str(parent_id).strip() or None,
                parent_path=str(parent_path or "").strip(),
                collection_name=str(collection_name or "").strip(),
                dataset_type=str(dataset_type or "normal").strip().lower(),
                format=str(format or "png").strip().lower(),
                quality=int(quality),
                operation_id=str(operation_id or "").strip(),
                force_new=bool(force_new),
            )

        @tool("遮一下：把会话渲染成原图像素尺寸的本地文件（PNG/JPEG，默认 png）。"
              "output_path 留空时写到工作区 artifacts 下的 mask-desk 目录；默认拒绝覆盖来源文件，除非 overwrite_source=True。"
              "返回 outputPath、width/height、bytes 与 maskCount。仅导出到本地文件，不修改工作区资产。")
        def studio_mask_desk_export_image(
            session_id: str,
            output_path: str = "",
            format: str = "png",
            quality: int = 90,
            overwrite_source: bool = False,
        ) -> dict:
            return client.mask_desk_export_image(
                str(session_id).strip(),
                output_path=str(output_path).strip() or None,
                format=str(format or "png").strip().lower(),
                quality=int(quality),
                overwrite_source=bool(overwrite_source),
            )

        @tool("遮一下：关闭打码会话并释放内存中的原图与区域。已导出的工作区资产不会受影响。")
        def studio_mask_desk_close(session_id: str) -> dict:
            return client.mask_desk_close(str(session_id).strip())

        @tool("列出全部 I2I 配对项目（含 startPoolCount / endPoolCount / pairCount）。")
        def studio_pairing_list() -> dict:
            projects = client.list_pairing_projects()
            return {"count": len(projects), "projects": projects}

        @tool("读取指定 I2I 集合的配对工作台完整状态：startPool、endPool（含已配对可复用的 End）、pairs 与 endPairCounts。")
        def studio_pairing_state(collection_id: str) -> dict:
            return client.pairing_state(collection_id)

        @tool("向 I2I 集合的 start 或 end 池装入素材（三选一：source_collection_id / asset_ids / files 本地路径）。")
        def studio_pairing_add_pool(
            collection_id: str,
            side: str,
            source_collection_id: str | None = None,
            asset_ids: list[str] | None = None,
            files: list[str] | None = None,
        ) -> dict:
            if side not in {"start", "end"}:
                raise ValueError("side 只能是 start 或 end")
            modes = sum(
                bool(x) for x in (source_collection_id, asset_ids, files)
            )
            if modes != 1:
                raise ValueError("source_collection_id、asset_ids、files 必须且只能提供其中一个")
            if source_collection_id:
                return client.pairing_add_pool_collection(
                    collection_id, side, source_collection_id
                )
            if asset_ids:
                return client.pairing_add_pool_assets(collection_id, side, asset_ids)
            resolved_paths: list[Path] = []
            for raw_path in files or []:
                p = Path(raw_path).expanduser().resolve()
                if not p.is_file():
                    raise ValueError(f"文件不存在：{raw_path}")
                resolved_paths.append(p)
            return client.pairing_upload_pool_files(collection_id, side, resolved_paths)

        @tool("从 I2I 集合的 start 或 end 池移出一个未配对素材。")
        def studio_pairing_remove_pool(
            collection_id: str, side: str, asset_id: str
        ) -> dict:
            if side not in {"start", "end"}:
                raise ValueError("side 只能是 start 或 end")
            return client.pairing_remove_pool_asset(collection_id, side, asset_id)

        @tool("在 I2I 集合内配对一张 Start 图与一张 End 图（Start 集合内唯一，End 可被多个 Start 复用；校验 2% 长宽比容差），并可选写入编辑指令。")
        def studio_pairing_create_pair(
            collection_id: str,
            start_asset_id: str,
            end_asset_id: str,
            instruction: str = "",
        ) -> dict:
            return client.pairing_create_pair(
                collection_id, start_asset_id, end_asset_id, instruction=instruction
            )

        @tool("修改已有 I2I 配对的编辑指令（instruction）。")
        def studio_pairing_update_pair(
            collection_id: str, pair_id: str, instruction: str
        ) -> dict:
            return client.pairing_update_pair(collection_id, pair_id, instruction)

        @tool("解除一条 I2I 配对；其他共享同一 End 的配对与 End 池记录保持不变。")
        def studio_pairing_delete_pair(collection_id: str, pair_id: str) -> dict:
            return client.pairing_delete_pair(collection_id, pair_id)

        def _normalize_pair_instructions(instructions) -> dict[str, str]:
            """dict[pair_id -> text] or list[{pairId, instruction}] -> clean mapping."""
            raw: list[tuple[str, object]] = []
            if isinstance(instructions, dict):
                raw = [(str(k), v) for k, v in instructions.items()]
            elif isinstance(instructions, list):
                for item in instructions:
                    if not isinstance(item, dict):
                        raise ValueError(
                            "instructions 列表项必须是 {pairId, instruction} 对象")
                    pair_id = str(item.get("pairId") or "").strip()
                    if not pair_id:
                        raise ValueError("instructions 列表项缺少 pairId")
                    raw.append((pair_id, item.get("instruction")))
            else:
                raise ValueError(
                    "instructions 必须是 dict[pairId->instruction] 或 list[{pairId, instruction}]")
            merged: dict[str, str] = {}
            for pair_id, value in raw:
                text = str(value or "").strip()
                if text:
                    merged[pair_id] = text
            return merged

        @tool("按 agent 提供的编辑指令批量写入 I2I 配对的 instruction（不依赖打标模型）。"
              "instructions 支持 dict[pairId->instruction] 或 list[{pairId, instruction}]；"
              "集合必须存在且为 i2i 类型；未知 pair id、空指令与只含继承配对的条目记入 skipped。"
              "only_uncaptioned=true 时跳过已有指令的配对。返回 updated / skipped / pairs。")
        def studio_i2i_caption_pairs(
            collection_id: str,
            instructions: dict | list,
            pair_ids: list[str] | None = None,
            only_uncaptioned: bool = False,
        ) -> dict:
            mapping = _normalize_pair_instructions(instructions)
            if not mapping:
                raise ValueError("instructions 中没有非空指令")
            ws = client.workspace()
            target = None
            for c in ws.get("collections") or []:
                if c.get("id") == collection_id:
                    target = c
                    break
            if target is None:
                raise ValueError(f"集合不存在或已移入回收站：{collection_id}")
            if target.get("datasetType") != "i2i":
                raise ValueError(
                    f"集合 {target.get('name')!r} 不是 i2i 类型"
                    f"（datasetType={target.get('datasetType')!r}）")
            state = client.pairing_state(collection_id)
            pair_map = {p["id"]: p for p in state.get("pairs") or []}
            wanted = [str(pid).strip() for pid in (pair_ids or []) if str(pid).strip()]
            if wanted:
                unknown = [pid for pid in wanted if pid not in mapping]
                if unknown:
                    raise ValueError(f"pair_ids 中没有对应指令的 id：{unknown}")
                targets = {pid: mapping[pid] for pid in wanted}
            else:
                targets = dict(mapping)
            updated: list[dict] = []
            skipped: list[dict] = []
            for pair_id, text in targets.items():
                pair = pair_map.get(pair_id)
                if pair is None:
                    skipped.append({"pairId": pair_id, "reason": "unknown_pair"})
                    continue
                if pair.get("isInherited"):
                    skipped.append({"pairId": pair_id, "reason": "inherited_pair"})
                    continue
                if only_uncaptioned and (pair.get("instruction") or "").strip():
                    skipped.append({"pairId": pair_id, "reason": "already_captioned"})
                    continue
                result = client.pairing_update_pair(collection_id, pair_id, text)
                updated.append({
                    "pairId": pair_id,
                    "pairNumber": result.get("pairNumber") or pair.get("pairNumber"),
                    "instruction": text,
                })
            return {
                "collectionId": collection_id,
                "updated": updated,
                "skipped": skipped,
                "pairs": updated,
                "counts": {"updated": len(updated), "skipped": len(skipped)},
            }

        @tool("列出服务节点（Fizgig / Modal / ComfyUI / Caption）；可按 kind 过滤或附带 GPU 规格目录。")
        def studio_servers_list(
            kind: str = "", include_gpu_catalog: bool = False
        ) -> dict:
            if kind and kind not in {"fizgig", "modal", "comfyui", "caption"}:
                raise ValueError("kind 只能是 fizgig / modal / comfyui / caption")
            rows = client.list_servers()
            if kind:
                rows = [s for s in rows if s.get("kind") == kind]
            out: dict = {"count": len(rows), "servers": rows}
            if include_gpu_catalog:
                out["gpuCatalog"] = client.gpu_catalog()
            return out

        @tool("添加服务节点实例（kind=fizgig|modal|comfyui|caption），创建后立即探测连通性。"
              "返回结果中敏感令牌仅显示布尔值。")
        def studio_server_create(
            kind: str,
            name: str,
            url: str,
            gpu: str | None = None,
            model_name: str | None = None,
            auto_stop_idle: bool | None = None,
            token: str | None = None,
            password: str | None = None,
            activate: bool = True,
            config: dict | None = None,
        ) -> dict:
            if kind not in {"fizgig", "modal", "comfyui", "caption"}:
                raise ValueError("kind 只能是 fizgig / modal / comfyui / caption")
            body = {
                "kind": kind,
                "name": name,
                "url": url,
                "activate": bool(activate),
            }
            for key, value in (
                ("gpu", gpu),
                ("modelName", model_name),
                ("autoStopIdle", auto_stop_idle),
                ("token", token),
                ("password", password),
                ("config", config),
            ):
                if value is not None:
                    body[key] = value
            return client.create_server(body)

        @tool("更新服务节点的 URL、GPU、模型名、空闲自动停止或认证凭据。")
        def studio_server_update(
            server_id: str,
            name: str | None = None,
            url: str | None = None,
            gpu: str | None = None,
            model_name: str | None = None,
            auto_stop_idle: bool | None = None,
            token: str | None = None,
            clear_token: bool = False,
            password: str | None = None,
            clear_password: bool = False,
            config: dict | None = None,
        ) -> dict:
            body: dict = {}
            for key, value in (
                ("name", name),
                ("url", url),
                ("gpu", gpu),
                ("modelName", model_name),
                ("autoStopIdle", auto_stop_idle),
                ("token", token),
                ("password", password),
                ("config", config),
            ):
                if value is not None:
                    body[key] = value
            if clear_token:
                body["clearToken"] = True
            if clear_password:
                body["clearPassword"] = True
            if not body:
                raise ValueError("至少提供一个要更新的字段")
            return client.patch_server(server_id, body)

        @tool("探测指定服务节点的实时连通性与延迟。")
        def studio_server_test(server_id: str) -> dict:
            return client.test_server(server_id)

        @tool("将指定服务节点设为该类型的当前激活实例。")
        def studio_server_select(server_id: str) -> dict:
            return {"servers": client.select_server(server_id)}

        @tool("唤醒或停止指定服务节点。唤醒离线 Modal GPU 节点会产生按分钟计费，"
              "必须经用户明确同意后传 confirm_spend=true。")
        def studio_server_power(
            server_id: str, confirm_spend: bool = False
        ) -> dict:
            servers = client.list_servers()
            srv = next((s for s in servers if s.get("id") == server_id), None)
            if srv is None:
                raise ValueError(f"未找到服务节点：{server_id}")
            if (
                srv.get("kind") == "modal"
                and srv.get("status") == "offline"
                and not confirm_spend
            ):
                raise ValueError(
                    "启动 Modal GPU 实例会产生按分钟计费，必须经用户明确同意后传 confirm_spend=true"
                )
            return client.toggle_server_power(server_id)

        @tool("删除指定服务节点。")
        def studio_server_delete(server_id: str) -> dict:
            return {"servers": client.delete_server(server_id)}

        @tool("查看 Studio v2 全局训练队列（所有任务状态、阶段、进度与采样输出）。")
        def studio_train_queue() -> dict:
            jobs = client.list_training_jobs()
            return {"count": len(jobs), "jobs": jobs}

        @tool("读取指定训练任务的完整配置与状态（用于复刻上次参数）；"
              "可传 job_id，或传 dataset_name 取该数据集最新任务。")
        def studio_train_job(job_id: str = "", dataset_name: str = "") -> dict:
            jid = str(job_id or "").strip()
            dname = str(dataset_name or "").strip()
            if not jid and not dname:
                raise ValueError("需要提供 job_id 或 dataset_name")
            jobs = client.list_training_jobs()
            job = _latest_training_job(jobs, job_id=jid, dataset_name=dname)
            if job is None:
                raise ValueError(
                    f"未找到匹配的训练任务（job_id={jid or '-'}, dataset_name={dname or '-'}）"
                )
            return {"job": job, "summary": _job_epoch_summary(job)}

        @tool("将当前或指定训练任务的完整参数保存为训练模板（全局共享、可跨工作区复用）；"
              "job_id 留空时取队列最新任务，或传 dataset_name 取该数据集最新任务；"
              "name/description 留空时自动生成。")
        def studio_train_save_template(
            job_id: str = "",
            dataset_name: str = "",
            name: str = "",
            description: str = "",
        ) -> dict:
            jid = str(job_id or "").strip()
            dname = str(dataset_name or "").strip()
            if not jid:
                jobs = client.list_training_jobs()
                if dname:
                    job = _latest_training_job(jobs, dataset_name=dname)
                    if job is None:
                        raise ValueError(f"未找到数据集匹配的训练任务：{dname}")
                    jid = str(job.get("id") or "")
                elif jobs:
                    jid = str(jobs[0].get("id") or "")
                if not jid:
                    raise ValueError("训练队列为空，无法保存训练模板")
            return client.save_training_template_from_job(
                jid, name=name, description=description
            )

        @tool("打包集合（含 I2I start/end 自动校验）并推入训练队列。"
              "支持完整训练参数：family/lora_name/target_lora/preset/overrides/"
              "sample_every_n_epochs/sample_ref_collection_id/sample_ref_asset_ids/"
              "sample_pairing/sample_max_outputs/shutdown_after_train。"
              "传入 template_job_id 可复用历史任务的训练参数：未显式传入的参数继承模板，"
              "数据集变化时默认按新数据集生成 <dataset>_vN 的 LoRA 名与仓库组（可用 lora_name/target_lora 覆盖）。"
              "注意：模板的 epochs 优先取实际完成 epoch（产物 _eN 或当前进度），而非未完成任务记录的配置目标；需覆盖请显式传 epochs。"
              "sample_enabled=false 会强制关闭采样（SAMPLE_ENABLED/SAMPLE_EVERY_N_EPOCHS/SAMPLE_AT_FIRST）。"
              "server_id 留空时优先继承模板节点，否则自动选择当前激活的 Fizgig/Modal 节点。")
        def studio_train_enqueue(
            dataset_id: str,
            server_id: str | None = None,
            train_mode: str | None = None,
            family: str | None = None,
            lora_name: str | None = None,
            target_lora: str | None = None,
            rank: int | None = None,
            epochs: int | None = None,
            megapixels: str | None = None,
            sample_at_first: bool | None = None,
            val_collection_id: str | None = None,
            sample_prompts: list[str] | None = None,
            sample_ref_collection_id: str | None = None,
            sample_ref_asset_ids: list[str] | None = None,
            sample_pairing: str | None = None,
            sample_max_outputs: int | None = None,
            sample_every_n_epochs: int | None = None,
            preset: str | None = None,
            overrides: dict[str, Any] | None = None,
            shutdown_after_train: bool | None = None,
            template_job_id: str = "",
            sample_enabled: bool | None = None,
        ) -> dict:
            tid = str(template_job_id or "").strip()
            jobs: list[dict[str, Any]] | None = None
            template: dict[str, Any] | None = None
            if tid:
                jobs = client.list_training_jobs()
                template = _latest_training_job(jobs, job_id=tid)
                if template is None:
                    raise ValueError(f"未找到模板训练任务：{tid}")
            t_cfg = (
                template.get("sampleConfig")
                if template and isinstance(template.get("sampleConfig"), dict)
                else {}
            )
            t_overrides = (
                t_cfg.get("overrides")
                if isinstance(t_cfg.get("overrides"), dict)
                else {}
            )
            t_summary = _job_epoch_summary(template) if template else None

            effective_mode = (
                str(train_mode or "").strip()
                or (str(template.get("trainMode") or "").strip() if template else "")
                or "auto"
            )
            if effective_mode not in {"auto", "t2i", "i2i"}:
                raise ValueError("train_mode 只能是 auto / t2i / i2i")

            chosen_server = str(server_id or "").strip()
            if not chosen_server and template:
                chosen_server = str(template.get("serverId") or "").strip()
            if not chosen_server:
                servers = client.list_servers()
                candidates = [
                    s for s in servers if s.get("kind") in {"fizgig", "modal"}
                ]
                preferred = next((s for s in candidates if s.get("active")), None)
                if preferred is None and candidates:
                    preferred = candidates[0]
                if preferred is None:
                    raise ValueError(
                        "未找到可用的 Fizgig 或 Modal 训练节点，请先通过 studio_server_create 添加"
                    )
                chosen_server = str(preferred["id"])

            eff_rank = int(rank) if rank is not None else int(
                (template or {}).get("rank") or 16
            )
            eff_epochs = _template_effective_epochs(t_summary, epochs, default=20)
            if megapixels is not None:
                eff_megapixels = str(megapixels or "1.0").strip() or "1.0"
            elif template:
                eff_megapixels = str(
                    t_cfg.get("megapixels") or template.get("megapixels") or "1.0"
                ).strip() or "1.0"
            else:
                eff_megapixels = "1.0"
            eff_family = (
                str(family).strip()
                if family is not None
                else str((template or {}).get("family") or "").strip()
            )
            if sample_at_first is not None:
                eff_sample_at_first = bool(sample_at_first)
            elif template:
                eff_sample_at_first = bool(
                    t_cfg.get(
                        "sampleAtFirst",
                        template.get("sampleAtFirst", False),
                    )
                )
            else:
                eff_sample_at_first = False
            if val_collection_id is not None:
                eff_val_id = str(val_collection_id).strip() or None
            elif template:
                eff_val_id = str(t_cfg.get("valCollectionId") or "").strip() or None
            else:
                eff_val_id = None
            if sample_prompts is not None:
                eff_prompts = [str(p) for p in sample_prompts]
            elif template:
                eff_prompts = [str(p) for p in (template.get("samplePrompts") or [])]
            else:
                eff_prompts = []
            if sample_ref_collection_id is not None:
                eff_ref_col_id = str(sample_ref_collection_id).strip() or None
            elif template:
                eff_ref_col_id = str(
                    t_cfg.get("refCollectionId")
                    or t_cfg.get("valCollectionId")
                    or ""
                ).strip() or None
            else:
                eff_ref_col_id = None
            if sample_ref_asset_ids is not None:
                eff_ref_ids = [str(a) for a in sample_ref_asset_ids]
            elif template:
                eff_ref_ids = [str(a) for a in (t_cfg.get("refAssetIds") or [])]
            else:
                eff_ref_ids = []
            eff_pairing = (
                str(sample_pairing).strip()
                if sample_pairing is not None
                else str(t_cfg.get("pairing") or "one_to_one")
            )
            if eff_pairing not in {"one_to_one", "matrix", "first_only"}:
                raise ValueError(
                    "sample_pairing 只能是 one_to_one / matrix / first_only"
                )
            eff_max_outputs = (
                int(sample_max_outputs)
                if sample_max_outputs is not None
                else int(t_cfg.get("maxOutputs") or 6)
            )
            eff_every = (
                int(sample_every_n_epochs)
                if sample_every_n_epochs is not None
                else int(t_cfg.get("everyNEpochs") or 0)
            )
            eff_preset = (
                str(preset)
                if preset is not None
                else str(t_cfg.get("preset") or "")
            )
            eff_shutdown = (
                bool(shutdown_after_train)
                if shutdown_after_train is not None
                else bool(t_cfg.get("shutdownAfterTrain", False))
            )
            explicit_override_keys = (
                set(overrides.keys()) if isinstance(overrides, dict) else set()
            )
            eff_overrides: dict[str, Any] = dict(t_overrides)
            if isinstance(overrides, dict):
                eff_overrides.update(overrides)
            if sample_enabled is False:
                eff_sample_at_first = False
                eff_every = 0
                eff_overrides["SAMPLE_ENABLED"] = False
                eff_overrides["SAMPLE_EVERY_N_EPOCHS"] = 0
                eff_overrides["SAMPLE_AT_FIRST"] = False
            elif sample_enabled is True:
                eff_overrides["SAMPLE_ENABLED"] = True
                eff_overrides["SAMPLE_EVERY_N_EPOCHS"] = eff_every
                eff_overrides["SAMPLE_AT_FIRST"] = eff_sample_at_first
            elif "SAMPLE_ENABLED" not in explicit_override_keys and (
                (sample_every_n_epochs is not None and int(sample_every_n_epochs) > 0)
                or sample_at_first is True
            ):
                eff_overrides["SAMPLE_ENABLED"] = True
                eff_overrides["SAMPLE_EVERY_N_EPOCHS"] = eff_every
                eff_overrides["SAMPLE_AT_FIRST"] = eff_sample_at_first

            eff_lora_name = str(lora_name or "").strip()
            eff_target_lora = str(target_lora or "").strip()
            if not eff_lora_name and template:
                if jobs is None:
                    jobs = client.list_training_jobs()
                eff_lora_name, derived_target = _next_lora_identity(
                    client,
                    dataset_id,
                    jobs,
                    fallback_base=str(template.get("targetLora") or ""),
                )
                if not eff_target_lora:
                    eff_target_lora = derived_target
            if eff_lora_name and not eff_target_lora:
                base, version = _versioned_lora_name(eff_lora_name)
                eff_target_lora = base if version else eff_lora_name

            body: dict[str, Any] = {
                "datasetId": dataset_id,
                "trainMode": effective_mode,
                "serverId": chosen_server,
                "rank": eff_rank,
                "epochs": eff_epochs,
                "megapixels": eff_megapixels,
                "sampleAtFirst": eff_sample_at_first,
                "valCollectionId": eff_val_id,
                "samplePrompts": eff_prompts,
                "sampleRefCollectionId": eff_ref_col_id,
                "sampleRefAssetIds": eff_ref_ids,
                "samplePairing": eff_pairing,
                "sampleMaxOutputs": eff_max_outputs,
                "sampleEveryNEpochs": eff_every,
                "preset": eff_preset,
                "overrides": eff_overrides,
                "shutdownAfterTrain": eff_shutdown,
            }
            if eff_family:
                body["family"] = eff_family
            if eff_lora_name:
                body["loraName"] = eff_lora_name
            if eff_target_lora:
                body["targetLora"] = eff_target_lora
            result = client.enqueue_training_job(body)
            if t_summary and t_summary.get("warning") and isinstance(result, dict):
                note = str(t_summary["warning"])
                if epochs is not None:
                    note += f"；本次显式指定 epochs={eff_epochs}"
                result = {**result, "templateWarning": note}
            return result

        @tool("为已有训练任务追加 epochs 并继续训练。")
        def studio_train_continue(job_id: str, extra_epochs: int = 10) -> dict:
            if int(extra_epochs) < 1:
                raise ValueError("extra_epochs 必须 >= 1")
            return client.continue_training_job(job_id, int(extra_epochs))

        @tool("继续完成已停止或中断的训练任务：从原训练机最新保存的 state 恢复到原定 epochs，不追加 epoch。")
        def studio_train_resume(job_id: str) -> dict:
            return client.resume_training_job(job_id)

        @tool("控制已有训练任务：action=stop（停止）| retry（重新入队）| delete（删除记录）。")
        def studio_train_control(job_id: str, action: str) -> dict:
            if action not in {"stop", "retry", "delete"}:
                raise ValueError("action 只能是 stop / retry / delete")
            if action == "stop":
                return client.stop_training_job(job_id)
            if action == "retry":
                return client.retry_training_job(job_id)
            return client.delete_training_job(job_id)

        @tool("只读扫描离线 data/raw、data/dataset、train_queue 与服务器配置，"
              "供同步导入到 Studio v2 工作区。")
        def studio_import_scan() -> dict:
            return client.scan_import_sources()

        @tool("选择性将离线 data/raw 或 data/dataset（如 ldp_fetch/ldp_build 产出）、"
              "本地目录或历史训练/节点配置导入 Studio v2 SQLite 工作区。")
        def studio_import_execute(
            sources: list[dict] | None = None,
            custom_folder_path: str | None = None,
            custom_collection_name: str | None = None,
            training_job_ids: list[str] | None = None,
            server_ids: list[str] | None = None,
        ) -> dict:
            if not (
                sources
                or (custom_folder_path and custom_folder_path.strip())
                or training_job_ids
                or server_ids
            ):
                raise ValueError(
                    "至少需要指定一项导入来源（sources / custom_folder_path / training_job_ids / server_ids）"
                )
            res = client.execute_import({
                "sources": list(sources or []),
                "customFolderPath": custom_folder_path,
                "customCollectionName": custom_collection_name,
                "trainingJobIds": list(training_job_ids or []),
                "serverIds": list(server_ids or []),
            })
            ws = res.pop("workspace", None)
            if isinstance(ws, dict):
                res["workspaceAssetCount"] = len(ws.get("assets") or [])
                res["workspaceCollectionCount"] = len(ws.get("collections") or [])
            return res

    return server


def list_tool_specs(*, studio_up: bool = True) -> list[dict]:
    """Return all MCP tool metadata without spawning stdio or HTTP loopback probes."""
    srv = build_server(studio="", studio_up_override=studio_up)
    specs: list[dict] = []
    for item in srv._tool_manager.list_tools():
        name = str(item.name)
        specs.append({
            "name": name,
            "description": str(item.description or ""),
            "layer": "studio" if name.startswith("studio_") else "ldp",
        })
    return specs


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
