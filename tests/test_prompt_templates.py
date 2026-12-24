"""Prompt template CRUD and example image API tests."""

from __future__ import annotations

import io
import json
import os
import stat
from pathlib import Path

from PIL import Image
from fastapi.testclient import TestClient
import pytest

from backend import db
from backend.main import app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_root = tmp_path / "workspace_data"
    monkeypatch.setenv("LATENT_FORGE_DATA_DIR", str(data_root))
    db._INITIALIZED_PATH = None
    with TestClient(app) as tc:
        yield tc, data_root
    db._INITIALIZED_PATH = None


def _png_bytes(size=(120, 160), color=(80, 110, 150)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def test_prompt_templates_crud(client):
    tc, data_root = client

    initial = tc.get("/api/prompt-templates")
    assert initial.status_code == 200
    assert initial.json() == {"templates": []}

    created = tc.post(
        "/api/prompt-templates",
        json={
            "name": "人物特写",
            "description": "适合人像 LoRA 采样",
            "prompt": "close-up portrait, soft rim light, 85mm lens",
            "model": "Flux.1 Dev",
        },
    )
    assert created.status_code == 200
    template = created.json()
    tid = template["id"]
    assert tid.startswith("pt_")
    assert template["name"] == "人物特写"
    assert template["prompt"] == "close-up portrait, soft rim light, 85mm lens"
    assert template["model"] == "Flux.1 Dev"
    assert template["hasExampleImage"] is False
    assert template["exampleImageUrl"] == ""
    assert template["createdAt"] > 0

    listed = tc.get("/api/prompt-templates").json()["templates"]
    assert [item["id"] for item in listed] == [tid]

    patched = tc.patch(
        f"/api/prompt-templates/{tid}",
        json={"name": "人物特写 v2", "model": "Krea 2"},
    )
    assert patched.status_code == 200
    updated = patched.json()
    assert updated["name"] == "人物特写 v2"
    assert updated["model"] == "Krea 2"
    assert updated["prompt"] == template["prompt"]
    assert updated["createdAt"] == template["createdAt"]

    persisted_path = data_root / "prompt_templates.json"
    assert persisted_path.is_file()
    raw = json.loads(persisted_path.read_text(encoding="utf-8"))
    assert raw["schema"] == 1
    assert raw["templates"][0]["id"] == tid
    assert stat.S_IMODE(os.stat(persisted_path).st_mode) == 0o600

    deleted = tc.delete(f"/api/prompt-templates/{tid}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": tid}
    assert tc.get("/api/prompt-templates").json() == {"templates": []}
    assert tc.delete(f"/api/prompt-templates/{tid}").status_code == 404


def test_prompt_template_validation(client):
    tc, _ = client

    blank_name = tc.post("/api/prompt-templates", json={"name": "  ", "prompt": "x"})
    assert blank_name.status_code == 400
    assert "模板名称" in blank_name.json()["detail"]

    blank_prompt = tc.post("/api/prompt-templates", json={"name": "x", "prompt": "   "})
    assert blank_prompt.status_code == 400
    assert "提示词" in blank_prompt.json()["detail"]

    missing_prompt = tc.post("/api/prompt-templates", json={"name": "x"})
    assert missing_prompt.status_code == 422

    missing = tc.patch("/api/prompt-templates/pt_missing", json={"name": "不存在"})
    assert missing.status_code == 404


def test_prompt_template_example_image_lifecycle(client):
    tc, data_root = client

    created = tc.post(
        "/api/prompt-templates",
        json={"name": "风景", "prompt": "misty mountain lake at sunrise", "model": "SDXL 1.0"},
    ).json()
    tid = created["id"]

    bad = tc.post(
        f"/api/prompt-templates/{tid}/image",
        files=[("image", ("note.txt", b"not an image", "text/plain"))],
    )
    assert bad.status_code == 400

    uploaded = tc.post(
        f"/api/prompt-templates/{tid}/image",
        files=[("image", ("example.png", _png_bytes(), "image/png"))],
    )
    assert uploaded.status_code == 200
    with_image = uploaded.json()
    assert with_image["hasExampleImage"] is True
    assert with_image["exampleImageUrl"].startswith(f"/api/prompt-templates/{tid}/image?v=")
    assert with_image["updatedAt"] >= created["updatedAt"]

    image_path = data_root / "prompt_template_assets" / f"{tid}.png"
    assert image_path.is_file()
    assert stat.S_IMODE(os.stat(image_path).st_mode) == 0o600

    served = tc.get(f"/api/prompt-templates/{tid}/image")
    assert served.status_code == 200
    assert served.headers["content-type"].startswith("image/png")
    assert served.content == _png_bytes()

    # Replacing with a JPEG must drop the old PNG file.
    buf = io.BytesIO()
    Image.new("RGB", (100, 100), (20, 30, 40)).save(buf, format="JPEG")
    replaced = tc.post(
        f"/api/prompt-templates/{tid}/image",
        files=[("image", ("example.jpg", buf.getvalue(), "image/jpeg"))],
    )
    assert replaced.status_code == 200
    assert (data_root / "prompt_template_assets" / f"{tid}.jpg").is_file()
    assert not image_path.exists()

    # Patching metadata keeps the example image.
    patched = tc.patch(f"/api/prompt-templates/{tid}", json={"description": "更新"}).json()
    assert patched["hasExampleImage"] is True

    cleared = tc.delete(f"/api/prompt-templates/{tid}/image")
    assert cleared.status_code == 200
    assert cleared.json()["hasExampleImage"] is False
    assert cleared.json()["exampleImageUrl"] == ""
    assert tc.get(f"/api/prompt-templates/{tid}/image").status_code == 404
    assert not (data_root / "prompt_template_assets" / f"{tid}.jpg").exists()

    # Upload again then delete the template: the image file must be removed too.
    tc.post(
        f"/api/prompt-templates/{tid}/image",
        files=[("image", ("example.png", _png_bytes(), "image/png"))],
    )
    assert tc.delete(f"/api/prompt-templates/{tid}").status_code == 200
    assert not (data_root / "prompt_template_assets" / f"{tid}.png").exists()
