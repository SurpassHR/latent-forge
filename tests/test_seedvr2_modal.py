"""Static guards for the dedicated SeedVR2 Modal worker."""

from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "modal" / "seedvr2" / "app.py"
README_PATH = ROOT / "modal" / "seedvr2" / "README.md"
DOC_PATH = ROOT / "docs" / "seedvr2-modal.md"


def _source() -> str:
    return APP_PATH.read_text(encoding="utf-8")


def _literal_constants() -> dict[str, object]:
    tree = ast.parse(_source())
    constants: dict[str, object] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            try:
                constants[node.targets[0].id] = ast.literal_eval(node.value)
            except (ValueError, TypeError):
                continue
    return constants


def test_worker_pins_official_cuda13_pytorch_stack():
    constants = _literal_constants()
    assert constants["TORCH_VERSION"] == "2.14.1"
    assert constants["TORCHVISION_VERSION"] == "0.29.1"
    assert constants["CUDA_WHEEL_TAG"] == "cu130"
    assert constants["CUDA_WHEEL_INDEX"] == "https://download.pytorch.org/whl/cu130"

    source = _source()
    assert 'f"torch=={TORCH_VERSION}+{CUDA_WHEEL_TAG}"' in source
    assert 'f"torchvision=={TORCHVISION_VERSION}+{CUDA_WHEEL_TAG}"' in source
    assert "index_url=CUDA_WHEEL_INDEX" in source


def test_worker_blocks_requirement_files_from_replacing_torch():
    source = _source()
    assert "torch=={TORCH_VERSION}+{CUDA_WHEEL_TAG}" in source
    assert "torchvision=={TORCHVISION_VERSION}+{CUDA_WHEEL_TAG}" in source
    assert source.count("--constraint {CONSTRAINTS_PATH}") == 2
    assert "-r requirements.txt" in source
    assert "-r custom_nodes/seedvr2_videoupscaler/requirements.txt" in source

    assert "assert torch.__version__ ==" in source
    assert "assert torchvision.__version__ ==" in source
    assert "torch.version.cuda.startswith('13.')" in source


def test_worker_uses_modern_gpu_fallbacks_and_keeps_identity():
    constants = _literal_constants()
    assert constants["APP_NAME"] == "lora-seedvr2"
    assert constants["COMFY_DIR"] == "/opt/ComfyUI"
    assert constants["MODEL_DIR"] == "/models/SEEDVR2"
    assert constants["GPU_FALLBACKS"] == ["L4", "A10G"]

    source = _source()
    assert "modal.Volume.from_name(\"lora-seedvr2-models\", create_if_missing=True)" in source
    assert "@app.cls(gpu=GPU_FALLBACKS, max_containers=1, scaledown_window=300," in source
    assert "startup_timeout=900" in source
    assert '"T4"' not in source
    assert "cu126" not in source

    assert "SeedVR2 runtime:" in source
    assert "torch.cuda.get_device_capability(0)" in source
    assert "torch.cuda.get_device_name(0)" in source
    assert "torch.version.cuda" in source


def test_docs_describe_cuda13_24gb_profile_and_costs():
    readme = README_PATH.read_text(encoding="utf-8")
    doc = DOC_PATH.read_text(encoding="utf-8")

    for text in (readme, doc):
        assert "L4" in text
        assert "A10G" in text
        assert "24GB" in text
        assert "cu130" in text
        assert "torch==2.14.1+cu130" in text
        for stale in ("T4", "cu126", "torch==2.7", "16GB"):
            assert stale not in text

    assert "cold start" in readme.lower()
    assert "$0.74" in readme
    assert "OOM" in readme
    assert "冷启动" in doc
    assert "GPU 费用" in doc
    assert "SeedVR2 runtime:" in doc
