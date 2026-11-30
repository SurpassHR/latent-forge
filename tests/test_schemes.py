"""Dataset schemes drive captions, trigger policy, preflight and API config."""

import json

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import server as server_mod
from ldp import schemes
from ldp.build import build_dataset
from ldp.presets import resolve as resolve_preset
from ldp.trainpack import preflight


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def test_catalog_has_the_four_training_semantics():
    assert list(schemes.SCHEMES) == [
        "anime_character", "real_person", "style", "scenery",
    ]
    assert schemes.resolve("anime").id == "anime_character"
    assert schemes.resolve("landscape").id == "scenery"
    assert schemes.uses_trigger("style") is False
    assert schemes.uses_trigger("") is True  # legacy datasets keep old behaviour


def test_character_and_style_use_different_caption_prompts():
    anime = schemes.caption_prompt_for("anime_character", "long")
    style = schemes.caption_prompt_for("style", "long")
    assert "character's identity" in anime
    assert "STYLE LoRA" in style
    assert "never describe" in style.lower()
    assert schemes.caption_prompt_for("", "long") == ""


def test_steps_follow_scheme_and_are_clamped():
    assert schemes.recommended_steps("anime_character", 25)["steps"] == 3000
    assert schemes.recommended_steps("style", 10)["steps"] == 1500
    assert schemes.recommended_steps("style", 100)["steps"] == 3000
    assert schemes.recommended_steps("scenery", 40)["steps"] == 3000


def test_style_build_does_not_write_a_trigger(tmp_path: Path):
    raw = tmp_path / "raw"
    raw.mkdir()
    Image.new("RGB", (64, 64), (20, 40, 60)).save(raw / "a.png")
    (raw / "captions.json").write_text(json.dumps({
        "a.png": {"caption": "a person reading in a cafe"},
    }))

    out = tmp_path / "dataset"
    build_dataset(raw, out, trigger="my_style", scheme="style")

    assert (out / "0000.txt").read_text().strip() == "a person reading in a cafe"
    info = json.loads((out / "dataset_info.json").read_text())
    assert info["scheme"] == "style"
    assert info["trigger"] == "my_style"  # kept for the UI, not written into captions


def test_character_build_keeps_trigger_and_records_scheme(tmp_path: Path):
    raw = tmp_path / "raw"
    raw.mkdir()
    Image.new("RGB", (64, 64), (20, 40, 60)).save(raw / "a.png")
    (raw / "captions.json").write_text(json.dumps({
        "a.png": {"caption": "sitting by a window"},
    }))

    out = tmp_path / "dataset"
    build_dataset(raw, out, trigger="hero", scheme="anime_character")

    assert (out / "0000.txt").read_text().strip() == "hero, sitting by a window"
    assert json.loads((out / "dataset_info.json").read_text())["scheme"] == "anime_character"


def test_preflight_flags_identity_leaks_and_recommends_steps(tmp_path: Path):
    ds = tmp_path / "dataset"
    ds.mkdir()
    Image.new("RGB", (512, 512), (20, 40, 60)).save(ds / "0000.png")
    (ds / "0000.txt").write_text("hero, long blonde hair and blue eyes, cafe\n")
    (ds / "dataset_info.json").write_text(json.dumps({
        "scheme": "anime_character", "trigger": "hero",
    }))

    report = preflight(ds, resolve_preset("sdxl"), trigger="hero")

    assert report["scheme"]["id"] == "anime_character"
    assert report["scheme"]["steps_plan"]["steps"] == 1500
    assert report["caption_leak"]["identity"]
    assert any("固定外貌" in warning for warning in report["warnings"])


def test_chinese_identity_terms_are_detected_inside_a_sentence():
    assert schemes.identity_leaks("黑色头发和蓝眼睛，站在窗边") == ["头发", "眼睛"]
    assert schemes.style_leaks("这是一张水彩插画") == ["插画", "水彩"]


def test_style_preflight_flags_medium_words(tmp_path: Path):
    ds = tmp_path / "dataset"
    ds.mkdir()
    Image.new("RGB", (512, 512), (20, 40, 60)).save(ds / "0000.png")
    (ds / "0000.txt").write_text("a watercolor painting of a cafe\n")
    (ds / "dataset_info.json").write_text(json.dumps({"scheme": "style"}))

    report = preflight(ds, resolve_preset("sdxl"), trigger="")

    assert report["caption_leak"]["style"]
    assert any("style caption" in warning for warning in report["warnings"])


def test_style_caption_cleanup_removes_medium_and_ui_text():
    caption = (
        "Digital illustration of an anime-style woman with red hair sitting in a chair. "
        "She wears a white off-shoulder top and black shorts. "
        "A red webcam indicator is in the top right corner. "
        "The bottom has a live stream interface with icons and Korean text."
    )
    cleaned = schemes.clean_style_caption(caption)
    assert cleaned.startswith("A woman with red hair sitting in a chair.")
    assert "anime-style" not in cleaned
    assert "illustration" not in cleaned.lower()
    assert "webcam" not in cleaned.lower()
    assert "interface" not in cleaned.lower()
    assert "white off-shoulder top" in cleaned


def test_style_caption_cleanup_handles_joycaption_lead_ins():
    """JoyCaption never says exactly "Digital illustration of"; these are the
    real openers it produced on a 128-image style set."""
    cases = {
        "This is a digital anime-style illustration of a young woman with pink hair, "
        "tied with a red bow. She smiles.":
            "A young woman with pink hair, tied with a red bow. She smiles.",
        "This digital anime-style drawing features a cat-girl with long pink hair.":
            "A cat-girl with long pink hair.",
        "Digital anime-style drawing of a blue-haired girl in a white dress.":
            "A blue-haired girl in a white dress.",
        "This is a digitally created anime-style image of a woman with pale skin.":
            "A woman with pale skin.",
        "This is a digital illustration in an anime style featuring a woman on a bed.":
            "A woman on a bed.",
        "The image is a CGI-rendered image depicting a stylized character in a hall.":
            "A stylized character in a hall.",
    }
    for caption, expected in cases.items():
        assert schemes.clean_style_caption(caption) == expected


def test_style_caption_cleanup_drops_trailing_art_commentary():
    caption = (
        "A young woman with long black hair sits on a bed. "
        "The overall style is clean and vibrant, typical of modern digital anime art."
    )
    cleaned = schemes.clean_style_caption(caption)
    assert cleaned == "A young woman with long black hair sits on a bed."
    assert schemes.style_leaks(cleaned) == []


def test_style_caption_cleanup_drops_medium_only_sentences():
    caption = ("This is a digital drawing in an anime style. "
               "The image depicts a nude woman standing in a bright restroom.")
    assert schemes.clean_style_caption(caption) == \
        "A nude woman standing in a bright restroom."

    shading = ("A woman sits on a bed. The drawing uses soft shading and a "
               "limited color palette, emphasizing her eyes.")
    assert schemes.clean_style_caption(shading) == "A woman sits on a bed."


def test_http_create_and_change_scheme(client):
    created = client.post("/api/datasets", json={
        "name": "hero_set", "type": "t2i", "trigger": "hero",
        "scheme": "anime_character",
    })
    assert created.status_code == 200, created.text
    assert created.json()["scheme"] == "anime_character"

    changed = client.patch("/api/datasets/hero_set/config", json={
        "name": "hero_set", "trigger": "hero", "scheme": "style",
    })
    assert changed.status_code == 200, changed.text
    assert changed.json()["scheme"] == "style"
    assert changed.json()["scheme_changed"] is True
    assert changed.json()["recaption_required"] is True

    detail = client.get("/api/datasets/hero_set").json()
    assert detail["scheme"] == "style"


def test_http_rejects_unknown_scheme(client):
    response = client.post("/api/datasets", json={
        "name": "bad_set", "type": "t2i", "scheme": "not-a-scheme",
    })
    assert response.status_code == 400


def test_style_caption_stats_report_place_and_view_coverage():
    captions = [
        "A woman sits on a bed. Facing the viewer.",
        "A woman stands in a room.",
        "A woman with long hair. Seen from behind.",
        "A woman.",
    ]
    stats = schemes.style_caption_stats(captions)
    assert stats["total"] == 4
    assert stats["with_place"] == 0.5
    assert stats["with_view"] == 0.5
    assert stats["over_70_words"] == 0


def test_short_style_caption_keeps_a_dropped_place_sentence():
    caption = (
        "A woman with long black hair sits cross-legged. She has fair skin and a "
        "slight smile. She wears a white t-shirt. Her arms are relaxed. The "
        "background is a bright room with a window."
    )
    out = schemes.short_style_caption(caption)
    assert "room" in out.lower() or "window" in out.lower()


def test_short_style_caption_uses_the_background_fallback():
    out = schemes.short_style_caption("A woman with long hair smiles.", 
                                      background="plain white background")
    assert out.endswith("plain white background.")
