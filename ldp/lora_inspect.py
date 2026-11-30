"""Read a LoRA .safetensors and say how it was trained.

A safetensors file is a JSON header plus raw tensors, so it can be read without
torch: the header carries every tensor's name, shape and dtype, and
__metadata__ carries whatever the trainer wrote there.

kohya (sd-scripts), AI Toolkit and Fizgig all write ss_* keys - learning rate,
optimizer, epochs, steps, batch size, seed, resolution, dataset counts,
network dim/alpha - and Fizgig additionally embeds fizgig_training_config with
the resolved runtime plan. When a publisher stripped the metadata only the
shape-level facts survive: rank, which modules were trained, dtype, format.
"""

from __future__ import annotations

import json
import struct

from collections import Counter
from pathlib import Path

HEADER_LIMIT = 200 * 1024 * 1024   # the real header is a few hundred KB at most


def read_header(path: Path) -> tuple[dict, dict]:
    """(tensor entries, __metadata__) from a safetensors file."""
    path = Path(path)
    with path.open("rb") as handle:
        head = handle.read(8)
        if len(head) != 8:
            raise ValueError(f"{path.name}: not a safetensors file (too short)")
        size = struct.unpack("<Q", head)[0]
        if size <= 2 or size > HEADER_LIMIT:
            raise ValueError(f"{path.name}: header length {size} looks wrong")
        raw = handle.read(size)
    try:
        header = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"{path.name}: header is not JSON ({exc})") from exc
    if not isinstance(header, dict):
        raise ValueError(f"{path.name}: header is not an object")
    meta = header.pop("__metadata__", {}) or {}
    return header, meta


def _kind(name: str) -> str:
    low = name.lower()
    if "lokr_w" in low:
        return "lokr"
    if "dora_scale" in low:
        return "dora"
    if "hada_" in low:
        return "loha"
    if "lora_down" in low or "lora_up" in low or "lora_a" in low or "lora_b" in low:
        return "lora"
    return "other"


_SUFFIXES = (
    ".lora_down.weight", ".lora_up.weight", ".lora_A.weight", ".lora_B.weight",
    ".alpha", ".dora_scale", ".lokr_w1", ".lokr_w2",
    ".hada_w1_a", ".hada_w1_b", ".hada_w2_a", ".hada_w2_b",
)


def _module_path(name: str) -> str:
    for suffix in _SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _rank(name: str, shape: list[int]) -> int | None:
    if not shape:
        return None
    low = name.lower()
    if "lora_down" in low or "lora_a" in low:
        return int(shape[0])
    return None


def _coerce(value):
    """Metadata is stored as text; numbers read better as numbers."""
    if isinstance(value, (int, float)) or not isinstance(value, str):
        return value
    text = value.strip()
    try:
        if text.lstrip("-").isdigit():
            return int(text)
        return float(text)
    except ValueError:
        return value


# longest first: "proj_ffn_up_gate" must win over "gate"
_MODULE_TAILS = (
    "proj_ffn_up_gate", "proj_ffn_down", "ffn_up_gate", "ffn_gate", "ffn_up",
    "ffn_down", "proj_in", "proj_out", "proj_q", "proj_k", "proj_v", "proj_o",
    "to_out", "to_q", "to_k", "to_v", "qkv", "linear1", "linear2",
    "conv_in", "conv_out", "ffn", "proj", "w1", "w2", "w3",
    "down", "up", "q", "k", "v", "o",
)


def _split_module(name: str) -> tuple[str, str]:
    """('layers_0', 'proj_q') for lora_unet_layers_0_proj_q."""
    base = name
    for prefix in ("lora_unet_", "lora_transformer_", "lora_te1_", "lora_te2_",
                   "lora_te_", "lora_"):
        if base.startswith(prefix):
            base = base[len(prefix):]
            break
    for tail in _MODULE_TAILS:
        if base == tail:
            return "", tail
        if base.endswith("_" + tail):
            return base[: -len(tail) - 1], tail
    head, _, tail = base.rpartition("_")
    return head, tail or base


def inspect_lora(path: Path) -> dict:
    path = Path(path)
    tensors, meta = read_header(path)

    formats = Counter(_kind(n) for n in tensors)
    # a DoRA/LoKr file also carries ordinary LoRA tensors, so the special
    # structure wins over the plain count
    for special in ("dora", "lokr", "loha"):
        if formats.get(special):
            fmt = special
            break
    else:
        fmt = formats.most_common(1)[0][0] if formats else "unknown"

    ranks = [r for n, e in tensors.items()
             for r in [_rank(n, list(e.get("shape") or []))] if r]
    rank = Counter(ranks).most_common(1)[0][0] if ranks else None

    modules = sorted({_module_path(n) for n in tensors})
    module_types: Counter = Counter()
    layers = set()
    for name in modules:
        head, tail = _split_module(name)
        if head:
            layers.add(head)
        module_types[tail or name] += 1

    dtypes = Counter(str(e.get("dtype")) for e in tensors.values())
    alpha = meta.get("ss_network_alpha")
    try:
        alpha = float(alpha) if alpha not in (None, "") else None
    except (TypeError, ValueError):
        alpha = None

    training = {}
    for key, label in (
        ("ss_learning_rate", "learning_rate"),
        ("ss_optimizer", "optimizer"),
        ("ss_lr_scheduler", "lr_scheduler"),
        ("ss_lr_warmup_steps", "lr_warmup_steps"),
        ("ss_num_epochs", "epochs"),
        ("ss_epoch", "trained_epochs"),
        ("ss_steps", "steps"),
        ("ss_max_train_steps", "max_train_steps"),
        ("ss_batch_size_per_device", "batch_size"),
        ("ss_gradient_accumulation_steps", "grad_accumulation"),
        ("ss_seed", "seed"),
        ("ss_resolution", "resolution"),
        ("ss_mixed_precision", "mixed_precision"),
        ("ss_base_precision", "base_precision"),
        ("ss_num_train_images", "train_images"),
        ("ss_num_reg_images", "reg_images"),
        ("ss_num_datasets", "datasets"),
        ("ss_network_dim", "network_dim"),
        ("ss_network_alpha", "network_alpha"),
        ("ss_network_module", "network_module"),
        ("ss_sd_model_name", "base_model"),
        ("ss_base_model_version", "base_version"),
        ("ss_training_started_at", "started_at"),
        ("ss_training_finished_at", "finished_at"),
        ("ss_trained_words", "trained_words"),
    ):
        if key in meta and str(meta[key]).strip():
            training[label] = _coerce(meta[key])
    declared = bool(training)
    if rank and "network_dim" not in training:
        training["network_dim"] = rank

    runtime = {}
    spec_raw = meta.get("fizgig_training_config")
    if spec_raw:
        try:
            cfg = json.loads(spec_raw)
            spec = cfg.get("training_spec") or {}
            runtime = {
                "base_model": cfg.get("base_model"),
                "base_precision": cfg.get("base_precision"),
                "resolution": cfg.get("resolution"),
                "training_method": cfg.get("training_method"),
                "epochs": cfg.get("epochs"),
                "steps": cfg.get("steps"),
                "training_seconds": cfg.get("training_seconds"),
                "optimizer": spec.get("optimizer") or {},
                "network": spec.get("network") or {},
                "memory": spec.get("memory") or {},
                "schedule": spec.get("schedule") or {},
                "features": spec.get("training_features") or {},
            }
        except ValueError:
            runtime = {}

    return {
        "file": str(path),
        "size_bytes": path.stat().st_size,
        "format": fmt,
        "rank": rank,
        "alpha": alpha,
        "tensors": len(tensors),
        "dtypes": dict(dtypes.most_common(4)),
        "modules": len(modules),
        "module_types": dict(module_types.most_common(8)),
        "layers": len(layers),
        "training": training,
        "runtime": runtime,
        "metadata_keys": sorted(meta),
        "has_training_metadata": declared,
    }


def report(info: dict) -> str:
    """Human-readable summary (Chinese: this is a Studio-facing tool)."""
    name = Path(info["file"]).name
    fmt = {"lora": "LoRA", "lokr": "LoKr", "loha": "LoHa", "dora": "DoRA"}.get(
        info["format"], info["format"])
    rank = info["rank"] if info["rank"] is not None else "?"
    alpha = info["alpha"] if info["alpha"] is not None else "?"
    types = ", ".join(info["module_types"])
    dtypes = ", ".join(info["dtypes"])
    lines = [
        f"{name}  ·  {info['size_bytes'] / 1e6:.1f} MB  ·  {info['tensors']} 个张量",
        f"结构: {fmt} · rank {rank} / alpha {alpha} · {info['layers']} 层 "
        f"{types} · {dtypes}",
    ]
    t, rt = info["training"], info["runtime"]
    base = rt.get("base_model") or t.get("base_model") or t.get("base_version")
    if base:
        lines.append(f"底座: {base}")
    if not info["has_training_metadata"]:
        lines.append("训练参数: 没有写进元数据（发布时被剥掉了）。只能确定上面的结构、"
                     "覆盖模块与 dtype；学习率、优化器、epoch、数据量无法从权重反推。")
        return "\n".join(lines)
    precision = rt.get("base_precision") or t.get("base_precision") or "?"
    swap = (rt.get("memory") or {}).get("blocks_to_swap", "?")
    lines.append(f"训练方法: {rt.get('training_method') or 'standard'} LoRA · "
                 f"底座精度 {precision} · 换块 {swap}")
    for key, label in (
        ("optimizer", "优化器"), ("learning_rate", "学习率"),
        ("lr_scheduler", "调度"), ("lr_warmup_steps", "预热步数"),
        ("seed", "种子"), ("resolution", "分辨率"),
    ):
        if t.get(key) not in (None, "", 0, 0.0):
            lines.append(f"{label}: {t[key]}")
    epochs = t.get("trained_epochs") or t.get("epochs")
    steps = t.get("steps") or t.get("max_train_steps")
    if epochs or steps:
        extra = f" · batch {t['batch_size']}" if t.get("batch_size") else ""
        lines.append(f"训练量: {epochs or '?'} epochs · {steps or '?'} steps{extra}")
    if t.get("train_images") is not None:
        reg = f" / 正则 {t['reg_images']}" if t.get("reg_images") else ""
        lines.append(f"数据: {t.get('datasets', 1)} 个数据集 / {t['train_images']} 张{reg}")
    if t.get("trained_words"):
        lines.append(f"触发词: {t['trained_words']}")
    return "\n".join(lines)
