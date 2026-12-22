"""Backend tests for Mask Desk (遮一下): masking engine and workspace bridge."""

from __future__ import annotations

import base64
import hashlib
import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend import db
from backend.main import app


def _pattern_png(width: int = 320, height: int = 200) -> bytes:
    image = Image.new("RGB", (width, height))
    pixels = image.load()
    for y in range(height):
        for x in range(width):
            pixels[x, y] = ((x * 3) % 256, (y * 4) % 256, ((x + y) * 2) % 256)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _decode_b64_image(encoded: str) -> Image.Image:
    image = Image.open(io.BytesIO(base64.b64decode(encoded)))
    image.load()
    return image


def _create_collection(
    client: TestClient, name: str, parent_id: str | None = None, **extra
) -> dict:
    response = client.post(
        "/api/collections",
        json={"name": name, "parentId": parent_id, "datasetType": "normal", **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _upload_image(
    client: TestClient,
    collection_id: str | None,
    filename: str = "source.png",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> dict:
    raw = data or _pattern_png()
    form = {"collectionId": collection_id} if collection_id else {}
    response = client.post(
        "/api/assets/upload",
        files=[("files", (filename, raw, "image/png"))],
        data=form,
        headers=headers or {},
    )
    assert response.status_code == 200, response.text
    return response.json()["assets"][0]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_root = tmp_path / "mask_desk_data"
    monkeypatch.setenv("LATENT_FORGE_DATA_DIR", str(data_root))
    db._INITIALIZED_PATH = None
    with TestClient(app) as tc:
        yield tc
    db._INITIALIZED_PATH = None


def test_mask_desk_sessions_masks_preview_and_workspace_export(
    client: TestClient, tmp_path: Path
):
    collection = _create_collection(client, "来源集合")
    source_one = _upload_image(
        client, collection["id"], "source.png", _pattern_png(320, 200)
    )
    source_two = _upload_image(
        client, collection["id"], "second.png", _pattern_png(240, 160)
    )
    original_one = client.get(f"/media/{source_one['id']}").content
    original_two = client.get(f"/media/{source_two['id']}").content

    listed = client.get("/api/mask-desk/collections")
    assert listed.status_code == 200
    listed_body = listed.json()
    row = next(
        item for item in listed_body["collections"] if item["id"] == collection["id"]
    )
    assert row["name"] == "来源集合"
    assert row["path"] == "根 / 来源集合"
    assert row["imageCount"] == 2
    assert row["directImageCount"] == 2
    assert listed_body["workspaceId"]

    opened_asset = client.post(
        "/api/mask-desk/sessions/open-asset",
        json={"assetId": source_one["id"], "maxDimension": 200},
    )
    assert opened_asset.status_code == 200, opened_asset.text
    session = opened_asset.json()
    session_id = session["sessionId"]
    assert session["original"]["width"] == 320
    assert session["original"]["height"] == 200
    assert session["preview"]["width"] == 200
    assert session["preview"]["height"] == 125
    original_preview = _decode_b64_image(session["previewBase64"]).convert("RGB")
    assert original_preview.size == (200, 125)

    regions = [
        {
            "mode": "mosaic",
            "shape": "rect",
            "x": 8,
            "y": 8,
            "width": 36,
            "height": 28,
            "pixelSize": 12,
        },
        {
            "mode": "blur",
            "shape": "ellipse",
            "x": 52,
            "y": 8,
            "width": 44,
            "height": 28,
            "blurRadius": 8,
        },
        {
            "mode": "heart",
            "x": 104,
            "y": 8,
            "width": 36,
            "height": 36,
            "color": "#ff0000",
        },
        {
            "mode": "bar",
            "shape": "rect",
            "x": 146,
            "y": 8,
            "width": 40,
            "height": 12,
            "color": "#123456",
        },
        {
            "mode": "bar",
            "shape": "polygon",
            "points": [[145, 50], [190, 50], [190, 68], [145, 68]],
            "color": "#00ff00",
        },
    ]
    applied = client.post(
        f"/api/mask-desk/sessions/{session_id}/masks",
        json={"regions": regions},
    )
    assert applied.status_code == 200, applied.text
    applied_body = applied.json()
    assert len(applied_body["addedMasks"]) == 5
    assert len(applied_body["addedMaskIds"]) == 5
    assert applied_body["maskCount"] == 5
    assert applied_body["addedMasks"][2]["mode"] == "heart"
    assert applied_body["addedMasks"][2]["shape"] == "rect"
    masked_preview = _decode_b64_image(applied_body["previewBase64"]).convert("RGB")
    assert masked_preview.size == (200, 125)
    assert masked_preview.tobytes() != original_preview.tobytes()
    assert masked_preview.getpixel((160, 12)) == (0x12, 0x34, 0x56)
    assert masked_preview.getpixel((165, 59)) == (0x00, 0xFF, 0x00)

    bad_region = client.post(
        f"/api/mask-desk/sessions/{session_id}/masks",
        json={"regions": [{"mode": "laser", "x": 1, "y": 1, "width": 5, "height": 5}]},
    )
    assert bad_region.status_code == 400

    preview_res = client.get(f"/api/mask-desk/sessions/{session_id}/preview")
    assert preview_res.status_code == 200
    assert preview_res.json()["maskCount"] == 5
    assert _decode_b64_image(preview_res.json()["previewBase64"]).size == (200, 125)

    # Open the source collection (read-only) before exporting anything so the
    # snapshot contains exactly the two original images.
    opened_collection = client.post(
        "/api/mask-desk/sessions/open-collection",
        json={"collectionId": collection["id"], "maxDimension": 200, "maxImages": 10},
    )
    assert opened_collection.status_code == 200, opened_collection.text
    opened_body = opened_collection.json()
    assert opened_body["totalImages"] == 2
    assert len(opened_body["images"]) == 2
    assert opened_body["collection"]["id"] == collection["id"]
    batch_session_ids = [entry["sessionId"] for entry in opened_body["images"]]
    assert all(entry["previewBase64"] for entry in opened_body["images"])

    assets_before = len(client.get("/api/workspace").json()["assets"])
    single_payload = {
        "sessionId": session_id,
        "targetCollectionId": collection["id"],
        "format": "jpeg",
        "quality": 90,
        "operationId": "single-op-1",
    }
    single_export = client.post("/api/mask-desk/export", json=single_payload)
    assert single_export.status_code == 200, single_export.text
    single = single_export.json()
    assert single["complete"] is True
    assert single["createdCollection"] is False
    assert single["reusedExistingCollection"] is True
    assert single["collection"]["id"] == collection["id"]
    assert single["collectionPath"] == "根 / 来源集合"
    assert len(single["uploaded"]) == 1
    uploaded_one = single["uploaded"][0]
    assert uploaded_one["filename"] == "source-masked.jpg"
    assert uploaded_one["width"] == 320 and uploaded_one["height"] == 200
    new_asset_id = uploaded_one["assetId"]
    assert new_asset_id != source_one["id"]
    assert not single["failed"]

    workspace_after_single = client.get("/api/workspace").json()
    assert len(workspace_after_single["assets"]) == assets_before + 1
    new_asset = next(
        asset for asset in workspace_after_single["assets"] if asset["id"] == new_asset_id
    )
    assert new_asset["collectionId"] == collection["id"]
    exported_media = client.get(f"/media/{new_asset_id}")
    assert exported_media.status_code == 200
    exported_image = Image.open(io.BytesIO(exported_media.content))
    assert exported_image.size == (320, 200)

    # Source assets are untouched; retrying the same operation is idempotent.
    assert (
        _sha256(client.get(f"/media/{source_one['id']}").content)
        == _sha256(original_one)
    )
    assert (
        _sha256(client.get(f"/media/{source_two['id']}").content)
        == _sha256(original_two)
    )
    repeated = client.post("/api/mask-desk/export", json=single_payload)
    assert repeated.status_code == 200, repeated.text
    repeated_body = repeated.json()
    assert repeated_body["alreadyCompleted"] is True
    assert repeated_body["uploaded"][0]["assetId"] == new_asset_id
    assert len(client.get("/api/workspace").json()["assets"]) == assets_before + 1

    replaced = client.post(
        f"/api/mask-desk/sessions/{session_id}/masks",
        json={
            "regions": [
                {
                    "mode": "bar",
                    "shape": "rect",
                    "x": 0,
                    "y": 0,
                    "width": 20,
                    "height": 10,
                    "color": "#abcdef",
                }
            ],
            "replace": True,
        },
    )
    assert replaced.status_code == 200
    assert replaced.json()["maskCount"] == 1
    assert len(replaced.json()["addedMaskIds"]) == 1

    # Batch-export the two collection sessions to a new collection.
    assets_before_batch = len(client.get("/api/workspace").json()["assets"])
    batch_payload = {
        "sessionIds": batch_session_ids,
        "collectionName": "批量输出",
        "datasetType": "t2i",
        "format": "png",
        "operationId": "batch-op-1",
    }
    batch_res = client.post("/api/mask-desk/export", json=batch_payload)
    assert batch_res.status_code == 200, batch_res.text
    batch = batch_res.json()
    assert batch["complete"] is True
    assert batch["createdCollection"] is True
    assert batch["reusedCollection"] is False
    assert batch["collection"]["datasetType"] == "t2i"
    assert batch["collectionPath"] == "根 / 批量输出"
    assert len(batch["uploaded"]) == 2
    assert not batch["failed"]
    batch_collection_id = batch["collection"]["id"]
    batch_asset_ids = [entry["assetId"] for entry in batch["uploaded"]]
    assert len(set(batch_asset_ids)) == 2
    assert not ({source_one["id"], source_two["id"], new_asset_id} & set(batch_asset_ids))
    for entry in batch["uploaded"]:
        assert entry["filename"].endswith("-masked.png")
        assert entry["width"] > 0 and entry["height"] > 0
    workspace_after_batch = client.get("/api/workspace").json()
    assert len(workspace_after_batch["assets"]) == assets_before_batch + 2
    assert {
        asset["id"]
        for asset in workspace_after_batch["assets"]
        if asset["collectionId"] == batch_collection_id
    } == set(batch_asset_ids)
    new_collections = client.get("/api/mask-desk/collections").json()["collections"]
    assert any(
        item["id"] == batch_collection_id and item["imageCount"] == 2
        for item in new_collections
    )

    batch_retry = client.post("/api/mask-desk/export", json=batch_payload)
    assert batch_retry.status_code == 200, batch_retry.text
    retry_body = batch_retry.json()
    assert retry_body["alreadyCompleted"] is True
    assert retry_body["createdCollection"] is False
    assert retry_body["reusedCollection"] is True
    assert retry_body["collection"]["id"] == batch_collection_id
    assert [entry["assetId"] for entry in retry_body["uploaded"]] == batch_asset_ids
    assert len(client.get("/api/workspace").json()["assets"]) == assets_before_batch + 2

    forced = client.post(
        "/api/mask-desk/export", json={**batch_payload, "forceNew": True}
    )
    assert forced.status_code == 200, forced.text
    forced_body = forced.json()
    assert forced_body["createdCollection"] is True
    assert forced_body["collection"]["id"] != batch_collection_id
    assert forced_body["collection"]["name"] != batch["collection"]["name"]
    assert len(forced_body["uploaded"]) == 2
    assert not (
        {entry["assetId"] for entry in forced_body["uploaded"]} & set(batch_asset_ids)
    )
    assert len(client.get("/api/workspace").json()["assets"]) == assets_before_batch + 4

    child_export = client.post(
        "/api/mask-desk/export",
        json={
            "sessionId": batch_session_ids[0],
            "parentId": collection["id"],
            "collectionName": "子输出",
            "datasetType": "normal",
            "format": "png",
            "operationId": "child-op-1",
        },
    )
    assert child_export.status_code == 200, child_export.text
    child_body = child_export.json()
    assert child_body["complete"] is True
    assert child_body["collection"]["parentId"] == collection["id"]
    assert child_body["collectionPath"] == "根 / 来源集合 / 子输出"

    closed = client.delete(f"/api/mask-desk/sessions/{session_id}")
    assert closed.status_code == 200 and closed.json()["closed"] is True
    assert client.get(f"/api/mask-desk/sessions/{session_id}/preview").status_code == 404


def test_asset_mask_data_upload_update_and_base_media(client: TestClient):
    collection = _create_collection(client, "可编辑打码数据集")
    base_bytes = _pattern_png(160, 120)
    source = Image.open(io.BytesIO(base_bytes)).convert("RGB")
    masked = source.copy()
    for x in range(40, 100):
        for y in range(30, 60):
            masked.putpixel((x, y), (0, 0, 0))
    masked_buffer = io.BytesIO()
    masked.save(masked_buffer, format="PNG")
    masked_bytes = masked_buffer.getvalue()

    first_mask = [
        {
            "id": "effect-1",
            "type": "bar",
            "mode": "line",
            "start": {"x": 0.1, "y": 0.25},
            "end": {"x": 0.7, "y": 0.25},
            "width": 0.12,
            "strength": 100,
            "color": "#000000",
        }
    ]
    uploaded = client.post(
        "/api/assets/upload",
        files=[
            ("files", ("source-masked.png", masked_bytes, "image/png")),
            ("maskBase", ("source.png", base_bytes, "image/png")),
        ],
        data={
            "collectionId": collection["id"],
            "maskData": json.dumps(first_mask),
        },
    )
    assert uploaded.status_code == 200, uploaded.text
    asset = uploaded.json()["assets"][0]
    assert asset["maskData"] == first_mask
    assert asset["maskBaseUrl"]
    assert client.get(f"/media/{asset['id']}").content == masked_bytes
    assert client.get(f"/media/{asset['id']}/mask-base").content == base_bytes

    updated = masked.copy()
    for x in range(80, 130):
        for y in range(50, 90):
            updated.putpixel((x, y), (20, 120, 220))
    updated_buffer = io.BytesIO()
    updated.save(updated_buffer, format="PNG")
    updated_bytes = updated_buffer.getvalue()
    next_mask = [
        {
            "id": "effect-2",
            "type": "mosaic",
            "mode": "brush",
            "points": [{"x": 0.5, "y": 0.5}],
            "radius": 0.08,
            "strength": 60,
        }
    ]
    saved = client.post(
        f"/api/assets/{asset['id']}/mask",
        files=[
            ("image", ("source-masked.png", updated_bytes, "image/png")),
            ("maskBase", ("source.png", base_bytes, "image/png")),
        ],
        data={"maskData": json.dumps(next_mask)},
    )
    assert saved.status_code == 200, saved.text
    saved_asset = saved.json()
    assert saved_asset["id"] == asset["id"]
    assert saved_asset["maskData"] == next_mask
    assert saved_asset["maskBaseUrl"]
    assert client.get(f"/media/{asset['id']}").content == updated_bytes
    assert client.get(f"/media/{asset['id']}/orig").content == masked_bytes
    assert client.get(f"/media/{asset['id']}/mask-base").content == base_bytes

    invalid = client.post(
        f"/api/assets/{asset['id']}/mask",
        files=[("image", ("source-masked.png", updated_bytes, "image/png"))],
        data={"maskData": "not-json"},
    )
    assert invalid.status_code == 400

    # A raster base uploaded with a non-raster filename is saved by its real
    # format, while SVG bytes are rejected instead of being stored as .png.
    relabeled_base = client.post(
        "/api/assets/upload",
        files=[
            ("files", ("relabeled-masked.png", masked_bytes, "image/png")),
            ("maskBase", ("source.svg", base_bytes, "image/svg+xml")),
        ],
        data={"maskData": json.dumps(first_mask)},
    )
    assert relabeled_base.status_code == 200, relabeled_base.text
    relabeled_asset = relabeled_base.json()["assets"][0]
    relabeled_base_res = client.get(
        f"/media/{relabeled_asset['id']}/mask-base"
    )
    assert relabeled_base_res.status_code == 200
    assert relabeled_base_res.headers["content-type"].startswith("image/png")
    assert relabeled_base_res.content == base_bytes

    svg_base = client.post(
        "/api/assets/upload",
        files=[
            ("files", ("svg-masked.png", masked_bytes, "image/png")),
            (
                "maskBase",
                (
                    "source.svg",
                    b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>',
                    "image/svg+xml",
                ),
            ),
        ],
        data={"maskData": json.dumps(first_mask)},
    )
    assert svg_base.status_code == 400


def test_mask_desk_local_image_export_image_and_overwrite_guard(
    client: TestClient, tmp_path: Path
):
    source_path = tmp_path / "local_source.png"
    source_bytes = _pattern_png(240, 160)
    source_path.write_bytes(source_bytes)
    opened = client.post(
        "/api/mask-desk/sessions/open-image",
        json={"path": str(source_path), "maxDimension": 240},
    )
    assert opened.status_code == 200, opened.text
    session_id = opened.json()["sessionId"]
    assert opened.json()["original"]["width"] == 240
    assert opened.json()["original"]["height"] == 160
    applied = client.post(
        f"/api/mask-desk/sessions/{session_id}/masks",
        json={
            "regions": [
                {
                    "mode": "bar",
                    "shape": "rect",
                    "x": 20,
                    "y": 20,
                    "width": 80,
                    "height": 16,
                    "color": "#102030",
                }
            ]
        },
    )
    assert applied.status_code == 200

    output_path = tmp_path / "local-masked.png"
    exported = client.post(
        f"/api/mask-desk/sessions/{session_id}/export-image",
        json={"outputPath": str(output_path), "format": "png"},
    )
    assert exported.status_code == 200, exported.text
    assert exported.json()["outputPath"] == str(output_path.resolve())
    assert exported.json()["width"] == 240 and exported.json()["height"] == 160
    out_image = Image.open(output_path).convert("RGB")
    assert out_image.size == (240, 160)
    assert out_image.getpixel((40, 26)) == (0x10, 0x20, 0x30)

    refused = client.post(
        f"/api/mask-desk/sessions/{session_id}/export-image",
        json={"outputPath": str(source_path), "format": "png"},
    )
    assert refused.status_code == 400
    assert source_path.read_bytes() == source_bytes

    closed = client.delete(f"/api/mask-desk/sessions/{session_id}")
    assert closed.status_code == 200


def test_mask_desk_rejects_unsafe_targets_and_isolates_workspaces(
    client: TestClient, tmp_path: Path
):
    source_collection = _create_collection(client, "安全来源")
    source_asset = _upload_image(
        client, source_collection["id"], "safe.png", _pattern_png(160, 120)
    )
    other_collection = _create_collection(client, "其他集合")
    opened = client.post(
        "/api/mask-desk/sessions/open-asset",
        json={"assetId": source_asset["id"], "maxDimension": 160},
    )
    assert opened.status_code == 200
    session_id = opened.json()["sessionId"]

    annotation = client.post(
        "/api/collections",
        json={"name": "标注只读", "parentId": None, "datasetType": "annotation"},
    )
    assert annotation.status_code == 200, annotation.text
    annotation_id = annotation.json()["id"]

    open_annotation = client.post(
        "/api/mask-desk/sessions/open-collection",
        json={"collectionId": annotation_id},
    )
    assert open_annotation.status_code == 400
    assert "Annotation" in open_annotation.json()["detail"]

    export_annotation = client.post(
        "/api/mask-desk/export",
        json={"sessionId": session_id, "targetCollectionId": annotation_id},
    )
    assert export_annotation.status_code == 400

    create_under_annotation = client.post(
        "/api/mask-desk/export",
        json={
            "sessionId": session_id,
            "parentId": annotation_id,
            "collectionName": "不允许的子集合",
        },
    )
    assert create_under_annotation.status_code == 400
    assert "标注数据集" in create_under_annotation.json()["detail"]

    merged = client.post(
        "/api/collections",
        json={
            "name": "合并只读",
            "parentId": None,
            "datasetType": "t2i",
            "sourceCollectionIds": [source_collection["id"], other_collection["id"]],
        },
    )
    assert merged.status_code == 200, merged.text
    merged_id = merged.json()["id"]
    export_merged = client.post(
        "/api/mask-desk/export",
        json={"sessionId": session_id, "targetCollectionId": merged_id},
    )
    assert export_merged.status_code == 400

    client.delete(f"/api/collections/{other_collection['id']}")
    export_trashed = client.post(
        "/api/mask-desk/export",
        json={"sessionId": session_id, "targetCollectionId": other_collection["id"]},
    )
    assert export_trashed.status_code == 400

    before_assets_count = len(client.get("/api/workspace").json()["assets"])
    new_export = client.post(
        "/api/mask-desk/export",
        json={"sessionIds": [session_id], "collectionName": "合法新集合"},
    )
    assert new_export.status_code == 200, new_export.text
    assert new_export.json()["complete"] is True
    assert len(client.get("/api/workspace").json()["assets"]) == before_assets_count + 1

    # Workspace isolation: another workspace cannot see this collection or export
    # a session created in the first workspace.
    created_ws = client.post("/api/workspaces", json={"name": "隔离工作区"})
    assert created_ws.status_code == 200, created_ws.text
    other_workspace_id = created_ws.json()["workspace"]["id"]
    headers = {"X-Workspace-Id": other_workspace_id}
    listed_other = client.get("/api/mask-desk/collections", headers=headers)
    assert listed_other.status_code == 200
    assert all(
        row["id"] != source_collection["id"]
        for row in listed_other.json()["collections"]
    )
    cross_open = client.post(
        "/api/mask-desk/sessions/open-asset",
        json={"assetId": source_asset["id"]},
        headers=headers,
    )
    assert cross_open.status_code == 404
    cross_export = client.post(
        "/api/mask-desk/export",
        json={"sessionId": session_id, "collectionName": "跨区导出"},
        headers=headers,
    )
    assert cross_export.status_code == 400
    assert "workspace" in cross_export.json()["detail"].lower()

    client.delete(f"/api/mask-desk/sessions/{session_id}")
    for entry in opened.json().get("images", []):
        if entry.get("sessionId"):
            client.delete(f"/api/mask-desk/sessions/{entry['sessionId']}")
