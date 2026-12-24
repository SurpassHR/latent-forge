"""Dataset-scoped I2I end-image instructions: association API, fallback and export."""

from __future__ import annotations

import io
from pathlib import Path
import zipfile

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend import db
from backend.config import exports_dir
from backend.main import app


def _png_bytes(width: int = 96, height: int = 96, color=(40, 90, 140)) -> bytes:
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


def _upload_pool_image(
    client: TestClient, col_id: str, side: str, name: str, color=(40, 90, 140)
) -> dict:
    resp = client.post(
        f"/api/pairing/{col_id}/pool/upload",
        data={"side": side},
        files=[("files", (name, _png_bytes(color=color), "image/png"))],
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["uploaded"][0]


def _export_end_texts(client: TestClient, col_id: str) -> list[str]:
    exp = client.post(
        f"/api/collections/{col_id}/export", json={"prependTrigger": False}
    )
    assert exp.status_code == 200, exp.text
    zpath = exports_dir() / exp.json()["filename"]
    with zipfile.ZipFile(zpath) as zf:
        names = sorted(
            n for n in zf.namelist() if n.startswith("end/") and n.endswith(".txt")
        )
        return [zf.read(n).decode("utf-8") for n in names]


def _end_associations(client: TestClient, asset_id: str) -> list[dict]:
    resp = client.get(f"/api/assets/{asset_id}/i2i-instructions")
    assert resp.status_code == 200, resp.text
    return resp.json()["items"]


def _save_instruction(
    client: TestClient, asset_id: str, collection_id: str, instruction: str
) -> list[dict]:
    resp = client.patch(
        f"/api/assets/{asset_id}/i2i-instructions",
        json={"collectionId": collection_id, "instruction": instruction},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["items"]


def test_same_end_image_can_have_one_instruction_per_i2i_dataset(client: TestClient):
    start_a = client.post("/api/collections", json={"name": "start_a"}).json()
    start_b = client.post("/api/collections", json={"name": "start_b"}).json()
    end_src = client.post("/api/collections", json={"name": "end_src"}).json()
    start_asset = _upload_image(client, start_a["id"], "start.png")
    end_asset = _upload_image(client, end_src["id"], "end.png")

    ds_a = client.post(
        "/api/collections",
        json={
            "name": "i2i_a",
            "datasetType": "i2i",
            "sourceCollectionIds": [start_a["id"], end_src["id"]],
        },
    ).json()
    ds_b = client.post(
        "/api/collections",
        json={
            "name": "i2i_b",
            "datasetType": "i2i",
            "sourceCollectionIds": [start_b["id"], end_src["id"]],
        },
    ).json()

    items = _end_associations(client, end_asset["id"])
    assert {i["collectionName"]: i["instruction"] for i in items} == {
        "i2i_a": "",
        "i2i_b": "",
    }
    assert _end_associations(client, start_asset["id"]) == []

    items = _save_instruction(client, end_asset["id"], ds_a["id"], "remove mosaic")
    assert {i["collectionId"]: i["instruction"] for i in items} == {
        ds_a["id"]: "remove mosaic",
        ds_b["id"]: "",
    }
    items = _save_instruction(client, end_asset["id"], ds_b["id"], "turn into anime")
    assert {i["collectionId"]: i["instruction"] for i in items} == {
        ds_a["id"]: "remove mosaic",
        ds_b["id"]: "turn into anime",
    }

    items = _save_instruction(client, end_asset["id"], ds_a["id"], "")
    assert {i["collectionId"]: i["instruction"] for i in items} == {
        ds_a["id"]: "",
        ds_b["id"]: "turn into anime",
    }

    bad = client.patch(
        f"/api/assets/{end_asset['id']}/i2i-instructions",
        json={"collectionId": "col-not-associated", "instruction": "x"},
    )
    assert bad.status_code == 400


def test_dataset_instruction_drives_pairing_export_and_clears_to_caption(
    client: TestClient,
):
    i2i = client.post(
        "/api/collections", json={"name": "edit_i2i", "datasetType": "i2i"}
    ).json()
    start = _upload_pool_image(client, i2i["id"], "start", "start.png", (10, 20, 30))
    end = _upload_pool_image(client, i2i["id"], "end", "end.png", (80, 90, 100))
    client.patch(
        f"/api/assets/{end['id']}", json={"caption": "descriptive end caption"}
    )
    pair = client.post(
        f"/api/pairing/{i2i['id']}/pairs",
        json={
            "startAssetId": start["id"],
            "endAssetId": end["id"],
            "instruction": "",
        },
    )
    assert pair.status_code == 200, pair.text
    pair_id = pair.json()["createdPairId"]

    _save_instruction(client, end["id"], i2i["id"], "remove mosaic bars")
    assert _export_end_texts(client, i2i["id"]) == ["remove mosaic bars"]
    state = client.get(f"/api/pairing/{i2i['id']}").json()
    assert state["pairs"][0]["instruction"] == "remove mosaic bars"
    assert state["endInstructions"][end["id"]] == "remove mosaic bars"

    _save_instruction(client, end["id"], i2i["id"], "remove black bars")
    assert _export_end_texts(client, i2i["id"]) == ["remove black bars"]

    _save_instruction(client, end["id"], i2i["id"], "")
    assert _export_end_texts(client, i2i["id"]) == ["descriptive end caption"]
    assert client.get(f"/api/pairing/{i2i['id']}").json()["endInstructions"][end["id"]] == ""

    updated = client.patch(
        f"/api/pairing/{i2i['id']}/pairs/{pair_id}",
        json={"instruction": "pair override"},
    )
    assert updated.status_code == 200, updated.text
    assert _export_end_texts(client, i2i["id"]) == ["pair override"]
    items = _end_associations(client, end["id"])
    assert items[0]["instruction"] == "pair override"


def test_merged_i2i_is_hidden_and_inherits_source_instruction(
    client: TestClient,
):
    src = client.post(
        "/api/collections", json={"name": "src_i2i", "datasetType": "i2i"}
    ).json()
    start = _upload_pool_image(client, src["id"], "start", "start.png", (10, 20, 30))
    end = _upload_pool_image(client, src["id"], "end", "end.png", (80, 90, 100))
    pair = client.post(
        f"/api/pairing/{src['id']}/pairs",
        json={
            "startAssetId": start["id"],
            "endAssetId": end["id"],
            "instruction": "",
        },
    )
    assert pair.status_code == 200, pair.text
    client.patch(f"/api/assets/{end['id']}", json={"caption": "end caption"})

    merged = client.post(
        "/api/collections",
        json={
            "name": "merged_i2i",
            "datasetType": "i2i",
            "sourceCollectionIds": [src["id"]],
        },
    )
    assert merged.status_code == 200, merged.text
    merged_id = merged.json()["id"]

    items = _end_associations(client, end["id"])
    assert {i["collectionId"]: i["collectionName"] for i in items} == {
        src["id"]: "src_i2i",
    }

    _save_instruction(client, end["id"], src["id"], "source instruction")
    assert {i["collectionId"]: i["instruction"] for i in _end_associations(client, end["id"])} == {
        src["id"]: "source instruction",
    }
    assert _export_end_texts(client, src["id"]) == ["source instruction"]
    assert _export_end_texts(client, merged_id) == ["source instruction"]

    merged_save = client.patch(
        f"/api/assets/{end['id']}/i2i-instructions",
        json={"collectionId": merged_id, "instruction": "merged instruction"},
    )
    assert merged_save.status_code == 400
    assert _export_end_texts(client, merged_id) == ["source instruction"]

    _save_instruction(client, end["id"], src["id"], "")
    assert _export_end_texts(client, merged_id) == ["end caption"]
    assert _export_end_texts(client, src["id"]) == ["end caption"]


def test_description_tagging_is_separate_from_caption_and_used_for_t2i_export(
    client: TestClient,
):
    col = client.post(
        "/api/collections", json={"name": "desc_t2i", "datasetType": "t2i"}
    ).json()
    asset = _upload_image(client, col["id"], "frame.png")
    patched = client.patch(
        f"/api/assets/{asset['id']}",
        json={"caption": "legacy instruction", "description": "a woman sitting indoors"},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["caption"] == "legacy instruction"
    assert body["description"] == "a woman sitting indoors"

    duplicated = client.post(f"/api/assets/{asset['id']}/duplicate")
    assert duplicated.status_code == 200, duplicated.text
    assert duplicated.json()["description"] == "a woman sitting indoors"

    col_copy = client.post(f"/api/collections/{col['id']}/duplicate", json={})
    assert col_copy.status_code == 200, col_copy.text
    copied_col_id = col_copy.json()["collection"]["id"]
    ws_after = client.get("/api/workspace").json()
    copied_assets = [a for a in ws_after["assets"] if a["collectionId"] == copied_col_id]
    assert copied_assets
    assert all(a["description"] == "a woman sitting indoors" for a in copied_assets)

    exp = client.post(
        f"/api/collections/{col['id']}/export", json={"prependTrigger": False}
    )
    assert exp.status_code == 200, exp.text
    with zipfile.ZipFile(exports_dir() / exp.json()["filename"]) as zf:
        txts = [zf.read(n).decode("utf-8") for n in zf.namelist() if n.endswith(".txt")]
    assert "a woman sitting indoors" in txts

    cleared = client.patch(f"/api/assets/{asset['id']}", json={"description": ""})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["description"] == ""
    assert cleared.json()["caption"] == "legacy instruction"


def test_i2i_instructions_single_source_schema_and_events(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    i2i = client.post(
        "/api/collections", json={"name": "single_src_i2i", "datasetType": "i2i"}
    ).json()
    start = _upload_pool_image(client, i2i["id"], "start", "start.png", (10, 20, 30))
    end = _upload_pool_image(client, i2i["id"], "end", "end.png", (80, 90, 100))
    pair = client.post(
        f"/api/pairing/{i2i['id']}/pairs",
        json={
            "startAssetId": start["id"],
            "endAssetId": end["id"],
            "instruction": "pair supplied",
        },
    )
    assert pair.status_code == 200, pair.text

    with db.get_conn() as conn:
        pair_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(i2i_pairs)").fetchall()
        }
        assert "instruction" not in pair_cols
        row = conn.execute(
            "SELECT instruction FROM i2i_end_instructions WHERE collection_id = ? AND asset_id = ?",
            (i2i["id"], end["id"]),
        ).fetchone()
        assert row["instruction"] == "pair supplied"

    from backend.services import pairing_service

    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        pairing_service.event_bus,
        "publish",
        lambda name, payload: events.append((name, payload)),
    )
    _save_instruction(client, end["id"], i2i["id"], "asset editor instruction")
    assert any(
        name == "pairing.updated" and payload.get("collectionId") == i2i["id"]
        for name, payload in events
    )
    state = client.get(f"/api/pairing/{i2i['id']}").json()
    assert state["pairs"][0]["instruction"] == "asset editor instruction"
    assert _export_end_texts(client, i2i["id"]) == ["asset editor instruction"]


def test_duplicate_collection_copies_end_instructions(client: TestClient):
    i2i = client.post(
        "/api/collections", json={"name": "dup_i2i", "datasetType": "i2i"}
    ).json()
    start = _upload_pool_image(client, i2i["id"], "start", "start.png", (10, 20, 30))
    end = _upload_pool_image(client, i2i["id"], "end", "end.png", (80, 90, 100))
    pair = client.post(
        f"/api/pairing/{i2i['id']}/pairs",
        json={
            "startAssetId": start["id"],
            "endAssetId": end["id"],
            "instruction": "copied instruction",
        },
    )
    assert pair.status_code == 200, pair.text
    dup = client.post(f"/api/collections/{i2i['id']}/duplicate", json={})
    assert dup.status_code == 200, dup.text
    copied_id = dup.json()["collection"]["id"]
    assert _export_end_texts(client, copied_id) == ["copied instruction"]


def test_frontend_tag_badges_follow_description_not_legacy_caption_status():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    canvas = (root / "frontend/src/components/WorkspaceCanvas.tsx").read_text(
        encoding="utf-8"
    )
    editor = (root / "frontend/src/components/AssetEditor.tsx").read_text(
        encoding="utf-8"
    )
    caption_modal = (root / "frontend/src/components/CaptionModal.tsx").read_text(
        encoding="utf-8"
    )
    assert "Boolean((asset.description || '').trim())" in canvas
    assert "asset.captionStatus === 'done'" not in canvas
    assert "hasDescriptionTag = Boolean((asset.description || '').trim())" in editor
    assert "hasTagContent = Boolean(fieldValue.trim())" in caption_modal
