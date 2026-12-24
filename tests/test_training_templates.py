"""Training template CRUD API tests."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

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


def test_training_templates_crud_and_persistence(client):
    tc, data_root = client

    initial = tc.get("/api/training/templates")
    assert initial.status_code == 200
    assert initial.json() == {"templates": []}

    payload = {
        "name": "Krea2 人物 20e",
        "description": "r16 + 1.0MP 默认配方",
        "family": "krea2",
        "trainMode": "t2i",
        "rank": 16,
        "epochs": 20,
        "megapixels": "1.0",
        "serverId": "srv-modal-l40s",
        "loraBase": "subject_style",
        "loraVersion": "v1",
        "preset": "standard",
        "overrides": {
            "LEARNING_RATE": 0.0001,
            "ADAPTIVE_LR": False,
            "BATCH_SIZE": 2,
            "bad key": 1,
            "nested": {"x": 1},
        },
        "sampleAtFirst": True,
        "shutdownAfterTrain": True,
        "sampleMaxOutputs": 4,
        "sampleEveryNEpochs": 5,
    }
    created = tc.post("/api/training/templates", json=payload)
    assert created.status_code == 200
    template = created.json()
    tid = template["id"]
    assert tid.startswith("tt_")
    assert template["name"] == payload["name"]
    assert template["family"] == "krea2"
    assert template["rank"] == 16
    assert template["epochs"] == 20
    assert template["sampleAtFirst"] is True
    assert template["shutdownAfterTrain"] is True
    assert template["overrides"] == {
        "LEARNING_RATE": 0.0001,
        "ADAPTIVE_LR": False,
        "BATCH_SIZE": 2,
    }
    assert template["createdAt"] > 0
    assert template["updatedAt"] >= template["createdAt"]

    listed = tc.get("/api/training/templates").json()["templates"]
    assert [item["id"] for item in listed] == [tid]

    patched = tc.patch(
        f"/api/training/templates/{tid}",
        json={"name": "Krea2 人物 24e", "rank": 32, "epochs": 24},
    )
    assert patched.status_code == 200
    updated = patched.json()
    assert updated["id"] == tid
    assert updated["name"] == "Krea2 人物 24e"
    assert updated["rank"] == 32
    assert updated["epochs"] == 24
    assert updated["createdAt"] == template["createdAt"]
    assert updated["overrides"] == template["overrides"]

    persisted_path = data_root / "training_templates.json"
    assert persisted_path.is_file()
    raw = json.loads(persisted_path.read_text(encoding="utf-8"))
    assert raw["schema"] == 1
    assert raw["templates"][0]["id"] == tid
    assert stat.S_IMODE(os.stat(persisted_path).st_mode) == 0o600

    deleted = tc.delete(f"/api/training/templates/{tid}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": tid}
    assert tc.get("/api/training/templates").json() == {"templates": []}
    assert tc.delete(f"/api/training/templates/{tid}").status_code == 404


def test_training_templates_validation(client):
    tc, _ = client

    blank = tc.post("/api/training/templates", json={"name": "   "})
    assert blank.status_code == 400
    assert "模板名称" in blank.json()["detail"]

    bad_mode = tc.post(
        "/api/training/templates",
        json={"name": "x", "trainMode": "invalid"},
    )
    assert bad_mode.status_code == 422

    clamped = tc.post(
        "/api/training/templates",
        json={"name": "边界", "rank": 999, "epochs": 0, "sampleMaxOutputs": 100},
    )
    assert clamped.status_code == 200
    body = clamped.json()
    assert body["rank"] == 128
    assert body["epochs"] == 1
    assert body["sampleMaxOutputs"] == 24

    missing = tc.patch(
        "/api/training/templates/tt_missing", json={"name": "不存在"}
    )
    assert missing.status_code == 404


def test_save_training_job_as_template(client):
    import io
    from PIL import Image

    tc, _data_root = client
    buf = io.BytesIO()
    Image.new("RGB", (120, 160), (80, 110, 150)).save(buf, format="PNG")
    up = tc.post(
        "/api/assets/upload",
        files=[("files", ("train.png", buf.getvalue(), "image/png"))],
    )
    assert up.status_code == 200
    asset_id = up.json()["assets"][0]["id"]
    col = tc.post(
        "/api/collections/from-selection",
        json={"name": "template_job_set", "assetIds": [asset_id]},
    ).json()["collection"]
    job_res = tc.post(
        "/api/training/jobs",
        json={
            "datasetId": col["id"],
            "trainMode": "t2i",
            "family": "moss_image",
            "loraName": "my_style_v2",
            "targetLora": "my_style",
            "serverId": "srv-fizgig-local",
            "rank": 16,
            "epochs": 12,
            "megapixels": "1.05",
            "preset": "custom-preset",
            "overrides": {"LEARNING_RATE": 0.0001, "BATCH_SIZE": 2},
            "sampleAtFirst": True,
            "sampleMaxOutputs": 4,
            "sampleEveryNEpochs": 3,
            "shutdownAfterTrain": True,
        },
    )
    assert job_res.status_code == 200
    job = job_res.json()

    saved_res = tc.post(
        f"/api/training/jobs/{job['id']}/save-template",
        json={"name": "我的训练模板", "description": "来自当前任务"},
    )
    assert saved_res.status_code == 200
    tpl = saved_res.json()
    assert tpl["name"] == "我的训练模板"
    assert tpl["description"] == "来自当前任务"
    assert tpl["family"] == "moss_image"
    assert tpl["trainMode"] == "t2i"
    assert tpl["rank"] == 16
    assert tpl["epochs"] == 12
    assert tpl["megapixels"] == "1.05"
    assert tpl["serverId"] == "srv-fizgig-local"
    assert tpl["loraBase"] == "my_style"
    assert tpl["loraVersion"] == "v2"
    assert tpl["preset"] == "custom-preset"
    assert tpl["overrides"]["LEARNING_RATE"] == 0.0001
    assert tpl["overrides"]["BATCH_SIZE"] == 2
    assert tpl["sampleAtFirst"] is True
    assert tpl["sampleMaxOutputs"] == 4
    assert tpl["sampleEveryNEpochs"] == 3
    assert tpl["shutdownAfterTrain"] is True

    auto = tc.post(
        f"/api/training/jobs/{job['id']}/save-template",
        json={},
    )
    assert auto.status_code == 200
    auto_tpl = auto.json()
    assert "my_style_v2" in auto_tpl["name"]
    assert job["id"] in auto_tpl["description"]

    missing = tc.post("/api/training/jobs/tq_missing/save-template", json={})
    assert missing.status_code == 404
