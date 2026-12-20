"""Annotation editor API tests: geometry updates, conflicts, and source safety."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend import db
from backend.config import blobs_dir, db_path, get_data_dir
from backend.main import app


def _png_bytes(width: int = 128, height: int = 192, color=(40, 90, 140)) -> bytes:
    image = Image.new("RGB", (width, height), color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_root = tmp_path / "workspace_data"
    monkeypatch.setenv("LATENT_FORGE_DATA_DIR", str(data_root))
    db._INITIALIZED_PATH = None
    with TestClient(app) as test_client:
        yield test_client
    db._INITIALIZED_PATH = None


def _upload_image(
    client: TestClient, collection_id: str, name: str = "photo.png"
) -> dict:
    resp = client.post(
        "/api/assets/upload",
        data={"collectionId": collection_id},
        files=[("files", (name, _png_bytes(), "image/png"))],
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["assets"][0]


def _create_dataset(
    client: TestClient,
    source_collection_id: str,
    asset_id: str,
    *,
    name: str = "editor_review",
) -> dict:
    resp = client.post(
        "/api/annotation-datasets",
        json={
            "name": name,
            "sourceCollectionId": source_collection_id,
            "detections": [
                {
                    "assetId": asset_id,
                    "label": "face",
                    "geometry": {
                        "kind": "bbox",
                        "x": 0.1,
                        "y": 0.2,
                        "w": 0.3,
                        "h": 0.4,
                    },
                    "confidence": 0.9,
                },
                {
                    "assetId": asset_id,
                    "label": "plate",
                    "geometry": {
                        "kind": "seg",
                        "points": [
                            [0.1, 0.1],
                            [0.5, 0.1],
                            [0.5, 0.3],
                            [0.1, 0.3],
                        ],
                    },
                },
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _annotation_files(collection_id: str) -> list[Path]:
    root = get_data_dir() / "annotations" / collection_id / "annotations"
    return sorted(root.glob("*.json"))


def _dataset_file(collection_id: str) -> Path:
    return get_data_dir() / "annotations" / collection_id / "dataset.json"


def _asset_rows() -> list[sqlite3.Row]:
    conn = sqlite3.connect(str(db_path()))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM assets ORDER BY id").fetchall()
    finally:
        conn.close()


def test_editor_updates_bbox_and_seg_to_normalized_files_without_touching_image(
    client: TestClient,
):
    source_col = client.post(
        "/api/collections", json={"name": "source_photos", "datasetType": "normal"}
    ).json()
    image = _upload_image(client, source_col["id"])
    created = _create_dataset(client, source_col["id"], image["id"])
    col_id = created["collectionId"]
    annotations = created["annotations"]
    bbox = next(a for a in annotations if a["geometry"]["kind"] == "bbox")
    seg = next(a for a in annotations if a["geometry"]["kind"] == "seg")

    source_path = blobs_dir() / image["id"] / "orig.png"
    source_bytes = source_path.read_bytes()
    source_sha = hashlib.sha256(source_bytes).hexdigest()
    dataset_hash = hashlib.sha256(_dataset_file(col_id).read_bytes()).hexdigest()
    assets_before = {row["id"] for row in _asset_rows()}
    blob_dirs_before = {p.name for p in blobs_dir().iterdir() if p.is_dir()}
    files_before = _annotation_files(col_id)

    new_bbox = {"kind": "bbox", "x": 0.125, "y": 0.25, "w": 0.375, "h": 0.25}
    resp = client.patch(
        f"/api/annotation-datasets/{col_id}/annotations/{bbox['id']}",
        params={"expectedUpdatedAt": bbox["updatedAt"]},
        json={
            "label": "face_edited",
            "geometry": new_bbox,
            "reviewed": True,
            "confidence": 0.98,
        },
    )
    assert resp.status_code == 200, resp.text
    updated_bbox = resp.json()
    assert updated_bbox["label"] == "face_edited"
    assert updated_bbox["geometry"] == new_bbox
    assert updated_bbox["reviewed"] is True
    assert updated_bbox["confidence"] == 0.98
    assert updated_bbox["updatedAt"] >= bbox["updatedAt"]

    new_seg = {
        "kind": "seg",
        "points": [
            [0.2, 0.3],
            [0.7, 0.35],
            [0.65, 0.8],
            [0.25, 0.75],
        ],
    }
    resp = client.patch(
        f"/api/annotation-datasets/{col_id}/annotations/{seg['id']}",
        params={"expectedUpdatedAt": seg["updatedAt"]},
        json={"geometry": new_seg},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["geometry"] == new_seg

    # Reopen/refresh sees the persisted normalized positions.
    detail = client.get(f"/api/annotation-datasets/{col_id}").json()
    by_id = {a["id"]: a for a in detail["annotations"]}
    assert by_id[bbox["id"]]["geometry"] == new_bbox
    assert by_id[seg["id"]]["geometry"] == new_seg

    # Latest revision files carry the normalized geometry.
    docs = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in _annotation_files(col_id)
    ]
    latest = {}
    for doc in docs:
        if doc["id"] not in latest or doc["revision"] > latest[doc["id"]]["revision"]:
            latest[doc["id"]] = doc
    assert latest[bbox["id"]]["geometry"] == new_bbox
    assert latest[bbox["id"]]["coordinateSpaceId"] == "normalized-v1"
    assert latest[seg["id"]]["geometry"] == new_seg
    assert len(_annotation_files(col_id)) == len(files_before) + 2

    # The editor only writes annotation revisions; image and dataset metadata stay intact.
    assert source_path.read_bytes() == source_bytes
    assert hashlib.sha256(source_path.read_bytes()).hexdigest() == source_sha
    assert hashlib.sha256(_dataset_file(col_id).read_bytes()).hexdigest() == dataset_hash
    assert {row["id"] for row in _asset_rows()} == assets_before
    assert {p.name for p in blobs_dir().iterdir() if p.is_dir()} == blob_dirs_before


def test_editor_rejects_stale_revision_conflict_and_keeps_annotation(
    client: TestClient,
):
    source_col = client.post(
        "/api/collections", json={"name": "source_photos", "datasetType": "normal"}
    ).json()
    image = _upload_image(client, source_col["id"])
    created = _create_dataset(client, source_col["id"], image["id"])
    col_id = created["collectionId"]
    ann = created["annotations"][0]
    original_geometry = ann["geometry"]

    first = client.patch(
        f"/api/annotation-datasets/{col_id}/annotations/{ann['id']}",
        params={"expectedUpdatedAt": ann["updatedAt"]},
        json={
            "geometry": {
                "kind": "bbox",
                "x": 0.15,
                "y": 0.25,
                "w": 0.35,
                "h": 0.35,
            }
        },
    )
    assert first.status_code == 200, first.text
    assert first.json()["updatedAt"] > ann["updatedAt"]
    files_after_first = len(_annotation_files(col_id))

    # A second editor still holding the old updatedAt gets a 409 conflict.
    stale = client.patch(
        f"/api/annotation-datasets/{col_id}/annotations/{ann['id']}",
        params={"expectedUpdatedAt": ann["updatedAt"]},
        json={
            "geometry": {
                "kind": "bbox",
                "x": 0.2,
                "y": 0.2,
                "w": 0.2,
                "h": 0.2,
            }
        },
    )
    assert stale.status_code == 409, stale.text
    assert "更新" in stale.json()["detail"]
    assert len(_annotation_files(col_id)) == files_after_first

    detail = client.get(f"/api/annotation-datasets/{col_id}").json()
    current = next(a for a in detail["annotations"] if a["id"] == ann["id"])
    assert current["geometry"] == first.json()["geometry"]
    assert current["geometry"] != original_geometry


def test_editor_validates_geometry_kind_ranges_ownership_and_finite_values(
    client: TestClient,
):
    source_col = client.post(
        "/api/collections", json={"name": "source_photos", "datasetType": "normal"}
    ).json()
    image = _upload_image(client, source_col["id"])
    created = _create_dataset(client, source_col["id"], image["id"])
    col_id = created["collectionId"]
    ann = created["annotations"][0]
    before = client.get(f"/api/annotation-datasets/{col_id}").json()["annotations"]
    files_before = len(_annotation_files(col_id))

    invalid_payloads = [
        {"geometry": {"kind": "bbox", "x": 0.8, "y": 0.1, "w": 0.4, "h": 0.2}},
        {"geometry": {"kind": "bbox", "x": 0.1, "y": 0.1, "w": 0, "h": 0.2}},
        {"geometry": {"kind": "bbox", "x": -0.1, "y": 0.1, "w": 0.2, "h": 0.2}},
        {"geometry": {"kind": "seg", "points": [[0.1, 0.1], [0.2, 0.2]]}},
        {"geometry": {"kind": "seg", "points": [[0.1, 0.1], [1.2, 0.2], [0.3, 0.3]]}},
        {"geometry": {"kind": "polygon", "points": [[0.1, 0.1], [0.2, 0.2], [0.3, 0.3]]}},
        {"geometry": {"kind": "bbox", "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2, "points": [[0, 0]]}},
        {"geometry": {"kind": "seg", "x": 0.1, "points": [[0.1, 0.1], [0.2, 0.2], [0.3, 0.3]]}},
    ]
    for payload in invalid_payloads:
        resp = client.patch(
            f"/api/annotation-datasets/{col_id}/annotations/{ann['id']}",
            json=payload,
        )
        assert resp.status_code in (400, 422), (payload, resp.status_code, resp.text)

    # NaN bypasses naive comparison checks and must be rejected by the service.
    nan_resp = client.patch(
        f"/api/annotation-datasets/{col_id}/annotations/{ann['id']}",
        content=(
            '{"geometry":{"kind":"bbox","x":NaN,"y":0.1,"w":0.2,"h":0.2}}'
        ),
        headers={"Content-Type": "application/json"},
    )
    assert nan_resp.status_code in (400, 422), nan_resp.text

    # The create endpoint must apply the same finite-value validation.
    nan_create = client.post(
        f"/api/annotation-datasets/{col_id}/annotations",
        content=(
            '{"assetId":"' + image["id"] + '","label":"bad",'
            '"geometry":{"kind":"bbox","x":NaN,"y":0.1,"w":0.2,"h":0.2}}'
        ),
        headers={"Content-Type": "application/json"},
    )
    assert nan_create.status_code in (400, 422), nan_create.text

    # Annotation must belong to the collection in the URL.
    other_col = client.post(
        "/api/collections", json={"name": "other_source", "datasetType": "normal"}
    ).json()
    other_image = _upload_image(client, other_col["id"], "other.png")
    other_dataset = _create_dataset(
        client, other_col["id"], other_image["id"], name="other_review"
    )
    cross = client.patch(
        f"/api/annotation-datasets/{other_dataset['collectionId']}/annotations/{ann['id']}",
        json={"geometry": {"kind": "bbox", "x": 0.2, "y": 0.2, "w": 0.2, "h": 0.2}},
    )
    assert cross.status_code == 404, cross.text

    # Nothing was changed by any rejected request.
    after = client.get(f"/api/annotation-datasets/{col_id}").json()["annotations"]
    assert after == before
    assert len(_annotation_files(col_id)) == files_before


def test_editor_rejects_unavailable_source_and_preserves_existing_annotation(
    client: TestClient,
):
    source_col = client.post(
        "/api/collections", json={"name": "source_photos", "datasetType": "normal"}
    ).json()
    image = _upload_image(client, source_col["id"])
    created = _create_dataset(client, source_col["id"], image["id"])
    col_id = created["collectionId"]
    ann = created["annotations"][0]
    before = client.get(f"/api/annotation-datasets/{col_id}").json()
    files_before = len(_annotation_files(col_id))
    image_path = blobs_dir() / image["id"] / "orig.png"
    image_bytes = image_path.read_bytes()

    # Trashed source: update is rejected as a conflict; annotations remain readable.
    trashed = client.post("/api/assets/trash", json={"assetIds": [image["id"]]})
    assert trashed.status_code == 200, trashed.text
    resp = client.patch(
        f"/api/annotation-datasets/{col_id}/annotations/{ann['id']}",
        json={"geometry": {"kind": "bbox", "x": 0.2, "y": 0.2, "w": 0.2, "h": 0.2}},
    )
    assert resp.status_code == 409, resp.text
    assert "只读" in resp.json()["detail"] or "回收站" in resp.json()["detail"]
    assert client.get(f"/api/annotation-datasets/{col_id}").json()["annotations"] == before["annotations"]
    assert len(_annotation_files(col_id)) == files_before
    assert image_path.read_bytes() == image_bytes

    # Restored source can be edited again.
    restored = client.post("/api/assets/restore", json={"assetIds": [image["id"]]})
    assert restored.status_code == 200, restored.text
    ok = client.patch(
        f"/api/annotation-datasets/{col_id}/annotations/{ann['id']}",
        json={"geometry": {"kind": "bbox", "x": 0.2, "y": 0.2, "w": 0.2, "h": 0.2}},
    )
    assert ok.status_code == 200, ok.text
    files_after_ok = len(_annotation_files(col_id))

    # Missing source file: update is rejected and no revision is written.
    image_path.unlink()
    resp = client.patch(
        f"/api/annotation-datasets/{col_id}/annotations/{ann['id']}",
        json={"geometry": {"kind": "bbox", "x": 0.3, "y": 0.3, "w": 0.2, "h": 0.2}},
    )
    assert resp.status_code == 409, resp.text
    assert len(_annotation_files(col_id)) == files_after_ok
    assert image_path.exists() is False

    # Restoring the bytes makes the source available again.
    image_path.write_bytes(image_bytes)
    ok = client.patch(
        f"/api/annotation-datasets/{col_id}/annotations/{ann['id']}",
        json={"geometry": {"kind": "bbox", "x": 0.3, "y": 0.3, "w": 0.2, "h": 0.2}},
    )
    assert ok.status_code == 200, ok.text
    files_after_ok = len(_annotation_files(col_id))

    # Permanently deleted source asset: rejected without deleting annotations.
    client.post("/api/assets/trash", json={"assetIds": [image["id"]]})
    client.delete("/api/assets/trash")
    resp = client.patch(
        f"/api/annotation-datasets/{col_id}/annotations/{ann['id']}",
        json={"geometry": {"kind": "bbox", "x": 0.4, "y": 0.4, "w": 0.1, "h": 0.1}},
    )
    assert resp.status_code == 409, resp.text
    detail = client.get(f"/api/annotation-datasets/{col_id}").json()
    assert detail["annotationCount"] == 2
    assert len(_annotation_files(col_id)) == files_after_ok


def test_editor_create_and_delete_validate_source_and_write_annotation_files(
    client: TestClient,
):
    source_col = client.post(
        "/api/collections", json={"name": "source_photos", "datasetType": "normal"}
    ).json()
    image = _upload_image(client, source_col["id"])
    created = _create_dataset(client, source_col["id"], image["id"])
    col_id = created["collectionId"]
    image_path = blobs_dir() / image["id"] / "orig.png"
    image_bytes = image_path.read_bytes()

    create_payload = {
        "assetId": image["id"],
        "label": "new_region",
        "geometry": {
            "kind": "seg",
            "points": [[0.1, 0.6], [0.4, 0.6], [0.25, 0.9]],
        },
        "reviewed": False,
    }
    added = client.post(
        f"/api/annotation-datasets/{col_id}/annotations", json=create_payload
    )
    assert added.status_code == 200, added.text
    new_id = added.json()["id"]
    files_after_add = len(_annotation_files(col_id))
    assert files_after_add == 3

    # New annotations cannot be added while the linked source is unavailable.
    client.post("/api/assets/trash", json={"assetIds": [image["id"]]})
    blocked = client.post(
        f"/api/annotation-datasets/{col_id}/annotations", json=create_payload
    )
    assert blocked.status_code == 409, blocked.text
    assert len(_annotation_files(col_id)) == files_after_add
    client.post("/api/assets/restore", json={"assetIds": [image["id"]]})

    deleted = client.delete(
        f"/api/annotation-datasets/{col_id}/annotations/{new_id}"
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True
    detail = client.get(f"/api/annotation-datasets/{col_id}").json()
    assert all(a["id"] != new_id for a in detail["annotations"])
    assert len(_annotation_files(col_id)) == files_after_add + 1
    tombstone = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in _annotation_files(col_id)
        if json.loads(path.read_text(encoding="utf-8"))["id"] == new_id
        and json.loads(path.read_text(encoding="utf-8")).get("deleted") is True
    ]
    assert len(tombstone) == 1
    assert image_path.read_bytes() == image_bytes
