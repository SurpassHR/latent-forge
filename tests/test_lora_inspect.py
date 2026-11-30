"""lora_inspect reads the safetensors header, so these fixtures are header-only."""

import json
import struct

from pathlib import Path

import pytest

from ldp.lora_inspect import inspect_lora, report


def write_lora(path: Path, tensors: dict, metadata: dict | None = None):
    header = {name: {"dtype": "BF16", "shape": shape,
                     "data_offsets": [0, 0]}
              for name, shape in tensors.items()}
    if metadata:
        header["__metadata__"] = {k: str(v) for k, v in metadata.items()}
    raw = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(raw)) + raw)
    return path


def fizgig_metadata():
    return {
        "ss_network_dim": 16,
        "ss_network_alpha": 16.0,
        "ss_learning_rate": 5e-05,
        "ss_optimizer": "muon",
        "ss_lr_scheduler": "constant",
        "ss_lr_warmup_steps": 77,
        "ss_epoch": 18,
        "ss_steps": 2304,
        "ss_batch_size_per_device": 1,
        "ss_seed": 42,
        "ss_resolution": "(992, 992)",
        "ss_base_precision": "nf4",
        "ss_num_train_images": 128,
        "ss_sd_model_name": "moss_image_base_bf16.safetensors",
    }


def moss_tensors(layers=2, rank=16):
    out = {}
    for i in range(layers):
        for tail in ("proj_q", "proj_k", "proj_v", "proj_o",
                     "proj_ffn_up_gate", "proj_ffn_down"):
            base = f"lora_unet_layers_{i}_{tail}"
            out[f"{base}.lora_down.weight"] = [rank, 4096]
            out[f"{base}.lora_up.weight"] = [4096, rank]
    return out


def test_reads_training_metadata_and_module_coverage(tmp_path):
    path = write_lora(tmp_path / "a.safetensors", moss_tensors(),
                      fizgig_metadata())
    info = inspect_lora(path)

    assert info["format"] == "lora"
    assert info["rank"] == 16
    assert info["alpha"] == 16.0
    assert info["layers"] == 2
    assert info["module_types"] == {
        "proj_ffn_down": 2, "proj_ffn_up_gate": 2, "proj_k": 2,
        "proj_o": 2, "proj_q": 2, "proj_v": 2,
    }
    assert info["training"]["learning_rate"] == 5e-05
    assert info["training"]["optimizer"] == "muon"
    assert info["training"]["steps"] == 2304
    assert info["has_training_metadata"] is True


def test_stripped_metadata_still_yields_structure(tmp_path):
    path = write_lora(tmp_path / "b.safetensors", moss_tensors(layers=3))
    info = inspect_lora(path)

    assert info["rank"] == 16
    assert info["layers"] == 3
    assert info["has_training_metadata"] is False
    assert "无法从权重反推" in report(info)


def test_report_mentions_the_key_numbers(tmp_path):
    path = write_lora(tmp_path / "c.safetensors", moss_tensors(),
                      fizgig_metadata())
    text = report(inspect_lora(path))

    assert "rank 16 / alpha 16.0" in text
    assert "学习率: 5e-05" in text
    assert "18 epochs · 2304 steps" in text
    assert "128 张" in text


def test_lokr_and_dora_are_named_by_their_tensors(tmp_path):
    lokr = write_lora(tmp_path / "d.safetensors", {
        "lora_unet_layers_0_proj_q.lokr_w1": [64, 64],
        "lora_unet_layers_0_proj_q.lokr_w2": [64, 64],
    })
    assert inspect_lora(lokr)["format"] == "lokr"

    dora = write_lora(tmp_path / "e.safetensors", {
        "lora_unet_layers_0_proj_q.lora_down.weight": [8, 64],
        "lora_unet_layers_0_proj_q.lora_up.weight": [64, 8],
        "lora_unet_layers_0_proj_q.dora_scale": [64],
    })
    assert inspect_lora(dora)["format"] == "dora"


def test_rejects_files_that_are_not_safetensors(tmp_path):
    bad = tmp_path / "x.safetensors"
    bad.write_bytes(b"nope")
    with pytest.raises(ValueError):
        inspect_lora(bad)
