"""Modal GPU catalogue: what the launcher may pick, and what it costs.

Prices are per second on modal.com/pricing (fetched 2026-12-01) multiplied by
3600. VRAM is the nominal capacity; the trainer sees about 94% of it (22.5 of
24 GiB on an L4), so sizing uses USABLE_RATIO.

T4 is deliberately absent. An int8 base only means the *weights* are 8-bit:
Fizgig computes forward activations and the whole backward pass in bf16, and
Turing (sm_75) has no bf16 hardware. L4 is therefore the floor.
"""

from __future__ import annotations

from dataclasses import dataclass

USABLE_RATIO = 0.94     # 22.5 GiB of an L4's 24 GiB is what a run can use

PRICE_SOURCE = "https://modal.com/pricing (2026-12-01)"


@dataclass(frozen=True)
class Gpu:
    id: str
    label: str
    vram_gb: float
    usd_per_hour: float

    @property
    def usd_per_second(self) -> float:
        return round(self.usd_per_hour / 3600, 9)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "vram_gb": self.vram_gb,
            "usable_gb": round(self.vram_gb * USABLE_RATIO, 2),
            "usd_per_hour": self.usd_per_hour,
        }


# cheapest first: the selector walks this order
CATALOG: tuple[Gpu, ...] = (
    Gpu("L4", "NVIDIA L4", 24, 0.80),
    Gpu("A10G", "NVIDIA A10G", 24, 1.10),
    Gpu("L40S", "NVIDIA L40S", 48, 1.95),
    Gpu("A100-40GB", "NVIDIA A100 40GB", 40, 2.10),
    Gpu("A100-80GB", "NVIDIA A100 80GB", 80, 2.50),
    Gpu("RTX-PRO-6000", "NVIDIA RTX PRO 6000", 96, 3.03),
    Gpu("H100", "NVIDIA H100 SXM5", 80, 3.95),
    Gpu("H200", "NVIDIA H200 SXM", 141, 4.54),
    Gpu("B200", "NVIDIA B200", 180, 6.25),
)

BY_ID = {gpu.id: gpu for gpu in CATALOG}
DEFAULT_ALLOWED: tuple[str, ...] = ("L4", "A10G", "L40S", "A100-40GB")
FALLBACK_GPU = "L4"


def normalize_allowed(values) -> list[str]:
    """Keep known ids in catalogue (cheapest-first) order, de-duplicated."""
    if isinstance(values, str):
        values = [part for part in values.replace(",", " ").split() if part]
    wanted = {str(value).strip() for value in (values or [])}
    return [gpu.id for gpu in CATALOG if gpu.id in wanted]


def head(value: str) -> str:
    """The first card of a Modal fallback chain (L4->A10G means L4 first)."""
    text = str(value or "").replace("→", "->").replace(",", "->")
    return text.split("->")[0].strip().upper()


def gpu(gpu_id: str) -> Gpu | None:
    return BY_ID.get(str(gpu_id or "").strip())


def usable_gb(gpu_id: str) -> float:
    entry = gpu(gpu_id)
    return round(entry.vram_gb * USABLE_RATIO, 2) if entry else 0.0


def usd_per_hour(gpu_id: str) -> float:
    entry = gpu(gpu_id)
    return entry.usd_per_hour if entry else 0.0


def pick(need_gb: float, allowed) -> str:
    """The cheapest allowed card whose usable VRAM covers need_gb."""
    order = normalize_allowed(allowed) or list(DEFAULT_ALLOWED)
    for gpu_id in order:
        if usable_gb(gpu_id) >= need_gb:
            return gpu_id
    return ""


def catalog_payload() -> list[dict]:
    return [entry.as_dict() for entry in CATALOG]
