"""Tests for in-place collection duplication (copy/paste collections)."""

from __future__ import annotations

import io
import json
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend import db
from backend.main import app
from backend.services.annotation_store import annotations_dir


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
    client: TestClient,
    col_id: str | None,
    name: str,
    color=(40, 90, 140),
    *,
    mask_data: list[dict] | None = None,
    mask_base: bytes | None = None,
) -> dict:
    data = {}
    if col_id is not None:
        data["collectionId"] = col_id
    if mask_data is not None:
        data["maskData"] = json.dumps(mask_data)
    files = [("files", (name, _png_bytes(color=color), "image/png"))]
    if mask_base is not None:
        files.append(("maskBase", ("base.png", mask_base, "image/png")))
    resp = client.post("/api/assets/upload", data=data, files=files)
    assert resp.status_code == 200, resp.text
    return resp.json()["assets"][0]


def test_duplicate_collection_in_place_copies_metadata_assets_and_subtree(
    client: TestClient,
):
    parent = client.post("/api/collections", json={"name": "Parent"}).json()
    child = client.post(
        "/api/collections",
        json={
            "name": "角色写真",
            "parentId": parent["id"],
            "datasetType": "t2i",
        },
    ).json()
    client.patch(
        f"/api/collections/{child['id']}",
        json={
            "triggerWord": "trig",
            "scheme": "anime_character",
            "captionMode": "tags",
        },
    )
    grandchild = client.post(
        "/api/collections",
        json={"name": "子场景", "parentId": child["id"]},
    ).json()

    mask_regions = [
        {
            "id": "m1",
            "mode": "mosaic",
            "x": 0.1,
            "y": 0.2,
            "width": 0.3,
            "height": 0.25,
            "intensity": 14,
            "color": "#00ff00",
        }
    ]
    base_bytes = _png_bytes(128, 192, (10, 20, 30))
    a1 = _upload_image(
        client,
        child["id"],
        "a1.png",
        color=(10, 20, 30),
        mask_data=mask_regions,
        mask_base=base_bytes,
    )
    a2 = _upload_image(client, child["id"], "a2.png", color=(200, 100, 50))
    g1 = _upload_image(client, grandchild["id"], "g1.png", color=(70, 180, 90))

    client.patch(f"/api/assets/{a1['id']}", json={"caption": "red apple"})
    client.patch(f"/api/assets/{a2['id']}", json={"caption": "blue sky"})
    crop = client.post(
        f"/api/assets/{a2['id']}/crop",
        json={"x": 10, "y": 10, "w": 50, "h": 50},
    )
    assert crop.status_code == 200, crop.text

    # In-place duplicate: no parentId -> stays under Parent.
    resp = client.post(f"/api/collections/{child['id']}/duplicate", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    copied = body["collection"]
    assert copied["id"] != child["id"]
    assert copied["name"] == "角色写真 副本"
    assert copied["parentId"] == parent["id"]
    assert copied["datasetType"] == "t2i"
    assert copied["triggerWord"] == "trig"
    assert copied["scheme"] == "anime_character"
    assert copied["captionMode"] == "tags"
    assert copied["updatedAt"] >= copied["createdAt"]

    assert len(body["collections"]) == 2
    copied_child = next(c for c in body["collections"] if c["id"] != copied["id"])
    assert copied_child["name"] == "子场景"
    assert copied_child["parentId"] == copied["id"]

    assert len(body["assets"]) == 3
    copied_by_title = {a["title"]: a for a in body["assets"]}
    assert set(copied_by_title) == {"a1.png", "a2.png", "g1.png"}

    cp_a1 = copied_by_title["a1.png"]
    cp_a2 = copied_by_title["a2.png"]
    cp_g1 = copied_by_title["g1.png"]
    assert cp_a1["collectionId"] == copied["id"]
    assert cp_a2["collectionId"] == copied["id"]
    assert cp_g1["collectionId"] == copied_child["id"]
    assert cp_a1["id"] != a1["id"]
    assert cp_a2["id"] != a2["id"]
    assert cp_g1["id"] != g1["id"]
    assert cp_a1["caption"] == "red apple"
    assert cp_a2["caption"] == "blue sky"
    assert cp_a1["maskData"] == mask_regions
    assert cp_a1["maskBaseUrl"]
    assert client.get(f"/media/{cp_a1['id']}/mask-base").content == base_bytes
    assert cp_a2["cropBox"] == crop.json()["cropBox"]

    # Cloned media files are independent copies (serving works after source delete).
    assert client.get(f"/media/{cp_a1['id']}").status_code == 200
    assert client.get(f"/media/{cp_a1['id']}/orig").status_code == 200
    assert client.get(f"/media/{cp_a2['id']}").status_code == 200
    with db.get_conn() as conn:
        src_row = conn.execute(
            "SELECT orig_path, current_path FROM assets WHERE id = ?", (a1["id"],)
        ).fetchone()
        cp_row = conn.execute(
            "SELECT orig_path, current_path FROM assets WHERE id = ?", (cp_a1["id"],)
        ).fetchone()
        assert Path(cp_row["orig_path"]).exists()
        assert Path(cp_row["current_path"]).exists()
        assert cp_row["orig_path"] != src_row["orig_path"]
        assert cp_row["current_path"] != src_row["current_path"]

    # Original collection and assets are untouched.
    cols = {c["id"]: c for c in client.get("/api/collections").json()}
    assert cols[child["id"]]["name"] == "角色写真"
    assert cols[child["id"]]["parentId"] == parent["id"]
    all_assets = {a["id"]: a for a in client.get("/api/assets").json()}
    assert all_assets[a1["id"]]["collectionId"] == child["id"]
    assert all_assets[g1["id"]]["collectionId"] == grandchild["id"]

    # Repeated copies get unique sibling names.
    resp2 = client.post(f"/api/collections/{child['id']}/duplicate", json={})
    assert resp2.status_code == 200
    assert resp2.json()["collection"]["name"] == "角色写真 副本 2"

    # Explicit parentId places the copy under that directory (root = null).
    resp_root = client.post(
        f"/api/collections/{child['id']}/duplicate",
        json={"parentId": None, "includeSubcollections": False},
    )
    assert resp_root.status_code == 200, resp_root.text
    root_copy = resp_root.json()["collection"]
    assert root_copy["parentId"] is None
    assert root_copy["name"] == "角色写真 副本"
    assert len(resp_root.json()["collections"]) == 1
    assert len(resp_root.json()["assets"]) == 2

    # Explicit parentId under a normal collection.
    resp_under = client.post(
        f"/api/collections/{grandchild['id']}/duplicate",
        json={"parentId": parent["id"], "includeSubcollections": False},
    )
    assert resp_under.status_code == 200
    assert resp_under.json()["collection"]["parentId"] == parent["id"]
    assert resp_under.json()["collection"]["name"] == "子场景 副本"

    # Deleting original collection must not break the copy's files.
    assert client.delete(f"/api/collections/{child['id']}").status_code == 200
    assert client.get(f"/media/{cp_a1['id']}").status_code == 200
    assert client.get(f"/media/{cp_g1['id']}").status_code == 200


def test_duplicate_collection_skips_trashed_children_and_assets(client: TestClient):
    root = client.post("/api/collections", json={"name": "Root"}).json()
    active_child = client.post(
        "/api/collections", json={"name": "ActiveChild", "parentId": root["id"]}
    ).json()
    trashed_child = client.post(
        "/api/collections", json={"name": "TrashedChild", "parentId": root["id"]}
    ).json()
    active_asset = _upload_image(client, root["id"], "keep.png", (1, 2, 3))
    trashed_asset = _upload_image(client, root["id"], "drop.png", (4, 5, 6))
    _upload_image(client, active_child["id"], "child.png", (7, 8, 9))

    assert client.delete(f"/api/collections/{trashed_child['id']}").status_code == 200
    assert (
        client.post(
            "/api/assets/trash", json={"assetIds": [trashed_asset["id"]]}
        ).status_code
        == 200
    )

    resp = client.post(f"/api/collections/{root['id']}/duplicate", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["collections"]) == 2
    names = {c["name"] for c in body["collections"]}
    assert names == {"Root 副本", "ActiveChild"}
    asset_titles = {a["title"] for a in body["assets"]}
    assert asset_titles == {"keep.png", "child.png"}
    assert active_asset["id"] not in {a["id"] for a in body["assets"]}


def test_duplicate_merged_and_i2i_collections(client: TestClient):
    # --- Merged T2I dataset duplicates its dynamic source links ---
    src_a = client.post(
        "/api/collections", json={"name": "src_a", "datasetType": "t2i"}
    ).json()
    src_b = client.post(
        "/api/collections", json={"name": "src_b", "datasetType": "t2i"}
    ).json()
    _upload_image(client, src_a["id"], "a.png", (10, 20, 30))
    _upload_image(client, src_b["id"], "b.png", (40, 50, 60))
    merged = client.post(
        "/api/collections",
        json={
            "name": "合并集",
            "datasetType": "t2i",
            "sourceCollectionIds": [src_a["id"], src_b["id"]],
        },
    ).json()
    client.patch(
        f"/api/collections/{merged['id']}",
        json={"triggerWord": "mt", "scheme": "style", "captionMode": "long"},
    )
    merged_resp = client.post(f"/api/collections/{merged['id']}/duplicate", json={})
    assert merged_resp.status_code == 200, merged_resp.text
    merged_copy = merged_resp.json()["collection"]
    assert merged_copy["id"] != merged["id"]
    assert merged_copy["name"] == "合并集 副本"
    assert merged_copy["datasetType"] == "t2i"
    assert merged_copy["triggerWord"] == "mt"
    assert merged_copy["sourceCollectionIds"] == [src_a["id"], src_b["id"]]
    assert merged_resp.json()["assets"] == []
    exp_copy = client.post(
        f"/api/collections/{merged_copy['id']}/export",
        json={"prependTrigger": True},
    )
    assert exp_copy.status_code == 200, exp_copy.text
    assert exp_copy.json()["itemCount"] == 2

    # --- I2I collection duplicates assets, pool items and pairs ---
    i2i = client.post(
        "/api/collections", json={"name": "配对集", "datasetType": "i2i"}
    ).json()
    start = _upload_image(client, i2i["id"], "start.png", (11, 22, 33))
    end = _upload_image(client, i2i["id"], "end.png", (44, 55, 66))
    pool_only = _upload_image(client, i2i["id"], "pool.png", (77, 88, 99))
    pair_res = client.post(
        f"/api/pairing/{i2i['id']}/pairs",
        json={
            "startAssetId": start["id"],
            "endAssetId": end["id"],
            "instruction": "make sunny",
        },
    )
    assert pair_res.status_code == 200, pair_res.text
    pool_res = client.post(
        f"/api/pairing/{i2i['id']}/pool/assets",
        json={"side": "start", "assetIds": [pool_only["id"]]},
    )
    assert pool_res.status_code == 200, pool_res.text

    i2i_resp = client.post(f"/api/collections/{i2i['id']}/duplicate", json={})
    assert i2i_resp.status_code == 200, i2i_resp.text
    i2i_body = i2i_resp.json()
    i2i_copy = i2i_body["collection"]
    assert i2i_copy["name"] == "配对集 副本"
    assert i2i_copy["datasetType"] == "i2i"
    assert len(i2i_body["assets"]) == 3
    assert len(i2i_body["pairs"]) == 1
    assert i2i_body["pairs"][0]["instruction"] == "make sunny"
    assert i2i_body["pairs"][0]["collectionId"] == i2i_copy["id"]

    orig_state = client.get(f"/api/pairing/{i2i['id']}").json()
    copy_state = client.get(f"/api/pairing/{i2i_copy['id']}").json()
    assert copy_state["counts"]["paired"] == orig_state["counts"]["paired"] == 1
    assert copy_state["counts"]["ownPaired"] == 1
    assert copy_state["counts"]["startTotal"] == 2
    assert copy_state["counts"]["endTotal"] == 1
    copy_pair = copy_state["pairs"][0]
    assert copy_pair["instruction"] == "make sunny"
    assert copy_pair["startAsset"]["id"] != start["id"]
    assert copy_pair["endAsset"]["id"] != end["id"]
    assert copy_pair["startAsset"]["collectionId"] == i2i_copy["id"]
    assert copy_pair["endAsset"]["collectionId"] == i2i_copy["id"]
    assert {a["id"] for a in copy_state["startPool"]} == {
        next(a["id"] for a in i2i_body["assets"] if a["title"] == "pool.png")
    }
    assert copy_state["startPool"][0]["id"] != pool_only["id"]
    assert copy_state["startPool"][0]["collectionId"] == i2i_copy["id"]

    # Editing the copied pair must not touch the original pair.
    upd = client.patch(
        f"/api/pairing/{i2i_copy['id']}/pairs/{copy_pair['id']}",
        json={"instruction": "copy only"},
    )
    assert upd.status_code == 200, upd.text
    orig_state2 = client.get(f"/api/pairing/{i2i['id']}").json()
    assert orig_state2["pairs"][0]["instruction"] == "make sunny"


def test_duplicate_annotation_dataset_copies_links_and_annotations(
    client: TestClient,
):
    source_col = client.post("/api/collections", json={"name": "源图集"}).json()
    src_asset = _upload_image(client, source_col["id"], "photo.png", (90, 120, 150))
    ann_col = client.post(
        "/api/annotation-datasets",
        json={
            "name": "隐私标注",
            "parentId": source_col["id"],
            "sourceCollectionId": source_col["id"],
            "model": "det-model",
            "sourceRun": "run-1",
            "detections": [
                {
                    "assetId": src_asset["id"],
                    "label": "face",
                    "geometry": {"kind": "bbox", "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4},
                    "confidence": 0.9,
                    "model": "det-model",
                    "sourceRun": "run-1",
                    "reviewed": True,
                }
            ],
        },
    )
    assert ann_col.status_code == 200, ann_col.text
    ann_id = ann_col.json()["collectionId"]
    assets_before = len(client.get("/api/assets").json())

    resp = client.post(f"/api/collections/{ann_id}/duplicate", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    ann_copy = body["collection"]
    assert ann_copy["id"] != ann_id
    assert ann_copy["name"] == "隐私标注 副本"
    assert ann_copy["parentId"] == source_col["id"]
    assert ann_copy["datasetType"] == "annotation"
    assert ann_copy["triggerWord"] == ""
    assert body["assets"] == []

    # Linked annotation datasets do not clone image assets.
    assert len(client.get("/api/assets").json()) == assets_before

    orig_detail = client.get(f"/api/annotation-datasets/{ann_id}").json()
    copy_detail = client.get(f"/api/annotation-datasets/{ann_copy['id']}").json()
    assert copy_detail["sourceCollectionId"] == orig_detail["sourceCollectionId"]
    assert copy_detail["model"] == "det-model"
    assert copy_detail["sourceRun"] == "run-1"
    assert copy_detail["assetCount"] == 1
    assert copy_detail["annotationCount"] == 1
    assert copy_detail["assets"][0]["id"] == src_asset["id"]
    assert copy_detail["assets"][0]["annotations"][0]["label"] == "face"
    assert copy_detail["annotations"][0]["id"] != orig_detail["annotations"][0]["id"]
    assert copy_detail["annotations"][0]["geometry"] == orig_detail["annotations"][0]["geometry"]
    assert copy_detail["annotations"][0]["reviewed"] is True

    # Files are published in a separate directory for the copy.
    copy_dir = annotations_dir() / ann_copy["id"]
    assert (copy_dir / "dataset.json").is_file()
    assert list((copy_dir / "annotations").glob("*.json"))
    dataset_doc = json.loads((copy_dir / "dataset.json").read_text(encoding="utf-8"))
    assert dataset_doc["collectionId"] == ann_copy["id"]
    assert dataset_doc["name"] == "隐私标注 副本"

    # Editing/deleting annotations in the copy leaves the original untouched.
    copy_ann_id = copy_detail["annotations"][0]["id"]
    upd = client.patch(
        f"/api/annotation-datasets/{ann_copy['id']}/annotations/{copy_ann_id}",
        json={"label": "face_copy"},
    )
    assert upd.status_code == 200, upd.text
    orig_after = client.get(f"/api/annotation-datasets/{ann_id}").json()
    assert orig_after["annotations"][0]["label"] == "face"
    copy_after = client.get(f"/api/annotation-datasets/{ann_copy['id']}").json()
    assert copy_after["annotations"][0]["label"] == "face_copy"

    assert (
        client.delete(
            f"/api/annotation-datasets/{ann_copy['id']}/annotations/{copy_ann_id}"
        ).status_code
        == 200
    )
    assert len(client.get(f"/api/annotation-datasets/{ann_id}").json()["annotations"]) == 1


def test_duplicate_collection_handles_empty_duplicate_sha_and_self_nesting(
    client: TestClient,
):
    parent = client.post("/api/collections", json={"name": "Dir"}).json()
    empty = client.post(
        "/api/collections",
        json={"name": "空集合", "parentId": parent["id"], "datasetType": "normal"},
    ).json()
    empty_resp = client.post(f"/api/collections/{empty['id']}/duplicate", json={})
    assert empty_resp.status_code == 200, empty_resp.text
    empty_copy = empty_resp.json()["collection"]
    assert empty_copy["name"] == "空集合 副本"
    assert empty_copy["parentId"] == parent["id"]
    assert empty_copy["datasetType"] == "normal"
    assert empty_resp.json()["assets"] == []

    # Assets with identical SHA-256 inside one collection must both be copied.
    dup_col = client.post(
        "/api/collections",
        json={"name": "重复图", "parentId": parent["id"], "datasetType": "t2i"},
    ).json()
    same_color = (33, 66, 99)
    a1 = _upload_image(client, dup_col["id"], "same_1.png", same_color)
    a2 = _upload_image(client, dup_col["id"], "same_2.png", same_color)
    assert a1["sha256"] == a2["sha256"]
    dup_resp = client.post(f"/api/collections/{dup_col['id']}/duplicate", json={})
    assert dup_resp.status_code == 200, dup_resp.text
    copied_assets = dup_resp.json()["assets"]
    assert len(copied_assets) == 2
    assert len({a["id"] for a in copied_assets}) == 2
    assert all(a["sha256"] == a1["sha256"] for a in copied_assets)

    # Copying a collection into itself nests the copy as a child without a cycle.
    self_resp = client.post(
        f"/api/collections/{dup_col['id']}/duplicate",
        json={"parentId": dup_col["id"], "includeSubcollections": False},
    )
    assert self_resp.status_code == 200, self_resp.text
    assert self_resp.json()["collection"]["parentId"] == dup_col["id"]

    # Orphaned source (missing parent) falls back to the library root.
    orphan = client.post("/api/collections", json={"name": "Orphan"}).json()
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE collections SET parent_id = 'col-missing' WHERE id = ?",
            (orphan["id"],),
        )
    orphan_resp = client.post(f"/api/collections/{orphan['id']}/duplicate", json={})
    assert orphan_resp.status_code == 200, orphan_resp.text
    assert orphan_resp.json()["collection"]["parentId"] is None
    assert orphan_resp.json()["collection"]["name"] == "Orphan 副本"


def test_duplicate_collection_validation_errors(client: TestClient):
    col = client.post("/api/collections", json={"name": "A"}).json()
    other = client.post("/api/collections", json={"name": "B"}).json()
    merged = client.post(
        "/api/collections",
        json={
            "name": "M",
            "datasetType": "t2i",
            "sourceCollectionIds": [col["id"]],
        },
    ).json()

    # Missing source -> 404.
    assert client.post("/api/collections/col-missing/duplicate", json={}).status_code == 404

    # Trashed source -> 404.
    assert client.delete(f"/api/collections/{other['id']}").status_code == 200
    assert client.post(f"/api/collections/{other['id']}/duplicate", json={}).status_code == 404

    # Merged collection cannot be used as a destination directory (read-only view).
    bad_parent = client.post(
        f"/api/collections/{col['id']}/duplicate",
        json={"parentId": merged["id"]},
    )
    assert bad_parent.status_code == 400
    assert "合并数据集" in bad_parent.json()["detail"]

    # Missing destination parent -> 404.
    bad_missing = client.post(
        f"/api/collections/{col['id']}/duplicate",
        json={"parentId": "col-missing"},
    )
    assert bad_missing.status_code == 404

    # Legacy read-only t2i_val cannot be duplicated.
    legacy_id = f"col-legacy-{uuid.uuid4().hex[:8]}"
    now_ms = 1700000000000
    with db.get_conn() as conn:
        conn.execute("DROP TRIGGER IF EXISTS trg_collections_reject_legacy_t2i_val_insert")
        conn.execute(
            """
            INSERT INTO collections (
                id, name, parent_id, favorite, date_group, created_at, updated_at,
                trashed, expanded, dataset_type, trigger_word, scheme, caption_mode
            ) VALUES (?, ?, NULL, 0, '今天', ?, ?, 0, 1, 't2i_val', '', 'style', 'long')
            """,
            (legacy_id, "legacy_val", now_ms, now_ms),
        )
    legacy_resp = client.post(f"/api/collections/{legacy_id}/duplicate", json={})
    assert legacy_resp.status_code == 400
    assert "t2i_val" in legacy_resp.json()["detail"]
