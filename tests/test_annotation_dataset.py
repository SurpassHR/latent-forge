"""Annotation dataset linking, file persistence, export, and compatibility tests."""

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
from backend.config import (
    blobs_dir,
    db_path,
    ensure_dirs,
    exports_dir,
    get_data_dir,
)
from backend.main import app
from backend.services import annotation_service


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


def _db_rows(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    conn = sqlite3.connect(str(db_path()))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _dataset_files(collection_id: str) -> tuple[Path, list[Path]]:
    root = get_data_dir() / "annotations" / collection_id
    dataset_file = root / "dataset.json"
    annotation_files = sorted((root / "annotations").glob("*.json"))
    return dataset_file, annotation_files


def _read_annotation_docs(collection_id: str) -> list[dict]:
    _, files = _dataset_files(collection_id)
    return [json.loads(path.read_text(encoding="utf-8")) for path in files]


def test_annotation_dataset_links_sources_without_copying_assets(client: TestClient):
    source = client.post(
        "/api/collections", json={"name": "raw_uploads", "datasetType": "normal"}
    ).json()
    img1 = _upload_image(client, source["id"], "one.png", (10, 20, 30))
    img2 = _upload_image(client, source["id"], "two.png", (200, 100, 50))
    src_bytes_1 = (blobs_dir() / img1["id"] / "orig.png").read_bytes()
    src_sha_1 = hashlib.sha256(src_bytes_1).hexdigest()
    src_sha_by_asset = {
        img1["id"]: src_sha_1,
        img2["id"]: hashlib.sha256(
            (blobs_dir() / img2["id"] / "orig.png").read_bytes()
        ).hexdigest(),
    }
    assets_before = _db_rows("SELECT id FROM assets ORDER BY id")
    blob_dirs_before = {p.name for p in blobs_dir().iterdir() if p.is_dir()}

    created = _create_annotation_dataset(client, source["id"], [img1["id"], img2["id"]])
    col_id = created["collectionId"]
    assert created["datasetType"] == "annotation"
    assert created["assetCount"] == 2
    assert created["availableAssetCount"] == 2
    assert created["unavailableAssetCount"] == 0
    assert created["annotationCount"] == 3
    assert created["reviewedCount"] == 1
    assert created["sourceCollectionId"] == source["id"]
    assert created["model"] == "privacy-detector-v1"
    assert created["sourceRun"] == "run-001"
    assert created["coordinateSpace"]["space"] == "normalized"
    assert created["storageMode"] == "linked"
    assert created["legacy"] is False
    assert created["writable"] is True
    assert created["linked"] is True

    # Creating an annotation dataset must not insert assets or copy image files.
    assets_after = _db_rows("SELECT id FROM assets ORDER BY id")
    assert {r["id"] for r in assets_after} == {r["id"] for r in assets_before}
    blob_dirs_after = {p.name for p in blobs_dir().iterdir() if p.is_dir()}
    assert blob_dirs_after == blob_dirs_before
    assert (blobs_dir() / img1["id"] / "orig.png").read_bytes() == src_bytes_1

    link_cols = {
        r["name"]
        for r in _db_rows("PRAGMA table_info(annotation_assets)")
    }
    assert "asset_id" not in link_cols
    assert {"collection_id", "source_asset_id", "source_collection_id"} <= link_cols
    links = _db_rows(
        """
        SELECT collection_id, source_asset_id, source_collection_id, source_sha256
        FROM annotation_assets WHERE collection_id = ?
        ORDER BY source_asset_id
        """,
        (col_id,),
    )
    assert {r["source_asset_id"] for r in links} == {img1["id"], img2["id"]}
    assert all(r["collection_id"] == col_id for r in links)
    assert all(r["source_collection_id"] == source["id"] for r in links)
    assert {r["source_asset_id"]: r["source_sha256"] for r in links}[
        img1["id"]
    ] == src_sha_1

    # Workspace assets are not owned by the annotation collection.
    ws = client.get("/api/workspace").json()
    original_col = next(c for c in ws["collections"] if c["id"] == source["id"])
    assert original_col["datasetType"] == "normal"
    source_assets = [a for a in ws["assets"] if a["collectionId"] == source["id"]]
    assert {a["id"] for a in source_assets} == {img1["id"], img2["id"]}
    assert [a for a in ws["assets"] if a["collectionId"] == col_id] == []

    # API resolves the linked source assets and keeps the legacy fields.
    ref_row = next(a for a in created["assets"] if a["sourceAssetId"] == img1["id"])
    assert ref_row["id"] == img1["id"]
    assert ref_row["assetId"] == img1["id"]
    assert ref_row["linked"] is True
    assert ref_row["unavailable"] is False
    assert ref_row["availability"] == "available"
    assert ref_row["sourceCollectionId"] == source["id"]
    assert ref_row["sourceSha256"] == src_sha_1
    assert ref_row["thumbnailUrl"].startswith(f"/media/{img1['id']}/thumb")
    assert ref_row["source"]["assetId"] == img1["id"]
    assert ref_row["annotationCount"] == 2

    # Annotation files exist under the configured data directory with ASCII paths.
    dataset_file, annotation_files = _dataset_files(col_id)
    assert dataset_file.exists()
    assert len(annotation_files) == 3
    for path in [dataset_file, *annotation_files]:
        assert str(path).isascii()
        assert not path.name.startswith(".")
        assert not path.name.endswith(".part")
    assert not [
        p
        for p in (get_data_dir() / "annotations").rglob("*")
        if p.name.endswith(".part")
    ]
    docs = _read_annotation_docs(col_id)
    required = {
        "sourceAssetId",
        "sourceCollectionId",
        "imageSha256",
        "coordinateSpace",
        "label",
        "geometry",
        "confidence",
        "model",
        "sourceRun",
        "reviewed",
    }
    for doc in docs:
        assert required <= set(doc)
        assert doc["sourceCollectionId"] == source["id"]
        assert doc["imageSha256"] == src_sha_by_asset[doc["sourceAssetId"]]
        assert doc["coordinateSpace"]["id"] == "normalized-v1"
        assert doc["geometry"]["kind"] in {"bbox", "seg"}

    # List datasets and read annotations.
    listed = client.get("/api/annotation-datasets").json()
    assert [d["collectionId"] for d in listed] == [col_id]
    assert listed[0]["annotationCount"] == 3
    assert listed[0]["storageMode"] == "linked"
    flat = client.get(f"/api/annotation-datasets/{col_id}/annotations").json()
    assert len(flat) == 3
    one_asset = client.get(
        f"/api/annotation-datasets/{col_id}/annotations",
        params={"assetId": img1["id"]},
    ).json()
    assert len(one_asset) == 2
    assert all(a["sourceAssetId"] == img1["id"] for a in one_asset)
    assert all(a["imageSha256"] == src_sha_1 for a in one_asset)

    # Add, edit, and delete annotations; source image stays untouched.
    added = client.post(
        f"/api/annotation-datasets/{col_id}/annotations",
        json={
            "assetId": img1["id"],
            "label": "hand",
            "geometry": {"kind": "bbox", "x": 0.6, "y": 0.6, "w": 0.2, "h": 0.2},
            "confidence": 0.7,
            "reviewed": False,
        },
    )
    assert added.status_code == 200, added.text
    ann_id = added.json()["id"]
    assert added.json()["sourceAssetId"] == img1["id"]
    assert added.json()["assetId"] == img1["id"]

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

    deleted = client.delete(
        f"/api/annotation-datasets/{col_id}/annotations/{ann_id}"
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True
    after = client.get(f"/api/annotation-datasets/{col_id}").json()
    assert after["annotationCount"] == 3
    assert (blobs_dir() / img1["id"] / "orig.png").read_bytes() == src_bytes_1

    # Invalid geometry is rejected.
    bad_geom = client.post(
        f"/api/annotation-datasets/{col_id}/annotations",
        json={
            "assetId": img1["id"],
            "label": "bad",
            "geometry": {"kind": "bbox", "x": 0.8, "y": 0.8, "w": 0.5, "h": 0.5},
        },
    )
    assert bad_geom.status_code == 422


def test_annotation_files_are_source_of_truth_and_never_overwritten(client: TestClient):
    source = client.post(
        "/api/collections", json={"name": "source_photos", "datasetType": "normal"}
    ).json()
    img = _upload_image(client, source["id"], "photo.png", (12, 34, 56))
    created = _create_annotation_dataset(client, source["id"], [img["id"]])
    col_id = created["collectionId"]
    _, files_before = _dataset_files(col_id)
    assert len(files_before) == 2

    # Simulate a lost DB index: files must rebuild links and annotations.
    conn = sqlite3.connect(str(db_path()))
    try:
        conn.execute("DELETE FROM annotations WHERE collection_id = ?", (col_id,))
        conn.execute("DELETE FROM annotation_assets WHERE collection_id = ?", (col_id,))
        conn.commit()
    finally:
        conn.close()
    rebuilt = client.get(f"/api/annotation-datasets/{col_id}").json()
    assert rebuilt["assetCount"] == 1
    assert rebuilt["annotationCount"] == 2
    assert len(rebuilt["annotations"]) == 2
    assert len(rebuilt["assets"]) == 1
    assert rebuilt["assets"][0]["sourceAssetId"] == img["id"]
    assert {
        a["label"] for a in rebuilt["annotations"]
    } == {"face", "license_plate"}

    # Updating an annotation writes a new revision file, leaving old files intact.
    ann = rebuilt["annotations"][0]
    old_file = next(
        p for p in files_before if p.name == f"{ann['id']}.json"
    )
    old_hash = hashlib.sha256(old_file.read_bytes()).hexdigest()
    updated = client.patch(
        f"/api/annotation-datasets/{col_id}/annotations/{ann['id']}",
        json={"reviewed": True, "label": "face_reviewed"},
    )
    assert updated.status_code == 200, updated.text
    _, files_after_update = _dataset_files(col_id)
    assert len(files_after_update) == 3
    assert old_file.exists()
    assert hashlib.sha256(old_file.read_bytes()).hexdigest() == old_hash

    # Deleting writes a tombstone; old revisions remain and DB read stays deleted.
    deleted = client.delete(
        f"/api/annotation-datasets/{col_id}/annotations/{ann['id']}"
    )
    assert deleted.status_code == 200, deleted.text
    _, files_after_delete = _dataset_files(col_id)
    assert len(files_after_delete) == 4
    tombstone_docs = [
        doc
        for doc in _read_annotation_docs(col_id)
        if doc["id"] == ann["id"] and doc.get("deleted") is True
    ]
    assert len(tombstone_docs) == 1
    after_delete = client.get(f"/api/annotation-datasets/{col_id}").json()
    assert after_delete["annotationCount"] == 1
    assert all(a["id"] != ann["id"] for a in after_delete["annotations"])

    # Publishing to an existing path is refused without modifying the file.
    existing = files_after_delete[0]
    original = existing.read_bytes()
    with pytest.raises(ValueError, match="拒绝覆盖"):
        annotation_service._publish_new_file(existing, b"should not replace")
    assert existing.read_bytes() == original


def test_source_unavailable_states_preserve_annotations_and_links(client: TestClient):
    source = client.post(
        "/api/collections", json={"name": "source_photos", "datasetType": "normal"}
    ).json()
    img1 = _upload_image(client, source["id"], "one.png", (10, 20, 30))
    img2 = _upload_image(client, source["id"], "two.png", (200, 100, 50))
    created = _create_annotation_dataset(client, source["id"], [img1["id"], img2["id"]])
    col_id = created["collectionId"]

    # Trash one source asset and delete the other source file.
    trash = client.post("/api/assets/trash", json={"assetIds": [img1["id"]]})
    assert trash.status_code == 200, trash.text
    img2_path = blobs_dir() / img2["id"] / "orig.png"
    img2_path.unlink()

    detail = client.get(f"/api/annotation-datasets/{col_id}").json()
    assert detail["assetCount"] == 2
    assert detail["availableAssetCount"] == 0
    assert detail["unavailableAssetCount"] == 2
    assert detail["annotationCount"] == 3
    by_source = {a["sourceAssetId"]: a for a in detail["assets"]}
    assert by_source[img1["id"]]["unavailable"] is True
    assert by_source[img1["id"]]["availability"] == "trashed"
    assert by_source[img1["id"]]["unavailableReason"] == "source_asset_trashed"
    assert by_source[img1["id"]]["thumbnailUrl"] is None
    assert by_source[img1["id"]]["annotationCount"] == 2
    assert by_source[img2["id"]]["unavailable"] is True
    assert by_source[img2["id"]]["availability"] == "missing"
    assert by_source[img2["id"]]["unavailableReason"] == "source_file_missing"
    assert by_source[img2["id"]]["annotationCount"] == 1
    assert len(detail["annotations"]) == 3
    flat = client.get(f"/api/annotation-datasets/{col_id}/annotations").json()
    assert len(flat) == 3

    # Default export still writes annotation files and references, no images.
    default_export = client.post(f"/api/annotation-datasets/{col_id}/export")
    assert default_export.status_code == 200, default_export.text
    default_body = default_export.json()
    assert default_body["includeImages"] is False
    assert default_body["embeddedImageCount"] == 0
    assert default_body["layout"] == "annotations-only"
    with zipfile.ZipFile(exports_dir() / default_body["filename"]) as zf:
        names = set(zf.namelist())
        assert not [n for n in names if n.startswith("images/")]
        assert "annotations/0000.json" in names
        assert "annotations/0001.json" in names
        docs = [
            json.loads(zf.read(f"annotations/{idx:04d}.json").decode("utf-8"))
            for idx in range(2)
        ]
        assert {d["availability"] for d in docs} == {"trashed", "missing"}
        assert sum(len(d["annotations"]) for d in docs) == 3

    # Carrying images is explicit and fails when a source is unavailable.
    with_images = client.post(
        f"/api/annotation-datasets/{col_id}/export",
        json={"includeImages": True},
    )
    assert with_images.status_code == 400
    assert "不可用" in with_images.json()["detail"]

    # Restoring the trashed source brings it back without losing annotations.
    restored = client.post("/api/assets/restore", json={"assetIds": [img1["id"]]})
    assert restored.status_code == 200, restored.text
    detail = client.get(f"/api/annotation-datasets/{col_id}").json()
    by_source = {a["sourceAssetId"]: a for a in detail["assets"]}
    assert by_source[img1["id"]]["availability"] == "available"
    assert by_source[img1["id"]]["unavailable"] is False

    # Permanently deleting a source asset leaves the link and annotations intact.
    client.post("/api/assets/trash", json={"assetIds": [img2["id"]]})
    client.delete("/api/assets/trash")
    detail = client.get(f"/api/annotation-datasets/{col_id}").json()
    assert detail["assetCount"] == 2
    assert detail["annotationCount"] == 3
    by_source = {a["sourceAssetId"]: a for a in detail["assets"]}
    assert by_source[img2["id"]]["availability"] == "deleted"
    assert by_source[img2["id"]]["unavailableReason"] == "source_asset_deleted"
    assert by_source[img2["id"]]["annotationCount"] == 1

    # Trashing/deleting the annotation dataset never touches source assets.
    source_path = blobs_dir() / img1["id"] / "orig.png"
    assert source_path.exists()
    trashed_col = client.delete(f"/api/collections/{col_id}")
    assert trashed_col.status_code == 200, trashed_col.text
    source_after = _db_rows("SELECT id, trashed FROM assets WHERE id = ?", (img1["id"],))
    assert source_after[0]["trashed"] == 0
    assert source_path.exists()
    client.delete("/api/assets/trash")
    source_after = _db_rows("SELECT id, trashed FROM assets WHERE id = ?", (img1["id"],))
    assert len(source_after) == 1
    assert source_after[0]["trashed"] == 0
    assert source_path.exists()


def test_annotation_export_manifest_hashes_and_no_overwrite(client: TestClient):
    source = client.post(
        "/api/collections", json={"name": "source_photos", "datasetType": "normal"}
    ).json()
    img = _upload_image(client, source["id"], "photo.png", (12, 34, 56))
    created = _create_annotation_dataset(
        client, source["id"], [img["id"]], name="Privacy Review / 2026"
    )
    col_id = created["collectionId"]
    src_path = blobs_dir() / img["id"] / "orig.png"
    src_bytes = src_path.read_bytes()
    src_sha = hashlib.sha256(src_bytes).hexdigest()

    # Default export: annotation files + source references/hashes only.
    exp1 = client.post(f"/api/annotation-datasets/{col_id}/export")
    assert exp1.status_code == 200, exp1.text
    first = exp1.json()
    assert re.fullmatch(
        r"privacy_review_2026_annotation_\d{8}-\d{6}\.zip", first["filename"]
    )
    assert first["includeImages"] is False
    assert first["embeddedImageCount"] == 0
    assert first["layout"] == "annotations-only"
    zip_path = exports_dir() / first["filename"]
    manifest_path = Path(first["manifestPath"])
    assert zip_path.exists() and manifest_path.exists()
    assert not [p for p in exports_dir().iterdir() if p.name.endswith(".part")]

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema"] == 1
    assert manifest["kind"] == "annotation-export"
    assert manifest["datasetType"] == "annotation"
    assert manifest["source"] == "annotation-dataset"
    assert manifest["includeImages"] is False
    assert manifest["layout"] == "annotations-only"
    assert manifest["imageCount"] == 1
    assert manifest["linkedImageCount"] == 1
    assert manifest["embeddedImageCount"] == 0
    assert manifest["availableImageCount"] == 1
    assert manifest["unavailableImageCount"] == 0
    assert manifest["sourceImages"] == [
        {
            "sourceAssetId": img["id"],
            "sourceCollectionId": source["id"],
            "imageSha256": src_sha,
            "width": 128,
            "height": 192,
            "availability": "available",
            "unavailableReason": "",
            "annotationFile": "annotations/0000.json",
            "embeddedImage": None,
        }
    ]
    assert manifest["sourceRun"] == "run-001"
    assert manifest["model"] == "privacy-detector-v1"
    assert set(manifest["models"]) == {"privacy-detector-v1", "privacy-detector-v2"}
    assert manifest["coordinateSpace"]["space"] == "normalized"
    assert manifest["coordinateSpace"]["origin"] == "top-left"
    assert manifest["annotationCount"] == 2
    assert manifest["reviewedCount"] == 1
    assert "+00:00" in manifest["created_at"] or manifest["created_at"].endswith("Z")
    assert manifest["archive"]["size"] == zip_path.stat().st_size
    assert manifest["archive"]["sha256"] == hashlib.sha256(
        zip_path.read_bytes()
    ).hexdigest()

    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
        assert not [n for n in names if n.startswith("images/")]
        assert "annotations/0000.json" in names
        assert "dataset.json" in names
        for entry in manifest["files"]:
            payload = zf.read(entry["path"])
            assert entry["size"] == len(payload)
            assert entry["sha256"] == hashlib.sha256(payload).hexdigest()
        annotation_doc = json.loads(
            zf.read("annotations/0000.json").decode("utf-8")
        )
        assert annotation_doc["sourceAssetId"] == img["id"]
        assert annotation_doc["sourceCollectionId"] == source["id"]
        assert annotation_doc["imageSha256"] == src_sha
        assert annotation_doc["image"] is None
        assert annotation_doc["coordinateSpace"]["id"] == "normalized-v1"
        assert annotation_doc["source"]["assetId"] == img["id"]
        assert annotation_doc["source"]["sha256"] == src_sha
        assert len(annotation_doc["annotations"]) == 2
        assert {a["label"] for a in annotation_doc["annotations"]} == {
            "face",
            "license_plate",
        }
        assert all(
            {
                "sourceAssetId",
                "sourceCollectionId",
                "imageSha256",
                "coordinateSpace",
                "label",
                "geometry",
                "confidence",
                "model",
                "sourceRun",
                "reviewed",
            }
            <= set(a)
            for a in annotation_doc["annotations"]
        )
        assert any(
            a["geometry"]["kind"] == "seg"
            for a in annotation_doc["annotations"]
        )
        dataset_doc = json.loads(zf.read("dataset.json").decode("utf-8"))
        assert dataset_doc["includeImages"] is False
        assert dataset_doc["assets"][0]["image"] is None
        assert dataset_doc["assets"][0]["sourceAssetId"] == img["id"]
        assert dataset_doc["assets"][0]["imageSha256"] == src_sha
        assert dataset_doc["coordinateSpace"]["space"] == "normalized"

    first_hash = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    first_manifest_hash = hashlib.sha256(manifest_path.read_bytes()).hexdigest()

    # Explicit opt-in to embed source images, with manifest documenting it.
    exp_images = client.post(
        f"/api/collections/{col_id}/export",
        json={"includeImages": True, "prependTrigger": True},
    )
    assert exp_images.status_code == 200, exp_images.text
    second = exp_images.json()
    assert second["filename"] != first["filename"]
    assert second["includeImages"] is True
    assert second["embeddedImageCount"] == 1
    assert second["layout"] == "annotations+images"
    assert hashlib.sha256(zip_path.read_bytes()).hexdigest() == first_hash
    assert hashlib.sha256(manifest_path.read_bytes()).hexdigest() == first_manifest_hash
    second_zip = exports_dir() / second["filename"]
    second_manifest = json.loads(
        Path(second["manifestPath"]).read_text(encoding="utf-8")
    )
    assert second_manifest["includeImages"] is True
    assert second_manifest["layout"] == "annotations+images"
    assert second_manifest["embeddedImageCount"] == 1
    with zipfile.ZipFile(second_zip) as zf:
        names = set(zf.namelist())
        assert "images/0000.png" in names
        assert zf.read("images/0000.png") == src_bytes
        annotation_doc = json.loads(
            zf.read("annotations/0000.json").decode("utf-8")
        )
        assert annotation_doc["image"] == "images/0000.png"
        assert annotation_doc["imageSha256"] == src_sha
        for entry in second_manifest["files"]:
            payload = zf.read(entry["path"])
            assert entry["size"] == len(payload)
            assert entry["sha256"] == hashlib.sha256(payload).hexdigest()

    # Changed source bytes: annotations-only still exports recorded hashes,
    # embedding images refuses to produce an unstable bundle.
    src_path.write_bytes(_png_bytes(color=(99, 88, 77)))
    default_again = client.post(f"/api/annotation-datasets/{col_id}/export")
    assert default_again.status_code == 200, default_again.text
    changed = client.post(
        f"/api/annotation-datasets/{col_id}/export",
        json={"includeImages": True},
    )
    assert changed.status_code == 400
    assert "内容已变化" in changed.json()["detail"]


def test_annotation_dataset_rejected_from_training_and_merges(client: TestClient):
    source = client.post(
        "/api/collections", json={"name": "source_photos", "datasetType": "normal"}
    ).json()
    img = _upload_image(client, source["id"], "photo.png")
    created = _create_annotation_dataset(client, source["id"], [img["id"]])
    col_id = created["collectionId"]

    servers = client.get("/api/workspace").json()["servers"]
    srv_id = servers[0]["id"]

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

    t2i = client.post(
        "/api/collections", json={"name": "plain_t2i", "datasetType": "t2i"}
    ).json()
    bad_patch = client.patch(
        f"/api/collections/{t2i['id']}",
        json={"sourceCollectionIds": [col_id]},
    )
    assert bad_patch.status_code == 400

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

    direct_upload = client.post(
        "/api/assets/upload",
        data={"collectionId": col_id},
        files=[("files", ("direct.png", _png_bytes(), "image/png"))],
    )
    assert direct_upload.status_code == 400
    assert "标注数据集" in direct_upload.json()["detail"]

    from_selection = client.post(
        "/api/collections/from-selection",
        json={
            "name": "bad_annotation",
            "assetIds": [img["id"]],
            "datasetType": "annotation",
        },
    )
    assert from_selection.status_code == 400

    normal_export = client.post(
        f"/api/collections/{source['id']}/export", json={"prependTrigger": True}
    )
    assert normal_export.status_code == 200


def _create_legacy_annotation_database(data_root: Path) -> tuple[str, str, str, str]:
    ensure_dirs()
    image_bytes = _png_bytes(color=(33, 66, 99))
    image_sha = hashlib.sha256(image_bytes).hexdigest()
    source_asset_id = "ast_legacy_src"
    clone_asset_id = "ast_legacy_clone"
    source_col_id = "col-legacy-src"
    annotation_col_id = "col-legacy-ann"
    image_path = blobs_dir() / source_asset_id / "orig.png"
    image_path.parent.mkdir(parents=True, exist_ok=True)
    image_path.write_bytes(image_bytes)

    conn = sqlite3.connect(str(db_path()))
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
        CREATE TABLE assets (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            kind TEXT NOT NULL,
            origin TEXT NOT NULL,
            aspect_ratio TEXT NOT NULL,
            numeric_ratio REAL NOT NULL,
            dimensions TEXT,
            duration_sec INTEGER,
            resolution TEXT,
            model TEXT,
            thinking_level TEXT,
            prompt TEXT,
            ingredient_ids_json TEXT,
            orig_path TEXT NOT NULL,
            current_path TEXT NOT NULL,
            hr_path TEXT,
            thumb_path TEXT,
            sha256 TEXT,
            favorite INTEGER NOT NULL DEFAULT 0,
            collection_id TEXT,
            date_group TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            trashed INTEGER NOT NULL DEFAULT 0,
            trashed_at INTEGER,
            upscaled INTEGER NOT NULL DEFAULT 0,
            upscale_scale TEXT,
            crop_box_json TEXT,
            crop_skipped INTEGER NOT NULL DEFAULT 0,
            caption TEXT NOT NULL DEFAULT '',
            caption_status TEXT NOT NULL DEFAULT 'none',
            caption_model TEXT
        );
        CREATE TABLE annotation_datasets (
            collection_id TEXT PRIMARY KEY,
            source_collection_id TEXT,
            model TEXT NOT NULL DEFAULT '',
            source_run TEXT NOT NULL DEFAULT '',
            coordinate_space TEXT NOT NULL DEFAULT 'normalized',
            created_at INTEGER NOT NULL,
            updated_at INTEGER,
            FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE
        );
        CREATE TABLE annotation_assets (
            collection_id TEXT NOT NULL,
            asset_id TEXT NOT NULL,
            source_asset_id TEXT NOT NULL,
            source_collection_id TEXT,
            source_sha256 TEXT NOT NULL DEFAULT '',
            image_path TEXT NOT NULL,
            width INTEGER,
            height INTEGER,
            created_at INTEGER NOT NULL,
            PRIMARY KEY (collection_id, asset_id),
            FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE,
            FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE
        );
        CREATE TABLE annotations (
            id TEXT PRIMARY KEY,
            collection_id TEXT NOT NULL,
            asset_id TEXT NOT NULL,
            source_asset_id TEXT NOT NULL DEFAULT '',
            label TEXT NOT NULL,
            geometry_kind TEXT NOT NULL CHECK (geometry_kind IN ('seg', 'bbox')),
            geometry_json TEXT NOT NULL,
            confidence REAL,
            model TEXT NOT NULL DEFAULT '',
            source_run TEXT NOT NULL DEFAULT '',
            reviewed INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE,
            FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE
        );
        """
    )
    conn.execute(
        """
        INSERT INTO collections (
            id, name, parent_id, favorite, date_group, created_at, updated_at,
            trashed, expanded, dataset_type, trigger_word, scheme, caption_mode
        ) VALUES (?, 'legacy_source', NULL, 0, '今天', 1000, 1000, 0, 1, 'normal', '', 'style', 'long')
        """,
        (source_col_id,),
    )
    conn.execute(
        """
        INSERT INTO collections (
            id, name, parent_id, favorite, date_group, created_at, updated_at,
            trashed, expanded, dataset_type, trigger_word, scheme, caption_mode
        ) VALUES (?, 'legacy_annotation', NULL, 0, '今天', 2000, 2000, 0, 1, 'annotation', '', 'style', 'long')
        """,
        (annotation_col_id,),
    )
    for asset_id, col_id in (
        (source_asset_id, source_col_id),
        (clone_asset_id, annotation_col_id),
    ):
        conn.execute(
            """
            INSERT INTO assets (
                id, title, kind, origin, aspect_ratio, numeric_ratio, dimensions,
                resolution, orig_path, current_path, thumb_path, sha256,
                favorite, collection_id, date_group, created_at, trashed,
                upscaled, crop_skipped, caption, caption_status
            ) VALUES (?, 'legacy.png', 'image', 'uploaded', '2:3', 0.6667,
                      '128x192', '1K', ?, ?, ?, ?, 0, ?, '今天', 1000, 0, 0, 0, '', 'none')
            """,
            (
                asset_id,
                str(image_path),
                str(image_path),
                str(image_path),
                image_sha,
                col_id,
            ),
        )
    conn.execute(
        """
        INSERT INTO annotation_datasets (
            collection_id, source_collection_id, model, source_run,
            coordinate_space, created_at, updated_at
        ) VALUES (?, ?, 'legacy-model', 'legacy-run', 'normalized', 2000, 2000)
        """,
        (annotation_col_id, source_col_id),
    )
    conn.execute(
        """
        INSERT INTO annotation_assets (
            collection_id, asset_id, source_asset_id, source_collection_id,
            source_sha256, image_path, width, height, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, 128, 192, 2000)
        """,
        (
            annotation_col_id,
            clone_asset_id,
            source_asset_id,
            source_col_id,
            image_sha,
            str(image_path),
        ),
    )
    conn.execute(
        """
        INSERT INTO annotations (
            id, collection_id, asset_id, source_asset_id, label,
            geometry_kind, geometry_json, confidence, model, source_run,
            reviewed, created_at, updated_at
        ) VALUES (?, ?, ?, ?, 'face', 'bbox',
                  '{"kind":"bbox","x":0.1,"y":0.2,"w":0.3,"h":0.4}',
                  0.9, 'legacy-model', 'legacy-run', 0, 2000, 2000)
        """,
        ("ann_legacy_0001", annotation_col_id, clone_asset_id, source_asset_id),
    )
    conn.commit()
    conn.close()
    return source_col_id, annotation_col_id, source_asset_id, clone_asset_id


def test_legacy_annotation_dataset_readonly_compat_and_dry_run_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    data_root = tmp_path / "legacy_annotation_data"
    monkeypatch.setenv("LATENT_FORGE_DATA_DIR", str(data_root))
    db._INITIALIZED_PATH = None
    (
        source_col_id,
        annotation_col_id,
        source_asset_id,
        clone_asset_id,
    ) = _create_legacy_annotation_database(data_root)

    with TestClient(app) as tc:
        # Old cloned assets stay intact; the dataset is readable but read-only.
        detail = tc.get(f"/api/annotation-datasets/{annotation_col_id}").json()
        assert detail["storageMode"] == "legacy-cloned"
        assert detail["legacy"] is True
        assert detail["writable"] is False
        assert detail["assetCount"] == 1
        assert detail["annotationCount"] == 1
        assert detail["assets"][0]["sourceAssetId"] == source_asset_id
        assert detail["assets"][0]["assetId"] == clone_asset_id
        assert detail["assets"][0]["legacyAssetId"] == clone_asset_id
        assert detail["assets"][0]["availability"] == "available"
        assert detail["annotations"][0]["sourceAssetId"] == source_asset_id
        assert detail["annotations"][0]["assetId"] == clone_asset_id

        asset_ids = {
            r["id"]
            for r in _db_rows("SELECT id FROM assets ORDER BY id")
        }
        assert {source_asset_id, clone_asset_id} <= asset_ids
        assert (blobs_dir() / source_asset_id / "orig.png").exists()

        # Writes to the legacy dataset are refused with a migration hint.
        write = tc.post(
            f"/api/annotation-datasets/{annotation_col_id}/annotations",
            json={
                "assetId": source_asset_id,
                "label": "hand",
                "geometry": {"kind": "bbox", "x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1},
            },
        )
        assert write.status_code == 400
        assert "只读兼容" in write.json()["detail"]

        # Dry-run reports the plan without creating files or changing storage mode.
        dry = tc.post("/api/annotation-datasets/migrate", json={"dryRun": True})
        assert dry.status_code == 200, dry.text
        dry_body = dry.json()
        assert dry_body["dryRun"] is True
        assert dry_body["migratedCount"] == 0
        assert len(dry_body["datasets"]) == 1
        assert dry_body["datasets"][0]["status"] == "would-migrate"
        assert not (get_data_dir() / "annotations" / annotation_col_id).exists()
        still_legacy = tc.get(f"/api/annotation-datasets/{annotation_col_id}").json()
        assert still_legacy["storageMode"] == "legacy-cloned"

        # Explicit migration writes annotation files and preserves source + clones.
        migrated = tc.post(
            "/api/annotation-datasets/migrate", params={"dryRun": "false"}
        )
        assert migrated.status_code == 200, migrated.text
        migrated_body = migrated.json()
        assert migrated_body["dryRun"] is False
        assert migrated_body["migratedCount"] == 1
        assert migrated_body["datasets"][0]["status"] == "migrated"
        assert migrated_body["datasets"][0]["preservedClonedAssetIds"] == [
            clone_asset_id
        ]
        dataset_file, annotation_files = _dataset_files(annotation_col_id)
        assert dataset_file.exists()
        assert len(annotation_files) == 1
        doc = json.loads(annotation_files[0].read_text(encoding="utf-8"))
        assert doc["sourceAssetId"] == source_asset_id
        assert doc["sourceCollectionId"] == source_col_id
        assert doc["label"] == "face"

        after = tc.get(f"/api/annotation-datasets/{annotation_col_id}").json()
        assert after["storageMode"] == "linked"
        assert after["legacy"] is False
        assert after["writable"] is True
        assert after["annotationCount"] == 1
        assert after["annotations"][0]["sourceAssetId"] == source_asset_id
        assert after["assets"][0]["sourceAssetId"] == source_asset_id

        asset_ids_after = {
            r["id"]
            for r in _db_rows("SELECT id FROM assets ORDER BY id")
        }
        assert {source_asset_id, clone_asset_id} <= asset_ids_after
        assert (blobs_dir() / source_asset_id / "orig.png").exists()

        # Migrated dataset accepts new annotations; repeat migration is a no-op.
        added = tc.post(
            f"/api/annotation-datasets/{annotation_col_id}/annotations",
            json={
                "assetId": source_asset_id,
                "label": "hand",
                "geometry": {"kind": "bbox", "x": 0.2, "y": 0.2, "w": 0.2, "h": 0.2},
            },
        )
        assert added.status_code == 200, added.text
        again = tc.post(
            "/api/annotation-datasets/migrate", params={"dryRun": "true"}
        ).json()
        assert again["datasets"] == []
        assert again["migratedCount"] == 0

        # Trashing the migrated dataset still leaves the source asset untouched.
        tc.delete(f"/api/collections/{annotation_col_id}")
        source_row = _db_rows(
            "SELECT id, trashed FROM assets WHERE id = ?", (source_asset_id,)
        )
        assert source_row[0]["trashed"] == 0
        assert (blobs_dir() / source_asset_id / "orig.png").exists()
    db._INITIALIZED_PATH = None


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
        link_cols = {
            r["name"]
            for r in check.execute("PRAGMA table_info(annotation_assets)").fetchall()
        }
        assert "source_asset_id" in link_cols
        assert "asset_id" not in link_cols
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
        assert created["storageMode"] == "linked"
    db._INITIALIZED_PATH = None
