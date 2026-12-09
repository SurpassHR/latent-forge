"""Peak VRAM a training job will need, before the container is created.

Anchors are Fizgig's own measured training peaks (the train_memory figures in
its family descriptions: the preview round at 1024px is included, the base is
frozen, gradient checkpointing on). They are quoted at one megapixel; above
that a modest activation slope is added, because the figures flatten out only
because the preview, not the step, sets the peak there.

Unknown families return None: the queue then keeps the current GPU instead of
guessing and silently buying the wrong card.
"""

from __future__ import annotations

# family -> precision -> ((megapixels, peak GB), ...)
FAMILY_MEMORY: dict[str, dict[str, tuple[tuple[float, float], ...]]] = {
    "moss_image": {
        "bf16": ((0.25, 15.1), (1.0, 15.1)),
        "int8": ((0.25, 10.5), (1.0, 10.5)),
        "nf4": ((0.25, 8.5), (1.0, 8.5)),
    },
    "anima": {
        "bf16": ((0.5, 8.9), (1.0, 8.9)),
        "int8": ((0.5, 7.3), (1.0, 7.3)),
    },
    "krea2": {
        "int8": ((0.25, 16.2), (1.0, 19.1)),
        "nf4": ((0.25, 11.4), (1.0, 15.0)),
    },
    "fibo2": {
        "bf16": ((0.25, 26.6), (1.0, 27.8)),
        "int8": ((0.25, 18.7), (1.0, 20.5)),
        "nf4": ((0.25, 10.1), (1.0, 13.0)),
    },
    "flux3": {
        "bf16": ((0.25, 12.3), (1.0, 12.7)),
        "int8": ((0.25, 8.7), (1.0, 9.1)),
    },
    "sdxl": {
        "bf16": ((0.5, 10.3), (1.0, 10.3)),
        "int8": ((0.5, 8.2), (1.0, 8.2)),
    },
    "zimage": {
        "bf16": ((0.5, 17.1), (1.0, 17.2)),
        "int8": ((0.5, 12.3), (1.0, 12.3)),
    },
    "klein": {
        "int8": ((0.25, 12.6), (1.0, 17.1)),
        "nf4": ((0.25, 7.9), (1.0, 9.9)),
    },
}

MARGIN = 1.15                    # headroom for rank, optimiser state, a busier desktop
ACTIVATION_GB_PER_MP = 2.5       # above 1 MP, checkpointed training activations
REFERENCE_MP = 1.0

_LABELS = {
    "int8 (8-bit, fastest)": "int8",
    "4-bit nf4 (smallest)": "nf4",
    "bf16 (full precision)": "bf16",
}


def precision_of(job: dict) -> str:
    """The base precision this job will run at (Auto means int8 for MOSS)."""
    raw = str((job.get("overrides") or {}).get("FAMILY_PRECISION") or "").strip()
    folded = raw.casefold()
    if folded in _LABELS:
        return _LABELS[folded]
    if not folded or folded.startswith("auto"):
        return "int8"
    if "hqq" in folded:
        return "nf4"
    if "bf16" in folded or folded == "fp8":
        return "bf16"
    if "nf4" in folded or "4-bit" in folded or "4bit" in folded:
        return "nf4"
    if "int8" in folded or "8-bit" in folded or "8bit" in folded:
        return "int8"
    return "int8"


def _interpolate(points: tuple[tuple[float, float], ...], megapixels: float) -> float:
    if megapixels <= points[0][0]:
        return points[0][1]
    for (mp_a, gb_a), (mp_b, gb_b) in zip(points, points[1:]):
        if megapixels <= mp_b:
            slope = (gb_b - gb_a) / (mp_b - mp_a) if mp_b > mp_a else 0.0
            return gb_a + slope * (megapixels - mp_a)
    (mp_a, gb_a), (mp_b, gb_b) = points[-2], points[-1]
    slope = (gb_b - gb_a) / (mp_b - mp_a) if mp_b > mp_a else 0.0
    return gb_b + slope * (megapixels - mp_b)


def estimate(family: str, precision: str, megapixels: float) -> float | None:
    """Peak GB for one job, or None when the family has no measured figures."""
    table = FAMILY_MEMORY.get(str(family or "").strip())
    if not table:
        return None
    points = table.get(precision)
    if not points:
        points = table.get("int8") or next(iter(table.values()))
    peak = _interpolate(points, max(0.05, float(megapixels or REFERENCE_MP)))
    peak += max(0.0, float(megapixels or REFERENCE_MP) - REFERENCE_MP) * ACTIVATION_GB_PER_MP
    return round(peak * MARGIN, 1)


def plan_for_job(job: dict) -> dict:
    """What the queue records on the job: the number every later step uses."""
    try:
        megapixels = float(job.get("megapixels") or REFERENCE_MP)
    except (TypeError, ValueError):
        megapixels = REFERENCE_MP
    family = str(job.get("family") or "")
    precision = precision_of(job)
    need = estimate(family, precision, megapixels)
    return {
        "family": family,
        "precision": precision,
        "megapixels": megapixels,
        "need_gb": need,
        "known": need is not None,
        "reason": "" if need is not None else "该训练系列没有实测显存基准，保持当前 GPU",
    }
