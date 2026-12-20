"""T2I pure-text validation prompts and legacy t2i_val compatibility."""

from __future__ import annotations

import io
import json
from pathlib import Path
import sqlite3
import time
import uuid

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend import db
from backend.main import app


def _png_bytes(width: int = 128, height: int = 128, color=(40, 90, 140)) -> bytes:
    im = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_root = tmp_path / "workspace_data"
    monkeypatch.setenv("LATENT_FORGE_DATA_DIR", str(data_root))
    db._INITIALIZED_PATH = None
    with TestClient(app) as tc:
        yield tc
    db._INITIALIZED_PATH = None


def _create_collection(client: TestClient, name: str, dataset_type: str) -> dict:
    resp = client.post(
        "/api/collections",
        json={"name": name, "datasetType": dataset_type},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _upload_image(
    client: TestClient,
    collection_id: str | None,
    name: str,
    color=(40, 90, 140),
) -> dict:
    data = {"collectionId": collection_id} if collection_id else {}
    resp = client.post(
        "/api/assets/upload",
        data=data,
        files=[("files", (name, _png_bytes(color=color), "image/png"))],
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["assets"][0]


def _seed_legacy_t2i_val(name: str = "legacy_t2i_val") -> str:
    col_id = f"col-legacy-{uuid.uuid4().hex[:10]}"
    now_ms = int(time.time() * 1000)
    with db.get_conn() as conn:
        conn.execute(
            "DROP TRIGGER IF EXISTS trg_collections_reject_legacy_t2i_val_insert"
        )
        conn.execute(
            "DROP TRIGGER IF EXISTS trg_collections_reject_legacy_t2i_val_update"
        )
        conn.execute(
            """
            INSERT INTO collections (
                id, name, parent_id, favorite, date_group, created_at, updated_at,
                trashed, expanded, dataset_type, trigger_word, scheme, caption_mode
            ) VALUES (?, ?, NULL, 0, '今天', ?, ?, 0, 1, 't2i_val', '', 'style', 'long')
            """,
            (col_id, name, now_ms, now_ms),
        )
    db.init_db(force=True)
    return col_id


def _enqueue(
    client: TestClient,
    dataset_id: str,
    *,
    train_mode: str = "t2i",
    sample_prompts: list[str] | None = None,
    val_collection_id: str | None = None,
) -> dict:
    payload: dict = {
        "datasetId": dataset_id,
        "trainMode": train_mode,
        "serverId": "srv-fizgig-local",
        "rank": 16,
        "epochs": 2,
        "lowResTestFirst": False,
        "samplePrompts": list(sample_prompts or []),
    }
    if val_collection_id:
        payload["valCollectionId"] = val_collection_id
    resp = client.post("/api/training/jobs", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_t2i_val_create_update_rejected_and_legacy_rows_are_readable(
    client: TestClient,
):
    create = client.post(
        "/api/collections",
        json={"name": "new_t2i_val", "datasetType": "t2i_val"},
    )
    assert create.status_code == 422

    normal = _create_collection(client, "plain_set", "normal")
    update = client.patch(
        f"/api/collections/{normal['id']}",
        json={"datasetType": "t2i_val"},
    )
    assert update.status_code == 422

    legacy_id = _seed_legacy_t2i_val()
    cols = client.get("/api/collections")
    assert cols.status_code == 200
    legacy = next(c for c in cols.json() if c["id"] == legacy_id)
    assert legacy["datasetType"] == "t2i_val"
    assert legacy["name"] == "legacy_t2i_val"

    workspace = client.get("/api/workspace")
    assert workspace.status_code == 200
    assert any(
        c["id"] == legacy_id and c["datasetType"] == "t2i_val"
        for c in workspace.json()["collections"]
    )

    now_ms = int(time.time() * 1000)
    with pytest.raises(sqlite3.IntegrityError):
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO collections (
                    id, name, parent_id, favorite, date_group, created_at, updated_at,
                    trashed, expanded, dataset_type, trigger_word, scheme, caption_mode
                ) VALUES (?, ?, NULL, 0, '今天', ?, ?, 0, 1, 't2i_val', '', 'style', 'long')
                """,
                ("col-new-legacy", "blocked_t2i_val", now_ms, now_ms),
            )

    with pytest.raises(sqlite3.IntegrityError):
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE collections SET dataset_type = 't2i_val' WHERE id = ?",
                (normal["id"],),
            )

    assert next(
        c for c in client.get("/api/collections").json() if c["id"] == normal["id"]
    )["datasetType"] == "normal"


def test_t2i_sample_prompts_enqueue_without_validation_images(client: TestClient):
    t2i = _create_collection(client, "portrait_t2i", "t2i")
    image = _upload_image(client, t2i["id"], "training.png")
    assert client.patch(
        f"/api/assets/{image['id']}", json={"caption": "training caption"}
    ).status_code == 200

    job = _enqueue(
        client,
        t2i["id"],
        sample_prompts=["plain portrait prompt", "rainy night street"],
    )
    assert job["samplePrompts"] == [
        "plain portrait prompt",
        "rainy night street",
    ]
    assert job["sampleConfig"]["refs"] == []
    assert not job["sampleConfig"].get("valCollectionId")
    assert not job["sampleConfig"].get("valCollectionName")

    auto = _enqueue(client, t2i["id"], sample_prompts=[])
    assert auto["samplePrompts"] == ["training caption"]
    assert auto["sampleConfig"]["refs"] == []

    legacy_id = _seed_legacy_t2i_val("legacy_prompt_source")
    legacy_image = _upload_image(client, legacy_id, "legacy_val.png")
    assert client.patch(
        f"/api/assets/{legacy_image['id']}",
        json={"caption": "legacy validation image caption"},
    ).status_code == 200

    ignored = _enqueue(
        client,
        t2i["id"],
        sample_prompts=["manual prompt wins"],
        val_collection_id=legacy_id,
    )
    assert ignored["samplePrompts"] == ["manual prompt wins"]
    assert ignored["sampleConfig"]["refs"] == []
    assert ignored["sampleConfig"]["valCollectionId"] is None
    assert ignored["sampleConfig"]["valCollectionName"] == ""

    with db.get_conn() as conn:
        conn.execute(
            "UPDATE training_jobs SET sample_config_json = ? WHERE id = ?",
            (
                json.dumps(
                    {
                        "valCollectionId": legacy_id,
                        "valCollectionName": "legacy_prompt_source",
                        "valCollectionType": "t2i_val",
                        "refCollectionId": legacy_id,
                        "refAssetIds": [legacy_image["id"]],
                        "refs": [{"id": legacy_image["id"], "title": "legacy_val.png"}],
                        "previewPairs": [],
                    }
                ),
                ignored["id"],
            ),
        )

    listed = client.get("/api/training/jobs").json()
    old_job = next(j for j in listed if j["id"] == ignored["id"])
    assert old_job["samplePrompts"] == ["manual prompt wins"]
    assert old_job["sampleConfig"]["valCollectionId"] is None
    assert old_job["sampleConfig"]["valCollectionName"] == ""
    assert old_job["sampleConfig"]["refs"] == []
    assert old_job["sampleConfig"]["refAssetIds"] == []

    legacy_as_train = client.post(
        "/api/training/jobs",
        json={
            "datasetId": legacy_id,
            "trainMode": "auto",
            "serverId": "srv-fizgig-local",
            "rank": 16,
            "epochs": 2,
            "samplePrompts": [],
        },
    )
    assert legacy_as_train.status_code == 400
    assert "只读遗留" in legacy_as_train.json()["detail"]


def test_i2i_validation_collection_still_uses_per_image_instructions(
    client: TestClient,
):
    i2i = _create_collection(client, "edit_i2i", "i2i")
    start = _upload_image(client, i2i["id"], "start.png", (10, 20, 30))
    end = _upload_image(client, i2i["id"], "end.png", (80, 90, 100))
    pair = client.post(
        f"/api/pairing/{i2i['id']}/pairs",
        json={
            "startAssetId": start["id"],
            "endAssetId": end["id"],
            "instruction": "turn the sketch into warm color",
        },
    )
    assert pair.status_code == 200, pair.text

    i2i_val = _create_collection(client, "edit_i2i_val", "i2i_val")
    val1 = _upload_image(client, i2i_val["id"], "val1.png", (120, 80, 40))
    val2 = _upload_image(client, i2i_val["id"], "val2.png", (60, 120, 80))
    assert client.patch(
        f"/api/assets/{val1['id']}", json={"caption": "keep the pose, add rain"}
    ).status_code == 200
    assert client.patch(
        f"/api/assets/{val2['id']}", json={"caption": "convert to watercolor"}
    ).status_code == 200

    job = _enqueue(
        client,
        i2i["id"],
        train_mode="i2i",
        sample_prompts=[],
        val_collection_id=i2i_val["id"],
    )
    assert job["samplePrompts"] == [
        "keep the pose, add rain",
        "convert to watercolor",
    ]
    assert job["sampleConfig"]["valCollectionId"] == i2i_val["id"]
    assert job["sampleConfig"]["valCollectionType"] == "i2i_val"
    assert [ref["id"] for ref in job["sampleConfig"]["refs"]] == [
        val1["id"],
        val2["id"],
    ]
    assert job["sampleConfig"]["pairing"] == "one_to_one"
    assert [pair["prompt"] for pair in job["sampleConfig"]["previewPairs"]] == [
        "keep the pose, add rain",
        "convert to watercolor",
    ]

    legacy_id = _seed_legacy_t2i_val("legacy_i2i_misuse")
    legacy_image = _upload_image(client, legacy_id, "legacy_i2i_val.png")
    assert client.patch(
        f"/api/assets/{legacy_image['id']}",
        json={"caption": "must not become an I2I validation prompt"},
    ).status_code == 200

    fallback = _enqueue(
        client,
        i2i["id"],
        train_mode="i2i",
        sample_prompts=[],
        val_collection_id=legacy_id,
    )
    assert fallback["samplePrompts"] == ["turn the sketch into warm color"]
    assert fallback["sampleConfig"]["valCollectionId"] is None
    assert fallback["sampleConfig"]["refs"] == []


def test_annotation_dataset_type_is_unaffected(client: TestClient):
    source = _create_collection(client, "annotation_source", "normal")
    image = _upload_image(client, source["id"], "face.png")
    created = client.post(
        "/api/annotation-datasets",
        json={
            "name": "privacy_review",
            "sourceCollectionId": source["id"],
            "model": "detector-v1",
            "sourceRun": "run-1",
            "detections": [
                {
                    "assetId": image["id"],
                    "label": "face",
                    "geometry": {
                        "kind": "bbox",
                        "x": 0.1,
                        "y": 0.2,
                        "w": 0.3,
                        "h": 0.4,
                    },
                    "confidence": 0.9,
                    "reviewed": False,
                }
            ],
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["datasetType"] == "annotation"
    assert body["annotationCount"] == 1

    listed = client.get("/api/annotation-datasets")
    assert listed.status_code == 200
    assert any(item["collectionId"] == body["collectionId"] for item in listed.json())

    collections = client.get("/api/collections").json()
    assert next(
        c for c in collections if c["id"] == body["collectionId"]
    )["datasetType"] == "annotation"
