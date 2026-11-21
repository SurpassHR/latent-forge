"""Krea 2 preset, per-image review labels, and the quota curator."""

import json

import pytest

from ldp import labels as labels_mod
from ldp import presets as preset_mod
from ldp.curate import DEFAULT_QUOTAS, curate, plan
from tests.test_filters import make_png


# --------------------------------------------------------------- helpers
def write_raw(raw, specs):
    """specs: list of (name, width, height, tags, episode)."""
    raw.mkdir(parents=True, exist_ok=True)
    with (raw / "meta.jsonl").open("a") as fh:
        for name, width, height, tags, episode in specs:
            (raw / name).write_bytes(make_png(size=(width, height)))
            row = {"post_id": f"frames:{name}", "file": name, "url": "",
                   "tags": list(tags), "rating": "", "md5": f"m_{name}",
                   "width": width, "height": height, "source": "frames"}
            if episode:
                row["episode"] = episode
            fh.write(json.dumps(row) + "\n")


def label_all(raw, framing, angle="front", background="scene", verdict="keep"):
    store = {}
    for p in sorted(raw.iterdir()):
        if p.suffix.lower() in {".jpg", ".png"}:
            store[p.name] = {"framing": framing, "angle": angle,
                             "background": background, "verdict": verdict}
    labels_mod.merge(raw, store)
    return raw


# --------------------------------------------------------------- presets
def test_krea2_preset_exists_and_matches_the_chosen_bucket_grid():
    p = preset_mod.resolve("krea2")
    assert p.id == "krea2"
    assert (p.resolution, p.bucket_min, p.bucket_max, p.bucket_steps) == (1024, 512, 2048, 64)
    assert p.upscale_short_edge == 1536
    assert "RAW" in p.label and "Turbo" in p.label


def test_krea2_1536_preset_uses_the_wider_bucket_grid():
    p = preset_mod.resolve("krea2-1536")
    assert p.id == "krea2-1536"
    assert (p.resolution, p.bucket_min, p.bucket_max, p.bucket_steps) == (1536, 768, 3072, 64)
    assert p.upscale_short_edge == 2048
    # the 1536 tier trains at 1536, so anything below it is worth upscaling
    assert preset_mod.upscale_decision(p, 1024, 1024)[0] is True
    assert preset_mod.upscale_decision(p, 1536, 1536)[0] is False
    assert preset_mod.resolve("krea-1536").id == "krea2-1536"


# ---------------------------------------------------------------- labels
def test_labels_merge_validates_and_reports_coverage(tmp_path):
    raw = tmp_path / "raw"
    write_raw(raw, [("a.jpg", 1200, 1600, (), 1), ("b.jpg", 1200, 1600, (), 2)])
    out = labels_mod.merge(raw, {
        "a.jpg": {"framing": "full_body", "angle": "front",
                  "background": "scene", "verdict": "keep"},
    })
    assert out["labeled"] == 1 and out["unlabeled"] == ["b.jpg"]
    assert out["coverage"]["framing"]["full_body"] == 1
    merged = labels_mod.merge(raw, {"b.jpg": {"framing": "close_up"}})
    assert merged["labels"]["a.jpg"]["framing"] == "full_body"  # untouched
    assert merged["labeled"] == 2
    assert json.loads((raw / "labels.json").read_text())["b.jpg"]["framing"] == "close_up"


def test_labels_reject_unknown_fields_and_values(tmp_path):
    raw = tmp_path / "raw"
    write_raw(raw, [("a.jpg", 1200, 1600, (), 1)])
    with pytest.raises(ValueError):
        labels_mod.merge(raw, {"a.jpg": {"framimg": "full_body"}})
    with pytest.raises(ValueError):
        labels_mod.merge(raw, {"a.jpg": {"framing": "wide_shot"}})
    with pytest.raises(ValueError):
        labels_mod.merge(raw, {"a.jpg": {"verdict": "maybe"}})


# ---------------------------------------------------------------- curate
def test_curate_honours_the_framing_quotas(tmp_path):
    raw = tmp_path / "raw"
    specs = ([("full%d.jpg" % i, 1080, 1920, (), 1) for i in range(8)]
             + [("upper%d.jpg" % i, 1080, 1920, (), 2) for i in range(8)]
             + [("close%d.jpg" % i, 1080, 1920, (), 3) for i in range(2)]
             + [("back%d.jpg" % i, 1080, 1920, (), 4) for i in range(2)])
    write_raw(raw, specs)
    prefix = {"full": "full_body", "upper": "upper_body",
              "close": "close_up", "back": "back"}
    for p in sorted(raw.iterdir()):
        if p.suffix != ".jpg":
            continue
        labels_mod.merge(raw, {p.name: {"framing": prefix[p.name.rstrip("0123456789.jpg")]}})
    report = curate(raw, target=8)
    assert report["selected"] and len(report["selected"]) == 8
    counts = report["counts"]["framing"]
    for bucket, n in counts.items():
        assert n <= report["quotas"]["framing"][bucket]
    # 35/35/20/10 of 8 rounds to 3/3/2/1: every cap is a ceiling, not a promise
    assert counts["close_up"] == 2
    assert counts["back"] == report["quotas"]["framing"]["back"]


def test_curate_rejects_small_extreme_and_labeled_reject(tmp_path):
    raw = tmp_path / "raw"
    write_raw(raw, [
        ("small.jpg", 400, 400, (), 1),
        ("wide.jpg", 4000, 900, (), 1),
        ("bad.jpg", 1080, 1920, (), 1),
        ("good.jpg", 1080, 1920, (), 1),
    ])
    labels_mod.merge(raw, {
        "bad.jpg": {"framing": "full_body", "verdict": "reject"},
        "good.jpg": {"framing": "full_body", "verdict": "keep"},
    })
    report = curate(raw, target=5)
    reasons = {r["file"]: r["reason"] for r in report["rejected"]}
    assert reasons["small.jpg"] == "too_small"
    assert reasons["wide.jpg"] == "aspect"
    assert reasons["bad.jpg"] == "labeled_reject"
    assert report["selected"] == ["good.jpg"]  # only the clean one survives
    assert (raw / "_rejected" / "bad.jpg").exists()
    assert (raw / "good.jpg").exists()  # unsure/keep items stay on disk


def test_curate_moves_only_rejects_and_is_idempotent(tmp_path):
    raw = tmp_path / "raw"
    write_raw(raw, [("a.jpg", 1080, 1920, (), 1), ("b.jpg", 1080, 1920, (), 2)])
    labels_mod.merge(raw, {
        "a.jpg": {"framing": "full_body", "verdict": "keep"},
        "b.jpg": {"framing": "full_body", "verdict": "reject"},
    })
    first = curate(raw, target=5)
    assert first["moved"] == ["b.jpg"]
    assert not (raw / "b.jpg").exists()
    assert (raw / "_rejected" / "b.jpg").exists()
    second = curate(raw, target=5)  # nothing left to reject: must not crash
    assert second["moved"] == []
    assert (raw / "curate_report.md").exists()
    assert (raw / "curate_report.json").exists()


def test_curate_honours_tag_filters_and_per_episode_cap(tmp_path):
    raw = tmp_path / "raw"
    write_raw(raw, [
        ("e1a.jpg", 1080, 1920, ("1girl", "hat"), 1),
        ("e1b.jpg", 1080, 1920, ("1girl",), 1),
        ("e1c.jpg", 1080, 1920, ("1girl",), 1),
        ("e2a.jpg", 1080, 1920, ("1girl",), 2),
    ])
    report = curate(raw, target=4, reject_tags=["hat"], max_per_episode=1,
                    quotas=DEFAULT_QUOTAS, require_tags=["1girl"], dry_run=True)
    assert all("hat" not in f for f in report["selected"])
    assert len([f for f in report["selected"] if f.startswith("e1")]) <= 1
    assert (raw / "e1a.jpg").exists()  # dry_run never moves files


def test_curate_reports_gaps_for_unmet_quota(tmp_path):
    raw = tmp_path / "raw"
    write_raw(raw, [("u%d.jpg" % i, 1080, 1920, (), 1) for i in range(3)])
    label_all(raw, "upper_body")
    report = curate(raw, target=10, dry_run=True)
    assert report["gaps"]["framing"]["full_body"] > 0
    assert "full_body" in report["report_md"]
