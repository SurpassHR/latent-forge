"""Training-base presets: pick one, get resolution + bucket grid + upscale target.

A preset is the single knob that ties the three new stages together:

* the geometry stage never keeps more pixels than a bucket can use
  (``bucket_max``), and never upscales,
* the kohya ``train_network.toml`` gets ``resolution`` / ``min_bucket_reso`` /
  ``max_bucket_reso`` / ``bucket_reso_steps`` from here,
* the SeedVR2 worker only touches media whose short edge is below
  ``resolution`` and aims at ``upscale_short_edge``.

All values are multiples of ``bucket_steps`` so kohya's aspect-ratio bucketing
can place every image without extra cropping (see kohya docs
``docs/config_README-en.md``: enable_bucket / min_bucket_reso / max_bucket_reso
/ bucket_reso_steps are dataset options).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class BasePreset:
    id: str
    label: str
    resolution: int  # training resolution: both sides of the base bucket
    bucket_min: int  # min_bucket_reso
    bucket_max: int  # max_bucket_reso
    bucket_steps: int  # bucket_reso_steps
    upscale_short_edge: int  # target short edge handed to SeedVR2 / other upscalers
    note: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


PRESETS: dict[str, BasePreset] = {
    "sd15": BasePreset(
        "sd15", "SD 1.5 · 512", 512, 256, 1024, 64, 768,
        "老底模 / 显存紧张，桶范围最窄",
    ),
    "sdxl": BasePreset(
        "sdxl", "SDXL · Illustrious · 1024", 1024, 512, 1536, 64, 1280,
        "主流插画底模，推荐默认",
    ),
    "flux": BasePreset(
        "flux", "Flux · Qwen-Image · 1024", 1024, 512, 2048, 64, 1536,
        "VAE 16px 对齐，长图长边可到 2048",
    ),
}

DEFAULT_PRESET = "sdxl"


def resolve(preset_id: str | None) -> BasePreset:
    """Never fail on an unknown preset: an empty value means the default."""
    return PRESETS.get((preset_id or "").strip().lower(), PRESETS[DEFAULT_PRESET])


def is_known(preset_id: str | None) -> bool:
    return (preset_id or "").strip().lower() in PRESETS


def preset_list() -> list[dict]:
    return [p.as_dict() for p in PRESETS.values()]


def upscale_decision(preset: BasePreset, width: int, height: int) -> tuple[bool, int, str]:
    """Should this media be upscaled, and to which short edge?

    Gating rule: training already upscales anything below ``resolution`` (and
    does it worse, with a plain resampler), so those are the ones worth a
    diffusion upscale. Anything at or above training resolution gains nothing
    that survives the training-time downscale.
    """
    short = min(int(width or 0), int(height or 0))
    if short <= 0:
        return False, 0, "尺寸未知"
    if short >= preset.resolution:
        return False, short, f"短边 {short} ≥ 训练分辨率 {preset.resolution}"
    target = min(preset.upscale_short_edge, preset.bucket_max)
    return True, target, f"短边 {short} < 训练分辨率 {preset.resolution}"


def long_edge_cap(preset: BasePreset, factor: float = 1.0) -> int:
    """Long-edge ceiling for the geometry stage (never upscale, never keep junk)."""
    return int(preset.bucket_max * factor)
