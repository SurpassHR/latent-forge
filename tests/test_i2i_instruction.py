"""Pair-level instruction writing and i2i build integration."""

from __future__ import annotations

import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

import server as server_mod
from ldp import i2i
from ldp import i2i_instruction


def image_bytes(*, width=800, height=1000, bar=False, dot=False,
                background="white") -> bytes:
    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)
    if bar:
        draw.rectangle((180, 460, 620, 520), fill="black")
    if dot:
        draw.ellipse((360, 400, 560, 600), fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def setup_dataset(tmp_path):
    raw = tmp_path / "raw" / "pairs"
    i2i.create_i2i(raw, trigger="pair")
    i2i.import_side(raw, "start", [
        ("a.png", image_bytes(bar=True)),
        ("same.png", image_bytes(background=(245, 245, 245))),
        ("large.png", image_bytes(width=3200, height=1000, dot=True)),
    ])
    i2i.import_side(raw, "end", [
        ("b.png", image_bytes()),
        ("same.png", image_bytes(background=(245, 245, 245))),
        ("large.png", image_bytes(width=3200, height=1000)),
    ])
    for start, end in (("a.png", "b.png"), ("same.png", "same.png"),
                       ("large.png", "large.png")):
        i2i.add_pair(raw, start, end)
    i2i.finalize(raw)
    return raw


def test_instruction_dry_run_reports_diff_degenerate_and_long_pairs(tmp_path):
    raw = setup_dataset(tmp_path)
    captions_before = (raw / "end" / "captions.json").read_text() if (raw / "end" / "captions.json").exists() else None

    report = i2i_instruction.write_instructions(
        raw, analyze=True, dry_run=True, skip_degenerate=True,
    )

    assert report["analyzed"] == 3
    assert report["would_write"] == 2
    assert report["written"] == 0
    assert report["skipped_degenerate"] == ["same.png"]
    assert report["long_pairs"][0]["file"] == "large.png"
    assert report["pairs"][0]["censoring_type"] == "bar"
    statuses = {row["pair"]: row["status"] for row in report["pairs"]}
    assert statuses == {"0001": "would_write", "0002": "skipped", "0003": "would_write"}
    assert report["pairs"][0]["written"] is False
    assert report["pairs"][0]["would_write"] is True
    assert report["pairs"][1]["skip_reason"] == "degenerate"
    assert not (raw / "end" / "b.txt").exists()
    assert not (raw / "start" / "a.txt").exists()
    if captions_before is None:
        assert not (raw / "end" / "captions.json").exists()
    else:
        assert (raw / "end" / "captions.json").read_text() == captions_before


def test_instruction_writes_both_side_txt_idempotently_and_builds(tmp_path):
    raw = setup_dataset(tmp_path)
    marker = i2i.read_marker(raw)
    instruction = "Remove the censorship and restore the hidden detail."

    report = i2i_instruction.write_instructions(
        raw, analyze=True, skip_degenerate=True, template_pool=[instruction],
        keep_clause_prob=0, seed=7,
    )

    assert report["written"] == 2
    written_statuses = {row["pair"]: row["status"] for row in report["pairs"]}
    assert written_statuses == {"0001": "written", "0002": "skipped", "0003": "written"}
    assert all(row["written"] for row in report["pairs"] if row["pair"] != "0002")
    assert all(row["skip_reason"] for row in report["pairs"] if row["pair"] == "0002")
    assert (raw / "end" / "b.txt").read_text().strip() == instruction
    assert (raw / "start" / "a.txt").read_text().strip() == instruction
    assert not (raw / "end" / "same.txt").exists()
    prev_path = raw / "_i2i" / "instruction.prev.json"
    assert prev_path.is_file()
    prev_raw = prev_path.read_text(encoding="utf-8")
    assert prev_raw.endswith("\n")
    assert '\n "files": {' in prev_raw
    prev = json.loads(prev_raw)
    assert prev["files"]["end/b.txt"] is None
    assert not list(raw.rglob("*.part"))
    state = i2i.state(raw)
    assert state["sides"]["end"]["captioned"] == 2
    first_pair = next(pair for pair in state["pairs"] if pair["id"] == "0001")
    assert first_pair["instruction"] == instruction
    assert first_pair["start_instruction"] == instruction
    assert first_pair["end_instruction"] == instruction
    assert first_pair["end_captioned"] is True

    second = i2i_instruction.write_instructions(
        raw, analyze=True, skip_degenerate=True, template_pool=[instruction],
        keep_clause_prob=0, seed=7,
    )
    assert second["written"] == 0
    assert second["skipped"] == 2
    assert second["skipped_total"] == 3
    assert set(second["skipped_existing"]) == {"b.png", "large.png"}

    forced = i2i_instruction.write_instructions(
        raw, analyze=True, skip_degenerate=True, force=True,
        template_pool=[instruction], keep_clause_prob=0, seed=7,
    )
    assert forced["written"] == 2

    # Degenerate pairs are intentionally skipped; exclude the pair before
    # assembling the 33-pair training set (the same flow the agent uses).
    assert i2i.remove_pair(raw, "0002") is True
    out = tmp_path / "dataset"
    info = i2i.build_i2i(raw, out)
    assert info["instruction_mode"] is True
    assert (out / "0000.txt").read_text().strip() == instruction
    assert (out / "_control" / "0000.txt").read_text().strip() == instruction
    assert (out / "_control" / "0000.png").is_file()
    assert i2i.state(raw)["caption_mode"] == marker["caption_mode"]


def test_explicit_instructions_take_priority_and_validation_skips_bad_text(tmp_path):
    raw = setup_dataset(tmp_path)
    explicit = "Remove the black bar and reconstruct the hidden detail."

    report = i2i_instruction.write_instructions(
        raw, dry_run=True,
        instructions={"0001": explicit},
        template_pool=["Remove the censorship and restore the hidden detail."],
        keep_clause_prob=0,
    )
    pair = next(row for row in report["pairs"] if row["pair"] == "0001")
    assert pair["instruction"] == explicit
    assert report["template_usage"]["explicit"] == 1

    bad = i2i_instruction.write_instructions(
        raw, dry_run=True, banned_words=["nsfw"],
        instructions={"0001": "Remove the censor and make it NSFW."},
    )
    assert bad["written"] == 0
    assert any("banned word" in row["reason"] for row in bad["violations"])

    too_long = i2i_instruction.write_instructions(
        raw, dry_run=True, max_words=3,
        instructions={"0001": "Remove the censorship and restore the hidden detail."},
    )
    assert any("max_words" in row["reason"] for row in too_long["violations"])


def test_explicit_rejection_keeps_old_instruction_and_explains_the_row(tmp_path):
    raw = setup_dataset(tmp_path)
    old = "Remove the old censorship."
    (raw / "end" / "b.txt").write_text(old + "\n", encoding="utf-8")
    (raw / "start" / "a.txt").write_text(old + "\n", encoding="utf-8")
    requested = "Remove the censorship and restore the hidden detail."

    report = i2i_instruction.write_instructions(
        raw, dry_run=False, force=True, max_words=3,
        instructions={"0001": requested},
    )

    assert report["written"] == 0
    assert report["would_write"] == 0
    assert (raw / "end" / "b.txt").read_text(encoding="utf-8").strip() == old
    assert (raw / "start" / "a.txt").read_text(encoding="utf-8").strip() == old
    row = next(row for row in report["pairs"] if row["pair"] == "0001")
    assert row["status"] == "rejected"
    assert row["written"] is False
    assert row["would_write"] is False
    assert row["instruction"] == ""
    assert row["requested_instruction"] == requested
    assert row["effective_instruction"] == old
    assert "max_words" in row["rejection_reason"]
    assert row["rejection_reason"] == row["skip_reason"]
    assert row["reason"] == row["skip_reason"]

    assert all(row["status"] for row in report["pairs"])
    for row in report["pairs"]:
        if row["status"] in {"rejected", "skipped", "error"}:
            assert row["skip_reason"] or row["rejection_reason"]


def test_rejection_reason_is_identical_for_dry_run_and_write(tmp_path):
    raw = setup_dataset(tmp_path)
    old = "Remove the old censorship."
    (raw / "end" / "b.txt").write_text(old + "\n", encoding="utf-8")
    requested = "Remove the censorship and restore the hidden detail."
    kwargs = {
        "force": True, "max_words": 3, "instructions": {"0001": requested},
    }

    preview = i2i_instruction.write_instructions(raw, dry_run=True, **kwargs)
    written = i2i_instruction.write_instructions(raw, dry_run=False, **kwargs)
    preview_row = next(row for row in preview["pairs"] if row["pair"] == "0001")
    written_row = next(row for row in written["pairs"] if row["pair"] == "0001")

    assert preview_row["status"] == written_row["status"] == "rejected"
    assert preview_row["rejection_reason"] == written_row["rejection_reason"]
    assert preview_row["requested_instruction"] == written_row["requested_instruction"]
    assert preview_row["effective_instruction"] == written_row["effective_instruction"] == old
    assert (raw / "end" / "b.txt").read_text(encoding="utf-8").strip() == old


def test_write_oserror_is_reported_on_the_pair_row(tmp_path, monkeypatch):
    raw = setup_dataset(tmp_path)
    real_atomic_write = i2i_instruction._atomic_write

    def failing_write(path, text):
        if path.suffix == ".txt":
            raise OSError("disk full")
        return real_atomic_write(path, text)

    monkeypatch.setattr(i2i_instruction, "_atomic_write", failing_write)
    report = i2i_instruction.write_instructions(
        raw, force=True, preview_pairs=["0001"],
        template_pool=["Remove the censor."], keep_clause_prob=0,
    )
    row = report["pairs"][0]
    assert report["written"] == 0
    assert row["status"] == "error"
    assert row["written"] is False
    assert "write failed" in row["skip_reason"]
    assert row["skip_reason"] == row["reason"]


def test_preview_pairs_and_rollback(tmp_path):
    raw = setup_dataset(tmp_path)
    preview = i2i_instruction.write_instructions(
        raw, dry_run=True, preview_pairs=["0001"], analyze=True,
    )
    assert preview["total_pairs"] == 1
    assert len(preview["pairs"]) == 1

    written = i2i_instruction.write_instructions(
        raw, analyze=True, skip_degenerate=True,
        template_pool=["Remove the censorship and restore the detail."],
        keep_clause_prob=0,
    )
    assert written["written"] == 2
    rollback = i2i_instruction.rollback_instructions(raw)
    assert rollback["restored"] == 4
    assert not (raw / "end" / "b.txt").exists()
    assert not (raw / "start" / "a.txt").exists()
    assert not (raw / "_i2i" / "instruction.prev.json").exists()


def test_unknown_selector_is_reported_without_writing(tmp_path):
    raw = setup_dataset(tmp_path)
    report = i2i_instruction.write_instructions(
        raw, dry_run=True, instructions={"missing.png": "Remove the censor."},
    )
    assert report["ok"] is False
    assert report["errors"][0]["pair"] == "missing.png"
    assert not (raw / "end" / "b.txt").exists()


def test_instruction_api_is_synchronous_and_skips_the_job_queue(tmp_path, monkeypatch):
    raw = setup_dataset(tmp_path)
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    client = TestClient(server_mod.app)

    preview = client.post("/api/datasets/pairs/i2i/caption", json={
        "mode": "instruction", "dry_run": True, "analyze": True,
        "skip_degenerate": True, "seed": 11,
        "template_pool": ["Remove the censor and restore the detail."],
        "keep_clause_prob": 0,
    })
    assert preview.status_code == 200, preview.text
    assert preview.json()["job_id"] is None
    assert preview.json()["would_write"] == 2
    assert not server_mod.manager.jobs

    written = client.post("/api/datasets/pairs/i2i/caption", json={
        "mode": "instruction", "analyze": True, "skip_degenerate": True,
        "seed": 11, "template_pool": ["Remove the censor and restore the detail."],
        "keep_clause_prob": 0,
    })
    assert written.status_code == 200, written.text
    assert written.json()["written"] == 2
    assert (raw / "end" / "b.txt").read_text().strip() == (
        "Remove the censor and restore the detail.")

    rollback = client.post("/api/datasets/pairs/i2i/instruction/rollback")
    assert rollback.status_code == 200, rollback.text
    assert rollback.json()["restored"] == 4


def test_instruction_api_returns_rejection_reason_in_pair_row(tmp_path, monkeypatch):
    raw = setup_dataset(tmp_path)
    old = "Remove the old censorship."
    (raw / "end" / "b.txt").write_text(old + "\n", encoding="utf-8")
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    client = TestClient(server_mod.app)

    response = client.post("/api/datasets/pairs/i2i/caption", json={
        "mode": "instruction", "dry_run": False, "force": True, "max_words": 3,
        "instructions": {
            "0001": "Remove the censorship and restore the hidden detail.",
        },
    })
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["written"] == 0
    row = next(row for row in payload["pairs"] if row["pair"] == "0001")
    assert row["status"] == "rejected"
    assert "max_words" in row["rejection_reason"]
    assert row["requested_instruction"] == (
        "Remove the censorship and restore the hidden detail.")
    assert row["effective_instruction"] == old
    assert (raw / "end" / "b.txt").read_text(encoding="utf-8").strip() == old
