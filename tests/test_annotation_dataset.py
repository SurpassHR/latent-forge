"""Annotation dataset type, CRUD, export, and guard-rail tests."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import zipfile

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend import db
from backend.config import blobs_dir, db_path, ensure_dirs, exports_dir
from backend.main import app


def _png_bytes(width: int = 128, height: int = 192, color=(40, 90, 140)) -> bytes:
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


def _upload_image(
    client: TestClient, col_id: str | None, name: str, color=(40, 90, 140)
) -> dict:
    data = {"collectionId": col_id} if col_id else {}
    resp = client.post(
        "/api/assets/upload",
        data=data,
        files=[("files", (name, _png_bytes(color=color), "image/png"))],
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["assets"][0]


def _create_annotation_dataset(
    client: TestClient,
    source_col_id: str,
    asset_ids: list[str],
    *,
    name: str = "privacy_review",
    model: str = "privacy-detector-v1",
    source_run: str = "run-001",
) -> dict:
    detections = []
    for asset_id in asset_ids:
        detections.append(
            {
                "assetId": asset_id,
                "label": "face",
                "geometry": {"kind": "bbox", "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4},
                "confidence": 0.91,
                "reviewed": False,
            }
        )
    detections.append(
        {
            "assetId": asset_ids[0],
            "label": "license_plate",
            "geometry": {
                "kind": "seg",
                "points": [[0.1, 0.1], [0.5, 0.1], [0.5, 0.3], [0.1, 0.3]],
            },
            "confidence": 0.82,
            "model": "privacy-detector-v2",
            "sourceRun": "run-002",
            "reviewed": True,
        }
    )
    resp = client.post(
        "/api/annotation-datasets",
        json={
            "name": name,
            "sourceCollectionId": source_col_id,
            "model": model,
            "sourceRun": source_run,
            "detections": detections,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_dataset_type_annotation_compat_and_crud(client: TestClient):
    source = client.post(
        "/api/collections", json={"name": "raw_uploads", "datasetType": "normal"}
    ).json()
    img1 = _upload_image(client, source["id"], "one.png", (10, 20, 30))
    img2 = _upload_image(client, source["id"], "two.png", (200, 100, 50))
    src_bytes_1 = (blobs_dir() / img1["id"] / "orig.png").read_bytes()

    created = _create_annotation_dataset(client, source["id"], [img1["id"], img2["id"]])
    col_id = created["collectionId"]
    assert created["datasetType"] == "annotation"
    assert created["assetCount"] == 2
    assert created["annotationCount"] == 3
    assert created["reviewedCount"] == 1
    assert created["sourceCollectionId"] == source["id"]
    assert created["model"] == "privacy-detector-v1"
    assert created["sourceRun"] == "run-001"
    assert created["coordinateSpace"]["space"] == "normalized"

    # Independent collection: original collection and image bytes are untouched.
    ws = client.get("/api/workspace").json()
    original_col = next(c for c in ws["collections"] if c["id"] == source["id"])
    assert original_col["datasetType"] == "normal"
    source_assets = [a for a in ws["assets"] if a["collectionId"] == source["id"]]
    assert {a["id"] for a in source_assets} == {img1["id"], img2["id"]}
    annotation_assets = [a for a in ws["assets"] if a["collectionId"] == col_id]
    assert len(annotation_assets) == 2
    assert all(a["id"] not in {img1["id"], img2["id"]} for a in annotation_assets)
    assert all(a["sha256"] for a in annotation_assets)
    ref_row = created["assets"][0]
    assert ref_row["sourceAssetId"] == img1["id"]
    assert (blobs_dir() / img1["id"] / "orig.png").read_bytes() == src_bytes_1

    # List datasets.
    listed = client.get("/api/annotation-datasets").json()
    assert [d["collectionId"] for d in listed] == [col_id]
    assert listed[0]["annotationCount"] == 3

    # Read annotations (flat and per asset).
    flat = client.get(f"/api/annotation-datasets/{col_id}/annotations").json()
    assert len(flat) == 3
    one_asset = client.get(
        f"/api/annotation-datasets/{col_id}/annotations",
        params={"assetId": ref_row["assetId"]},
    ).json()
    assert len(one_asset) == 2

    # Add a manual annotation (one image can hold multiple annotations).
    added = client.post(
        f"/api/annotation-datasets/{col_id}/annotations",
        json={
            "assetId": ref_row["assetId"],
            "label": "hand",
            "geometry": {"kind": "bbox", "x": 0.6, "y": 0.6, "w": 0.2, "h": 0.2},
            "confidence": 0.7,
            "reviewed": False,
        },
    )
    assert added.status_code == 200, added.text
    ann_id = added.json()["id"]
    assert added.json()["sourceAssetId"] == img1["id"]

    # Edit label, geometry, and review state.
    edited = client.patch(
        f"/api/annotation-datasets/{col_id}/annotations/{ann_id}",
        json={
            "label": "hand_reviewed",
            "geometry": {
                "kind": "seg",
                "points": [[0.5, 0.5], [0.8, 0.5], [0.8, 0.8]],
            },
            "reviewed": True,
            "confidence": 0.75,
        },
    )
    assert edited.status_code == 200, edited.text
    edited_body = edited.json()
    assert edited_body["label"] == "hand_reviewed"
    assert edited_body["geometry"]["kind"] == "seg"
    assert edited_body["reviewed"] is True
    assert edited_body["confidence"] == 0.75

    detail = client.get(f"/api/annotation-datasets/{col_id}").json()
    assert detail["annotationCount"] == 4
    assert detail["reviewedCount"] == 2

    # Delete annotation.
    deleted = client.delete(
        f"/api/annotation-datasets/{col_id}/annotations/{ann_id}"
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True
    after = client.get(f"/api/annotation-datasets/{col_id}").json()
    assert after["annotationCount"] == 3

    # Invalid geometry is rejected (normalized coordinates must stay in [0,1]).
    bad_geom = client.post(
        f"/api/annotation-datasets/{col_id}/annotations",
        json={
            "assetId": ref_row["assetId"],
            "label": "bad",
            "geometry": {"kind": "bbox", "x": 0.8, "y": 0.8, "w": 0.5, "h": 0.5},
        },
    )
    assert bad_geom.status_code == 422


def test_annotation_export_manifest_hashes_and_no_overwrite(client: TestClient):
    source = client.post(
        "/api/collections", json={"name": "source_photos", "datasetType": "normal"}
    ).json()
    img = _upload_image(client, source["id"], "photo.png", (12, 34, 56))
    created = _create_annotation_dataset(
        client, source["id"], [img["id"]], name="Privacy Review / 2026"
    )
    col_id = created["collectionId"]
    src_bytes = (blobs_dir() / img["id"] / "orig.png").read_bytes()

    exp1 = client.post(f"/api/annotation-datasets/{col_id}/export")
    assert exp1.status_code == 200, exp1.text
    first = exp1.json()
    assert re.fullmatch(
        r"privacy_review_2026_annotation_\d{8}-\d{6}\.zip", first["filename"]
    )
    zip_path = exports_dir() / first["filename"]
    manifest_path = Path(first["manifestPath"])
    assert zip_path.exists() and manifest_path.exists()
    assert not [p for p in exports_dir().iterdir() if p.name.endswith(".part")]

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema"] == 1
    assert manifest["kind"] == "annotation-export"
    assert manifest["datasetType"] == "annotation"
    assert manifest["source"] == "annotation-dataset"
    assert manifest["sourceRun"] == "run-001"
    assert manifest["model"] == "privacy-detector-v1"
    assert set(manifest["models"]) == {"privacy-detector-v1", "privacy-detector-v2"}
    assert manifest["coordinateSpace"]["space"] == "normalized"
    assert manifest["coordinateSpace"]["origin"] == "top-left"
    assert manifest["annotationCount"] == 2
    assert manifest["reviewedCount"] == 1
    assert "+00:00" in manifest["created_at"] or manifest["created_at"].endswith("Z")
    assert manifest["archive"]["size"] == zip_path.stat().st_size
    assert manifest["archive"]["sha256"] == hashlib.sha256(zip_path.read_bytes()).hexdigest()

    # Every manifest file entry matches the ZIP payload hash and size.
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
        assert "images/0000.png" in names
        assert "annotations/0000.json" in names
        assert "dataset.json" in names
        assert zf.read("images/0000.png") == src_bytes
        for entry in manifest["files"]:
            payload = zf.read(entry["path"])
            assert entry["size"] == len(payload)
            assert entry["sha256"] == hashlib.sha256(payload).hexdigest()
        annotation_doc = json.loads(zf.read("annotations/0000.json").decode("utf-8"))
        assert annotation_doc["image"] == "images/0000.png"
        assert annotation_doc["imageSha256"] == hashlib.sha256(src_bytes).hexdigest()
        assert annotation_doc["source"]["assetId"] == img["id"]
        assert len(annotation_doc["annotations"]) == 2
        assert {a["label"] for a in annotation_doc["annotations"]} == {
            "face",
            "license_plate",
        }
        assert any(a["geometry"]["kind"] == "seg" for a in annotation_doc["annotations"])
        dataset_doc = json.loads(zf.read("dataset.json").decode("utf-8"))
        assert dataset_doc["coordinateSpace"]["space"] == "normalized"
        assert dataset_doc["assets"][0]["image"] == "images/0000.png"

    first_hash = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    first_manifest_hash = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    exp2 = client.post(f"/api/collections/{col_id}/export", json={"prependTrigger": True})
    assert exp2.status_code == 200, exp2.text
    second = exp2.json()
    assert second["filename"] != first["filename"]
    assert hashlib.sha256(zip_path.read_bytes()).hexdigest() == first_hash
    assert hashlib.sha256(manifest_path.read_bytes()).hexdigest() == first_manifest_hash
    assert (exports_dir() / second["filename"]).exists()


def test_annotation_dataset_rejected_from_training_and_merges(client: TestClient):
    source = client.post(
        "/api/collections", json={"name": "source_photos", "datasetType": "normal"}
    ).json()
    img = _upload_image(client, source["id"], "photo.png")
    created = _create_annotation_dataset(client, source["id"], [img["id"]])
    col_id = created["collectionId"]

    servers = client.get("/api/workspace").json()["servers"]
    srv_id = servers[0]["id"]

    # Cannot be enqueued for training.
    enqueue = client.post(
        "/api/training/jobs",
        json={
            "datasetId": col_id,
            "trainMode": "t2i",
            "serverId": srv_id,
            "rank": 16,
            "epochs": 2,
            "samplePrompts": ["test prompt"],
        },
    )
    assert enqueue.status_code == 400
    assert "标注数据集" in enqueue.json()["detail"]
    assert client.get("/api/training/jobs").json() == []

    # Cannot be a T2I/I2I merge source.
    for target_type in ("t2i", "i2i"):
        merged = client.post(
            "/api/collections",
            json={
                "name": f"merge_{target_type}",
                "datasetType": target_type,
                "sourceCollectionIds": [col_id],
            },
        )
        assert merged.status_code == 400
        assert "不兼容" in merged.json()["detail"]

    # Cannot be linked as a source via patch either.
    t2i = client.post(
        "/api/collections", json={"name": "plain_t2i", "datasetType": "t2i"}
    ).json()
    bad_patch = client.patch(
        f"/api/collections/{t2i['id']}",
        json={"sourceCollectionIds": [col_id]},
    )
    assert bad_patch.status_code == 400

    # Cannot switch types to bypass training/merge guards.
    to_trainable = client.patch(
        f"/api/collections/{col_id}", json={"datasetType": "t2i"}
    )
    assert to_trainable.status_code == 400
    assert "不能直接切换" in to_trainable.json()["detail"]
    to_annotation = client.patch(
        f"/api/collections/{t2i['id']}", json={"datasetType": "annotation"}
    )
    assert to_annotation.status_code == 400
    assert "只能由检测结果创建" in to_annotation.json()["detail"]

    # Cannot be used as a validation collection.
    bad_val = client.post(
        "/api/training/jobs",
        json={
            "datasetId": t2i["id"],
            "trainMode": "t2i",
            "serverId": srv_id,
            "rank": 16,
            "epochs": 2,
            "samplePrompts": ["test prompt"],
            "valCollectionId": col_id,
        },
    )
    assert bad_val.status_code == 400
    assert "标注数据集" in bad_val.json()["detail"]

    # Cannot move/copy assets directly into an annotation dataset.
    transfer = client.post(
        f"/api/collections/{source['id']}/transfer",
        json={"targetCollectionId": col_id, "mode": "copy"},
    )
    assert transfer.status_code == 400
    assert "标注数据集" in transfer.json()["detail"]
    transfer_out = client.post(
        f"/api/collections/{col_id}/transfer",
        json={"targetCollectionId": source["id"], "mode": "copy"},
    )
    assert transfer_out.status_code == 400
    assert "标注数据集" in transfer_out.json()["detail"]

    # Cannot upload new assets directly into an annotation dataset.
    direct_upload = client.post(
        "/api/assets/upload",
        data={"collectionId": col_id},
        files=[("files", ("direct.png", _png_bytes(), "image/png"))],
    )
    assert direct_upload.status_code == 400
    assert "标注数据集" in direct_upload.json()["detail"]

    # Generic create-from-selection cannot create an annotation dataset by moving assets.
    from_selection = client.post(
        "/api/collections/from-selection",
        json={
            "name": "bad_annotation",
            "assetIds": [img["id"]],
            "datasetType": "annotation",
        },
    )
    assert from_selection.status_code == 400

    # The source collection still exports normally.
    normal_export = client.post(
        f"/api/collections/{source['id']}/export", json={"prependTrigger": True}
    )
    assert normal_export.status_code == 200


def test_legacy_database_migration_preserves_old_types(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    data_root = tmp_path / "legacy_data"
    monkeypatch.setenv("LATENT_FORGE_DATA_DIR", str(data_root))
    ensure_dirs()
    legacy_path = db_path()
    conn = sqlite3.connect(str(legacy_path))
    conn.executescript(
        """
        CREATE TABLE collections (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            parent_id TEXT,
            favorite INTEGER NOT NULL DEFAULT 0,
            date_group TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            updated_at INTEGER,
            trashed INTEGER NOT NULL DEFAULT 0,
            expanded INTEGER NOT NULL DEFAULT 1,
            dataset_type TEXT NOT NULL DEFAULT 'normal',
            trigger_word TEXT NOT NULL DEFAULT '',
            scheme TEXT NOT NULL DEFAULT 'style',
            caption_mode TEXT NOT NULL DEFAULT 'long'
        );
        """
    )
    legacy_types = ["normal", "t2i", "t2i_val", "i2i", "i2i_val"]
    for idx, dtype in enumerate(legacy_types):
        conn.execute(
            """
            INSERT INTO collections (
                id, name, parent_id, favorite, date_group, created_at, updated_at,
                trashed, expanded, dataset_type, trigger_word, scheme, caption_mode
            ) VALUES (?, ?, NULL, 0, '今天', ?, ?, 0, 1, ?, '', 'style', 'long')
            """,
            (f"col-legacy-{idx}", f"legacy_{dtype}", 1000 + idx, 1000 + idx, dtype),
        )
    conn.commit()
    conn.close()

    db._INITIALIZED_PATH = None
    db.init_db(force=True)
    db._INITIALIZED_PATH = None

    with sqlite3.connect(str(legacy_path)) as check:
        check.row_factory = sqlite3.Row
        rows = check.execute(
            "SELECT id, dataset_type, name FROM collections ORDER BY created_at"
        ).fetchall()
        assert [r["dataset_type"] for r in rows] == legacy_types
        tables = {
            r["name"]
            for r in check.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"annotation_datasets", "annotation_assets", "annotations"} <= tables
        with pytest.raises(sqlite3.IntegrityError):
            check.execute(
                """
                INSERT INTO collections (
                    id, name, date_group, created_at, dataset_type
                ) VALUES ('col-invalid', 'invalid', '今天', 9999, 'bogus')
                """
            )

    assert db.normalize_dataset_type("annotation") == "annotation"
    with pytest.raises(ValueError):
        db.normalize_dataset_type("not-a-type")

    # New annotation datasets work alongside migrated legacy collections.
    db._INITIALIZED_PATH = None
    with TestClient(app) as tc:
        ws = tc.get("/api/workspace").json()
        by_id = {c["id"]: c for c in ws["collections"]}
        assert by_id["col-legacy-1"]["datasetType"] == "t2i"
        assert by_id["col-legacy-3"]["datasetType"] == "i2i"
        assert tc.get("/api/annotation-datasets").json() == []

        source = tc.post(
            "/api/collections", json={"name": "migrated_source", "datasetType": "normal"}
        ).json()
        img = _upload_image(tc, source["id"], "migrated.png")
        created = _create_annotation_dataset(tc, source["id"], [img["id"]])
        assert created["datasetType"] == "annotation"
        assert created["annotationCount"] == 2
    db._INITIALIZED_PATH = None
