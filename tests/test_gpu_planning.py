"""GPU sizing: catalogue, VRAM estimate, and the queue's preflight gate."""

import pytest

import server as server_mod
from ldp import gpu_catalog as catalog
from ldp import vram_estimate as estimate
from ldp.trainqueue import TrainingQueue


def test_catalogue_is_cheapest_first_and_has_no_t4():
    prices = [item.usd_per_hour for item in catalog.CATALOG]
    assert prices == sorted(prices)
    ids = {item.id for item in catalog.CATALOG}
    assert "T4" not in ids          # Turing has no bf16 hardware
    assert min(ids, key=lambda i: catalog.usd_per_hour(i)) == "L4"


def test_pick_takes_the_cheapest_card_that_fits():
    assert catalog.pick(12.0, catalog.DEFAULT_ALLOWED) == "L4"
    assert catalog.pick(44.0, catalog.DEFAULT_ALLOWED) == "L40S"
    assert catalog.pick(46.0, catalog.DEFAULT_ALLOWED) == ""      # nothing allowed fits
    assert catalog.pick(46.0, ("L4", "L40S", "A100-80GB")) == "A100-80GB"


def test_normalize_allowed_keeps_known_ids_in_price_order():
    assert catalog.normalize_allowed(["A100-40GB", "L4", "T4"]) == ["L4", "A100-40GB"]
    assert catalog.normalize_allowed([]) == []


def test_estimate_uses_the_measured_family_figures():
    assert estimate.estimate("moss_image", "int8", 1.5) == pytest.approx(13.5, abs=0.1)
    assert estimate.estimate("moss_image", "bf16", 2.4) == pytest.approx(21.4, abs=0.1)
    assert estimate.estimate("nope", "int8", 1.0) is None


def test_precision_label_maps_to_the_trainer_keys():
    assert estimate.precision_of({"overrides": {"FAMILY_PRECISION": "INT8 (8-bit, fastest)"}}) == "int8"
    assert estimate.precision_of({"overrides": {"FAMILY_PRECISION": "4-bit NF4 (smallest)"}}) == "nf4"
    assert estimate.precision_of({"overrides": {"FAMILY_PRECISION": "bf16"}}) == "bf16"
    assert estimate.precision_of({"overrides": {"FAMILY_PRECISION": "bf16 (full precision)"}}) == "bf16"
    assert estimate.precision_of({"overrides": {"FAMILY_PRECISION": "nf4"}}) == "nf4"
    assert estimate.precision_of({"overrides": {"FAMILY_PRECISION": "auto"}}) == "int8"
    assert estimate.precision_of({}) == "int8"


def test_plan_for_job_reports_unknown_families():
    plan = estimate.plan_for_job({"family": "qwen_image21", "megapixels": "1.5"})
    assert plan["known"] is False and plan["need_gb"] is None


class FakeClient:
    def run(self):
        return {"state": "idle"}


def make_queue(tmp_path, preflight):
    return TrainingQueue(
        lambda: tmp_path / "queue.sqlite3",
        client_factory=lambda: FakeClient(),
        dataset_check=lambda name: True,
        upload_dataset=lambda name: {},
        preflight=preflight,
        autostart=False,
    )


def job():
    return {"id": "tq_1", "name": "demo", "status": "queued", "strategy": "formal",
            "epochs": 1, "megapixels": "1.5", "family": "moss_image",
            "created": 1.0, "lora_name": "demo"}


def test_queue_keeps_the_job_parked_when_preflight_says_no(tmp_path):
    queue = make_queue(tmp_path, lambda job: (False, "允许的 GPU 都装不下"))
    row = job()
    queue._jobs.append(row)

    queue._start_locked(row)

    assert row["status"] == "queued"
    assert "装不下" in row["error"]
    assert row["waiting_for_runtime"] is True


def test_queue_starts_when_preflight_passes(tmp_path):
    calls = []

    def preflight(row):
        calls.append(row["id"])
        return True, ""

    queue = make_queue(tmp_path, preflight)
    row = job()
    queue._jobs.append(row)
    # stop right after the gate: no Fizgig calls beyond run() are stubbed
    queue._upload_dataset = lambda name: (_ for _ in ()).throw(RuntimeError("stub"))

    queue._start_locked(row)

    assert calls == ["tq_1"]


def _modal_config(**extra):
    return {
        "configured": True, "gpu": "L40S", "auto_gpu": True,
        "allowed_gpus": ["L4", "A10G", "L40S"], **extra,
    }


def test_preflight_switches_to_the_cheapest_fitting_card(monkeypatch):
    switched = []
    monkeypatch.setattr(server_mod.modal_runtime, "launch_config", _modal_config)
    monkeypatch.setattr(server_mod.modal_runtime, "fizgig_url",
                        lambda: "https://x--modal-fizgig.modal.run")
    monkeypatch.setattr(server_mod.modal_runtime, "ensure_gpu",
                        lambda gpu, **kw: switched.append(gpu) or (True, "已开始切换 L4"))
    monkeypatch.setattr(server_mod.modal_runtime, "status",
                        lambda: {"phase": "ready"})

    row = job()
    ok, detail = server_mod._training_preflight(row)

    assert ok and not detail
    assert switched == ["L4"]
    assert row["resource_plan"]["gpu"] == "L4"
    assert row["resource_plan"]["switched_from"] == "L40S"


def test_preflight_reports_when_nothing_fits(monkeypatch):
    monkeypatch.setattr(server_mod.modal_runtime, "launch_config",
                        lambda: _modal_config(gpu="L4", allowed_gpus=["L4"]))
    monkeypatch.setattr(server_mod.modal_runtime, "fizgig_url",
                        lambda: "https://x--modal-fizgig.modal.run")
    monkeypatch.setattr(server_mod.modal_runtime, "ensure_gpu",
                        lambda gpu, **kw: pytest.fail("must not redeploy"))

    row = job()
    row["megapixels"] = "9.0"
    ok, detail = server_mod._training_preflight(row)

    assert ok is False
    assert "装不下" in detail


def test_preflight_skips_a_non_modal_fizgig(monkeypatch):
    monkeypatch.setattr(server_mod.modal_runtime, "launch_config", _modal_config)
    monkeypatch.setattr(server_mod.modal_runtime, "fizgig_url",
                        lambda: "http://127.0.0.1:18081")
    monkeypatch.setattr(server_mod.modal_runtime, "ensure_gpu",
                        lambda gpu, **kw: pytest.fail("must not redeploy"))

    row = job()
    ok, _ = server_mod._training_preflight(row)
    assert ok is True
    assert "不是 Modal" in row["resource_plan"]["reason"]


def test_a_fallback_chain_is_not_a_strict_match(monkeypatch):
    """L4->A10G almost always lands on A10G (Modal never waits for L4), so a
    chain must be replaced by the strict card the job actually needs."""
    switched = []
    monkeypatch.setattr(server_mod.modal_runtime, "launch_config",
                        lambda: _modal_config(gpu="L4->A10G"))
    monkeypatch.setattr(server_mod.modal_runtime, "fizgig_url",
                        lambda: "https://x--modal-fizgig.modal.run")
    monkeypatch.setattr(server_mod.modal_runtime, "ensure_gpu",
                        lambda gpu, **kw: switched.append(gpu) or (True, "已开始切换 L4"))
    monkeypatch.setattr(server_mod.modal_runtime, "status",
                        lambda: {"phase": "ready"})

    row = job()
    ok, _ = server_mod._training_preflight(row)

    assert ok is True
    assert switched == ["L4"]
    assert row["resource_plan"]["gpu"] == "L4"
    assert row["resource_plan"]["switched_from"] == "L4->A10G"


def test_device_matching_tolerates_modal_naming():
    from ldp.modal_runtime import _device_matches, _gpu_spec

    assert _gpu_spec("l4 -> a10g") == "L4 -> A10G"
    assert _device_matches("L4", "NVIDIA L4")
    assert _device_matches("A10G", "NVIDIA A10")      # AWS calls it A10
    assert not _device_matches("L4", "NVIDIA A10G")
    assert _device_matches("L4", "")                  # unknown never forces a swap


def test_preflight_parks_while_the_container_starts(monkeypatch):
    monkeypatch.setattr(server_mod.modal_runtime, "launch_config", _modal_config)
    monkeypatch.setattr(server_mod.modal_runtime, "fizgig_url",
                        lambda: "https://x--modal-fizgig.modal.run")
    monkeypatch.setattr(server_mod.modal_runtime, "ensure_gpu",
                        lambda gpu, **kw: (True, "已开始切换到 L4"))
    monkeypatch.setattr(server_mod.modal_runtime, "status",
                        lambda: {"phase": "starting_fizgig"})

    row = job()
    ok, detail = server_mod._training_preflight(row)

    assert ok is False
    assert "继续排队" in detail
