"""Tests for dynamic linked/merged T2I and I2I datasets."""

from __future__ import annotations

import io
import json
from pathlib import Path
import zipfile

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend import db
from backend.config import exports_dir
from backend.main import app
from backend.services import training_service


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


def _upload_image(client: TestClient, col_id: str, name: str, color=(40, 90, 140)) -> dict:
    resp = client.post(
        "/api/assets/upload",
        data={"collectionId": col_id},
        files=[("files", (name, _png_bytes(color=color), "image/png"))],
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["assets"][0]


def _upload_i2i_pool_image(
    client: TestClient, col_id: str, side: str, name: str, color=(40, 90, 140)
) -> dict:
    resp = client.post(
        f"/api/pairing/{col_id}/pool/upload",
        data={"side": side},
        files=[("files", (name, _png_bytes(color=color), "image/png"))],
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["uploaded"][0]


def test_merged_t2i_dynamic_sync_dedup_and_safe_delete(client: TestClient):
    col_a = client.post("/api/collections", json={"name": "sub_a", "datasetType": "t2i"}).json()
    col_b = client.post("/api/collections", json={"name": "sub_b", "datasetType": "t2i"}).json()

    a1 = _upload_image(client, col_a["id"], "a1.png", (10, 20, 30))
    # Upload identical image content into col_b to test SHA-256 dedup
    b_dup = _upload_image(client, col_b["id"], "b_dup.png", (10, 20, 30))
    b2 = _upload_image(client, col_b["id"], "b2.png", (200, 100, 50))

    client.patch(f"/api/assets/{a1['id']}", json={"caption": "red apple"})
    client.patch(f"/api/assets/{b_dup['id']}", json={"caption": "dup apple"})
    client.patch(f"/api/assets/{b2['id']}", json={"caption": "blue sky"})

    merged = client.post(
        "/api/collections",
        json={
            "name": "mix_t2i",
            "datasetType": "t2i",
            "sourceCollectionIds": [col_a["id"], col_b["id"]],
        },
    )
    assert merged.status_code == 200, merged.text
    merged_col = merged.json()
    assert merged_col["sourceCollectionIds"] == [col_a["id"], col_b["id"]]

    # Workspace snapshot preserves sourceCollectionIds
    ws = client.get("/api/workspace").json()
    ws_col = next(c for c in ws["collections"] if c["id"] == merged_col["id"])
    assert ws_col["sourceCollectionIds"] == [col_a["id"], col_b["id"]]

    # Initial export: a1 + b2 (b_dup deduplicated by sha256)
    exp1 = client.post(f"/api/collections/{merged_col['id']}/export", json={"prependTrigger": True})
    assert exp1.status_code == 200, exp1.text
    assert exp1.json()["itemCount"] == 2
    manifest = json.loads(Path(exp1.json()["manifestPath"]).read_text(encoding="utf-8"))
    assert manifest["isMerged"] is True
    assert manifest["sourceCollectionIds"] == [col_a["id"], col_b["id"]]
    assert [s["name"] for s in manifest["sourceCollections"]] == ["sub_a", "sub_b"]

    # Add a new asset & update caption in source sub_a -> merged export reflects immediately
    a2 = _upload_image(client, col_a["id"], "a2.png", (90, 180, 70))
    client.patch(f"/api/assets/{a2['id']}", json={"caption": "green leaf"})
    client.patch(f"/api/assets/{a1['id']}", json={"caption": "updated red apple"})

    exp2 = client.post(f"/api/collections/{merged_col['id']}/export", json={"prependTrigger": True})
    assert exp2.status_code == 200, exp2.text
    assert exp2.json()["itemCount"] == 3
    zpath = exports_dir() / exp2.json()["filename"]
    with zipfile.ZipFile(zpath) as zf:
        txts = sorted(n for n in zf.namelist() if n.endswith(".txt"))
        contents = [zf.read(t).decode("utf-8") for t in txts]
    assert "updated red apple" in contents
    assert "green leaf" in contents
    assert "blue sky" in contents

    # Trash source sub_b -> b2 disappears from merged dataset
    tr = client.delete(f"/api/collections/{col_b['id']}")
    assert tr.status_code == 200
    exp3 = client.post(f"/api/collections/{merged_col['id']}/export", json={"prependTrigger": True})
    assert exp3.status_code == 200
    assert exp3.json()["itemCount"] == 2

    # Restore source sub_b -> b2 reappears automatically
    rs = client.post(f"/api/collections/{col_b['id']}/restore")
    assert rs.status_code == 200
    exp4 = client.post(f"/api/collections/{merged_col['id']}/export", json={"prependTrigger": True})
    assert exp4.status_code == 200
    assert exp4.json()["itemCount"] == 3

    # Deleting merged dataset must NOT trash source datasets or their assets
    del_m = client.delete(f"/api/collections/{merged_col['id']}")
    assert del_m.status_code == 200
    assert col_a["id"] not in del_m.json()["trashedIds"]
    assert col_b["id"] not in del_m.json()["trashedIds"]
    assert a1["id"] not in del_m.json()["trashedAssetIds"]
    assert b2["id"] not in del_m.json()["trashedAssetIds"]


def test_merged_i2i_dynamic_pairs_dedup_and_edit_sync(client: TestClient):
    col_a = client.post("/api/collections", json={"name": "pair_a", "datasetType": "i2i"}).json()
    col_b = client.post("/api/collections", json={"name": "pair_b", "datasetType": "i2i"}).json()

    sa = _upload_i2i_pool_image(client, col_a["id"], "start", "sa.png", (11, 22, 33))
    ea = _upload_i2i_pool_image(client, col_a["id"], "end", "ea.png", (44, 55, 66))
    p_a = client.post(
        f"/api/pairing/{col_a['id']}/pairs",
        json={"startAssetId": sa["id"], "endAssetId": ea["id"], "instruction": "make sunny"},
    )
    assert p_a.status_code == 200, p_a.text
    pair_a_id = p_a.json()["createdPairId"]

    sb = _upload_i2i_pool_image(client, col_b["id"], "start", "sb.png", (77, 88, 99))
    eb = _upload_i2i_pool_image(client, col_b["id"], "end", "eb.png", (120, 130, 140))
    p_b = client.post(
        f"/api/pairing/{col_b['id']}/pairs",
        json={"startAssetId": sb["id"], "endAssetId": eb["id"], "instruction": "make snowy"},
    )
    assert p_b.status_code == 200, p_b.text

    # Add identical content pair into col_b to test (start_sha256, end_sha256) dedup
    sa_dup = _upload_i2i_pool_image(client, col_b["id"], "start", "sa_dup.png", (11, 22, 33))
    ea_dup = _upload_i2i_pool_image(client, col_b["id"], "end", "ea_dup.png", (44, 55, 66))
    assert (
        client.post(
            f"/api/pairing/{col_b['id']}/pairs",
            json={"startAssetId": sa_dup["id"], "endAssetId": ea_dup["id"], "instruction": "dup"},
        ).status_code
        == 200
    )

    merged = client.post(
        "/api/collections",
        json={
            "name": "mix_i2i",
            "datasetType": "i2i",
            "sourceCollectionIds": [col_a["id"], col_b["id"]],
        },
    )
    assert merged.status_code == 200, merged.text
    merged_id = merged.json()["id"]

    # Pairing state resolves 2 deduplicated inherited pairs with source metadata
    st = client.get(f"/api/pairing/{merged_id}").json()
    assert st["isMerged"] is True
    assert st["counts"]["paired"] == 2
    assert st["counts"]["inheritedPaired"] == 2
    assert st["counts"]["ownPaired"] == 0
    assert [p["pairNumber"] for p in st["pairs"]] == ["0001", "0002"]
    assert all(p["isInherited"] is True for p in st["pairs"])
    assert st["pairs"][0]["sourceCollectionId"] == col_a["id"]
    assert st["pairs"][0]["sourceCollectionName"] == "pair_a"

    # Update instruction in source col_a -> merged dataset updates immediately
    upd = client.patch(
        f"/api/pairing/{col_a['id']}/pairs/{pair_a_id}",
        json={"instruction": "make golden sunset"},
    )
    assert upd.status_code == 200
    st2 = client.get(f"/api/pairing/{merged_id}").json()
    assert st2["pairs"][0]["instruction"] == "make golden sunset"

    # Export merged I2I ZIP with merged trigger word (non-destructive)
    client.patch(f"/api/collections/{merged_id}", json={"triggerWord": "mixtrig"})
    exp = client.post(f"/api/collections/{merged_id}/export", json={"prependTrigger": True})
    assert exp.status_code == 200, exp.text
    assert exp.json()["itemCount"] == 2
    assert exp.json()["layout"] == "start-end"
    with zipfile.ZipFile(exports_dir() / exp.json()["filename"]) as zf:
        names = set(zf.namelist())
        assert {"start/0000.png", "end/0000.png", "end/0000.txt", "start/0001.png", "end/0001.png", "end/0001.txt"} <= names
        assert zf.read("end/0000.txt").decode("utf-8") == "mixtrig, make golden sunset"
        assert zf.read("end/0001.txt").decode("utf-8") == "mixtrig, make snowy"

    # Enqueue training job using merged I2I dataset -> must NOT mutate source instructions
    servers = client.get("/api/workspace").json()["servers"]
    srv_id = servers[0]["id"]
    job = client.post(
        "/api/training/jobs",
        json={
            "datasetId": merged_id,
            "trainMode": "i2i",
            "serverId": srv_id,
            "rank": 16,
            "epochs": 2,
            "samplePrompts": [],
        },
    )
    assert job.status_code == 200, job.text
    src_state = client.get(f"/api/pairing/{col_a['id']}").json()
    assert src_state["pairs"][0]["instruction"] == "make golden sunset"

    # Deleting pair in source col_a immediately removes it from merged dataset
    dp = client.delete(f"/api/pairing/{col_a['id']}/pairs/{pair_a_id}")
    assert dp.status_code == 200
    st3 = client.get(f"/api/pairing/{merged_id}").json()
    # Now the remaining pair from col_b (sa_dup/ea_dup) and (sb/eb) show up (2 pairs total)
    assert st3["counts"]["paired"] == 2
    assert all(p["sourceCollectionId"] == col_b["id"] for p in st3["pairs"])


def test_merged_dataset_nested_cycles_and_type_validation(client: TestClient):
    t1 = client.post("/api/collections", json={"name": "t1", "datasetType": "t2i"}).json()
    t2 = client.post("/api/collections", json={"name": "t2", "datasetType": "t2i"}).json()
    i1 = client.post("/api/collections", json={"name": "i1", "datasetType": "i2i"}).json()
    _upload_image(client, t1["id"], "t1.png", (1, 2, 3))
    _upload_image(client, t2["id"], "t2.png", (4, 5, 6))

    # Reject incompatible source type (i2i inside t2i merged)
    bad_mix = client.post(
        "/api/collections",
        json={"name": "bad", "datasetType": "t2i", "sourceCollectionIds": [t1["id"], i1["id"]]},
    )
    assert bad_mix.status_code == 400

    # Reject linking sources to 'normal' collection
    bad_normal = client.post(
        "/api/collections",
        json={"name": "bad_n", "datasetType": "normal", "sourceCollectionIds": [t1["id"]]},
    )
    assert bad_normal.status_code == 400

    # Merged dataset cannot link another merged dataset.
    m1 = client.post(
        "/api/collections",
        json={"name": "m1", "datasetType": "t2i", "sourceCollectionIds": [t1["id"]]},
    ).json()
    nested = client.post(
        "/api/collections",
        json={"name": "m2", "datasetType": "t2i", "sourceCollectionIds": [m1["id"], t2["id"]]},
    )
    assert nested.status_code == 400
    assert "一个合并数据集不能关联另一个合并数据集" in nested.json()["detail"]

    m2 = client.post(
        "/api/collections",
        json={"name": "m2", "datasetType": "t2i", "sourceCollectionIds": [t2["id"]]},
    ).json()
    exp = client.post(f"/api/collections/{m2['id']}/export", json={"prependTrigger": False})
    assert exp.status_code == 200
    assert exp.json()["itemCount"] == 1

    # Reject self-reference
    self_ref = client.patch(
        f"/api/collections/{m1['id']}",
        json={"sourceCollectionIds": [m1["id"]]},
    )
    assert self_ref.status_code == 400

    # Reject linking an existing merged dataset into another merged dataset.
    link_merged = client.patch(
        f"/api/collections/{m2['id']}",
        json={"sourceCollectionIds": [t2["id"], m1["id"]]},
    )
    assert link_merged.status_code == 400

    # Reject switching datasetType to incompatible type while sources remain linked
    bad_switch = client.patch(f"/api/collections/{m1['id']}", json={"datasetType": "i2i"})
    assert bad_switch.status_code == 400

    # Fizgig training ZIP builder also resolves merged dataset dynamically
    tmp_zip_dir = exports_dir() / "_fizgig_tmp_test"
    tmp_zip_dir.mkdir(parents=True, exist_ok=True)
    target_zip, control_zip, *_ = training_service._build_fizgig_dataset_zips(
        m2["id"], "t2i", False, tmp_zip_dir
    )
    assert control_zip is None
    with zipfile.ZipFile(target_zip) as zf:
        imgs = [n for n in zf.namelist() if n.lower().endswith((".png", ".jpg", ".jpeg"))]
    assert len(imgs) == 1


def test_collection_updated_at_tracks_mutations_and_propagates_to_merged(client: TestClient):
    import time

    src = client.post("/api/collections", json={"name": "src_ds", "datasetType": "t2i"}).json()
    merged = client.post(
        "/api/collections",
        json={"name": "merged_ds", "datasetType": "t2i", "sourceCollectionIds": [src["id"]]},
    ).json()
    assert src["updatedAt"] >= src["createdAt"]
    assert merged["updatedAt"] >= merged["createdAt"]

    before_src = src["updatedAt"]
    before_merged = merged["updatedAt"]
    time.sleep(0.02)

    # Uploading an asset into source dataset bumps both source and linked merged updatedAt
    _upload_image(client, src["id"], "new.png", (33, 66, 99))
    cols = {c["id"]: c for c in client.get("/api/collections").json()}
    assert cols[src["id"]]["updatedAt"] > before_src
    assert cols[merged["id"]]["updatedAt"] > before_merged

    # Toggling UI-only expanded/favorite must NOT bump updatedAt
    stable_ts = cols[src["id"]]["updatedAt"]
    time.sleep(0.02)
    client.patch(f"/api/collections/{src['id']}", json={"expanded": False, "favorite": True})
    cols2 = {c["id"]: c for c in client.get("/api/collections").json()}
    assert cols2[src["id"]]["updatedAt"] == stable_ts


def test_merged_dataset_blocks_direct_content_mutations(client: TestClient):
    src_t2i = client.post("/api/collections", json={"name": "ro_t2i", "datasetType": "t2i"}).json()
    other_t2i = client.post("/api/collections", json={"name": "other_t2i", "datasetType": "t2i"}).json()
    a1 = _upload_image(client, other_t2i["id"], "o.png", (10, 50, 90))
    merged_t2i = client.post(
        "/api/collections",
        json={"name": "m_ro_t2i", "datasetType": "t2i", "sourceCollectionIds": [src_t2i["id"]]},
    ).json()

    # Upload directly into merged dataset -> 400
    up = client.post(
        "/api/assets/upload",
        data={"collectionId": merged_t2i["id"]},
        files=[("files", ("x.png", _png_bytes(), "image/png"))],
    )
    assert up.status_code == 400

    # Generate / move / copy / patch collectionId / transfer into merged dataset -> 400
    assert (
        client.post("/api/assets/generate", json={"prompt": "test", "collectionId": merged_t2i["id"]}).status_code
        == 400
    )
    assert (
        client.post("/api/assets/move", json={"assetIds": [a1["id"]], "collectionId": merged_t2i["id"]}).status_code
        == 400
    )
    assert (
        client.post("/api/assets/copy", json={"assetIds": [a1["id"]], "collectionId": merged_t2i["id"]}).status_code
        == 400
    )
    assert (
        client.patch(f"/api/assets/{a1['id']}", json={"collectionId": merged_t2i["id"]}).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/collections/{other_t2i['id']}/transfer",
            json={"targetCollectionId": merged_t2i["id"], "mode": "copy"},
        ).status_code
        == 400
    )

    # Merged I2I blocks pool upload, pool add, pair create
    src_i2i = client.post("/api/collections", json={"name": "ro_i2i", "datasetType": "i2i"}).json()
    s1 = _upload_i2i_pool_image(client, src_i2i["id"], "start", "s1.png", (1, 2, 3))
    e1 = _upload_i2i_pool_image(client, src_i2i["id"], "end", "e1.png", (4, 5, 6))
    pair_res = client.post(
        f"/api/pairing/{src_i2i['id']}/pairs",
        json={"startAssetId": s1["id"], "endAssetId": e1["id"], "instruction": "orig"},
    )
    assert pair_res.status_code == 200
    pair_id = pair_res.json()["createdPairId"]

    merged_i2i = client.post(
        "/api/collections",
        json={"name": "m_ro_i2i", "datasetType": "i2i", "sourceCollectionIds": [src_i2i["id"]]},
    ).json()
    assert (
        client.post(
            f"/api/pairing/{merged_i2i['id']}/pool/assets",
            json={"side": "start", "assetIds": [s1["id"]]},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/pairing/{merged_i2i['id']}/pool/collection",
            json={"side": "start", "sourceCollectionId": other_t2i["id"]},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/pairing/{merged_i2i['id']}/pool/upload",
            data={"side": "start"},
            files=[("files", ("p.png", _png_bytes(), "image/png"))],
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/pairing/{merged_i2i['id']}/pairs",
            json={"startAssetId": s1["id"], "endAssetId": e1["id"], "instruction": "hack"},
        ).status_code
        == 400
    )
    assert (
        client.patch(
            f"/api/pairing/{merged_i2i['id']}/pairs/{pair_id}",
            json={"instruction": "hack"},
        ).status_code
        == 400
    )
    assert (
        client.delete(f"/api/pairing/{merged_i2i['id']}/pairs/{pair_id}").status_code == 400
    )


def test_restore_clears_dangling_parent_and_delete_reparents_children(client: TestClient):
    root = client.post("/api/collections", json={"name": "root"}).json()
    child = client.post(
        "/api/collections", json={"name": "child", "parentId": root["id"]}
    ).json()
    grandchild = client.post(
        "/api/collections", json={"name": "grandchild", "parentId": child["id"]}
    ).json()
    img = _upload_image(client, grandchild["id"], "shot.png", (10, 20, 30))

    # Trash the root subtree, then permanently delete only the root: surviving
    # descendants must be reparented instead of keeping a dangling parent_id.
    trashed = client.delete(f"/api/collections/{root['id']}")
    assert trashed.status_code == 200
    assert set(trashed.json()["trashedIds"]) == {
        root["id"],
        child["id"],
        grandchild["id"],
    }

    permanent = client.request(
        "DELETE", "/api/assets/permanent", json={"collectionIds": [root["id"]]}
    )
    assert permanent.status_code == 200
    cols = {c["id"]: c for c in client.get("/api/collections").json()}
    assert cols[child["id"]]["parentId"] is None
    assert cols[grandchild["id"]]["parentId"] == child["id"]

    # Restoring child brings back its trashed descendant and assets.
    restored = client.post(f"/api/collections/{child['id']}/restore")
    assert restored.status_code == 200
    body = restored.json()
    assert {child["id"], grandchild["id"]} <= set(body["restoredCollectionIds"])
    assert img["id"] in body["restoredAssetIds"]
    cols = {c["id"]: c for c in client.get("/api/collections").json()}
    assert cols[child["id"]]["trashed"] is False
    assert cols[child["id"]]["parentId"] is None
    assert cols[grandchild["id"]]["trashed"] is False

    # Legacy dangling parent (parent row already gone): restoring promotes to root.
    orphan = client.post("/api/collections", json={"name": "orphan"}).json()
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE collections SET parent_id = 'col-missing00' WHERE id = ?",
            (orphan["id"],),
        )
    assert client.delete(f"/api/collections/{orphan['id']}").status_code == 200
    healed = client.post(f"/api/collections/{orphan['id']}/restore")
    assert healed.status_code == 200
    cols = {c["id"]: c for c in client.get("/api/collections").json()}
    assert cols[orphan["id"]]["trashed"] is False
    assert cols[orphan["id"]]["parentId"] is None

    # Restoring assets inside a trashed collection with a dangling parent also
    # restores the collection and detaches it to root.
    orphan2 = client.post("/api/collections", json={"name": "orphan2"}).json()
    img2 = _upload_image(client, orphan2["id"], "orphan2.png", (40, 50, 60))
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE collections SET parent_id = 'col-missing01', trashed = 1 WHERE id = ?",
            (orphan2["id"],),
        )
        conn.execute(
            "UPDATE assets SET trashed = 1, trashed_at = 1 WHERE id = ?",
            (img2["id"],),
        )
    asset_restore = client.post("/api/assets/restore", json={"assetIds": [img2["id"]]})
    assert asset_restore.status_code == 200
    assert orphan2["id"] in asset_restore.json()["restoredCollectionIds"]
    cols = {c["id"]: c for c in client.get("/api/collections").json()}
    assert cols[orphan2["id"]]["trashed"] is False
    assert cols[orphan2["id"]]["parentId"] is None

    # Emptying trash reparents an active child whose trashed parent is deleted.
    trashed_parent = client.post("/api/collections", json={"name": "tp"}).json()
    assert client.delete(f"/api/collections/{trashed_parent['id']}").status_code == 200
    active_child = client.post("/api/collections", json={"name": "ac"}).json()
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE collections SET parent_id = ? WHERE id = ?",
            (trashed_parent["id"], active_child["id"]),
        )
    assert client.delete("/api/assets/trash").status_code == 200
    cols = {c["id"]: c for c in client.get("/api/collections").json()}
    assert cols[active_child["id"]]["parentId"] is None
    assert trashed_parent["id"] not in cols


def test_i2i_source_rules_normal_pools_and_ordinary_i2i_merge(client: TestClient) -> None:
    n1 = client.post("/api/collections", json={"name": "pool_n1", "datasetType": "normal"}).json()
    n2 = client.post("/api/collections", json={"name": "pool_n2", "datasetType": "normal"}).json()
    n3 = client.post("/api/collections", json={"name": "pool_n3", "datasetType": "normal"}).json()

    # Ordinary I2I dataset can link exactly two normal datasets (Start/End pools).
    one = client.post(
        "/api/collections",
        json={"name": "bad_i2i_one", "datasetType": "i2i", "sourceCollectionIds": [n1["id"]]},
    )
    assert one.status_code == 400
    assert "两个普通数据集" in one.json()["detail"]

    three = client.post(
        "/api/collections",
        json={
            "name": "bad_i2i_three",
            "datasetType": "i2i",
            "sourceCollectionIds": [n1["id"], n2["id"], n3["id"]],
        },
    )
    assert three.status_code == 400

    i1 = client.post(
        "/api/collections",
        json={
            "name": "ordinary_i2i_1",
            "datasetType": "i2i",
            "sourceCollectionIds": [n1["id"], n2["id"]],
        },
    )
    assert i1.status_code == 200, i1.text
    assert i1.json()["sourceCollectionIds"] == [n1["id"], n2["id"]]

    i2 = client.post(
        "/api/collections",
        json={
            "name": "ordinary_i2i_2",
            "datasetType": "i2i",
            "sourceCollectionIds": [n2["id"], n3["id"]],
        },
    )
    assert i2.status_code == 200, i2.text

    # Associated/merged I2I dataset can link ordinary (non-merged) I2I datasets.
    merged = client.post(
        "/api/collections",
        json={
            "name": "merged_i2i",
            "datasetType": "i2i",
            "sourceCollectionIds": [i1.json()["id"], i2.json()["id"]],
        },
    )
    assert merged.status_code == 200, merged.text
    assert merged.json()["sourceCollectionIds"] == [i1.json()["id"], i2.json()["id"]]

    # Mixing normal and I2I sources is rejected.
    mixed = client.post(
        "/api/collections",
        json={
            "name": "mixed_i2i",
            "datasetType": "i2i",
            "sourceCollectionIds": [n1["id"], i1.json()["id"]],
        },
    )
    assert mixed.status_code == 400


def test_i2i_paired_pool_uses_linked_normal_datasets(client: TestClient) -> None:
    start_pool = client.post(
        "/api/collections", json={"name": "paired_start_pool", "datasetType": "normal"}
    ).json()
    end_pool = client.post(
        "/api/collections", json={"name": "paired_end_pool", "datasetType": "normal"}
    ).json()

    start_asset = _upload_image(client, start_pool["id"], "s1.png", (12, 34, 56))
    end_asset = _upload_image(client, end_pool["id"], "e1.png", (90, 80, 70))

    created_i2i = client.post(
        "/api/collections",
        json={
            "name": "paired_i2i",
            "datasetType": "i2i",
            "sourceCollectionIds": [start_pool["id"], end_pool["id"]],
        },
    )
    assert created_i2i.status_code == 200, created_i2i.text
    i2i_id = created_i2i.json()["id"]

    state_resp = client.get(f"/api/pairing/{i2i_id}")
    assert state_resp.status_code == 200, state_resp.text
    state = state_resp.json()
    assert state["isMerged"] is False
    assert state["linkedPoolI2i"] is True
    assert state["startPoolCollectionId"] == start_pool["id"]
    assert state["endPoolCollectionId"] == end_pool["id"]
    assert [a["id"] for a in state["startPool"]] == [start_asset["id"]]
    assert [a["id"] for a in state["endPool"]] == [end_asset["id"]]
    assert state["counts"]["paired"] == 0
    assert state["counts"]["startUnpaired"] == 1
    assert state["counts"]["endAvailable"] == 1

    empty_export = client.post(
        f"/api/collections/{i2i_id}/export", json={"prependTrigger": True}
    )
    assert empty_export.status_code == 400
    assert "还没有已配对图像" in empty_export.json()["detail"]

    wrong_side = client.post(
        f"/api/pairing/{i2i_id}/pairs",
        json={
            "startAssetId": end_asset["id"],
            "endAssetId": start_asset["id"],
            "instruction": "wrong side",
        },
    )
    assert wrong_side.status_code == 400
    assert "Start" in wrong_side.json()["detail"]

    paired = client.post(
        f"/api/pairing/{i2i_id}/pairs",
        json={
            "startAssetId": start_asset["id"],
            "endAssetId": end_asset["id"],
            "instruction": "paired instruction",
        },
    )
    assert paired.status_code == 200, paired.text
    paired_state = paired.json()
    assert paired_state["counts"]["paired"] == 1
    assert len(paired_state["pairs"]) == 1
    pair = paired_state["pairs"][0]
    assert pair["isInherited"] is False
    assert pair["startAsset"]["id"] == start_asset["id"]
    assert pair["endAsset"]["id"] == end_asset["id"]
    assert pair["instruction"] == "paired instruction"
    assert paired_state["startPool"] == []
    assert paired_state["endPairCounts"][end_asset["id"]] == 1

    paired_export = client.post(
        f"/api/collections/{i2i_id}/export", json={"prependTrigger": True}
    )
    assert paired_export.status_code == 200, paired_export.text
    assert paired_export.json()["itemCount"] == 1
    assert paired_export.json()["layout"] == "start-end"

    all_assets = client.get("/api/assets").json()
    direct_assets = [a for a in all_assets if a.get("collectionId") == i2i_id]
    assert direct_assets == []
    assert any(
        a["id"] == start_asset["id"] and a.get("collectionId") == start_pool["id"]
        for a in all_assets
    )
    assert any(
        a["id"] == end_asset["id"] and a.get("collectionId") == end_pool["id"]
        for a in all_assets
    )
