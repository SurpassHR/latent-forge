"""Upscale stage: proportional (aspect-preserving) upscaling through a remote ComfyUI.

The studio never loads diffusion weights locally (this box is an M1 Pro / 16GB
and already hosts the 8B captioner). Instead it drives a ComfyUI instance —
local or on the GPU box — with the same REST calls the ComfyUI frontend uses:

    POST /upload/image   → put the source into ComfyUI's input dir
    POST /prompt         → queue a SeedVR2 workflow (API format)
    GET  /history/{id}   → poll until the prompt has outputs
    GET  /view           → download the produced image

Two kinds of graph can be queued: the built-in one-megapixel SeedVR2 graph
(:func:`compose_workflow`), or any API-format export the caller hands us as a
``WorkflowTemplate`` — the user's tiled 2x graph with its own model/device
choices, for instance. A template is only *patched*: the single ``LoadImage``
node gets the uploaded name (``SaveImage`` gets a readable prefix) and the rest
of the author's graph is submitted untouched.

Gating follows the training preset (:mod:`ldp.presets`): only media whose short
edge is below the training resolution is queued, and the target short edge is
``upscale_short_edge``. Results land in ``<raw>/_hr/<same name>`` (re-encoded to
the source format so the build stage can swap them in transparently) with a
per-file ``_hr/manifest.json``; the originals are never touched, existing
derivatives are reused unless ``force`` is set.
"""

from __future__ import annotations

import copy
import io
import json
import os
import shutil
import time

from dataclasses import dataclass
from pathlib import Path

import requests

from PIL import Image

from .crop import read_crop_state
from .presets import BasePreset, upscale_decision

DEFAULT_COMFYUI_URL = os.environ.get("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
DEFAULT_DIT_MODEL = os.environ.get("SEEDVR2_DIT_MODEL", "seedvr2_ema_3b_fp8_e4m3fn.safetensors")
DEFAULT_VAE_MODEL = os.environ.get("SEEDVR2_VAE_MODEL", "ema_vae_fp16.safetensors")
DEFAULT_DEVICE = os.environ.get("SEEDVR2_DEVICE", "cuda:0")
DEFAULT_OFFLOAD = os.environ.get("SEEDVR2_OFFLOAD_DEVICE", "cpu")
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
# terminal nodes that make ComfyUI publish an image in /history (and therefore
# something we can download); SaveImage writes to the output dir, PreviewImage
# to the temp dir — both land in the same history payload
OUTPUT_CLASSES = ("SaveImage", "PreviewImage")


class ComfyUIError(RuntimeError):
    """Anything that makes the remote ComfyUI unusable for this run."""


@dataclass
class UpscaleOptions:
    dit_model: str = DEFAULT_DIT_MODEL
    vae_model: str = DEFAULT_VAE_MODEL
    device: str = DEFAULT_DEVICE
    offload_device: str = DEFAULT_OFFLOAD
    color_correction: str = "lab"  # 保色最稳（对比原图）
    seed: int = 42
    timeout: float = 900.0  # per image, generous: a 3B model on a small GPU is slow
    poll_interval: float = 2.0
    tiled: bool = True  # VAE tiling keeps large inputs from OOMing
    blocks_to_swap: int = 0
    max_short_edge: int = 1280  # T4 16GB profile; 1536 is opt-in
    max_resolution: int = 2048


class WorkflowTemplate:
    """A caller-supplied API-format workflow, patched per image.

    The built-in graph is a plain SeedVR2 upscale; this is the escape hatch for
    real exports (tile grids, custom samplers, someone else's device layout).
    We only rewrite the ``LoadImage`` input — every other node is submitted
    exactly as authored, so any working ComfyUI graph can stand in.
    """

    data: dict
    path: Path | None
    image_node: str

    def __init__(self, data: dict, *, path: Path | None = None, image_node: str = ""):
        self.data = data
        self.path = path
        self.image_node = image_node

    @classmethod
    def load(cls, source) -> "WorkflowTemplate":
        """Accept a path, an already-parsed dict, or another template."""
        if isinstance(source, WorkflowTemplate):
            return source
        path: Path | None = None
        if isinstance(source, (str, Path)):
            path = Path(source).expanduser()
            try:
                data = json.loads(path.read_text())
            except FileNotFoundError:
                raise ValueError(f"找不到工作流文件 {path}") from None
            except ValueError as exc:
                raise ValueError(f"工作流 JSON 解析失败（{path}）: {exc}") from exc
        elif isinstance(source, dict):
            data = source
        else:
            raise ValueError("workflow 需要是 API 格式 .json 的路径或已解析的 dict")
        return cls(data, path=path, image_node=check_workflow(data, path=path))

    def build(self, image_name: str, *, filename_prefix: str = "") -> dict:
        """Deep-copy the graph and point it at one image in ComfyUI's input dir."""
        workflow = copy.deepcopy(self.data)
        workflow[self.image_node]["inputs"]["image"] = image_name
        if filename_prefix:
            for node in workflow.values():
                if isinstance(node, dict) and node.get("class_type") == "SaveImage":
                    node.setdefault("inputs", {})["filename_prefix"] = filename_prefix
        return workflow

    def describe(self) -> str:
        return str(self.path) if self.path else "内联工作流"


def check_workflow(workflow: dict, *, path: Path | None = None) -> str:
    """Validate an API-format export; return the node that loads the image.

    Real exports are the target: exactly one image input and at least one node
    that publishes a picture. Anything else is a friendly ValueError (the CLI
    and the MCP tool both surface it as-is).
    """
    where = f"（{path}）" if path else ""
    if not isinstance(workflow, dict) or not workflow:
        raise ValueError(f"工作流不是 API 格式的节点表{where}：应为 {{\"1\": {{\"class_type\": …}}}}")
    nodes = {nid: node for nid, node in workflow.items() if isinstance(node, dict)}
    if not nodes:
        raise ValueError(f"工作流里没有一个节点{where}（导出时选「API 格式」再导出）")
    inputs = [nid for nid, node in nodes.items()
              if str(node.get("class_type", "")).endswith("LoadImage")]
    if not inputs:
        raise ValueError(f"工作流里没有 LoadImage 节点{where}："
                         f"导出 API 格式时要保留「加载图片」这一步，放大时才好替换成待处理的图")
    if len(inputs) > 1:
        named = "、".join(f"{nid}（{_title(nodes[nid])}）" for nid in inputs)
        raise ValueError(f"工作流里有多个 LoadImage 节点{where}：{named}；"
                         f"只保留一个作为待放大图片的输入")
    if not any(str(node.get("class_type", "")).startswith(OUTPUT_CLASSES)
               for node in nodes.values()):
        raise ValueError(f"工作流没有 SaveImage / PreviewImage 输出节点{where}："
                         f"ComfyUI 不会把结果交给我们下载")
    return inputs[0]


def _title(node: dict) -> str:
    meta = node.get("_meta") or {}
    return str(meta.get("title") or node.get("class_type") or "未命名")


def compose_workflow(image_name: str, target_short_edge: int, *,
                     filename_prefix: str = "lds_hr",
                     options: UpscaleOptions | None = None,
                     max_resolution: int = 0) -> dict:
    """API-format SeedVR2 workflow: LoadImage → DiT/VAE → upscaler → SaveImage.

    Deliberately minimal: one image, ``batch_size = 1`` (the 4n+1 rule only
    matters for temporal batches), no pre-downscale — the caller has already
    decided this file is worth upscaling. Node names/inputs match the
    ComfyUI-SeedVR2 node pack (v2.5.x).
    """
    opt = options or UpscaleOptions()
    return {
        "1": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "2": {"class_type": "SeedVR2LoadDiTModel", "inputs": {
            "model": opt.dit_model, "device": opt.device,
            "blocks_to_swap": int(opt.blocks_to_swap),
            "swap_io_components": False, "offload_device": opt.offload_device,
            "cache_model": "sdpa", "attention_mode": "sdpa",
        }},
        "3": {"class_type": "SeedVR2LoadVAEModel", "inputs": {
            "model": opt.vae_model, "device": opt.device,
            "encode_tiled": opt.tiled, "encode_tile_size": 1024,
            "encode_tile_overlap": 128,
            "decode_tiled": opt.tiled, "decode_tile_size": 1024,
            "decode_tile_overlap": 128, "tile_debug": "false",
            "offload_device": opt.offload_device, "cache_model": False,
        }},
        "4": {"class_type": "SeedVR2VideoUpscaler", "inputs": {
            "seed": opt.seed,
            "resolution": min(int(target_short_edge), int(opt.max_short_edge)),
            "max_resolution": int(max_resolution or opt.max_resolution), "batch_size": 1,
            "uniform_batch_size": False, "color_correction": opt.color_correction,
            "temporal_overlap": 0, "prepend_frames": 0,
            "input_noise_scale": 0, "latent_noise_scale": 0,
            "offload_device": opt.offload_device, "enable_debug": False,
            "image": ["1", 0], "dit": ["2", 0], "vae": ["3", 0],
        }},
        "5": {"class_type": "SaveImage", "inputs": {
            "images": ["4", 0], "filename_prefix": filename_prefix,
        }},
    }


class ComfyUIClient:
    """The four ComfyUI endpoints this pipeline needs, with timeouts."""

    def __init__(self, base_url: str = DEFAULT_COMFYUI_URL, *, timeout: float = 30.0,
                 proxy_token: str = ""):
        self.base_url = (base_url or DEFAULT_COMFYUI_URL).rstrip("/")
        self.timeout = timeout
        token = str(proxy_token or "").strip()
        if token and not token.lower().startswith("bearer "):
            token = f"Bearer {token}"
        self.headers = {"Authorization": token} if token else {}

    # ---- health -------------------------------------------------------
    def ping(self) -> dict:
        """Return /system_stats; raises ComfyUIError when unreachable."""
        try:
            r = requests.get(f"{self.base_url}/system_stats",
                             headers=self.headers, timeout=self.timeout)
            r.raise_for_status()
            return r.json()
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else 0
            if status in (401, 403):
                raise ComfyUIError(
                    f"ComfyUI 拒绝访问（HTTP {status}）：Modal 代理令牌无效或缺失"
                ) from exc
            if status == 404:
                raise ComfyUIError(
                    f"ComfyUI 地址不存在（HTTP 404）：检查 Modal App 是否已部署、URL 是否过期"
                ) from exc
            raise ComfyUIError(f"ComfyUI 不可达（{self.base_url}）: {exc}") from exc
        except requests.Timeout as exc:
            raise ComfyUIError(
                f"ComfyUI 连接超时（{self.base_url}）：Modal T4 可能正在冷启动"
            ) from exc
        except Exception as exc:  # noqa: BLE001 - surface a readable reason
            raise ComfyUIError(f"ComfyUI 不可达（{self.base_url}）: {exc}") from exc

    def reachable(self) -> tuple[bool, str]:
        try:
            stats = self.ping()
        except ComfyUIError as exc:
            return False, str(exc)
        dev = (stats.get("devices") or [{}])[0]
        name = dev.get("name") or "unknown"
        vram = dev.get("vram_total")
        extra = f"，显存 {round(vram / 2**30)}GB" if isinstance(vram, (int, float)) and vram else ""
        return True, f"{name}{extra}"

    # ---- the pipeline --------------------------------------------------
    def upload_image(self, path: Path, *, subfolder: str = "lds") -> str:
        """Upload one file into ComfyUI's input dir; returns the name to load."""
        try:
            with path.open("rb") as fh:
                r = requests.post(
                    f"{self.base_url}/upload/image",
                    files={"image": (path.name, fh, "application/octet-stream")},
                    data={"overwrite": "true", "subfolder": subfolder},
                    headers=self.headers,
                    timeout=max(self.timeout, 120.0))
            r.raise_for_status()
            body = r.json()
        except Exception as exc:  # noqa: BLE001
            raise ComfyUIError(f"上传 {path.name} 到 ComfyUI 失败: {exc}") from exc
        name = body.get("name") or path.name
        sub = body.get("subfolder") or subfolder
        return f"{sub}/{name}" if sub else name

    def queue(self, workflow: dict) -> str:
        try:
            r = requests.post(f"{self.base_url}/prompt",
                              json={"prompt": workflow}, headers=self.headers,
                              timeout=self.timeout)
            if r.status_code >= 400:
                raise ComfyUIError(f"ComfyUI 拒绝了这个工作流（HTTP {r.status_code}）: "
                                   f"{r.text[:400]}")
            body = r.json()
        except ComfyUIError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ComfyUIError(f"提交工作流失败: {exc}") from exc
        if body.get("node_errors"):
            raise ComfyUIError(f"工作流节点报错: {json.dumps(body['node_errors'], ensure_ascii=False)[:400]}")
        prompt_id = body.get("prompt_id")
        if not prompt_id:
            raise ComfyUIError(f"ComfyUI 没有返回 prompt_id: {json.dumps(body)[:300]}")
        return prompt_id

    def history(self, prompt_id: str) -> dict:
        try:
            r = requests.get(f"{self.base_url}/history/{prompt_id}",
                             headers=self.headers, timeout=self.timeout)
            r.raise_for_status()
            return r.json() or {}
        except Exception as exc:  # noqa: BLE001
            raise ComfyUIError(f"查询任务状态失败: {exc}") from exc

    def wait(self, prompt_id: str, *, timeout: float = 900.0,
             poll_interval: float = 2.0, on_poll=None) -> dict:
        """Poll /history until the prompt produced outputs; returns them."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            entry = self.history(prompt_id).get(prompt_id)
            if entry:
                status = (entry.get("status") or {}).get("status_str")
                if status == "error":
                    msgs = (entry.get("status") or {}).get("messages") or []
                    raise ComfyUIError(f"ComfyUI 执行失败: {json.dumps(msgs, ensure_ascii=False)[:400]}")
                outputs = entry.get("outputs") or {}
                images = [img for out in outputs.values()
                          for img in (out.get("images") or [])]
                if images:
                    return images
            if on_poll:
                on_poll()
            time.sleep(poll_interval)
        raise ComfyUIError(f"等待 ComfyUI 超时（{timeout:.0f}s）")

    def view(self, image: dict) -> bytes:
        params = {"filename": image.get("filename", ""),
                  "subfolder": image.get("subfolder", ""),
                  "type": image.get("type", "output")}
        try:
            r = requests.get(f"{self.base_url}/view", params=params,
                             headers=self.headers,
                             timeout=max(self.timeout, 120.0))
            r.raise_for_status()
            return r.content
        except Exception as exc:  # noqa: BLE001
            raise ComfyUIError(f"下载放大结果失败: {exc}") from exc


# ---------------------------------------------------------------- planning

def upscale_source(raw_dir: Path, name: str) -> tuple[Path, str]:
    """The pixels to feed the upscaler: the geometry-normalized copy wins.

    ``_norm`` already trimmed the border and capped the long edge, and build
    prefers ``_hr`` over ``_norm`` — so upscaling the raw file instead would
    silently drop the geometry pass from the shipped dataset. ``_hr`` itself is
    never an input.
    """
    norm = raw_dir / "_norm" / name
    if norm.is_file():
        return norm, "norm"
    return raw_dir / name, "src"


def plan_upscale(raw_dir: Path, preset: BasePreset, *,
                 files: list[str] | None = None) -> dict:
    """Which images need an upscale, and to what short edge (no network calls)."""
    wanted = None if files is None else set(files)
    entries: list[dict] = []
    for path in sorted(raw_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        if wanted is not None and path.name not in wanted:
            continue
        source, src_variant = upscale_source(raw_dir, path.name)
        try:
            with Image.open(source) as im:
                width, height = im.size
        except Exception as exc:  # noqa: BLE001
            entries.append({"file": path.name, "needed": False,
                            "src_variant": src_variant,
                            "reason": f"打不开: {type(exc).__name__}"})
            continue
        needed, target, reason = upscale_decision(preset, width, height)
        entries.append({"file": path.name, "size": [width, height],
                        "src_variant": src_variant,
                        "needed": needed, "target_short_edge": target,
                        "reason": reason})
    return {
        "preset": preset.id,
        "preset_label": preset.label,
        "total": len(entries),
        "needed": sum(1 for e in entries if e["needed"]),
        "entries": entries,
    }


def _reencode(raw: bytes, suffix: str) -> bytes:
    """Save ComfyUI's output back in the source format (jpg/webp/png)."""
    suffix = suffix.lower()
    if suffix in (".jpg", ".jpeg"):
        with Image.open(io.BytesIO(raw)) as im:
            buf = io.BytesIO()
            im.convert("RGB").save(buf, format="JPEG", quality=95, subsampling=0)
            return buf.getvalue()
    if suffix == ".webp":
        with Image.open(io.BytesIO(raw)) as im:
            buf = io.BytesIO()
            im.convert("RGB").save(buf, format="WEBP", quality=95)
            return buf.getvalue()
    return raw  # png: ComfyUI already saved one


def _slug(name: str) -> str:
    """A filesystem-safe folder name for ComfyUI's input dir."""
    safe = "".join(ch if (ch.isalnum() or ch in "-_.") else "_" for ch in name)
    return (safe.strip("._") or "ds")[:40]


def upscale_dir(raw_dir: Path, preset: BasePreset, *,
                client: ComfyUIClient | None = None, files: list[str] | None = None,
                force: bool = False, options: UpscaleOptions | None = None,
                workflow: "WorkflowTemplate | dict | str | Path | None" = None,
                progress=None) -> dict:
    """Upscale the gated images into ``<raw>/_hr_src/`` and journal the run.

    Idempotent: an existing ``_hr_src/<file>`` is reused unless ``force`` is set, so
    a run interrupted half-way (or a whole server restart) resumes cleanly.

    ``_hr/`` is the final, human-cropped variant.  A fresh upscale copies each
    result to ``_hr/`` only when no final variant exists (or ``force`` is set);
    the Crop stage later replaces ``_hr/`` from ``_hr_src/`` without touching raw.

    ``workflow`` swaps the built-in SeedVR2 graph for a caller-supplied
    API-format export (path or parsed dict); the preset still decides *which*
    images are worth queueing.
    """
    opt = options or UpscaleOptions()
    comfy = client or ComfyUIClient()
    template = None if workflow in (None, "") else WorkflowTemplate.load(workflow)
    plan = plan_upscale(raw_dir, preset, files=files)
    targets = [e for e in plan["entries"] if e["needed"]]
    out_dir = raw_dir / "_hr_src"
    manifest_path = out_dir / "manifest.json"
    manifest: dict = {"preset": preset.id, "files": {}}
    if template is None:
        manifest.update({"workflow": "builtin", "dit_model": opt.dit_model,
                         "vae_model": opt.vae_model,
                         "color_correction": opt.color_correction})
    else:
        manifest["workflow"] = template.describe()
    if manifest_path.exists():
        try:
            old = json.loads(manifest_path.read_text())
            manifest["files"] = old.get("files") or {}
        except ValueError:
            pass

    if not targets:
        return {"total": 0, "upscaled": 0, "skipped": 0, "failed": 0,
                "planned": plan["needed"], "entries": [],
                "message": "没有需要放大的图（都达到训练分辨率）"}

    ok, why = comfy.reachable()
    if not ok:
        raise ComfyUIError(why)

    summary = {"total": len(targets), "upscaled": 0, "skipped": 0, "failed": 0,
               "planned": plan["needed"], "entries": []}
    if progress:
        progress({"type": "upscale_start", "total": len(targets),
                  "dataset": raw_dir.name, "preset": preset.id,
                  "target_short_edge": preset.upscale_short_edge})
    for idx, entry in enumerate(targets, 1):
        name = entry["file"]
        dest = out_dir / name
        source, src_variant = upscale_source(raw_dir, name)
        if dest.is_file() and not force:
            summary["skipped"] += 1
            cached_size = None
            try:
                with Image.open(dest) as im:
                    cached_size = [im.width, im.height]
            except Exception:  # noqa: BLE001
                pass
            cached_url = f"/data/raw/{raw_dir.name}/_hr_src/{name}"
            summary["entries"].append({**entry, "status": "cached",
                                       "url": cached_url, "size": cached_size})
            if progress:
                progress({"type": "upscale_image", "done": idx, "total": len(targets),
                          "file": name, "status": "cached", "url": cached_url,
                          "size": cached_size, "v": int(dest.stat().st_mtime)})
            continue
        started = time.time()
        record = {"src_size": entry.get("size"), "src_variant": src_variant,
                  "target_short_edge": entry.get("target_short_edge")}
        if template is None:
            record.update({"dit_model": opt.dit_model,
                           "color_correction": opt.color_correction})
        else:
            record["workflow"] = template.describe()
        try:
            # one ComfyUI input subfolder per dataset: two datasets can share
            # file names (01.png everywhere) and must not overwrite each other
            uploaded = comfy.upload_image(source, subfolder=f"lds_{_slug(raw_dir.name)}")
            if template is None:
                graph = compose_workflow(
                    uploaded, entry["target_short_edge"],
                    filename_prefix=f"lds_{source.stem}",
                    options=opt, max_resolution=0)
            else:
                graph = template.build(uploaded, filename_prefix=f"lds_{source.stem}")
            prompt_id = comfy.queue(graph)
            images = comfy.wait(prompt_id, timeout=opt.timeout,
                                poll_interval=opt.poll_interval)
            raw = comfy.view(images[0])
            out_dir.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(_reencode(raw, source.suffix))
            final = raw_dir / "_hr" / name
            crop_entry = (read_crop_state(raw_dir).get("files") or {}).get(name) or {}
            preserve_final = bool(crop_entry.get("cropped") or crop_entry.get("migrated"))
            if force or not final.is_file() or not preserve_final:
                final.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, final)
            with Image.open(dest) as im:
                record["size"] = [im.width, im.height]
            record.update({"status": "ok", "prompt_id": prompt_id,
                           "seconds": round(time.time() - started, 1)})
            summary["upscaled"] += 1
            result_url = f"/data/raw/{raw_dir.name}/_hr_src/{name}"
            manifest["files"][name] = record
            if progress:
                progress({"type": "upscale_image", "done": idx, "total": len(targets),
                          "file": name, "status": "ok",
                          "url": result_url, "size": record.get("size"),
                          "v": int(dest.stat().st_mtime), "seconds": record["seconds"]})
        except ComfyUIError as exc:
            record.update({"status": "failed", "error": str(exc),
                           "seconds": round(time.time() - started, 1)})
            summary["failed"] += 1
            summary["entries"].append({**entry, "status": "failed", "error": str(exc)})
            manifest["files"][name] = record
            if progress:
                progress({"type": "upscale_image", "done": idx, "total": len(targets),
                          "file": name, "status": "failed", "error": str(exc)})
            continue
        summary["entries"].append({**entry, "status": "ok", "url": result_url})

    manifest["finished"] = time.time()
    manifest["summary"] = {k: summary[k] for k in ("total", "upscaled", "skipped", "failed")}
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    # Keep the legacy manifest location readable for older Studio builds.
    legacy_manifest = raw_dir / "_hr" / "manifest.json"
    legacy_manifest.parent.mkdir(parents=True, exist_ok=True)
    legacy_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    summary["manifest"] = str(manifest_path)
    if progress:
        progress({"type": "upscale_done", **{k: summary[k] for k in
                                             ("total", "upscaled", "skipped", "failed")}})
    return summary
