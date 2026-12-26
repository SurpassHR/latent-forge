"""End-to-end API tests for Latent Forge backend."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import sqlite3
import time
import zipfile

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend import db
from backend.main import app


def _make_png_bytes(width: int = 120, height: int = 180, color=(40, 90, 140)) -> bytes:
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


def test_health_and_initial_workspace(client: TestClient):
    h = client.get("/api/health")
    assert h.status_code == 200
    health_body = h.json()
    assert health_body["ok"] is True
    assert health_body["api"] == "v2"
    assert health_body["version"]

    mcp_res = client.get("/api/agent/mcp")
    assert mcp_res.status_code == 200
    mcp_body = mcp_res.json()
    assert mcp_body["ok"] is True
    assert mcp_body["studioUp"] is True
    assert mcp_body["count"] > 50
    tool_names = {t["name"] for t in mcp_body["tools"]}
    assert {
        "ldp_fetch",
        "studio_workspace_summary",
        "studio_pairing_create_pair",
        "studio_import_execute",
    } <= tool_names

    ws = client.get("/api/workspace")
    assert ws.status_code == 200
    body = ws.json()
    assert body["projectTitle"] == "Latent Forge 工作区"
    assert body["sidebarOrder"] == [
        "library",
        "pairing",
        "trash",
        "privacy",
        "mask",
    ]
    assert len(body["servers"]) == 4
    assert len(body["agentSessions"]) == 1
    assert body["assets"] == []
    assert body["collections"] == []


def test_upload_crop_restore_upscale_and_media_serving(client: TestClient):
    png = _make_png_bytes(160, 240)
    up = client.post(
        "/api/assets/upload",
        files=[("files", ("portrait_ref.png", png, "image/png"))],
    )
    assert up.status_code == 200
    asset = up.json()["assets"][0]
    aid = asset["id"]
    assert asset["dimensions"] == "160x240"

    assert client.get(f"/media/{aid}").status_code == 200
    assert client.get(f"/media/{aid}/thumb").status_code == 200

    # Non-destructive crop -> updates dimensions & keeps originalThumbnailUrl
    cropped = client.post(
        f"/api/assets/{aid}/crop",
        json={"x": 10, "y": 10, "w": 50, "h": 50},
    )
    assert cropped.status_code == 200
    c_body = cropped.json()
    assert c_body["dimensions"] == "80x120"
    # The URL carries the workspace scope so <img>/<a> tags (which cannot send
    # the X-Workspace-Id header) still resolve inside the right domain.
    assert c_body["originalThumbnailUrl"].startswith(f"/media/{aid}/orig")
    assert client.get(f"/media/{aid}/orig").status_code == 200

    # Restore uncropped original
    restored = client.post(f"/api/assets/{aid}/crop/restore")
    assert restored.status_code == 200
    assert restored.json()["dimensions"] == "160x240"
    assert restored.json()["cropBox"] is None

    # Local Lanczos upscale (ComfyUI offline -> graceful fallback)
    upscaled = client.post("/api/ops/upscale", json={"assetIds": [aid], "scale": "2x"})
    assert upscaled.status_code == 200
    u_asset = upscaled.json()["updated"][0]
    assert u_asset["upscaled"] is True
    assert u_asset["dimensions"] == "320x480"

    # Auto-crop to nearest aspect ratio (170x100 snaps to 16:9 -> 170x96)
    wide_up = client.post(
        "/api/assets/upload",
        files=[("files", ("wide_ref.png", _make_png_bytes(170, 100), "image/png"))],
    )
    assert wide_up.status_code == 200
    wid = wide_up.json()["assets"][0]["id"]
    auto_res = client.post("/api/ops/auto-crop", json={"assetIds": [wid]})
    assert auto_res.status_code == 200
    auto_body = auto_res.json()
    assert auto_body["presets"][wid] == "16:9"
    assert auto_body["updated"][0]["dimensions"] in ("170x96", "170x95", "169x95")
    assert auto_body["updated"][0]["cropBox"] is not None
    assert client.post(f"/api/assets/{wid}/crop/restore").json()["dimensions"] == "170x100"


def test_collections_from_selection_export_zip_and_training(client: TestClient):
    png = _make_png_bytes(200, 200)
    up = client.post(
        "/api/assets/upload",
        files=[
            ("files", ("sample_a.png", png, "image/png")),
            ("files", ("sample_b.png", png, "image/png")),
        ],
    )
    ids = [a["id"] for a in up.json()["assets"]]

    # Caption manually
    client.patch(f"/api/assets/{ids[0]}", json={"caption": "side portrait"})
    client.patch(f"/api/assets/{ids[1]}", json={"caption": "standing character"})

    # Create collection from selection
    col_res = client.post(
        "/api/collections/from-selection",
        json={"name": "Rick Style", "assetIds": ids},
    )
    assert col_res.status_code == 200
    col = col_res.json()["collection"]
    cid = col["id"]

    # Update dataset config
    patched = client.patch(
        f"/api/collections/{cid}",
        json={"triggerWord": "rm_style", "scheme": "style", "captionMode": "long"},
    )
    assert patched.status_code == 200
    assert patched.json()["triggerWord"] == "rm_style"

    # Export ZIP + verify manifest SHA-256
    exp = client.post(f"/api/collections/{cid}/export", json={"prependTrigger": True})
    assert exp.status_code == 200
    exp_body = exp.json()
    assert exp_body["itemCount"] == 2
    manifest_path = Path(exp_body["manifestPath"])
    assert manifest_path.exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["kind"] == "dataset-export"
    assert len(manifest["files"]) == 4

    dl = client.get(exp_body["downloadUrl"])
    assert dl.status_code == 200
    assert hashlib.sha256(dl.content).hexdigest() == exp_body["sha256"]
    with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
        names = sorted(zf.namelist())
        assert names == ["0000.png", "0000.txt", "0001.png", "0001.txt"]
        assert zf.read("0000.txt").decode("utf-8").startswith("rm_style, ")

    # Enqueue & drive training job lifecycle
    job_res = client.post(
        "/api/training/jobs",
        json={
            "datasetId": cid,
            "trainMode": "t2i",
            "serverId": "srv-fizgig-local",
            "rank": 16,
            "epochs": 20,
            "samplePrompts": ["portrait on black background"],
        },
    )
    assert job_res.status_code == 200
    job = job_res.json()
    jid = job["id"]
    assert jid.startswith("tq_")
    assert job["samplePrompts"][0].startswith("rm_style, ")

    assert client.post(f"/api/training/jobs/{jid}/continue", json={"extraEpochs": 5}).json()["epochs"] == 25
    assert client.post(f"/api/training/jobs/{jid}/stop").json()["phase"] == "stopped"
    resumed = client.post(f"/api/training/jobs/{jid}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["phase"] == "training"
    assert resumed.json()["epochs"] == 25
    assert client.post(f"/api/training/jobs/{jid}/retry").json()["phase"] == "training"
    assert client.delete(f"/api/training/jobs/{jid}").json()["deleted"] == jid


def test_servers_agent_prefs_and_reset(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    # Mock HTTP probe to simulate online ComfyUI server
    class FakeResp:
        status_code = 200

    monkeypatch.setattr("backend.services.server_service.requests.get", lambda *a, **kw: FakeResp())
    tested = client.post("/api/servers/srv-comfy-seedvr2/test")
    assert tested.status_code == 200
    assert tested.json()["status"] == "online"

    # Unconfigured default Modal server rejects power toggle with 400 (not fake online)
    modal = client.post("/api/servers/srv-modal-l40s/power")
    assert modal.status_code == 400
    assert "Modal 启动配置不完整" in modal.json()["detail"]

    added = client.post(
        "/api/servers",
        json={"kind": "fizgig", "name": "Remote 4090", "url": "http://127.0.0.1:7869"},
    )
    assert added.status_code == 200
    assert added.json()["active"] is True
    added_id = added.json()["id"]

    # Patch Modal GPU to L4 + save & clear auth token (without leaking auth_token)
    patched = client.patch(
        "/api/servers/srv-modal-l40s",
        json={"gpu": "L4 (24GB)", "token": "sk-test-token"},
    )
    assert patched.status_code == 200
    assert patched.json()["gpu"] == "L4 (24GB)"
    assert patched.json()["tokenSet"] is True
    assert "auth_token" not in patched.json()

    cleared = client.patch(
        "/api/servers/srv-modal-l40s",
        json={"clearToken": True},
    )
    assert cleared.status_code == 200
    assert cleared.json()["tokenSet"] is False

    # Delete added Fizgig server and promote srv-fizgig-local back to active
    deleted = client.delete(f"/api/servers/{added_id}")
    assert deleted.status_code == 200
    remaining = {item["id"]: item for item in deleted.json()}
    assert added_id not in remaining
    assert remaining["srv-fizgig-local"]["active"] is True

    # GPU catalog includes L4 and L40S
    cat = client.get("/api/servers/gpu-catalog")
    assert cat.status_code == 200
    cat_ids = {g["id"] for g in cat.json()}
    assert {"L4", "L40S", "B200"}.issubset(cat_ids)

    # Multi-instance Modal creation with activate=False & nested config
    second_modal = client.post(
        "/api/servers",
        json={
            "kind": "modal",
            "name": "Modal L4 Backup",
            "url": "https://modal.run/xmsthc/fizgig-l4",
            "activate": False,
            "config": {
                "project_dir": "/tmp/modal-fizgig",
                "gpu": "L4",
                "auto_gpu": False,
                "allowed_gpus": ["L4", "A10G"],
            },
        },
    )
    assert second_modal.status_code == 200
    sm = second_modal.json()
    assert sm["active"] is False
    assert sm["gpu"] == "L4 (24GB)"
    assert sm["config"]["project_dir"] == "/tmp/modal-fizgig"
    assert sm["config"]["auto_gpu"] is False
    assert sm["config"]["allowed_gpus"] == ["L4", "A10G"]

    switched = client.post(f"/api/servers/{sm['id']}/select")
    assert switched.status_code == 200
    by_id = {item["id"]: item for item in switched.json()}
    assert by_id[sm["id"]]["active"] is True
    assert by_id["srv-modal-l40s"]["active"] is False

    cleaned = client.delete(f"/api/servers/{sm['id']}")
    assert cleaned.status_code == 200
    assert {item["id"]: item for item in cleaned.json()}["srv-modal-l40s"]["active"] is True

    # Nested Fizgig launcher & password persistence without leaking raw auth_password
    fz_patch = client.patch(
        "/api/servers/srv-fizgig-local",
        json={
            "password": "secret-pass",
            "config": {"launcher": {"start_command": "bash start.sh", "host": "gpu-box"}},
        },
    )
    assert fz_patch.status_code == 200
    fz = fz_patch.json()
    assert fz["passwordSet"] is True
    assert "auth_password" not in fz
    assert fz["config"]["launcher"]["start_command"] == "bash start.sh"
    assert fz["config"]["launcher"]["host"] == "gpu-box"

    # Agent session & real workspace status query
    ses = client.post("/api/agent/sessions", json={"model": "Claude Sonnet 4"}).json()
    reply = client.post(
        f"/api/agent/sessions/{ses['id']}/messages",
        json={"text": "检查当前数据集与服务器状态"},
    )
    assert reply.status_code == 200
    assert reply.json()["agentMessage"]["toolCalls"][0]["tool"] == "ldp_dataset_status"

    # Prefs persistence
    client.patch(
        "/api/workspace/prefs",
        json={
            "projectTitle": "测试项目",
            "sidebarOrder": ["library", "servers", "pairing", "training"],
        },
    )
    ws = client.get("/api/workspace").json()
    assert ws["projectTitle"] == "测试项目"
    assert ws["sidebarOrder"] == [
        "library",
        "pairing",
        "trash",
        "privacy",
        "mask",
    ]

    # Reset restores defaults
    rst = client.post("/api/workspace/reset")
    assert rst.status_code == 200
    assert rst.json()["projectTitle"] == "Latent Forge 工作区"
    assert rst.json()["sidebarOrder"] == [
        "library",
        "pairing",
        "trash",
        "privacy",
        "mask",
    ]


def test_selective_manual_import(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    legacy_root = tmp_path / "legacy_data"
    raw_picked = legacy_root / "raw" / "rm_start"
    raw_skipped = legacy_root / "raw" / "rm_other"
    ds_dir = legacy_root / "dataset" / "rm_ds"
    (raw_picked / "_hr").mkdir(parents=True)
    raw_skipped.mkdir(parents=True)
    ds_dir.mkdir(parents=True)

    (raw_picked / "frame_01.png").write_bytes(_make_png_bytes(100, 150))
    (raw_picked / "_hr" / "frame_01.png").write_bytes(_make_png_bytes(200, 300))
    (raw_picked / "captions.json").write_text(
        json.dumps({"frame_01.png": "rm_style, cartoon portrait"}), encoding="utf-8"
    )
    (raw_skipped / "ignored.png").write_bytes(_make_png_bytes(80, 80))

    (ds_dir / "0000.png").write_bytes(_make_png_bytes(120, 120))
    (ds_dir / "0000.txt").write_text("rm_style, character sheet", encoding="utf-8")
    (ds_dir / "dataset_info.json").write_text(
        json.dumps({"trigger": "rm_style", "scheme": "style"}), encoding="utf-8"
    )

    # Legacy fizgig config with a secret that must NEVER appear in scan/workspace
    (legacy_root / "fizgig.json").write_text(
        json.dumps(
            {
                "instances": [
                    {
                        "id": "fz_custom",
                        "name": "Lab 4090",
                        "url": "http://192.168.1.99:7860",
                        "proxy_token": "super-secret-token-value",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    # Legacy train_queue.sqlite3
    tq_conn = sqlite3.connect(str(legacy_root / "train_queue.sqlite3"))
    tq_conn.execute(
        "CREATE TABLE jobs (id TEXT PRIMARY KEY, created REAL, status TEXT, payload TEXT, updated REAL)"
    )
    tq_conn.execute(
        "INSERT INTO jobs VALUES (?, ?, ?, ?, ?)",
        (
            "tq_old1234567",
            1765890000.0,
            "completed",
            json.dumps({"lora_name": "rm_lora_v1", "dataset": "rm_ds", "epochs": 24}),
            1765891000.0,
        ),
    )
    tq_conn.commit()
    tq_conn.close()

    monkeypatch.setenv("LATENT_FORGE_IMPORT_SOURCE_DIR", str(legacy_root))

    scan = client.get("/api/import/scan")
    assert scan.status_code == 200
    assert "super-secret-token-value" not in scan.text
    sbody = scan.json()
    folder_names = {f["name"]: f for f in sbody["folders"]}
    assert set(folder_names) == {"rm_start", "rm_other", "rm_ds"}
    assert folder_names["rm_start"]["hasHr"] is True
    assert folder_names["rm_start"]["captionedCount"] == 1
    assert sbody["servers"][0]["hasSecret"] is True

    # Preview route & traversal guard
    prev_ok = client.get(
        "/api/import/preview",
        params={"kind": "raw", "name": "rm_start", "file": "frame_01.png"},
    )
    assert prev_ok.status_code == 200
    prev_bad = client.get(
        "/api/import/preview",
        params={"kind": "raw", "name": "..", "file": "fizgig.json"},
    )
    assert prev_bad.status_code in (400, 404)

    # Selective import: ONLY rm_start + server + training job (NOT rm_other or rm_ds)
    res = client.post(
        "/api/import/execute",
        json={
            "sources": [{"kind": "raw", "name": "rm_start", "targetName": "Rick Start"}],
            "trainingJobIds": ["tq_old1234567"],
            "serverIds": ["fizgig:fz_custom"],
        },
    )
    assert res.status_code == 200
    ebody = res.json()
    assert ebody["collectionsCreated"] == 1
    assert ebody["assetsImported"] == 1
    assert ebody["trainingJobsImported"] == 1
    assert ebody["serversImported"] == 1
    ws = ebody["workspace"]
    assert [c["name"] for c in ws["collections"]] == ["Rick Start"]
    assert len(ws["assets"]) == 1
    assert ws["assets"][0]["upscaled"] is True
    assert ws["assets"][0]["dimensions"] == "200x300"
    assert ws["assets"][0]["caption"] == "rm_style, cartoon portrait"
    assert "super-secret-token-value" not in json.dumps(ws)
    # Source files untouched
    assert (raw_picked / "frame_01.png").exists()
    assert (raw_skipped / "ignored.png").exists()


def test_legacy_sidebar_order_includes_pairing(client: TestClient):
    with db.get_conn() as conn:
        db.set_kv(conn, "sidebarOrder", ["library", "training", "servers"])
    ws = client.get("/api/workspace")
    assert ws.status_code == 200
    # training/servers are fixed global entries now (filtered out of the order);
    # only the draggable workspace items remain, with defaults appended.
    assert ws.json()["sidebarOrder"] == [
        "library",
        "pairing",
        "trash",
        "privacy",
        "mask",
    ]


def test_i2i_pairing_flow_and_start_end_export(client: TestClient):
    # Create an I2I pairing dataset collection
    i2i_res = client.post(
        "/api/collections",
        json={"name": "Pair Style", "datasetType": "i2i"},
    )
    assert i2i_res.status_code == 200
    i2i_col = i2i_res.json()
    i2i_id = i2i_col["id"]
    assert i2i_col["datasetType"] == "i2i"

    # Exporting before any pairs exist should return 400
    empty_exp = client.post(f"/api/collections/{i2i_id}/export", json={"prependTrigger": True})
    assert empty_exp.status_code == 400

    # Configure triggerWord
    client.patch(f"/api/collections/{i2i_id}", json={"triggerWord": "fx_edit"})

    # Create a source library collection and verify loading it into pairing stays non-destructive
    src_up = client.post(
        "/api/assets/upload",
        files=[("files", ("src_start.png", _make_png_bytes(160, 120), "image/png"))],
    )
    src_asset_id = src_up.json()["assets"][0]["id"]
    src_col = client.post(
        "/api/collections/from-selection",
        json={"name": "Library Source", "assetIds": [src_asset_id]},
    ).json()["collection"]

    load_res = client.post(
        f"/api/pairing/{i2i_id}/pool/collection",
        json={"side": "start", "sourceCollectionId": src_col["id"]},
    )
    assert load_res.status_code == 200
    assert len(load_res.json()["startPool"]) == 1
    # Original asset still belongs to Library Source collection
    ws_assets = {a["id"]: a for a in client.get("/api/assets").json()}
    assert ws_assets[src_asset_id]["collectionId"] == src_col["id"]

    # Direct upload into end pool (one matching 4:3, one mismatching 1:2)
    end_up = client.post(
        f"/api/pairing/{i2i_id}/pool/upload",
        data={"side": "end"},
        files=[
            ("files", ("end_match.png", _make_png_bytes(200, 150), "image/png")),
            ("files", ("end_mismatch.png", _make_png_bytes(120, 240), "image/png")),
        ],
    )
    assert end_up.status_code == 200
    end_match_id = end_up.json()["uploaded"][0]["id"]
    end_mismatch_id = end_up.json()["uploaded"][1]["id"]

    # Aspect-ratio mismatch (>2%) is rejected
    bad_pair = client.post(
        f"/api/pairing/{i2i_id}/pairs",
        json={"startAssetId": src_asset_id, "endAssetId": end_mismatch_id},
    )
    assert bad_pair.status_code == 400

    # Compatible pair succeeds
    good_pair = client.post(
        f"/api/pairing/{i2i_id}/pairs",
        json={
            "startAssetId": src_asset_id,
            "endAssetId": end_match_id,
            "instruction": "turn daylight street into neon rain",
        },
    )
    assert good_pair.status_code == 200
    gbody = good_pair.json()
    assert gbody["counts"]["paired"] == 1
    assert gbody["counts"]["startUnpaired"] == 0
    assert gbody["counts"]["endUnpaired"] == 1
    pair_id = gbody["pairs"][0]["id"]

    # Duplicate pairing of same start is rejected
    dup_pair = client.post(
        f"/api/pairing/{i2i_id}/pairs",
        json={"startAssetId": src_asset_id, "endAssetId": end_mismatch_id},
    )
    assert dup_pair.status_code == 400

    # Update pair instruction
    upd_pair = client.patch(
        f"/api/pairing/{i2i_id}/pairs/{pair_id}",
        json={"instruction": "convert to neon rainy night"},
    )
    assert upd_pair.status_code == 200
    assert upd_pair.json()["pairs"][0]["instruction"] == "convert to neon rainy night"

    # Workspace snapshot includes i2iPairs so Library view displays completed pairs
    ws_pairs = client.get("/api/workspace").json()["i2iPairs"]
    assert len(ws_pairs) == 1
    assert ws_pairs[0]["collectionId"] == i2i_id
    assert ws_pairs[0]["startAssetId"] == src_asset_id
    assert ws_pairs[0]["endAssetId"] == end_match_id
    assert ws_pairs[0]["instruction"] == "convert to neon rainy night"

    # Cannot remove paired asset from pool until unpaired
    blocked_rm = client.delete(f"/api/pairing/{i2i_id}/pool/start/{src_asset_id}")
    assert blocked_rm.status_code == 400

    # Export I2I ZIP -> start/0000.png, end/0000.png, end/0000.txt + manifest
    exp = client.post(f"/api/collections/{i2i_id}/export", json={"prependTrigger": True})
    assert exp.status_code == 200
    ebody = exp.json()
    assert ebody["itemCount"] == 1
    assert ebody["layout"] == "start-end"

    manifest = json.loads(Path(ebody["manifestPath"]).read_text(encoding="utf-8"))
    assert manifest["datasetType"] == "i2i"
    assert manifest["layout"] == "start-end"
    assert [f["path"] for f in manifest["files"]] == [
        "start/0000.png",
        "end/0000.png",
        "end/0000.txt",
    ]

    dl = client.get(ebody["downloadUrl"])
    assert dl.status_code == 200
    assert hashlib.sha256(dl.content).hexdigest() == ebody["sha256"]
    with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
        assert sorted(zf.namelist()) == ["end/0000.png", "end/0000.txt", "start/0000.png"]
        assert zf.read("end/0000.txt").decode("utf-8") == "fx_edit, convert to neon rainy night"

    # Enqueue training job with trainMode="auto" resolves to "i2i"
    servers = client.get("/api/servers").json()
    job_res = client.post(
        "/api/training/jobs",
        json={
            "datasetId": i2i_id,
            "trainMode": "auto",
            "serverId": servers[0]["id"],
            "rank": 16,
            "epochs": 10,
            "samplePrompts": ["rainy neon street"],
        },
    )
    assert job_res.status_code == 200
    assert job_res.json()["trainMode"] == "i2i"

    # Unpair then remove from pool
    unpair_res = client.delete(f"/api/pairing/{i2i_id}/pairs/{pair_id}")
    assert unpair_res.status_code == 200
    assert unpair_res.json()["counts"]["paired"] == 0
    assert client.get("/api/workspace").json()["i2iPairs"] == []
    rm_ok = client.delete(f"/api/pairing/{i2i_id}/pool/start/{src_asset_id}")
    assert rm_ok.status_code == 200
    assert rm_ok.json()["counts"]["startTotal"] == 0


def _unique_index_columns(conn: sqlite3.Connection, table: str) -> list[list[str]]:
    out: list[list[str]] = []
    for idx in conn.execute(f"PRAGMA index_list({table})").fetchall():
        if not int(idx["unique"]):
            continue
        name = str(idx["name"]).replace("'", "''")
        out.append(
            [
                row["name"]
                for row in conn.execute(f"PRAGMA index_info('{name}')").fetchall()
            ]
        )
    return out


def test_i2i_pairing_migrates_legacy_end_unique(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root = tmp_path / "legacy_workspace"
    monkeypatch.setenv("LATENT_FORGE_DATA_DIR", str(data_root))
    db._INITIALIZED_PATH = None
    try:
        db.init_db(force=True)
        now = 1797700000000
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO collections (id, name, date_group, created_at, dataset_type)
                VALUES ('col_legacy', 'Legacy I2I', 'today', ?, 'i2i')
                """,
                (now,),
            )
            for asset_id in ("start_a", "start_b", "start_c", "end_shared", "end_other"):
                conn.execute(
                    """
                    INSERT INTO assets (
                        id, title, kind, origin, aspect_ratio, numeric_ratio,
                        orig_path, current_path, date_group, created_at
                    ) VALUES (?, ?, 'image', 'upload', '4:3', 1.333, ?, ?, 'today', ?)
                    """,
                    (
                        asset_id,
                        asset_id,
                        f"/tmp/{asset_id}.png",
                        f"/tmp/{asset_id}.png",
                        now,
                    ),
                )
            conn.executemany(
                """
                INSERT INTO i2i_pool_items (id, collection_id, side, asset_id, added_at)
                VALUES (?, 'col_legacy', ?, ?, ?)
                """,
                [
                    ("pool_start_a", "start", "start_a", now + 1),
                    ("pool_start_b", "start", "start_b", now + 2),
                    ("pool_end_shared", "end", "end_shared", now + 3),
                    ("pool_end_other", "end", "end_other", now + 4),
                ],
            )
            # Recreate the old schema with both start and end unique constraints.
            conn.execute("DROP TABLE i2i_pairs")
            conn.execute(
                """
                CREATE TABLE i2i_pairs (
                    id TEXT PRIMARY KEY,
                    collection_id TEXT NOT NULL,
                    pair_index INTEGER NOT NULL,
                    start_asset_id TEXT NOT NULL,
                    end_asset_id TEXT NOT NULL,
                    instruction TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    UNIQUE(collection_id, start_asset_id),
                    UNIQUE(collection_id, end_asset_id),
                    FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE,
                    FOREIGN KEY (start_asset_id) REFERENCES assets(id) ON DELETE CASCADE,
                    FOREIGN KEY (end_asset_id) REFERENCES assets(id) ON DELETE CASCADE
                )
                """
            )
            conn.executemany(
                """
                INSERT INTO i2i_pairs (
                    id, collection_id, pair_index, start_asset_id, end_asset_id,
                    instruction, created_at
                ) VALUES (?, 'col_legacy', ?, ?, ?, ?, ?)
                """,
                [
                    (
                        "pair_legacy_a",
                        3,
                        "start_a",
                        "end_shared",
                        "legacy instruction a",
                        now + 10,
                    ),
                    (
                        "pair_legacy_b",
                        7,
                        "start_b",
                        "end_other",
                        "legacy instruction b",
                        now + 20,
                    ),
                ],
            )
            before_pairs = [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT id, collection_id, pair_index, start_asset_id,
                           end_asset_id, created_at
                    FROM i2i_pairs ORDER BY pair_index
                    """
                ).fetchall()
            ]
            before_pool = [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT id, collection_id, side, asset_id, added_at
                    FROM i2i_pool_items ORDER BY added_at
                    """
                ).fetchall()
            ]
            assert ["collection_id", "end_asset_id"] in _unique_index_columns(
                conn, "i2i_pairs"
            )

        # The migration runs during init_db and is idempotent.
        db.init_db(force=True)
        db.init_db(force=True)

        with db.get_conn() as conn:
            unique_cols = _unique_index_columns(conn, "i2i_pairs")
            assert ["collection_id", "start_asset_id"] in unique_cols
            assert ["collection_id", "end_asset_id"] not in unique_cols

            after_pairs = [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT id, collection_id, pair_index, start_asset_id,
                           end_asset_id, created_at
                    FROM i2i_pairs ORDER BY pair_index
                    """
                ).fetchall()
            ]
            after_pool = [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT id, collection_id, side, asset_id, added_at
                    FROM i2i_pool_items ORDER BY added_at
                    """
                ).fetchall()
            ]
            assert after_pairs == before_pairs
            assert after_pool == before_pool
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
            pair_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(i2i_pairs)").fetchall()
            }
            assert "instruction" not in pair_cols
            end_instructions = {
                row["asset_id"]: row["instruction"]
                for row in conn.execute(
                    "SELECT asset_id, instruction FROM i2i_end_instructions WHERE collection_id = 'col_legacy'"
                ).fetchall()
            }
            assert end_instructions == {
                "end_shared": "legacy instruction a",
                "end_other": "legacy instruction b",
            }

            # A different start can now reuse the existing end.
            conn.execute(
                """
                INSERT INTO i2i_pairs (
                    id, collection_id, pair_index, start_asset_id, end_asset_id,
                    created_at
                ) VALUES ('pair_legacy_c', 'col_legacy', 8, 'start_c', 'end_shared', ?)
                """,
                (now + 30,),
            )
            assert (
                conn.execute(
                    "SELECT COUNT(*) FROM i2i_pairs WHERE end_asset_id = 'end_shared'"
                ).fetchone()[0]
                == 2
            )

            # The same start still cannot be paired twice.
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO i2i_pairs (
                        id, collection_id, pair_index, start_asset_id, end_asset_id,
                        created_at
                    ) VALUES ('pair_legacy_dup', 'col_legacy', 9, 'start_a', 'end_other', ?)
                    """,
                    (now + 40,),
                )
    finally:
        db._INITIALIZED_PATH = None


def test_i2i_pairing_shared_end_reuse_delete_and_export(
    client: TestClient, tmp_path: Path
) -> None:
    i2i_id = client.post(
        "/api/collections",
        json={"name": "Shared End Pair", "datasetType": "i2i"},
    ).json()["id"]
    client.patch(f"/api/collections/{i2i_id}", json={"triggerWord": "fx_edit"})

    start_up = client.post(
        f"/api/pairing/{i2i_id}/pool/upload",
        data={"side": "start"},
        files=[
            ("files", ("start_a.png", _make_png_bytes(160, 120, (10, 20, 30)), "image/png")),
            ("files", ("start_b.png", _make_png_bytes(160, 120, (40, 50, 60)), "image/png")),
        ],
    )
    assert start_up.status_code == 200
    start_ids = [a["id"] for a in start_up.json()["uploaded"]]

    end_up = client.post(
        f"/api/pairing/{i2i_id}/pool/upload",
        data={"side": "end"},
        files=[
            ("files", ("shared_end.png", _make_png_bytes(160, 120, (200, 10, 10)), "image/png")),
        ],
    )
    assert end_up.status_code == 200
    end_id = end_up.json()["uploaded"][0]["id"]

    first = client.post(
        f"/api/pairing/{i2i_id}/pairs",
        json={
            "startAssetId": start_ids[0],
            "endAssetId": end_id,
            "instruction": "first edit",
        },
    )
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["counts"]["paired"] == 1
    assert first_body["counts"]["endAvailable"] == 1
    assert first_body["counts"]["endUsed"] == 1
    assert first_body["counts"]["endUnpaired"] == 0
    assert first_body["endPairCounts"][end_id] == 1
    assert [a["id"] for a in first_body["endPool"]] == [end_id]

    # A second, different start may reuse the same end.
    second = client.post(
        f"/api/pairing/{i2i_id}/pairs",
        json={
            "startAssetId": start_ids[1],
            "endAssetId": end_id,
            "instruction": "second edit",
        },
    )
    assert second.status_code == 200
    second_body = second.json()
    assert second_body["counts"]["paired"] == 2
    assert second_body["counts"]["endAvailable"] == 1
    assert second_body["counts"]["endUsed"] == 1
    assert second_body["counts"]["endUnpaired"] == 0
    assert second_body["endPairCounts"][end_id] == 2
    assert [a["id"] for a in second_body["endPool"]] == [end_id]
    assert second_body["startPool"] == []
    assert {p["startAsset"]["id"] for p in second_body["pairs"]} == set(start_ids)
    assert all(p["endAsset"]["id"] == end_id for p in second_body["pairs"])

    # Reusing a start is still rejected.
    dup = client.post(
        f"/api/pairing/{i2i_id}/pairs",
        json={"startAssetId": start_ids[0], "endAssetId": end_id},
    )
    assert dup.status_code == 400
    assert "Start" in dup.json()["detail"]

    # State/API keeps the shared end selectable with its usage count.
    state = client.get(f"/api/pairing/{i2i_id}")
    assert state.status_code == 200
    state_body = state.json()
    assert [a["id"] for a in state_body["endPool"]] == [end_id]
    assert state_body["endPairCounts"][end_id] == 2
    assert state_body["counts"]["endAvailable"] == 1
    assert state_body["counts"]["endUsed"] == 1

    # The shared end cannot be removed from the pool while any pair uses it.
    blocked_rm = client.delete(f"/api/pairing/{i2i_id}/pool/end/{end_id}")
    assert blocked_rm.status_code == 400

    # Dataset export writes one numbered start/end/instruction set per pair.
    exp = client.post(f"/api/collections/{i2i_id}/export", json={"prependTrigger": True})
    assert exp.status_code == 200
    exp_body = exp.json()
    assert exp_body["itemCount"] == 2
    assert exp_body["layout"] == "start-end"
    manifest = json.loads(Path(exp_body["manifestPath"]).read_text(encoding="utf-8"))
    assert [f["path"] for f in manifest["files"]] == [
        "start/0000.png",
        "end/0000.png",
        "end/0000.txt",
        "start/0001.png",
        "end/0001.png",
        "end/0001.txt",
    ]
    dl = client.get(exp_body["downloadUrl"])
    assert dl.status_code == 200
    assert hashlib.sha256(dl.content).hexdigest() == exp_body["sha256"]
    with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
        assert sorted(zf.namelist()) == [
            "end/0000.png",
            "end/0000.txt",
            "end/0001.png",
            "end/0001.txt",
            "start/0000.png",
            "start/0001.png",
        ]
        assert zf.read("end/0000.txt").decode("utf-8") == "fx_edit, second edit"
        assert zf.read("end/0001.txt").decode("utf-8") == "fx_edit, second edit"
        assert zf.read("end/0000.png") == zf.read("end/0001.png")
        assert zf.read("start/0000.png") != zf.read("start/0001.png")

    # Training ZIPs likewise duplicate the shared end into numbered entries.
    from backend.services import training_service

    out_dir = tmp_path / "fizgig_shared"
    out_dir.mkdir()
    target_zip, control_zip, _, _, _ = training_service._build_fizgig_dataset_zips(
        i2i_id, "i2i", True, out_dir
    )
    assert control_zip is not None
    with zipfile.ZipFile(control_zip) as zf_start, zipfile.ZipFile(target_zip) as zf_end:
        assert sorted(zf_start.namelist()) == ["0000.jpg", "0001.jpg"]
        assert sorted(zf_end.namelist()) == [
            "0000.jpg",
            "0000.txt",
            "0001.jpg",
            "0001.txt",
        ]
        assert zf_start.read("0000.jpg") != zf_start.read("0001.jpg")
        assert zf_end.read("0000.jpg") == zf_end.read("0001.jpg")
        assert zf_end.read("0000.txt").decode("utf-8") == "fx_edit, second edit"
        assert zf_end.read("0001.txt").decode("utf-8") == "fx_edit, second edit"

    # Removing one pair keeps the other pair and the shared end intact.
    pair_first_id = next(
        p["id"] for p in second_body["pairs"] if p["startAsset"]["id"] == start_ids[0]
    )
    pair_second_id = next(
        p["id"] for p in second_body["pairs"] if p["startAsset"]["id"] == start_ids[1]
    )
    after_first_delete = client.delete(
        f"/api/pairing/{i2i_id}/pairs/{pair_first_id}"
    )
    assert after_first_delete.status_code == 200
    after_first_body = after_first_delete.json()
    assert after_first_body["counts"]["paired"] == 1
    assert after_first_body["endPairCounts"][end_id] == 1
    assert [a["id"] for a in after_first_body["endPool"]] == [end_id]
    assert [p["startAsset"]["id"] for p in after_first_body["pairs"]] == [start_ids[1]]
    assert [a["id"] for a in after_first_body["startPool"]] == [start_ids[0]]
    assert client.delete(f"/api/pairing/{i2i_id}/pool/end/{end_id}").status_code == 400

    after_second_delete = client.delete(
        f"/api/pairing/{i2i_id}/pairs/{pair_second_id}"
    )
    assert after_second_delete.status_code == 200
    after_second_body = after_second_delete.json()
    assert after_second_body["counts"]["paired"] == 0
    assert after_second_body["endPairCounts"][end_id] == 0
    assert after_second_body["counts"]["endAvailable"] == 1
    assert after_second_body["counts"]["endUsed"] == 0
    assert [a["id"] for a in after_second_body["endPool"]] == [end_id]
    rm_ok = client.delete(f"/api/pairing/{i2i_id}/pool/end/{end_id}")
    assert rm_ok.status_code == 200
    assert rm_ok.json()["endPool"] == []


def test_i2i_pairing_replaces_pair_when_previous_end_is_trashed(
    client: TestClient,
) -> None:
    i2i_id = client.post(
        "/api/collections",
        json={"name": "trashed_end_reuse", "datasetType": "i2i"},
    ).json()["id"]
    start_up = client.post(
        f"/api/pairing/{i2i_id}/pool/upload",
        data={"side": "start"},
        files=[("files", ("start.png", _make_png_bytes(160, 120, (10, 20, 30)), "image/png"))],
    )
    assert start_up.status_code == 200
    start_id = start_up.json()["uploaded"][0]["id"]
    end_up = client.post(
        f"/api/pairing/{i2i_id}/pool/upload",
        data={"side": "end"},
        files=[
            ("files", ("end_a.png", _make_png_bytes(160, 120, (200, 10, 10)), "image/png")),
            ("files", ("end_b.png", _make_png_bytes(160, 120, (10, 200, 10)), "image/png")),
        ],
    )
    assert end_up.status_code == 200
    end_a_id, end_b_id = [a["id"] for a in end_up.json()["uploaded"]]

    first = client.post(
        f"/api/pairing/{i2i_id}/pairs",
        json={"startAssetId": start_id, "endAssetId": end_a_id},
    )
    assert first.status_code == 200
    trashed = client.post("/api/assets/trash", json={"assetIds": [end_a_id]})
    assert trashed.status_code == 200
    state = client.get(f"/api/pairing/{i2i_id}").json()
    assert state["pairs"] == []
    assert [a["id"] for a in state["startPool"]] == [start_id]

    replace = client.post(
        f"/api/pairing/{i2i_id}/pairs",
        json={"startAssetId": start_id, "endAssetId": end_b_id},
    )
    assert replace.status_code == 200, replace.text
    body = replace.json()
    assert len(body["pairs"]) == 1
    assert body["pairs"][0]["endAsset"]["id"] == end_b_id


def test_copy_assets_and_transfer_collection_between_collections(client: TestClient):
    col_a = client.post("/api/collections", json={"name": "Source A"}).json()["id"]
    col_b = client.post("/api/collections", json={"name": "Target B"}).json()["id"]

    img_1 = _make_png_bytes(160, 160, color=(20, 40, 80))
    img_2 = _make_png_bytes(180, 120, color=(90, 30, 50))
    up_a = client.post(
        "/api/assets/upload",
        data={"collectionId": col_a},
        files=[
            ("files", ("a_one.png", img_1, "image/png")),
            ("files", ("a_two.png", img_2, "image/png")),
        ],
    )
    assert up_a.status_code == 200
    a_ids = [a["id"] for a in up_a.json()["assets"]]

    # Upload img_1 into Target B so copy dedup skips it
    up_b = client.post(
        "/api/assets/upload",
        data={"collectionId": col_b},
        files=[("files", ("b_dup.png", img_1, "image/png"))],
    )
    assert up_b.status_code == 200

    # Non-destructive copy transfer A -> B skips 1 duplicate and copies 1 new image
    cp_res = client.post(
        f"/api/collections/{col_a}/transfer",
        json={"targetCollectionId": col_b, "mode": "copy"},
    )
    assert cp_res.status_code == 200
    cp_body = cp_res.json()
    assert cp_body["mode"] == "copy"
    assert cp_body["skipped"] == 1
    assert len(cp_body["assets"]) == 1
    assert cp_body["assets"][0]["collectionId"] == col_b
    assert cp_body["assets"][0]["title"] == "a_two.png"

    all_assets = client.get("/api/assets").json()
    assert len([a for a in all_assets if a["collectionId"] == col_a]) == 2
    assert len([a for a in all_assets if a["collectionId"] == col_b]) == 2

    # Self-transfer is rejected
    self_res = client.post(
        f"/api/collections/{col_a}/transfer",
        json={"targetCollectionId": col_a, "mode": "copy"},
    )
    assert self_res.status_code == 400

    # Direct asset copy to root library (collectionId=None) & dedup on repeat
    root_cp = client.post(
        "/api/assets/copy",
        json={"assetIds": [a_ids[0]], "collectionId": None},
    )
    assert root_cp.status_code == 200
    assert root_cp.json()["skipped"] == 0
    assert len(root_cp.json()["assets"]) == 1
    assert root_cp.json()["assets"][0]["collectionId"] is None
    assert root_cp.json()["assets"][0]["title"] == "a_one.png"

    root_cp_dup = client.post(
        "/api/assets/copy",
        json={"assetIds": [a_ids[0]], "collectionId": None},
    )
    assert root_cp_dup.status_code == 200
    assert root_cp_dup.json()["skipped"] == 1
    assert root_cp_dup.json()["assets"] == []

    # Move transfer A -> B moves A's 2 assets while keeping Source A collection intact
    mv_res = client.post(
        f"/api/collections/{col_a}/transfer",
        json={"targetCollectionId": col_b, "mode": "move"},
    )
    assert mv_res.status_code == 200
    assert mv_res.json()["mode"] == "move"
    assert len(mv_res.json()["assets"]) == 2
    after_assets = client.get("/api/assets").json()
    assert len([a for a in after_assets if a["collectionId"] == col_a]) == 0
    assert len([a for a in after_assets if a["collectionId"] == col_b]) == 4
    cols = {c["id"]: c for c in client.get("/api/collections").json()}
    assert cols[col_a]["trashed"] == 0


def test_sync_legacy_servers_imports_fizgig_modal_comfyui_and_is_idempotent(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    legacy = tmp_path / "legacy"
    legacy.mkdir(parents=True)

    (legacy / "fizgig.json").write_text(
        json.dumps(
            {
                "active_id": "fz_local",
                "instances": [
                    {
                        "id": "fz_modal",
                        "name": "modal",
                        "url": "https://example-modal.invalid",
                        "proxy_token": "tok-modal-secret",
                        "launcher": {"host": "", "start_command": ""},
                    },
                    {
                        "id": "fz_local",
                        "name": "workstation",
                        "url": "http://127.0.0.1:18081",
                        "proxy_token": "tok-local-secret",
                        "launcher": {"host": "127.0.0.1", "start_command": "bash run.sh"},
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    (legacy / "modal.json").write_text(
        json.dumps(
            {
                "active_id": "md_default",
                "instances": [
                    {
                        "id": "md_default",
                        "name": "默认",
                        "project_dir": "/tmp/example-modal-dir",
                        "app_file": "app.py",
                        "app_name": "example-fizgig",
                        "workspace_volume": "example-vol",
                        "gpu": "L4",
                        "allowed_gpus": ["L4"],
                        "auto_gpu": True,
                        "min_containers": 1,
                        "scaledown_seconds": 300,
                        "auto_stop": False,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (legacy / "comfyui.json").write_text(
        json.dumps(
            {
                "url": "http://127.0.0.1:55554",
                "color_correction": "wavelet",
                "max_short_edge": 1536,
                "max_resolution": 2048,
                "endpoints": [
                    {
                        "id": "ep_remote",
                        "name": "remote-seedvr2",
                        "url": "https://example-comfy.invalid",
                        "proxy_token": "tok-comfy-secret",
                    },
                    {
                        "id": "ep_tunnel",
                        "name": "127.0.0.1:55554",
                        "url": "http://127.0.0.1:55554",
                        "proxy_token": "",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("LATENT_FORGE_IMPORT_SOURCE_DIR", str(legacy))

    res = client.post("/api/servers/sync-legacy")
    assert res.status_code == 200
    body = res.json()
    assert body["synced"] == 5
    assert set(body["kinds"]) == {"comfyui", "fizgig", "modal"}

    raw_text = json.dumps(body, ensure_ascii=False)
    for secret in ("tok-modal-secret", "tok-local-secret", "tok-comfy-secret"):
        assert secret not in raw_text

    by_id = {s["id"]: s for s in body["servers"]}
    # Placeholders for synced kinds were replaced while caption placeholder remains
    assert "srv-fizgig-local" not in by_id
    assert "srv-modal-l40s" not in by_id
    assert "srv-comfy-seedvr2" not in by_id
    assert "srv-caption-joy" in by_id

    fz_list = [s for s in body["servers"] if s["kind"] == "fizgig"]
    assert len(fz_list) == 2
    assert by_id["srv-fz-fz_local"]["active"] is True
    assert by_id["srv-fz-fz_modal"]["active"] is False
    assert by_id["srv-fz-fz_local"]["tokenSet"] is True

    md = by_id["srv-md-md_default"]
    assert md["gpu"] == "L4 (24GB)"
    assert md["autoStopIdle"] is False
    assert md["config"]["project_dir"] == "/tmp/example-modal-dir"
    assert md["config"]["min_containers"] == 1

    cf_list = [s for s in body["servers"] if s["kind"] == "comfyui"]
    assert len(cf_list) == 2
    assert by_id["srv-cf-ep_tunnel"]["active"] is True
    assert by_id["srv-cf-ep_remote"]["active"] is False
    assert by_id["srv-cf-ep_remote"]["tokenSet"] is True
    assert by_id["srv-cf-ep_remote"]["config"]["max_short_edge"] == 1536
    assert by_id["srv-cf-ep_remote"]["config"]["color_correction"] == "wavelet"

    # Repeating sync is idempotent and does not duplicate servers
    res2 = client.post("/api/servers/sync-legacy")
    assert res2.status_code == 200
    assert len(res2.json()["servers"]) == len(body["servers"])


def test_upscale_uses_comfyui_view_and_forwards_proxy_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    from backend.services import ops_service

    up = client.post(
        "/api/assets/upload",
        files=[("files", ("target_end.png", _make_png_bytes(160, 240), "image/png"))],
    )
    assert up.status_code == 200
    asset_id = up.json()["assets"][0]["id"]

    patch_res = client.patch(
        "/api/servers/srv-comfy-seedvr2",
        json={
            "token": "tok-seedvr2",
            "config": {
                "max_short_edge": 1536,
                "max_resolution": 2048,
                "color_correction": "wavelet",
            },
        },
    )
    assert patch_res.status_code == 200

    recorded: dict = {}
    out_png = _make_png_bytes(480, 720, color=(90, 180, 120))

    class StubComfyUIClient:
        def __init__(self, base_url: str, *, timeout: float = 30.0, proxy_token: str = ""):
            recorded["base_url"] = base_url
            recorded["proxy_token"] = proxy_token

        def reachable(self) -> tuple[bool, str]:
            return True, "stub online"

        def upload_image(self, path: Path, *, subfolder: str = "lds") -> str:
            recorded["uploaded_name"] = path.name
            recorded["subfolder"] = subfolder
            return "uploaded_target.png"

        def queue(self, workflow: dict) -> str:
            recorded["workflow"] = workflow
            return "prompt_123"

        def wait(self, prompt_id: str, *, timeout: float = 900.0, poll_interval: float = 2.0):
            recorded["wait_prompt_id"] = prompt_id
            return [{"filename": "out_hr.png", "subfolder": "", "type": "output"}]

        def view(self, image: dict) -> bytes:
            recorded["viewed_image"] = image
            return out_png

    monkeypatch.setattr(ops_service, "ComfyUIClient", StubComfyUIClient)

    res = client.post(
        "/api/ops/upscale",
        json={"assetIds": [asset_id], "scale": "2x", "allowLocalFallback": False, "quiet": True},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["engine"] == "comfyui-seedvr2"
    assert len(body["updated"]) == 1
    assert body["updated"][0]["upscaled"] is True
    assert body["updated"][0]["dimensions"] == "480x720"
    assert recorded["proxy_token"] == "tok-seedvr2"
    assert recorded["wait_prompt_id"] == "prompt_123"
    assert recorded["viewed_image"]["filename"] == "out_hr.png"
    node4 = recorded["workflow"]["4"]["inputs"]
    assert node4["max_resolution"] == 2048
    assert node4["color_correction"] == "wavelet"


def test_background_upscale_job_reports_progress_and_supports_cancel(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    import threading
    import time
    from backend.services import ops_service
    from ldp.upscale import ComfyUIError, _node_stage_info

    assert _node_stage_info({"4": {"class_type": "SeedVR2VideoUpscaler"}}, "4")[0] == "SeedVR2 推理/解码"

    up = client.post(
        "/api/assets/upload",
        files=[
            ("files", ("a_one.png", _make_png_bytes(160, 240), "image/png")),
            ("files", ("a_two.png", _make_png_bytes(160, 240), "image/png")),
        ],
    )
    assert up.status_code == 200
    a_ids = [a["id"] for a in up.json()["assets"]]

    out_png = _make_png_bytes(320, 480, color=(40, 160, 120))
    stages_seen: list[str] = []

    class StubWsComfyClient:
        def __init__(self, base_url: str, *, timeout: float = 30.0, proxy_token: str = ""):
            self.base_url = base_url

        def reachable(self) -> tuple[bool, str]:
            return True, "stub online"

        def upload_image(self, path: Path, *, subfolder: str = "lds") -> str:
            return path.name

        def run_workflow(self, workflow: dict, *, timeout: float = 300.0, poll_interval: float = 1.5, on_progress=None, cancel_event=None):
            if on_progress:
                for st, pct in (("加载 DiT 模型", 28), ("SeedVR2 推理/解码 (1/2)", 70)):
                    stages_seen.append(st)
                    on_progress({"stage": st, "percent": pct})
            return [{"filename": "ws_out.png", "subfolder": "", "type": "output"}]

        def view(self, image: dict) -> bytes:
            return out_png

    try:
        monkeypatch.setattr(ops_service, "ComfyUIClient", StubWsComfyClient)

        start_res = client.post(
            "/api/ops/upscale/jobs",
            json={"assetIds": a_ids, "scale": "2x", "allowLocalFallback": False},
        )
        assert start_res.status_code == 200
        assert start_res.json()["status"] == "running"
        assert start_res.json()["total"] == 2

        final_job = None
        for _ in range(100):
            cur = client.get("/api/ops/upscale/jobs/current").json()["job"]
            if cur and cur["status"] in ("completed", "failed", "canceled"):
                final_job = cur
                break
            time.sleep(0.05)

        assert final_job is not None
        assert final_job["status"] == "completed"
        assert final_job["completed"] == 2
        assert final_job["total"] == 2
        assert final_job["engine"] == "comfyui-seedvr2"
        assert "SeedVR2 推理/解码 (1/2)" in stages_seen

        ws = client.get("/api/workspace").json()
        assert ws["upscaleJob"]["id"] == final_job["id"]
        by_id = {a["id"]: a for a in ws["assets"]}
        assert by_id[a_ids[0]]["upscaled"] is True
        assert by_id[a_ids[1]]["upscaled"] is True

        # Cancellation test with blocking run_workflow
        entered = threading.Event()

        class BlockingComfyClient(StubWsComfyClient):
            def run_workflow(self, workflow: dict, *, timeout: float = 300.0, poll_interval: float = 1.5, on_progress=None, cancel_event=None):
                entered.set()
                while cancel_event is not None and not cancel_event.is_set():
                    time.sleep(0.02)
                raise ComfyUIError("已取消放大任务")

        monkeypatch.setattr(ops_service, "ComfyUIClient", BlockingComfyClient)
        cancel_start = client.post(
            "/api/ops/upscale/jobs",
            json={"assetIds": a_ids, "scale": "2x", "allowLocalFallback": False},
        )
        assert cancel_start.status_code == 200
        assert entered.wait(timeout=3.0)

        cancel_res = client.post("/api/ops/upscale/jobs/cancel")
        assert cancel_res.status_code == 200

        canceled_job = None
        for _ in range(100):
            cur = client.get("/api/ops/upscale/jobs/current").json()["job"]
            if cur and cur["status"] == "canceled":
                canceled_job = cur
                break
            time.sleep(0.05)

        assert canceled_job is not None
        assert canceled_job["status"] == "canceled"
    finally:
        with ops_service._UPSCALE_LOCK:
            if ops_service._UPSCALE_CANCEL is not None:
                ops_service._UPSCALE_CANCEL.set()
            ops_service._UPSCALE_JOB = None
            ops_service._UPSCALE_CANCEL = None


def test_modal_runtime_deploy_stop_and_probe(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from backend.services import modal_manager, server_service
    from ldp import modal_runtime

    project_dir = tmp_path / "modal-fizgig"
    project_dir.mkdir(parents=True)
    (project_dir / "app.py").write_text("# dummy app\n", encoding="utf-8")
    bin_dir = project_dir / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    cli_file = bin_dir / "modal"
    cli_file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    cli_file.chmod(0o755)

    deploy_calls: list[dict[str, str]] = []
    stop_calls: list[str] = []
    probe_state = {"online": True, "device": "NVIDIA L4"}

    def fake_deploy(config: dict, on_line):
        env = modal_runtime.build_deploy_env(config)
        deploy_calls.append({"gpu": config["gpu"], "modal_gpu": env["MODAL_GPU"]})
        on_line(f"部署 {config['app_name']} · GPU {env['MODAL_GPU']}")
        return 0, f"https://demo--{config['app_name']}.modal.run"

    def fake_stop(config: dict):
        stop_calls.append(str(config.get("app_name") or ""))
        return 0, "stopped"

    def fake_probe(url: str, token: str, timeout: float = 8.0, *, server_id: str = ""):
        if probe_state["online"]:
            dev = probe_state["device"]
            return True, 125, dev, f"Fizgig 已就绪 · {dev}"
        return False, None, "", "HTTP 404"

    monkeypatch.setattr(
        modal_manager,
        "_RUNTIME_KWARGS",
        {
            "deploy": fake_deploy,
            "stop_app": fake_stop,
            "probe": lambda url, token: (True, f"Fizgig 已就绪 · {probe_state['device']}")
            if probe_state["online"]
            else (False, "HTTP 404"),
            "autostart": False,
            "probe_interval": 0.02,
            "auto_interval": 0.05,
        },
    )
    monkeypatch.setattr(modal_manager, "_WATCH_INTERVAL", 0.02)
    monkeypatch.setattr(server_service, "_probe_modal_endpoint", fake_probe)
    monkeypatch.setattr(
        modal_manager,
        "inspect_modal_activity",
        lambda _sid: {
            "checked": True,
            "cli_found": True,
            "app_name": "modal-fizgig",
            "app_id": "ap-test",
            "app_state": "deployed",
            "tasks": 1 if probe_state["online"] else 0,
            "active_containers": 1 if probe_state["online"] else 0,
            "has_active_containers": bool(probe_state["online"]),
            "error": "",
            "detail": (
                "Modal 控制面检测到 1 个活跃容器"
                if probe_state["online"]
                else "Modal App 已部署，当前 0 个活跃容器（休眠待机、未计费）；已跳过 HTTP 探测以免唤醒 GPU"
            ),
        },
    )

    try:
        # Configure Fizgig modal token + Modal server with L4
        fz = client.post(
            "/api/servers",
            json={
                "kind": "fizgig",
                "name": "Modal",
                "url": "https://demo--modal-fizgig.modal.run",
                "token": "wk-test.ws-secret",
                "activate": False,
            },
        )
        assert fz.status_code == 200

        created = client.post(
            "/api/servers",
            json={
                "kind": "modal",
                "name": "Modal L4 Real",
                "url": "https://demo--modal-fizgig.modal.run",
                "gpu": "L4 (24GB)",
                "activate": False,
                "config": {
                    "project_dir": str(project_dir),
                    "app_name": "modal-fizgig",
                    "gpu": "L4",
                    "auto_gpu": False,
                },
            },
        )
        assert created.status_code == 200
        srv = created.json()
        sid = srv["id"]
        assert srv["status"] == "offline"
        assert srv["runtime"]["configured"] is True

        # Start Modal -> runs ModalRuntime with MODAL_GPU=L4 and reaches online
        started = client.post(f"/api/servers/{sid}/power")
        assert started.status_code == 200
        assert started.json()["status"] in ("starting", "online")

        ready_srv = None
        for _ in range(100):
            rt_res = client.get(f"/api/servers/{sid}/runtime").json()
            servers = client.get("/api/servers").json()
            cur = next(s for s in servers if s["id"] == sid)
            if cur["status"] == "online" and rt_res["runtime"]["phase"] == "ready":
                ready_srv = cur
                break
            time.sleep(0.03)

        assert ready_srv is not None
        assert deploy_calls == [{"gpu": "L4", "modal_gpu": "L4"}]
        assert ready_srv["runtime"]["device"] == "NVIDIA L4"
        assert ready_srv["runtime"]["deviceMatches"] is True
        assert "wk-test.ws-secret" not in json.dumps(ready_srv)

        # Simulate Modal returning wrong GPU (T4) -> deviceMatches should flag False
        probe_state["device"] = "NVIDIA T4"
        tested_t4 = client.post(f"/api/servers/{sid}/test")
        assert tested_t4.status_code == 200
        t4_data = tested_t4.json()
        assert t4_data["status"] == "online"
        assert t4_data["runtime"]["device"] == "NVIDIA T4"
        assert t4_data["runtime"]["deviceMatches"] is False

        # Simulate Modal stopped (HTTP 404 / FizgigError) -> must mark offline
        probe_state["online"] = False
        tested_down = client.post(f"/api/servers/{sid}/test")
        assert tested_down.status_code == 200
        assert tested_down.json()["status"] == "offline"

        # Non-modal HTTP 404 must NOT mark online
        class Resp404:
            status_code = 404

        monkeypatch.setattr(server_service.requests, "get", lambda *a, **kw: Resp404())
        comfy_404 = client.post("/api/servers/srv-comfy-seedvr2/test")
        assert comfy_404.status_code == 200
        assert comfy_404.json()["status"] == "offline"

        # Power back up then stop cleanly via modal app stop
        probe_state["online"] = True
        probe_state["device"] = "NVIDIA L4"
        restarted = client.post(f"/api/servers/{sid}/power")
        assert restarted.status_code == 200
        for _ in range(100):
            servers = client.get("/api/servers").json()
            cur = next(s for s in servers if s["id"] == sid)
            if cur["status"] == "online":
                break
            time.sleep(0.03)

        stopped = client.post(f"/api/servers/{sid}/power")
        assert stopped.status_code == 200
        assert stopped.json()["status"] in ("stopping", "offline")

        offline_srv = None
        for _ in range(100):
            servers = client.get("/api/servers").json()
            cur = next(s for s in servers if s["id"] == sid)
            if cur["status"] == "offline":
                offline_srv = cur
                break
            time.sleep(0.03)

        assert offline_srv is not None
        assert stop_calls == ["modal-fizgig"]
        assert offline_srv["runtime"]["phase"] == "stopped"
    finally:
        modal_manager.reset_all()


def test_seedvr2_workflow_defaults_and_comfy_config(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    from backend.services import ops_service
    from ldp.upscale import UpscaleOptions, compose_workflow

    wf = compose_workflow("lds/sample.png", 1280)
    assert wf["2"]["inputs"]["offload_device"] == "cuda:0"
    assert wf["2"]["inputs"]["cache_model"] is True
    assert wf["2"]["inputs"]["attention_mode"] == "sdpa"
    assert wf["3"]["inputs"]["offload_device"] == "cuda:0"
    assert wf["3"]["inputs"]["cache_model"] is True
    assert wf["3"]["inputs"]["encode_tiled"] is False
    assert wf["3"]["inputs"]["decode_tiled"] is True
    assert wf["4"]["inputs"]["offload_device"] == "none"

    # SeedVR2 invariant: offload_device='none' must force cache_model=False
    wf_nocache = compose_workflow(
        "lds/sample.png",
        1280,
        options=UpscaleOptions(offload_device="none", cache_model=True),
    )
    assert wf_nocache["2"]["inputs"]["offload_device"] == "none"
    assert wf_nocache["2"]["inputs"]["cache_model"] is False
    assert wf_nocache["3"]["inputs"]["cache_model"] is False

    monkeypatch.setattr(
        ops_service.ComfyUIClient,
        "reachable",
        lambda self: (True, "NVIDIA T4, 16GB"),
    )

    ok_def, _client_def, opts_def = ops_service._init_comfy_upscale_client()
    assert ok_def is True
    assert isinstance(opts_def, UpscaleOptions)
    assert opts_def.offload_device == "cuda:0"
    assert opts_def.cache_model is True
    assert opts_def.encode_tiled is False
    assert opts_def.decode_tiled is True

    patched = client.patch(
        "/api/servers/srv-comfy-seedvr2",
        json={
            "config": {
                "offload_device": "cpu",
                "cache_model": False,
                "encode_tiled": True,
                "decode_tiled": False,
            }
        },
    )
    assert patched.status_code == 200

    ok_custom, _client_custom, opts_custom = ops_service._init_comfy_upscale_client()
    assert ok_custom is True
    assert opts_custom.offload_device == "cpu"
    assert opts_custom.cache_model is False
    assert opts_custom.encode_tiled is True
    assert opts_custom.decode_tiled is False


def test_upscale_partial_failure_and_upload_retry(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import requests
    import time
    from backend.services import ops_service
    from ldp.upscale import ComfyUIClient

    # 1. Transient upload connection abort retries and succeeds on attempt 2
    img_file = tmp_path / "retry_src.png"
    img_file.write_bytes(_make_png_bytes(120, 160))
    attempts = {"count": 0}

    class OkResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"name": "retry_src.png", "subfolder": "lds"}

    def flaky_post(*args, **kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise requests.ConnectionError("Remote end closed connection without response")
        return OkResp()

    monkeypatch.setattr("ldp.upscale.requests.post", flaky_post)
    monkeypatch.setattr("ldp.upscale.time.sleep", lambda _s: None)
    comfy = ComfyUIClient("https://demo-comfy.example.com")
    assert comfy.upload_image(img_file) == "lds/retry_src.png"
    assert attempts["count"] == 2

    # 2. Partial failure (2 succeed + 2 fail) must report status="partial" with failedIds
    up = client.post(
        "/api/assets/upload",
        files=[
            ("files", (f"p_{idx}.png", _make_png_bytes(160, 240), "image/png"))
            for idx in range(4)
        ],
    )
    assert up.status_code == 200
    a_ids = [a["id"] for a in up.json()["assets"]]

    out_png = _make_png_bytes(320, 480, color=(40, 160, 120))
    call_idx = {"n": 0}

    class PartialComfyClient:
        def __init__(self, base_url: str, *, timeout: float = 30.0, proxy_token: str = ""):
            self.base_url = base_url

        def reachable(self) -> tuple[bool, str]:
            return True, "stub online"

        def upload_image(self, path: Path, *, subfolder: str = "lds") -> str:
            call_idx["n"] += 1
            if call_idx["n"] > 2:
                raise ops_service.ComfyUIError("上传 orig.jpg 到 ComfyUI 失败: RemoteDisconnected")
            return path.name

        def run_workflow(self, workflow: dict, *, timeout: float = 300.0, poll_interval: float = 1.5, on_progress=None, cancel_event=None):
            return [{"filename": "out.png", "subfolder": "", "type": "output"}]

        def view(self, image_info: dict) -> bytes:
            return out_png

    monkeypatch.setattr(ops_service, "ComfyUIClient", PartialComfyClient)
    try:
        res = client.post(
            "/api/ops/upscale/jobs",
            json={"assetIds": a_ids, "scale": "2x", "allowLocalFallback": False},
        )
        assert res.status_code == 200

        done_job = None
        for _ in range(100):
            cur = client.get("/api/ops/upscale/jobs/current").json()["job"]
            if cur and cur["status"] in ("completed", "partial", "failed"):
                done_job = cur
                break
            time.sleep(0.03)

        assert done_job is not None
        assert done_job["status"] == "partial"
        assert done_job["completed"] == 2
        assert done_job["failed"] == 2
        assert done_job["failedIds"] == a_ids[2:]
        assert done_job["currentPercent"] == 50
        assert "失败 2 张" in done_job["currentStage"]
    finally:
        with ops_service._UPSCALE_LOCK:
            ops_service._UPSCALE_JOB = None
            ops_service._UPSCALE_CANCEL = None


def test_training_enqueue_with_sample_test_set_and_live_fizgig_dispatch(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    from backend.services import training_service

    # 1. Schema fallback when server is offline
    schema_offline = client.get("/api/training/schema?server_id=srv-fizgig-local")
    assert schema_offline.status_code == 200
    assert schema_offline.json()["online"] is False
    assert any(f["key"] == "moss_image" and f["supportsEdit"] for f in schema_offline.json()["families"])

    # 2. Build an I2I collection with 2 paired samples + 2 test reference images
    up = client.post(
        "/api/assets/upload",
        files=[
            ("files", ("s1.png", _make_png_bytes(160, 240, (10, 20, 30)), "image/png")),
            ("files", ("e1.png", _make_png_bytes(160, 240, (110, 20, 30)), "image/png")),
            ("files", ("s2.png", _make_png_bytes(160, 240, (20, 30, 40)), "image/png")),
            ("files", ("e2.png", _make_png_bytes(160, 240, (120, 30, 40)), "image/png")),
            ("files", ("ref_a.png", _make_png_bytes(160, 240, (50, 60, 70)), "image/png")),
            ("files", ("ref_b.png", _make_png_bytes(160, 240, (80, 90, 100)), "image/png")),
        ],
    )
    assert up.status_code == 200
    s1, e1, s2, e2, ref_a, ref_b = [a["id"] for a in up.json()["assets"]]

    col = client.post(
        "/api/collections",
        json={"name": "rmtoon_i2i_demo", "datasetType": "i2i", "triggerWord": "rmtoon"},
    ).json()
    cid = col["id"]

    assert client.post(f"/api/pairing/{cid}/pairs", json={
        "startAssetId": s1, "endAssetId": e1, "instruction": "rmtoon, Restyle shot one"
    }).status_code == 200
    assert client.post(f"/api/pairing/{cid}/pairs", json={
        "startAssetId": s2, "endAssetId": e2, "instruction": "rmtoon, Restyle shot two"
    }).status_code == 200

    # 3. Mock online Fizgig server and inspect live upload + plan + start + test approval
    uploads: list[tuple[str, bool, list[str]]] = []
    start_calls: list[dict] = []
    continue_calls: list[dict] = []
    deleted_runs: list[str] = []
    stop_calls = {"n": 0}
    run_calls = {"n": 0}
    allow_continue = {"ok": True}

    class StubFizgigClient:
        def __init__(self, url: str, proxy_token: str = "", password: str = "", timeout: float = 15.0):
            self.url = url

        def _bootstrap(self) -> None:
            return None

        def schema(self) -> dict:
            return {
                "families": [
                    {
                        "key": "moss_image",
                        "display_name": "MOSS-Image",
                        "presets": [],
                        "form": {
                            "sections": [
                                {
                                    "title": "Core",
                                    "rows": [
                                        {"key": "FAMILY_KIND", "kind": "choice", "choices": ["standard", "Edit LoRA"], "sets": {"Edit LoRA": {"FAMILY_EDIT": True}}, "default": "standard"},
                                        {"key": "FAMILY_EDIT_DIR", "kind": "text", "default": ""},
                                        {"key": "FAMILY_EDIT_CAPTION", "kind": "text", "default": ""},
                                        {"key": "FAMILY_EDIT_PICTURES", "kind": "choice", "choices": ["The photo only", "Both"], "default": "The photo only"},
                                        {"key": "LORA_NAME", "kind": "text", "default": "lora"},
                                        {"key": "MAX_TRAIN_EPOCHS", "kind": "text", "default": "20"},
                                        {"key": "DATASET_MEGAPIXELS", "kind": "combo", "choices": ["0.25", "0.5", "1.0", "1.5", "2.4"], "default": "0.25"},
                                        {"key": "SAMPLE_ENABLED", "kind": "check", "default": True},
                                        {"key": "SAMPLE_AT_FIRST", "kind": "check", "default": True},
                                        {"key": "SAMPLE_PROMPT", "kind": "text", "default": ""},
                                        {"key": "SAMPLE_REFERENCE_DIR", "kind": "text", "default": ""},
                                        {"key": "SAMPLE_REFERENCE", "kind": "text", "default": ""},
                                        {"key": "SAMPLE_PAIRING", "kind": "text", "default": "one_to_one"},
                                        {"key": "SAMPLE_MAX_OUTPUTS", "kind": "text", "default": "6"},
                                        {"key": "SAMPLE_EVERY_N_EPOCHS", "kind": "cadence", "default": 2},
                                        {"key": "NETWORK_DIM", "kind": "int", "default": 16},
                                        {"key": "SAVE_STATE", "kind": "check", "default": False},
                                        {"key": "SAVE_STATE_ON_TRAIN_END", "kind": "check", "default": False},
                                    ],
                                }
                            ]
                        },
                    }
                ]
            }

        def upload_dataset(self, zip_path: Path, folder: str, *, nested: bool = False) -> dict:
            with zipfile.ZipFile(zip_path) as zf:
                names = sorted(zf.namelist())
            uploads.append((folder, nested, names))
            return {"path": f"/mnt/fizgig/datasets/{folder}"}

        def datasets(self) -> dict:
            return {"datasets": []}

        def plan(self, family_key: str, values: dict, dataset_path: str) -> dict:
            return {"problems": [], "warnings": [], "stages": []}

        def start(self, family_key: str, values: dict, dataset_path: str, *, anyway: bool = False) -> dict:
            start_calls.append({"family": family_key, "values": dict(values), "dataset": dataset_path})
            return {"ok": True}

        def run(self) -> dict:
            run_calls["n"] += 1
            return {
                "state": "completed",
                "history_id": f"run_{run_calls['n']}",
                "epoch": 2,
                "step": 24,
                "total_steps": 24,
                "loss": 0.1234,
                "lr": "1e-4",
                "speed": 1.8,
                "eta_seconds": 0,
            }

        def runs(self) -> dict:
            return {
                "runs": [
                    {
                        "id": f"run_{idx}",
                        "lora": "rmtoon_lora_v1",
                        "result": "finished",
                        "continue": allow_continue["ok"],
                    }
                    for idx in range(1, max(2, run_calls["n"]) + 1)
                ]
            }

        def continue_run(self, run_id: str, *, more_epochs: int) -> dict:
            continue_calls.append({"run_id": run_id, "more_epochs": more_epochs})
            return {"ok": True, "note": "resumed"}

        def set_sample_override(self, prompts: list[str], **options) -> dict:
            return {"ok": True, "prompts": prompts}

        def samples(self, folder: str, run: str = "") -> dict:
            return {"samples": []}

        def stop(self) -> dict:
            stop_calls["n"] += 1
            return {"ok": True}

        def delete_run(self, run_id: str) -> dict:
            deleted_runs.append(run_id)
            return {"ok": True}

    monkeypatch.setattr(training_service, "FizgigClient", StubFizgigClient)
    monkeypatch.setattr(training_service, "_POLL_INTERVAL", 0.02)

    # Mark srv-fizgig-local online in SQLite so live dispatch triggers
    with training_service.get_server_conn() as conn:
        conn.execute("UPDATE servers SET status = 'online' WHERE id = 'srv-fizgig-local'")

    schema_online = client.get("/api/training/schema?server_id=srv-fizgig-local")
    assert schema_online.status_code == 200
    assert schema_online.json()["online"] is True

    enqueued = client.post(
        "/api/training/jobs",
        json={
            "datasetId": cid,
            "trainMode": "i2i",
            "family": "moss_image",
            "loraName": "rmtoon_lora_v1",
            "serverId": "srv-fizgig-local",
            "rank": 32,
            "epochs": 24,
            "megapixels": "1.5",
            "sampleAtFirst": False,
            "samplePrompts": ["rmtoon, test prompt A", "rmtoon, test prompt B"],
            "sampleRefCollectionId": cid,
            "sampleRefAssetIds": [ref_a, ref_b],
            "samplePairing": "one_to_one",
            "sampleMaxOutputs": 6,
            "sampleEveryNEpochs": 2,
        },
    )
    assert enqueued.status_code == 200
    job = enqueued.json()
    assert job["family"] == "moss_image"
    assert job["loraName"] == "rmtoon_lora_v1"
    assert job["megapixels"] == "1.5"
    assert job["sampleAtFirst"] is False
    assert len(job["sampleConfig"]["refs"]) == 2
    assert job["sampleConfig"]["outputsPerEpoch"] == 2
    assert job["sampleConfig"]["pairing"] == "one_to_one"

    # Formal 24-epoch training launches directly (no low-res test stage) and completes cleanly
    completed = None
    for _ in range(100):
        jobs = client.get("/api/training/jobs").json()
        cur = next(j for j in jobs if j["id"] == job["id"])
        if cur["phase"] == "completed":
            completed = cur
            break
        time.sleep(0.03)

    assert completed is not None
    assert len(uploads) == 3
    assert uploads[0][0] == "rmtoon_i2i_demo"
    assert uploads[1][0] == "rmtoon_i2i_demo_start"
    assert uploads[2] == ("sample_refs/rmtoon_i2i_demo", True, ["00_ref_a.jpg", "01_ref_b.jpg"])

    assert len(start_calls) == 1
    v0 = start_calls[0]["values"]
    assert v0["FAMILY_EDIT"] is True
    assert v0["FAMILY_EDIT_DIR"] == "/mnt/fizgig/datasets/rmtoon_i2i_demo_start"
    assert v0["DATASET_MEGAPIXELS"] == "1.5"
    assert v0["SAMPLE_AT_FIRST"] is False
    assert v0["MAX_TRAIN_EPOCHS"] == "24"
    assert v0["SAVE_STATE_ON_TRAIN_END"] is True
    assert v0["SAVE_STATE"] is True
    assert v0["SAMPLE_REFERENCE_DIR"] == "/mnt/fizgig/datasets/sample_refs/rmtoon_i2i_demo"
    assert v0["SAMPLE_PAIRING"] == "one_to_one"
    assert v0["SAMPLE_MAX_OUTPUTS"] == "6"
    assert v0["SAMPLE_EVERY_N_EPOCHS"] == 2
    assert v0["NETWORK_DIM"] == 32
    assert completed["loraFilename"] == "rmtoon_lora_v1_r32_e24.safetensors"

    # Continue training from checkpoint -> invokes continue_run(run_2, more_epochs=34)
    cont_res = client.post(f"/api/training/jobs/{job['id']}/continue", json={"extraEpochs": 10})
    assert cont_res.status_code == 200
    resumed_done = None
    for _ in range(100):
        jobs = client.get("/api/training/jobs").json()
        cur = next(j for j in jobs if j["id"] == job["id"])
        if cur["phase"] == "completed" and cur["epochs"] == 34:
            resumed_done = cur
            break
        time.sleep(0.03)
    assert resumed_done is not None
    assert continue_calls == [{"run_id": "run_1", "more_epochs": 34}]
    assert resumed_done["loraFilename"] == "rmtoon_lora_v1_r32_e34.safetensors"

    # If Fizgig reports no saved checkpoint (continue: False), continue blocks clearly
    allow_continue["ok"] = False
    cont_blocked_res = client.post(f"/api/training/jobs/{job['id']}/continue", json={"extraEpochs": 4})
    assert cont_blocked_res.status_code == 200
    blocked_job = None
    for _ in range(100):
        jobs = client.get("/api/training/jobs").json()
        cur = next(j for j in jobs if j["id"] == job["id"])
        if cur["phase"] == "blocked":
            blocked_job = cur
            break
        time.sleep(0.03)
    assert blocked_job is not None
    assert "checkpoint" in blocked_job["error"]

    # Deleting the job in Studio also deletes the matching Fizgig run when online
    del_res = client.delete(f"/api/training/jobs/{job['id']}")
    assert del_res.status_code == 200
    assert del_res.json() == {"deleted": job["id"]}
    assert blocked_job["fizgigRunId"] in deleted_runs


def test_validation_collections_and_push_training_resolution(client: TestClient):
    # 1. Create i2i training set with 1 pair + i2i_val with 2 images & per-image captions
    up_train = client.post(
        "/api/assets/upload",
        files=[
            ("files", ("tr_s1.png", _make_png_bytes(160, 240, (10, 20, 30)), "image/png")),
            ("files", ("tr_e1.png", _make_png_bytes(160, 240, (120, 40, 20)), "image/png")),
        ],
    )
    assert up_train.status_code == 200
    tr_s1, tr_e1 = [a["id"] for a in up_train.json()["assets"]]

    i2i_col = client.post(
        "/api/collections",
        json={"name": "style_i2i_train", "datasetType": "i2i"},
    ).json()
    assert i2i_col["datasetType"] == "i2i"
    assert client.patch(f"/api/collections/{i2i_col['id']}", json={"triggerWord": "rmtoon"}).status_code == 200
    assert client.post(f"/api/pairing/{i2i_col['id']}/pairs", json={
        "startAssetId": tr_s1, "endAssetId": tr_e1, "instruction": "rmtoon, Redraw in comic style"
    }).status_code == 200

    val_i2i = client.post(
        "/api/collections",
        json={"name": "style_i2i_val", "datasetType": "i2i_val"},
    ).json()
    assert val_i2i["datasetType"] == "i2i_val"

    up_val = client.post(
        "/api/assets/upload",
        data={"collectionId": val_i2i["id"]},
        files=[
            ("files", ("val_1.png", _make_png_bytes(128, 192, (40, 80, 120)), "image/png")),
            ("files", ("val_2.png", _make_png_bytes(192, 128, (90, 60, 30)), "image/png")),
        ],
    )
    assert up_val.status_code == 200
    val1, val2 = up_val.json()["assets"]

    assert client.patch(f"/api/assets/{val1['id']}", json={"caption": "portrait close-up edit"}).status_code == 200
    assert client.patch(f"/api/assets/{val2['id']}", json={"caption": "rmtoon, wide street scene"}).status_code == 200

    # 2. Enqueue I2I job referencing valCollectionId directly (no manual samplePrompts/refIds)
    enq_i2i = client.post(
        "/api/training/jobs",
        json={
            "datasetId": i2i_col["id"],
            "trainMode": "auto",
            "serverId": "srv-fizgig-local",
            "rank": 16,
            "epochs": 12,
            "valCollectionId": val_i2i["id"],
            "samplePrompts": [],
            "sampleMaxOutputs": 6,
            "sampleEveryNEpochs": 2,
        },
    )
    assert enq_i2i.status_code == 200
    job_i2i = enq_i2i.json()
    assert job_i2i["trainMode"] == "i2i"
    sc = job_i2i["sampleConfig"]
    assert sc["valCollectionId"] == val_i2i["id"]
    assert sc["valCollectionName"] == "style_i2i_val"
    assert sc["valCollectionType"] == "i2i_val"
    assert sc["pairing"] == "one_to_one"
    assert [r["id"] for r in sc["refs"]] == [val1["id"], val2["id"]]
    assert sc["previewPairs"] == [
        {"refId": val1["id"], "refTitle": "val_1.png", "prompt": "rmtoon, portrait close-up edit"},
        {"refId": val2["id"], "refTitle": "val_2.png", "prompt": "rmtoon, wide street scene"},
    ]

    # 3. T2I sampling uses pure-text prompts; image validation sets are gone.
    up_t2i = client.post(
        "/api/assets/upload",
        files=[("files", ("t1.png", _make_png_bytes(128, 128, (30, 50, 70)), "image/png"))],
    ).json()["assets"][0]
    t2i_col = client.post(
        "/api/collections",
        json={"name": "char_t2i_train", "datasetType": "t2i"},
    ).json()
    assert client.patch(f"/api/collections/{t2i_col['id']}", json={"triggerWord": "miku_style"}).status_code == 200
    assert client.post("/api/assets/move", json={"assetIds": [up_t2i["id"]], "collectionId": t2i_col["id"]}).status_code == 200
    assert client.patch(
        f"/api/assets/{up_t2i['id']}",
        json={"caption": "rooftop sunset portrait"},
    ).status_code == 200

    enq_t2i = client.post(
        "/api/training/jobs",
        json={
            "datasetId": t2i_col["id"],
            "trainMode": "auto",
            "serverId": "srv-fizgig-local",
            "rank": 16,
            "epochs": 10,
            "samplePrompts": [],
        },
    )
    assert enq_t2i.status_code == 200
    job_t2i = enq_t2i.json()
    assert job_t2i["trainMode"] == "t2i"
    assert job_t2i["samplePrompts"] == ["miku_style, rooftop sunset portrait"]
    assert job_t2i["sampleConfig"]["refs"] == []
    assert job_t2i["sampleConfig"]["valCollectionId"] is None
    assert job_t2i["sampleConfig"]["valCollectionName"] == ""

    bad_t2i_val = client.post(
        "/api/collections",
        json={"name": "char_t2i_val", "datasetType": "t2i_val"},
    )
    assert bad_t2i_val.status_code == 422

    # 4. Pushing a validation collection directly as datasetId must be rejected with 400
    bad_i2i = client.post(
        "/api/training/jobs",
        json={
            "datasetId": val_i2i["id"],
            "trainMode": "auto",
            "serverId": "srv-fizgig-local",
            "rank": 16,
            "epochs": 10,
            "samplePrompts": [],
        },
    )
    assert bad_i2i.status_code == 400


def test_remote_training_runs_sync_dedup_and_controls(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    from types import SimpleNamespace
    from backend.services import training_service

    shared_url = "https://shared-fizgig.example.run"
    probe_calls: list[str] = []
    stop_calls: list[str] = []
    deleted_runs: list[str] = []
    sample_png = _make_png_bytes(32, 32, (200, 100, 50))

    class StubFizgigClient:
        def __init__(self, url: str, proxy_token: str = "", password: str = "", timeout: float = 15.0):
            self.url = url

        def run(self) -> dict:
            probe_calls.append(self.url)
            return {
                "state": "running",
                "stage": "Training",
                "lora": "rmstyle_v1",
                "output_dir": "/mnt/fizgig/output_loras",
                "family": "moss_image",
                "image_folder": "/mnt/fizgig/datasets/rickmorty_i2i",
                "history_id": "d4652ab56393",
                "started_at": 1797612626.4,
                "running": True,
                "values": {
                    "FAMILY_KIND": "Edit (original + edited photo pairs)",
                    "NETWORK_DIM": 16,
                    "MAX_TRAIN_EPOCHS": "12",
                    "DATASET_MEGAPIXELS": "0.25",
                    "SAMPLE_REFERENCE_DIR": "/mnt/fizgig/datasets/sample_refs/rickmorty_i2i",
                    "SAMPLE_PAIRING": "one_to_one",
                },
                "progress": {
                    "epoch": 2,
                    "total_epochs": 12,
                    "step": 113,
                    "total_steps": 744,
                    "speed": "2.65 s/it",
                    "loss": "0.4989",
                    "eta": "27:52",
                    "percent": 15.18,
                    "lr": "1.00e-04",
                },
            }

        def runs(self) -> dict:
            return {
                "runs": [
                    {
                        "id": "d4652ab56393",
                        "family": "moss_image",
                        "lora": "rmstyle_v1",
                        "result": "running",
                    },
                    {
                        "id": "old_run_01",
                        "family": "moss_image",
                        "lora": "old_lora",
                        "image_folder": "/mnt/fizgig/datasets/old_ds",
                        "result": "stopped",
                        "started_at": 1796800000.0,
                        "ended_at": 1796801000.0,
                        "continue": {"kind": "state"},
                        "values": {
                            "FAMILY_KIND": "Edit (original + edited photo pairs)",
                            "NETWORK_DIM": 16,
                            "MAX_TRAIN_EPOCHS": "12",
                            "DATASET_MEGAPIXELS": "1.0",
                        },
                        "progress": {
                            "epoch": 3,
                            "total_epochs": 12,
                            "loss": "0.3120",
                        },
                    },
                ]
            }

        def samples(self, folder: str, run: str = "") -> dict:
            if folder == "/mnt/fizgig/datasets/sample_refs/rickmorty_i2i":
                return {
                    "items": [
                        {
                            "name": "01_ref_b.png",
                            "path": "/mnt/fizgig/datasets/sample_refs/rickmorty_i2i/01_ref_b.png",
                        },
                        {
                            "name": "00_ref_a.png",
                            "path": "/mnt/fizgig/datasets/sample_refs/rickmorty_i2i/00_ref_a.png",
                        },
                    ]
                }
            assert folder == "/mnt/fizgig/output_loras/sample"
            assert run == "rmstyle_v1"
            return {
                "items": [
                    {
                        "name": "rmstyle_v1_e000004_r02_01.png",
                        "path": "/mnt/fizgig/output_loras/sample/rmstyle_v1_e000004_r02_01.png",
                        "epoch": 4,
                        "idx": 1,
                        "prompt": "rmtoon test",
                    }
                ]
            }

        def media(self, path: str):
            assert path in {
                "/mnt/fizgig/output_loras/sample/rmstyle_v1_e000004_r02_01.png",
                "/mnt/fizgig/datasets/sample_refs/rickmorty_i2i/01_ref_b.png",
            }
            return SimpleNamespace(
                content=sample_png,
                headers={"Content-Type": "image/png"},
                close=lambda: None,
            )

        def stop(self) -> dict:
            stop_calls.append(self.url)
            return {"ok": True}

        def delete_run(self, run_id: str) -> dict:
            deleted_runs.append(run_id)
            return {"ok": True}

    monkeypatch.setattr(training_service, "FizgigClient", StubFizgigClient)
    monkeypatch.setattr(
        training_service.modal_manager,
        "resolve_modal_auth",
        lambda _sid: (shared_url, "tok"),
    )

    with training_service.get_server_conn() as conn:
        conn.execute(
            "UPDATE servers SET status = 'online', url = ? WHERE id = 'srv-fizgig-local'",
            (shared_url,),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO servers (id, kind, name, url, status, active, gpu, created_at)
            VALUES ('srv-modal-dup', 'modal', 'Modal Dup', ?, 'online', 0, 'L4', 1)
            """,
            (f"{shared_url}/",),
        )
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_blocked01', 'col_dummy', 'rickmorty_i2i', 'rmtoon', 'i2i',
                'moss_image', 'rmstyle_v1', 'srv-fizgig-local', 'Fizgig Local', 'L4', 16, 12, 0,
                0, 288, 0.0, '1.0e-4', 0.0, 0,
                'blocked', '[]', '{}',
                '[]', '', 'name collision', '', 1000
            )
            """
        )

    # 0. Idle auto-poll (manual=false) must NOT hit Modal-like servers so containers can scale down
    idle_res = client.get("/api/training/remote-runs")
    assert idle_res.status_code == 200
    assert probe_calls == []
    assert idle_res.json()["activeRuns"] == []
    assert idle_res.json()["servers"][0].get("skippedIdle") is True

    # 1. Explicit manual sync: URL deduplication & real Fizgig progress/sample parsing
    res = client.get("/api/training/remote-runs?manual=true")
    assert res.status_code == 200
    body = res.json()
    assert len(probe_calls) == 1
    assert len(body["activeRuns"]) == 1
    active = body["activeRuns"][0]
    assert active["id"] == "d4652ab56393"
    assert active["serverId"] == "srv-fizgig-local"
    assert active["loraName"] == "rmstyle_v1"
    assert active["datasetName"] == "rickmorty_i2i"
    assert active["trainMode"] == "i2i"
    assert active["megapixels"] == "0.25"
    assert active["currentEpoch"] == 2
    assert active["epochs"] == 12
    assert active["step"] == 113
    assert active["totalSteps"] == 744
    assert active["loss"] == 0.4989
    assert active["speedItPerSec"] == round(1.0 / 2.65, 6)
    assert active["speedText"] == "2.65 s/it"
    # Verify slow s/it speeds round-trip without collapsing into 0.11 it/s -> 9.09 s/it
    from backend.services.training_service import _parse_speed_it_per_sec
    for sec in (8.73, 8.75, 8.76, 16.67):
        val, text = _parse_speed_it_per_sec(f"{sec:.2f} s/it")
        assert text == f"{sec:.2f} s/it"
        assert val is not None and round(1.0 / val, 2) == sec
    assert active["etaSec"] == 1672
    assert active["etaText"] == "27:52"
    assert active["matchedJobId"] == "tq_d4652ab563"
    assert len(active["samples"]) == 1
    assert active["samples"][0]["thumbnailUrl"].startswith(
        "/api/training/remote-media?server_id=srv-fizgig-local&path="
    )
    assert active["samples"][0]["idx"] == 1
    assert active["samples"][0]["refTitle"] == "01_ref_b.png"
    assert active["samples"][0]["refUrl"].startswith(
        "/api/training/remote-media?server_id=srv-fizgig-local&path=%2Fmnt%2Ffizgig%2Fdatasets%2Fsample_refs%2Frickmorty_i2i%2F01_ref_b.png"
    )

    # Adopted job is now persisted locally in Studio training_jobs
    jobs_res = client.get("/api/training/jobs")
    assert jobs_res.status_code == 200
    adopted_jobs = [j for j in jobs_res.json() if j["id"] == "tq_d4652ab563"]
    assert len(adopted_jobs) == 1
    adopted = adopted_jobs[0]
    assert adopted["phase"] == "training"
    assert adopted["loraName"] == "rmstyle_v1"
    assert adopted["currentEpoch"] == 2
    assert adopted["step"] == 113
    assert adopted["totalSteps"] == 744
    assert adopted["loss"] == 0.4989
    assert adopted["startedAt"] == 1797612626400
    assert adopted["endedAt"] is None
    assert adopted["samples"][0]["refTitle"] == "01_ref_b.png"

    # Re-probing remote-runs is idempotent and does not duplicate the local job
    res2 = client.get("/api/training/remote-runs?include_history=false")
    assert res2.status_code == 200
    assert [j["id"] for j in client.get("/api/training/jobs").json()].count("tq_d4652ab563") == 1

    assert len(body["historyRuns"]) == 1
    assert body["historyRuns"][0]["id"] == "old_run_01"
    assert body["historyRuns"][0]["canContinue"] is True

    # 2. Remote media proxy + traversal rejection
    media_ok = client.get(active["samples"][0]["thumbnailUrl"])
    assert media_ok.status_code == 200
    assert media_ok.content == sample_png
    media_bad = client.get(
        "/api/training/remote-media?server_id=srv-fizgig-local&path=/mnt/fizgig/../secret.png"
    )
    assert media_bad.status_code == 400

    # 3. Deleting a never-started blocked Studio job must NOT touch the existing Fizgig run
    del_blocked = client.delete("/api/training/jobs/tq_blocked01")
    assert del_blocked.status_code == 200
    assert stop_calls == []
    assert deleted_runs == []

    # 4. Explicit remote stop and remote history delete work
    stop_res = client.post("/api/training/remote-runs/srv-fizgig-local/stop")
    assert stop_res.status_code == 200
    assert len(stop_calls) == 1

    del_remote = client.delete("/api/training/remote-runs/srv-fizgig-local/old_run_01")
    assert del_remote.status_code == 200
    assert deleted_runs == ["old_run_01"]

    # 5. Stopping records endedAt; retrying clears startedAt/endedAt
    stop_local = client.post("/api/training/jobs/tq_d4652ab563/stop")
    assert stop_local.status_code == 200
    assert stop_local.json()["endedAt"] is not None
    assert stop_local.json()["endedAt"] >= stop_local.json()["startedAt"]

    retry_local = client.post("/api/training/jobs/tq_d4652ab563/retry")
    assert retry_local.status_code == 200
    assert retry_local.json()["startedAt"] is None
    assert retry_local.json()["endedAt"] is None

    # 6. History backfill populates missing startedAt / endedAt on matching local job
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_histfill', 'col_dummy', 'rickmorty_i2i', 'rmtoon', 'i2i',
                'moss_image', 'old_style', 'srv-fizgig-local', 'Fizgig Local', 'L4', 16, 12, 12,
                288, 288, 0.312, '1.0e-4', 0.0, 0,
                'completed', '[]', '{}',
                '[]', '', '', 'old_run_01', 1000
            )
            """
        )
    res_bf = client.get("/api/training/remote-runs?include_history=true&manual=true")
    assert res_bf.status_code == 200
    hist_job = next(
        j for j in client.get("/api/training/jobs").json() if j["id"] == "tq_histfill"
    )
    assert hist_job["startedAt"] == 1796800000000
    assert hist_job["endedAt"] == 1796801000000

    with training_service._DISPATCH_LOCK:
        for ev in training_service._ACTIVE_STOP_EVENTS.values():
            ev.set()
        training_service._ACTIVE_STOP_EVENTS.clear()


def test_hf_backup_config_dual_mode_upload_and_download(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    from backend.services import modal_manager, training_service

    # 1. GET default config (never leaks token string)
    get_res = client.get("/api/training/hf-config")
    assert get_res.status_code == 200
    cfg0 = get_res.json()
    assert isinstance(cfg0["localTokenDetected"], bool)
    assert "token" not in cfg0

    # 2. PATCH config persists cleanly (write-only token stored 0600, never returned)
    patch_res = client.patch(
        "/api/training/hf-config",
        json={
            "enabled": True,
            "repo": "poke7887/{target}",
            "path": "{version}",
            "private": True,
            "modal_secret_name": "hf-write-secret",
            "token": "hf_test_write_token_123",
            "include": {"loras": True, "samples": True, "states": False, "dataset": True},
        },
    )
    assert patch_res.status_code == 200
    cfg1 = patch_res.json()
    assert cfg1["enabled"] is True
    assert cfg1["repo"] == "poke7887/{target}"
    assert cfg1["modal_secret_name"] == "hf-write-secret"
    assert cfg1["tokenSet"] is True
    assert cfg1["tokenSource"] == "studio"
    assert "token" not in cfg1
    assert "hf_test_write_token_123" not in str(cfg1)
    assert cfg1["include"] == {"loras": True, "samples": True, "states": False, "dataset": True}
    tok_path = training_service.get_data_dir() / "hf_token"
    assert tok_path.is_file()
    assert (tok_path.stat().st_mode & 0o777) == 0o600

    # 3. Seed an offline Modal job and an online self-hosted Fizgig job
    with training_service.get_server_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO servers (id, kind, name, url, status, active, gpu, created_at)
            VALUES ('srv-modal-hf', 'modal', 'Modal HF', 'https://modal-hf.example.run', 'offline', 0, 'L4', 1)
            """
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO servers (id, kind, name, url, status, active, gpu, created_at)
            VALUES ('srv-host-hf', 'fizgig', 'MyHost HF', 'http://127.0.0.1:18082', 'online', 0, 'RTX 4090', 2)
            """
        )
    with training_service.get_conn() as conn:
        for jid, sid, sname, lora in (
            ("tq_modal_hf", "srv-modal-hf", "Modal HF", "modal_lora_v1"),
            ("tq_host_hf", "srv-host-hf", "MyHost HF", "host_lora_v1"),
        ):
            conn.execute(
                """
                INSERT INTO training_jobs (
                    id, dataset_id, dataset_name, trigger_word, train_mode,
                    family, lora_name, target_lora, server_id, server_name, gpu, rank, epochs, current_epoch,
                    step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                    phase, sample_prompts_json, sample_config_json,
                    samples_json, output_dir, error, fizgig_run_id, hf_backup_json, created_at
                ) VALUES (
                    ?, 'col_demo', 'demo_ds', 'demo', 'i2i',
                    'moss_image', ?, 'shared_rmstyle', ?, ?, 'L4', 16, 12, 12,
                    288, 288, 0.3, '1e-4', 0.5, 0,
                    'completed', '[]', '{"remoteDatasetPath":"/mnt/fizgig/datasets/demo_ds","remoteControlPath":"/mnt/fizgig/datasets/demo_ds_start"}',
                    '[]', '/mnt/fizgig/output_loras', '', ?, '{}', 1000
                )
                """,
                (jid, lora, sid, sname, f"run_{jid}"),
            )

    modal_calls: list[dict] = []
    host_upload_calls: list[dict] = []
    final_modal_url = "https://huggingface.co/SurpassHR/modal_lora_v1/resolve/main/demo_ds/modal_lora_v1/loras/modal_lora_v1.safetensors"
    host_repo_url = "https://huggingface.co/SurpassHR/host_lora_v1/tree/main/demo_ds/host_lora_v1/loras"

    monkeypatch.setattr(
        modal_manager,
        "find_modal_server_for_training",
        lambda sid: {"id": "srv-modal-hf", "kind": "modal"} if sid == "srv-modal-hf" else None,
    )

    def fake_modal_upload(modal_srv: dict, **kwargs) -> dict:
        modal_calls.append({"srv": modal_srv, **kwargs})
        return {
            "ok": True,
            "state": "done",
            "executor": "modal-cpu",
            "repo": "SurpassHR/modal_lora_v1",
            "prefix": "demo_ds/modal_lora_v1",
            "repoUrl": "https://huggingface.co/SurpassHR/modal_lora_v1/tree/main/demo_ds/modal_lora_v1/loras",
            "finalDownloadUrl": final_modal_url,
            "files": [
                {
                    "kind": "lora",
                    "name": "modal_lora_v1.safetensors",
                    "repoPath": "demo_ds/modal_lora_v1/loras/modal_lora_v1.safetensors",
                    "size": 1234,
                    "downloadUrl": final_modal_url,
                }
            ],
            "done": 1,
            "total": 1,
            "bytes": 1234,
            "error": "",
        }

    monkeypatch.setattr(modal_manager, "run_modal_hf_upload", fake_modal_upload)
    monkeypatch.setattr(training_service, "_POLL_INTERVAL", 0.02)

    class StubHostClient:
        def __init__(self, url: str, proxy_token: str = "", password: str = "", timeout: float = 15.0):
            self.url = url

        def upload_hf(self, payload: dict) -> dict:
            host_upload_calls.append(payload)
            return {
                "state": "running",
                "executor": "fizgig-host",
                "repo": "SurpassHR/host_lora_v1",
                "done": 0,
                "total": 1,
            }

        def hf_status(self, lora: str = "", run_id: str = "") -> dict:
            return {
                "ok": True,
                "state": "done",
                "executor": "fizgig-host",
                "repo": "SurpassHR/host_lora_v1",
                "prefix": "demo_ds/host_lora_v1",
                "repoUrl": host_repo_url,
                "finalDownloadUrl": "https://huggingface.co/SurpassHR/host_lora_v1/resolve/main/demo_ds/host_lora_v1/loras/host_lora_v1.safetensors",
                "files": [],
                "done": 1,
                "total": 1,
                "bytes": 999,
                "error": "",
            }

    monkeypatch.setattr(training_service, "FizgigClient", StubHostClient)

    # 4. Trigger Modal CPU-only upload even though Modal GPU server is offline
    m_res = client.post("/api/training/jobs/tq_modal_hf/upload-hf", json={"executor": "auto"})
    assert m_res.status_code == 200
    assert m_res.json()["hfBackup"]["executor"] == "modal-cpu"

    modal_done = None
    for _ in range(100):
        jobs = client.get("/api/training/jobs").json()
        cur = next(j for j in jobs if j["id"] == "tq_modal_hf")
        if cur.get("hfBackup") and cur["hfBackup"].get("state") == "done":
            modal_done = cur
            break
        time.sleep(0.02)
    assert modal_done is not None
    assert len(modal_calls) == 1
    assert modal_calls[0]["target"] == "shared_rmstyle"
    assert modal_calls[0]["repo"] == "poke7887/shared_rmstyle"
    assert modal_calls[0]["path_template"] == "v1"
    assert modal_calls[0]["dataset_dir"] == "/mnt/fizgig/datasets/demo_ds"
    assert modal_calls[0]["edit_dir"] == "/mnt/fizgig/datasets/demo_ds_start"
    assert modal_calls[0]["include"]["dataset"] is True
    assert modal_calls[0]["hf_token"] == "hf_test_write_token_123"
    assert modal_calls[0]["modal_secret_name"] == "hf-write-secret"
    assert modal_done["hfBackup"]["executor"] == "modal-cpu"
    assert modal_done["hfBackup"]["finalDownloadUrl"] == final_modal_url

    dl_res = client.get("/api/training/jobs/tq_modal_hf/download", follow_redirects=False)
    assert dl_res.status_code == 302
    assert dl_res.headers["location"] == final_modal_url

    # 5. Trigger self-hosted Fizgig direct upload
    h_res = client.post("/api/training/jobs/tq_host_hf/upload-hf", json={"executor": "auto"})
    assert h_res.status_code == 200
    assert h_res.json()["hfBackup"]["executor"] == "fizgig-host"

    host_done = None
    for _ in range(100):
        jobs = client.get("/api/training/jobs").json()
        cur = next(j for j in jobs if j["id"] == "tq_host_hf")
        if cur.get("hfBackup") and cur["hfBackup"].get("state") == "done":
            host_done = cur
            break
        time.sleep(0.02)
    assert host_done is not None
    assert len(host_upload_calls) == 1
    assert host_upload_calls[0]["target"] == "shared_rmstyle"
    assert host_upload_calls[0]["repo"] == "poke7887/shared_rmstyle"
    assert host_upload_calls[0]["path"] == "v1"
    assert host_upload_calls[0]["dataset_dir"] == "/mnt/fizgig/datasets/demo_ds"
    assert host_upload_calls[0]["edit_dir"] == "/mnt/fizgig/datasets/demo_ds_start"
    assert host_upload_calls[0]["include"]["dataset"] is True
    assert host_done["hfBackup"]["executor"] == "fizgig-host"
    assert host_done["hfBackup"]["repoUrl"] == host_repo_url

    # 6. clearToken removes Studio-stored token cleanly
    clr_res = client.patch("/api/training/hf-config", json={"clearToken": True})
    assert clr_res.status_code == 200
    assert not tok_path.exists()
    assert "token" not in clr_res.json()


def test_upload_zip_if_changed_skips_unchanged_and_reuploads_on_change(
    client: TestClient, tmp_path: Path
):
    from backend.services import training_service

    zip_a = tmp_path / "ds_a.zip"
    zip_b = tmp_path / "ds_b.zip"
    with zipfile.ZipFile(zip_a, "w") as zf:
        zf.writestr("0000.txt", "rmtoon, style v1")
        zf.writestr("0000.png", b"img-bytes-1")
    # Rebuilt zip with identical content must still hit cache
    with zipfile.ZipFile(zip_b, "w") as zf:
        zf.writestr("0000.png", b"img-bytes-1")
        zf.writestr("0000.txt", "rmtoon, style v1")

    uploaded: list[str] = []
    remote_folders: set[str] = set()

    class FakeClient:
        def upload_dataset(self, zip_path: Path, folder: str, *, nested: bool = False) -> dict:
            uploaded.append(folder)
            path = f"/mnt/fizgig/datasets/{folder}"
            remote_folders.add(path)
            return {"path": path}

        def datasets(self) -> dict:
            return {
                "datasets": [
                    {"name": Path(p).name, "path": p}
                    for p in remote_folders
                    if "/sample_refs/" not in p
                ]
            }

        def samples(self, folder: str, run: str = "") -> dict:
            return {"items": [{"name": "0000.png"}]} if folder in remote_folders else {"items": []}

    fc = FakeClient()
    url = "https://modal-cache.example.run"

    p1, reused1 = training_service._upload_zip_if_changed(fc, url, zip_a, "rm_ds")
    assert (p1, reused1) == ("/mnt/fizgig/datasets/rm_ds", False)
    assert uploaded == ["rm_ds"]

    # Same content, rebuilt zip -> skipped
    p2, reused2 = training_service._upload_zip_if_changed(fc, url, zip_b, "rm_ds")
    assert (p2, reused2) == ("/mnt/fizgig/datasets/rm_ds", True)
    assert uploaded == ["rm_ds"]

    # Remote folder vanished -> re-uploaded automatically
    remote_folders.clear()
    p3, reused3 = training_service._upload_zip_if_changed(fc, url, zip_b, "rm_ds")
    assert (p3, reused3) == ("/mnt/fizgig/datasets/rm_ds", False)
    assert uploaded == ["rm_ds", "rm_ds"]

    # Content changed -> re-uploaded automatically
    zip_c = tmp_path / "ds_c.zip"
    with zipfile.ZipFile(zip_c, "w") as zf:
        zf.writestr("0000.png", b"img-bytes-1")
        zf.writestr("0000.txt", "rmtoon, style v2")
    p4, reused4 = training_service._upload_zip_if_changed(fc, url, zip_c, "rm_ds")
    assert reused4 is False
    assert p4.startswith("/mnt/fizgig/datasets/rm_ds_")
    assert p4 != "/mnt/fizgig/datasets/rm_ds"
    assert len(uploaded) == 3
    assert uploaded[:2] == ["rm_ds", "rm_ds"]
    assert uploaded[2].startswith("rm_ds_")

    # Nested sample_refs also caches via client.samples()
    r1, rr1 = training_service._upload_zip_if_changed(
        fc, url, zip_c, "sample_refs/rm_ds", nested=True
    )
    assert (r1, rr1) == ("/mnt/fizgig/datasets/sample_refs/rm_ds", False)
    r2, rr2 = training_service._upload_zip_if_changed(
        fc, url, zip_c, "sample_refs/rm_ds", nested=True
    )
    assert (r2, rr2) == ("/mnt/fizgig/datasets/sample_refs/rm_ds", True)


def test_compose_caption_checks_existing_trigger_without_duplicating():
    from backend.services.dataset_service import _compose_caption

    # Trigger already at start -> untouched
    assert _compose_caption("rmtoon, Redraw this image.", "rmtoon", True) == "rmtoon, Redraw this image."
    # Trigger already in middle -> untouched (no duplicate prefix)
    assert _compose_caption("Redraw this image in rmtoon style.", "rmtoon", True) == "Redraw this image in rmtoon style."
    # Trigger missing -> prepended at start
    assert _compose_caption("Redraw this image in cartoon style.", "rmtoon", True) == "rmtoon, Redraw this image in cartoon style."
    # Substring inside another word must NOT falsely match
    assert _compose_caption("Transform the portrait.", "rm", True) == "rm, Transform the portrait."
    # Chinese trigger present -> untouched; missing -> prepended
    assert _compose_caption("将照片改为赛博朋克风格", "赛博朋克", True) == "将照片改为赛博朋克风格"
    assert _compose_caption("将照片改为油画风格", "赛博朋克", True) == "赛博朋克, 将照片改为油画风格"


def test_job_logs_incremental_and_blocked_when_not_running(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    from backend.services import training_service

    log_calls: list[int] = []

    class LogClient:
        def __init__(self, *args, **kwargs):
            pass

        def log_lines(self, since: int = 0, wait: float = 1.2) -> dict:
            log_calls.append(since)
            if since == 0:
                return {
                    "lines": [
                        {"line": 1, "text": "Epoch 1/12 starting"},
                        {"line": 2, "text": "steps:   1%| | 10/744 [01:00<12:00, 15.57s/it, avr_loss=0.5078, lr=1.00e-04]"},
                    ],
                    "next": 2,
                }
            return {
                "lines": [
                    {"line": 3, "text": "steps:   3%| | 20/744 [02:00<11:00, 15.50s/it, avr_loss=0.4512, lr=1.00e-04]"}
                ],
                "next": 3,
            }

    monkeypatch.setattr(training_service, "FizgigClient", LogClient)
    with training_service.get_server_conn() as conn:
        conn.execute(
            "UPDATE servers SET status = 'online', url = 'https://modal-log.example.run' WHERE id = 'srv-fizgig-local'"
        )
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_logtest', 'col_log', 'log_ds', 'rmtoon', 'i2i',
                'moss_image', 'log_v1', 'srv-fizgig-local', 'Modal', 'L4', 16, 12, 1,
                10, 288, 0.45, '1e-4', 0.3, 100,
                'training', '[]', '{}',
                '[]', '', '', 'log_run_1', 1000
            )
            """
        )

    # 0. Default open is pure local read (0 remote calls)
    r0 = client.get("/api/training/jobs/tq_logtest/logs?since=0")
    assert r0.status_code == 200
    assert r0.json()["lines"] == []
    assert log_calls == []

    # 1. Explicit backend pull (refresh=true) on running job fetches incrementally
    r1 = client.get("/api/training/jobs/tq_logtest/logs?since=0&refresh=true")
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["running"] is True
    assert b1["blocked"] is False
    assert [ln["line"] for ln in b1["lines"]] == [1, 2]
    assert b1["next"] == 2
    assert log_calls == [0]

    # 2. Explicit incremental pull from cursor
    r2 = client.get("/api/training/jobs/tq_logtest/logs?since=2&refresh=true")
    assert r2.status_code == 200
    b2 = r2.json()
    assert [ln["line"] for ln in b2["lines"]] == [3]
    assert b2["next"] == 3
    assert log_calls == [0, 2]

    # 3. Non-running job: NEVER hits remote log endpoint even with refresh=true
    with training_service.get_conn() as conn:
        conn.execute("UPDATE training_jobs SET phase = 'completed' WHERE id = 'tq_logtest'")
    r3 = client.get("/api/training/jobs/tq_logtest/logs?since=0&refresh=true")
    assert r3.status_code == 200
    b3 = r3.json()
    assert b3["running"] is False
    assert b3["blocked"] is True
    assert [ln["line"] for ln in b3["lines"]] == [1, 2, 3]
    assert log_calls == [0, 2]
    assert [(p["step"], p["loss"]) for p in b3["telemetry"]["lossHistory"]] == [
        (10, 0.5078),
        (20, 0.4512),
    ]
    assert b3["telemetry"]["speedText"] == "15.50s/it"

    # 4. Persisted logs AND loss curve survive in-memory cache clear with ZERO remote calls
    training_service._JOB_LOG_CACHE.pop("tq_logtest", None)
    r4 = client.get("/api/training/jobs/tq_logtest/logs?since=0")
    assert r4.status_code == 200
    assert [ln["line"] for ln in r4.json()["lines"]] == [1, 2, 3]
    assert [(p["step"], p["loss"]) for p in r4.json()["telemetry"]["lossHistory"]] == [
        (10, 0.5078),
        (20, 0.4512),
    ]
    assert log_calls == [0, 2]


def test_job_logs_unified_log_line_refresh_updates_metrics_loss_and_logs(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.events import event_bus
    from backend.services import training_service

    published: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        event_bus,
        "publish",
        lambda evt, payload=None: published.append((evt, dict(payload or {}))),
    )

    class UnifiedLogClient:
        def __init__(self, *args, **kwargs):
            pass

        def log_lines(self, since: int = 0, wait: float = 1.0) -> dict:
            if since == 0:
                return {
                    "lines": [
                        {"line": 1, "text": "INFO:fizgig.dataset.image_dataset:epoch incremented: 0 -> 1"},
                        {
                            "line": 2,
                            "text": "steps:  10%| | 45/630 [09:53<2:08:38, 13.19s/it, avr_loss=0.3336, gn=0.047, lr=2.00e-04]",
                        },
                        {"line": 3, "text": "INFO:fizgig.dataset.image_dataset:epoch incremented: 1 -> 2"},
                        {
                            "line": 4,
                            "text": "steps:  14%| | 46/630 [10:06<2:07:50, 13.10s/it, avr_loss=0.3300, gn=0.045, lr=1.99e-04]",
                        },
                    ],
                    "next": 4,
                }
            return {"lines": [], "next": since}

        def stats(self) -> dict:
            return {
                "vram": [1024, 2048],
                "ram": [2048, 4096],
                "vram_peak": 1536,
                "ram_peak": 3072,
                "device_name": "NVIDIA L4",
                "disk": {"used": 0, "total": 100, "free": 100},
            }

    monkeypatch.setattr(training_service, "FizgigClient", UnifiedLogClient)
    with training_service.get_server_conn() as conn:
        conn.execute(
            "UPDATE servers SET status = 'online', url = 'https://modal-log.example.run' WHERE id = 'srv-fizgig-local'"
        )
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_unified', 'col_u', 'unified_ds', 'rmtoon', 'i2i',
                'moss_image', 'unified_v1', 'srv-fizgig-local', 'Modal', '', 16, 14, 0,
                0, 0, 0.0, '', 0.0, 0,
                'training', '[]', '{}',
                '[]', '', '', 'unified_run_1', 3000
            )
            """
        )
    training_service._reset_job_log_state("tq_unified")
    published.clear()

    r1 = client.get("/api/training/jobs/tq_unified/logs?since=0&refresh=true")
    assert r1.status_code == 200
    body = r1.json()
    telemetry = body["telemetry"]
    assert telemetry["step"] == 46
    assert telemetry["totalSteps"] == 630
    assert telemetry["epoch"] == 2
    assert telemetry["epochs"] == 14
    assert telemetry["loss"] == 0.33
    assert telemetry["lr"] == "1.99e-04"
    assert telemetry["speedText"] == "13.10s/it"
    assert telemetry["speedItPerSec"] == round(1.0 / 13.10, 6)
    assert telemetry["etaText"] == "2:07:50"
    assert telemetry["etaSec"] == 2 * 3600 + 7 * 60 + 50
    assert telemetry["systemStats"]["deviceName"] == "NVIDIA L4"
    assert [(p["step"], p["epoch"], p["loss"]) for p in telemetry["lossHistory"]] == [
        (45, 1, 0.3336),
        (46, 2, 0.33),
    ]

    job = next(j for j in client.get("/api/training/jobs").json() if j["id"] == "tq_unified")
    assert job["step"] == 46
    assert job["totalSteps"] == 630
    assert job["currentEpoch"] == 2
    assert job["loss"] == 0.33
    assert job["lr"] == "1.99e-04"
    assert job["speedItPerSec"] == round(1.0 / 13.10, 6)
    assert job["etaSec"] == 2 * 3600 + 7 * 60 + 50

    log_events = [p for t, p in published if t == "training.log_updated"]
    assert len(log_events) == 1
    event = log_events[0]
    assert event["jobId"] == "tq_unified"
    assert [ln["line"] for ln in event["lines"]] == [1, 2, 3, 4]
    assert event["next"] == 4
    assert event["telemetry"]["step"] == 46
    assert event["telemetry"]["loss"] == 0.33
    assert event["telemetry"]["lossHistory"] == telemetry["lossHistory"]

    # No new log line -> no separate refresh / broadcast.
    r2 = client.get("/api/training/jobs/tq_unified/logs?since=4&refresh=true")
    assert r2.status_code == 200
    assert r2.json()["lines"] == []
    assert [p for t, p in published if t == "training.log_updated"] == log_events


def test_upsert_loss_point_preserves_full_run_range_when_compacting() -> None:
    from backend.services import training_service

    st: dict = {"lossHistory": []}
    for step in range(1, 2101):
        training_service._upsert_loss_point(st, step, 1, 0.5 - step * 0.0001)
    hist = st["lossHistory"]
    steps = [int(p["step"]) for p in hist]
    assert steps[0] == 1
    assert steps[-1] == 2100
    assert steps == sorted(steps)
    assert len(hist) <= training_service._MAX_LOSS_POINTS


def test_job_log_cache_miss_does_not_deadlock_with_job_update(client: TestClient) -> None:
    import threading
    import time as _time
    from backend.services import training_service

    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_lockcheck', 'col_l', 'lock_ds', 'rmtoon', 'i2i',
                'moss_image', 'lock_v1', 'srv-fizgig-local', 'Modal', '', 16, 12, 0,
                0, 0, 0.0, '', 0.0, 0,
                'training', '[]', '{}',
                '[]', '', '', 'lock_run_1', 3500
            )
            """
        )
    training_service._JOB_LOG_CACHE.pop("tq_lockcheck", None)
    errors: list[BaseException] = []

    def ensure_state() -> None:
        try:
            training_service._ensure_job_log_state("tq_lockcheck")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def hold_db_then_update() -> None:
        try:
            # Previously _update_job acquired _DB_LOCK and then _DISPATCH_LOCK,
            # while a cache-miss _ensure_job_log_state acquired them in reverse.
            with training_service.get_conn() as conn:
                conn.execute("SELECT 1").fetchone()
                _time.sleep(0.05)
                training_service._update_job("tq_lockcheck", {"gpu": "TEST-GPU"})
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t_update = threading.Thread(target=hold_db_then_update, daemon=True)
    t_ensure = threading.Thread(target=ensure_state, daemon=True)
    t_update.start()
    _time.sleep(0.01)
    t_ensure.start()
    t_update.join(timeout=3.0)
    t_ensure.join(timeout=3.0)
    assert not t_update.is_alive() and not t_ensure.is_alive(), "deadlock between log cache load and job update"
    assert errors == []
    job = next(j for j in client.get("/api/training/jobs").json() if j["id"] == "tq_lockcheck")
    assert job["gpu"] == "TEST-GPU"


def test_fizgig_log_lines_treats_streaming_read_timeout_as_end_of_slice():
    import requests
    from ldp.fizgig import FizgigClient

    class FakeResp:
        def iter_lines(self, chunk_size=1, decode_unicode=True):
            yield "id: 42"
            yield 'data: "Epoch 1/12 running"'
            raise requests.exceptions.ConnectionError(
                "HTTPSConnectionPool(host='demo.modal.run', port=443): Read timed out."
            )

        def close(self):
            pass

    cli = FizgigClient("https://demo.modal.run", proxy_token="tok", timeout=5.0)
    cli._request = lambda *args, **kwargs: FakeResp()
    res = cli.log_lines(since=40, wait=0.5)
    assert res["next"] == 42
    assert res["lines"] == [{"line": 42, "text": "Epoch 1/12 running"}]


def test_remote_media_caches_locally_and_blocks_idle_modal_miss(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    from types import SimpleNamespace
    from backend.services import training_service

    media_calls: list[str] = []
    png_bytes = b"\x89PNG\r\n\x1a\nfake-sample"

    class MediaClient:
        def __init__(self, *args, **kwargs):
            pass

        def media(self, path: str):
            media_calls.append(path)
            return SimpleNamespace(
                content=png_bytes,
                headers={"Content-Type": "image/png"},
                close=lambda: None,
            )

    monkeypatch.setattr(training_service, "FizgigClient", MediaClient)
    with training_service.get_server_conn() as conn:
        conn.execute(
            "UPDATE servers SET status = 'online', url = 'https://demo--modal-fizgig.modal.run' WHERE id = 'srv-fizgig-local'"
        )
    with training_service.get_conn() as conn:
        conn.execute("DELETE FROM training_jobs WHERE server_id = 'srv-fizgig-local'")

    # 1. Idle Modal server + uncached image -> blocked (404, ZERO remote HTTP calls)
    miss_idle = client.get(
        "/api/training/remote-media?server_id=srv-fizgig-local&path=/mnt/fizgig/output_loras/sample/uncached.png"
    )
    assert miss_idle.status_code == 404
    assert media_calls == []

    # 2. Active job on server -> fetches once and persists to local disk cache
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_media_act', 'col_m', 'media_ds', 'rmtoon', 'i2i',
                'moss_image', 'media_v1', 'srv-fizgig-local', 'Modal', 'L4', 16, 12, 1,
                10, 288, 0.4, '1e-4', 0.3, 100,
                'training', '[]', '{}',
                '[]', '', '', 'media_run_1', 1000
            )
            """
        )
    hit_active = client.get(
        "/api/training/remote-media?server_id=srv-fizgig-local&path=/mnt/fizgig/output_loras/sample/cached.png"
    )
    assert hit_active.status_code == 200
    assert hit_active.content == png_bytes
    assert "immutable" in hit_active.headers.get("cache-control", "")
    assert media_calls == ["/mnt/fizgig/output_loras/sample/cached.png"]

    # 3. Job completes -> cached image still serves from disk with ZERO remote calls
    with training_service.get_conn() as conn:
        conn.execute("UPDATE training_jobs SET phase = 'completed' WHERE id = 'tq_media_act'")
    hit_cached = client.get(
        "/api/training/remote-media?server_id=srv-fizgig-local&path=/mnt/fizgig/output_loras/sample/cached.png"
    )
    assert hit_cached.status_code == 200
    assert hit_cached.content == png_bytes
    assert media_calls == ["/mnt/fizgig/output_loras/sample/cached.png"]


def test_modal_bridge_blocks_unexpected_idle_requests(client: TestClient):
    from backend.services import modal_bridge, training_service

    modal_bridge.reset_audit()
    sent: list[tuple[str, str]] = []

    class DummySession:
        def request(self, method: str, url: str, *args, **kwargs):
            sent.append((method, url))
            return {"ok": True}

    class DummyClient:
        def __init__(self, url: str, **kwargs):
            self.base_url = url
            self.session = DummySession()

    with training_service.get_server_conn() as conn:
        conn.execute(
            "UPDATE servers SET status = 'online', url = 'https://guard--modal-fizgig.modal.run' WHERE id = 'srv-fizgig-local'"
        )
    with training_service.get_conn() as conn:
        conn.execute("DELETE FROM training_jobs WHERE server_id = 'srv-fizgig-local'")

    # 1. Passive / unknown intent on idle Modal endpoint must be blocked immediately
    with pytest.raises(modal_bridge.ModalIdleBlockedError):
        modal_bridge.build_fizgig_client(
            {"id": "srv-fizgig-local", "kind": "fizgig", "url": "https://guard--modal-fizgig.modal.run"},
            reason="auto_sync",
            client_cls=DummyClient,
        )
    with pytest.raises(modal_bridge.ModalIdleBlockedError):
        modal_bridge.guard_request(
            "https://guard--modal-fizgig.modal.run/api/run",
            reason="unknown_caller",
            server_id="srv-fizgig-local",
        )
    assert sent == []

    # 2. Explicit user intent is allowed and session.request is wrapped
    manual_cli = modal_bridge.build_fizgig_client(
        {"id": "srv-fizgig-local", "kind": "fizgig", "url": "https://guard--modal-fizgig.modal.run"},
        reason="user_manual",
        client_cls=DummyClient,
    )
    manual_cli.session.request("GET", "https://guard--modal-fizgig.modal.run/api/run")
    assert len(sent) == 1

    # 3. Cached passive client gets blocked automatically the moment active job finishes
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_br_act', 'col_b', 'br_ds', 'rmtoon', 'i2i',
                'moss_image', 'br_v1', 'srv-fizgig-local', 'Modal', 'L4', 16, 12, 1,
                5, 100, 0.4, '1e-4', 0.3, 100,
                'training', '[]', '{}',
                '[]', '', '', 'br_run_1', 1000
            )
            """
        )
    bg_cli = modal_bridge.build_fizgig_client(
        {"id": "srv-fizgig-local", "kind": "fizgig", "url": "https://guard--modal-fizgig.modal.run"},
        reason="active_job",
        client_cls=DummyClient,
    )
    bg_cli.session.request("GET", "https://guard--modal-fizgig.modal.run/api/run")
    assert len(sent) == 2

    with training_service.get_conn() as conn:
        conn.execute("UPDATE training_jobs SET phase = 'completed' WHERE id = 'tq_br_act'")
    with pytest.raises(modal_bridge.ModalIdleBlockedError):
        bg_cli.session.request("GET", "https://guard--modal-fizgig.modal.run/api/run")
    assert len(sent) == 2

    # 4. Audit endpoint reports allowed & blocked counts without leaking secrets
    audit = client.get("/api/servers/modal-bridge")
    assert audit.status_code == 200
    body = audit.json()
    assert body["blockedCount"] >= 3
    assert body["allowedCount"] >= 4


def test_training_schema_presets_and_advanced_overrides(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.services import training_service

    fake_schema = {
        "families": [
            {
                "key": "moss_image",
                "display_name": "MOSS-Image",
                "presets": [
                    {"name": "Edit", "values": {"LEARNING_RATE": 1e-4}},
                    {"name": "Edit Strong", "values": {"LEARNING_RATE": 5e-5, "NETWORK_ALPHA": 16}},
                ],
                "form": {
                    "sections": [
                        {
                            "title": "Training",
                            "rows": [
                                {"key": "FAMILY_KIND", "kind": "choice", "choices": ["Standard", "Edit"], "sets": {"Edit": {"FAMILY_EDIT": True}}},
                                {"key": "DATASET_MEGAPIXELS", "kind": "choice", "choices": ["0.5", "1.0"]},
                                {"key": "LEARNING_RATE", "kind": "text", "label": "Learning Rate", "default": "1e-4"},
                                {"key": "OPTIMIZER_TYPE", "kind": "choice", "label": "Optimizer", "choices": ["adamw8bit", "prodigy"], "default": "adamw8bit"},
                                {"key": "FAMILY_PRECISION", "kind": "choice", "label": "Base precision", "choices": ["Auto", "bf16", "int8"], "default": "Auto"},
                                {"key": "SAMPLE_AT_FIRST", "kind": "check", "default": True},
                            ],
                        }
                    ]
                },
            }
        ]
    }

    class SchemaClient:
        def schema(self):
            return fake_schema

    monkeypatch.setattr(training_service, "_ENABLE_LIVE_DISPATCH", False)
    monkeypatch.setattr(training_service, "_resolve_fizgig_client", lambda *_a, **_kw: SchemaClient())
    with training_service.get_server_conn() as conn:
        conn.execute("UPDATE servers SET status = 'online' WHERE id = 'srv-fizgig-local'")

    resp = client.get("/api/training/schema?server_id=srv-fizgig-local")
    assert resp.status_code == 200
    fams = resp.json()["families"]
    moss = next(f for f in fams if f["key"] == "moss_image")
    assert [p["name"] for p in moss["presets"]] == ["Edit", "Edit Strong"]
    field_keys = {f["key"] for f in moss["advancedFields"]}
    assert "LEARNING_RATE" in field_keys
    assert "OPTIMIZER_TYPE" in field_keys
    assert "FAMILY_PRECISION" in field_keys

    # Create minimal dataset
    col = client.post("/api/collections", json={"name": "preset_ds", "datasetType": "t2i"}).json()
    from PIL import Image
    from io import BytesIO
    buf = BytesIO()
    Image.new("RGB", (64, 64), (100, 120, 140)).save(buf, format="PNG")
    client.post(
        "/api/assets/upload",
        data={"collectionId": col["id"]},
        files=[("files", ("a.png", buf.getvalue(), "image/png"))],
    )

    # Reject invalid LEARNING_RATE
    bad = client.post(
        "/api/training/jobs",
        json={
            "datasetId": col["id"],
            "serverId": "srv-fizgig-local",
            "trainMode": "t2i",
            "family": "moss_image",
            "rank": 16,
            "epochs": 10,
            "overrides": {"LEARNING_RATE": -0.1},
        },
    )
    assert bad.status_code == 400

    # Persist valid preset & overrides into sampleConfig and initial lr
    ok = client.post(
        "/api/training/jobs",
        json={
            "datasetId": col["id"],
            "serverId": "srv-fizgig-local",
            "trainMode": "t2i",
            "family": "moss_image",
            "rank": 16,
            "epochs": 10,
            "preset": "Edit Strong",
            "overrides": {
                "LEARNING_RATE": "5e-5",
                "NETWORK_ALPHA": 16,
                "OPTIMIZER_TYPE": "prodigy",
                "SAVE_EVERY_N_EPOCHS": 2,
                "SAVE_STATE_ON_TRAIN_END": False,
            },
        },
    )
    assert ok.status_code == 200
    job = ok.json()
    assert job["lr"] == "5.00e-05"
    assert job["sampleConfig"]["preset"] == "Edit Strong"
    assert job["sampleConfig"]["overrides"]["OPTIMIZER_TYPE"] == "prodigy"
    assert job["sampleConfig"]["overrides"]["NETWORK_ALPHA"] == 16
    assert job["sampleConfig"]["overrides"]["SAVE_STATE_ON_TRAIN_END"] is False


def test_training_job_name_resolves_dynamically_by_collection_id(
    client: TestClient,
) -> None:
    ds = client.post(
        "/api/collections",
        json={"name": "old_train_name", "datasetType": "i2i"},
    ).json()
    val = client.post(
        "/api/collections",
        json={"name": "old_val_name", "datasetType": "i2i_val"},
    ).json()
    start_upload = client.post(
        f"/api/pairing/{ds['id']}/pool/upload",
        data={"side": "start"},
        files=[("files", ("start.png", _make_png_bytes(64, 64, (80, 90, 100)), "image/png"))],
    )
    assert start_upload.status_code == 200, start_upload.text
    end_upload = client.post(
        f"/api/pairing/{ds['id']}/pool/upload",
        data={"side": "end"},
        files=[("files", ("end.png", _make_png_bytes(64, 64, (120, 70, 40)), "image/png"))],
    )
    assert end_upload.status_code == 200, end_upload.text
    start_asset_id = start_upload.json()["uploaded"][0]["id"]
    end_asset_id = end_upload.json()["uploaded"][0]["id"]
    pair = client.post(
        f"/api/pairing/{ds['id']}/pairs",
        json={
            "startAssetId": start_asset_id,
            "endAssetId": end_asset_id,
            "instruction": "recolor the scene",
        },
    )
    assert pair.status_code == 200, pair.text
    val_image = client.post(
        "/api/assets/upload",
        data={"collectionId": val["id"]},
        files=[("files", ("val.png", _make_png_bytes(64, 64, (90, 60, 30)), "image/png"))],
    ).json()["assets"][0]
    assert client.patch(
        f"/api/assets/{val_image['id']}",
        json={"caption": "validation prompt"},
    ).status_code == 200
    job = client.post(
        "/api/training/jobs",
        json={
            "datasetId": ds["id"],
            "valCollectionId": val["id"],
            "serverId": "srv-fizgig-local",
            "trainMode": "i2i",
            "rank": 16,
            "epochs": 6,
            "samplePrompts": [],
        },
    ).json()
    assert job["datasetId"] == ds["id"]
    assert job["datasetName"] == "old_train_name"
    assert job["sampleConfig"]["valCollectionName"] == "old_val_name"

    # Rename both collections by ID — live job & workspace snapshot update,
    # while datasetSnapshotName stays frozen for archive/remote path integrity.
    assert client.patch(f"/api/collections/{ds['id']}", json={"name": "new_train_name"}).status_code == 200
    assert client.patch(f"/api/collections/{val['id']}", json={"name": "new_val_name"}).status_code == 200

    jobs = client.get("/api/training/jobs").json()
    found = next(j for j in jobs if j["id"] == job["id"])
    assert found["datasetName"] == "new_train_name"
    assert found["datasetSnapshotName"] == "old_train_name"
    assert found["sampleConfig"]["valCollectionName"] == "new_val_name"

    snap = client.get("/api/workspace").json()
    snap_job = next(j for j in snap["trainingJobs"] if j["id"] == job["id"])
    assert snap_job["datasetName"] == "new_train_name"
    assert snap_job["sampleConfig"]["valCollectionName"] == "new_val_name"


def test_training_system_stats_normalize_persist_and_serialize(
    client: TestClient,
) -> None:
    from backend.services import training_service

    raw = {
        "vram": [13189185536, 24152899584],
        "ram": [10117672960, 361036259328],
        "vram_peak": 16601251840,
        "ram_peak": 24189505536,
        "device_name": "NVIDIA L4",
        "disk": {"used": 0, "total": 409600000000, "free": 409600000000},
        "gpu_temp": 61.4,
        "cpu_temp": 72.2,
        "gpu_fan": 45,
        "fan_rpm": 1200,
        "gpu_util": 98,
        "gpu_power": 180.5,
        "gpu_power_limit": 220,
    }
    norm = training_service._normalize_system_stats(raw)
    assert norm is not None
    assert norm["deviceName"] == "NVIDIA L4"
    assert norm["vramUsed"] == 13189185536
    assert norm["vramTotal"] == 24152899584
    assert norm["vramPeak"] == 16601251840
    assert norm["diskFree"] == 409600000000
    assert norm["gpuTemp"] == 61.4
    assert norm["cpuTemp"] == 72.2
    assert norm["gpuFan"] == 45.0
    assert norm["fanRpm"] == 1200.0
    assert norm["gpuUtil"] == 98.0
    assert norm["gpuPower"] == 180.5
    assert norm["gpuPowerLimit"] == 220.0

    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_stats_1', 'col_s', 'stats_ds', 'rmtoon', 'i2i',
                'moss_image', 'stats_v1', 'srv-fizgig-local', 'Modal', 'L4', 16, 12, 4,
                100, 300, 0.38, '1e-4', 0.06, 3600,
                'training', '[]', '{}',
                '[]', '', '', 'stats_run_1', 2000
            )
            """
        )
    st = training_service._ensure_job_log_state("tq_stats_1")
    st["systemStats"] = norm
    training_service._persist_job_log_state("tq_stats_1", st)

    jobs = client.get("/api/training/jobs").json()
    found = next(j for j in jobs if j["id"] == "tq_stats_1")
    assert found["systemStats"]["deviceName"] == "NVIDIA L4"
    assert found["systemStats"]["ramTotal"] == 361036259328

    snap = client.get("/api/workspace").json()
    snap_found = next(j for j in snap["trainingJobs"] if j["id"] == "tq_stats_1")
    assert snap_found["systemStats"]["diskFree"] == 409600000000

    logs = client.get("/api/training/jobs/tq_stats_1/logs?since=0&refresh=false").json()
    assert logs["telemetry"]["systemStats"]["vramPeak"] == 16601251840


def test_recover_stuck_uploading_jobs_redispatches_or_queues(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.services import training_service

    with training_service.get_server_conn() as conn:
        conn.execute(
            "UPDATE servers SET status = 'online' WHERE id = 'srv-fizgig-local'"
        )
        conn.execute("UPDATE servers SET status = 'offline' WHERE id = 'srv-modal-l40s'")
    with training_service.get_conn() as conn:
        for jid, srv_id, srv_name in (
            ("tq_recover_upload", "srv-fizgig-local", "Local"),
            ("tq_recover_queued", "srv-modal-l40s", "Modal"),
        ):
            conn.execute(
                """
                INSERT INTO training_jobs (
                    id, dataset_id, dataset_name, trigger_word, train_mode,
                    family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                    step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                    phase, sample_prompts_json, sample_config_json,
                    samples_json, output_dir, error, fizgig_run_id, created_at
                ) VALUES (
                    ?, 'col_r', 'recover_ds', 'rmtoon', 'i2i',
                    'moss_image', 'recover_v1', ?, ?, 'L4', 16, 8, 0,
                    0, 192, 0.0, '1e-4', 0.0, 0,
                    'uploading', '[]', '{}',
                    '[]', '', '', '', 4000
                )
                """,
                (jid, srv_id, srv_name),
            )
    started: list[str] = []
    monkeypatch.setattr(
        training_service,
        "_start_dispatch_worker",
        lambda job_id: started.append(job_id),
    )
    recovered = training_service._recover_stuck_uploading_jobs()
    assert recovered == 1
    assert started == ["tq_recover_upload"]
    with training_service.get_conn() as conn:
        row = conn.execute(
            "SELECT phase FROM training_jobs WHERE id = 'tq_recover_queued'"
        ).fetchone()
    assert row["phase"] == "queued"


def test_recover_busy_blocked_job_becomes_queued(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.services import training_service

    with training_service.get_server_conn() as conn:
        conn.execute("UPDATE servers SET status = 'online' WHERE id = 'srv-fizgig-local'")
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_busy_block', 'col_r', 'busy_ds', 'rmtoon', 'i2i',
                'moss_image', 'busy_v1', 'srv-fizgig-local', 'Local', 'L4', 16, 8, 0,
                0, 192, 0.0, '1e-4', 0.0, 0,
                'blocked', '[]', '{}',
                '[]', '', 'A run is already going. Stop or pause it first.', '', 5000
            )
            """
        )
    drains: list[str] = []
    monkeypatch.setattr(
        training_service,
        "_schedule_queue_drain",
        lambda server_id, delay=0.0: drains.append(server_id),
    )
    training_service._recover_stuck_uploading_jobs()
    with training_service.get_conn() as conn:
        row = conn.execute(
            "SELECT phase, error FROM training_jobs WHERE id = 'tq_busy_block'"
        ).fetchone()
    assert row["phase"] == "queued"
    assert row["error"] == ""
    assert "srv-fizgig-local" in drains


def test_drain_queue_starts_oldest_waiting_job(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.services import training_service

    class IdleRunClient:
        def run(self):
            return {"state": "idle"}

    with training_service.get_server_conn() as conn:
        conn.execute("UPDATE servers SET status = 'online' WHERE id = 'srv-fizgig-local'")
    with training_service.get_conn() as conn:
        for jid, created in (("tq_q_late", 6001), ("tq_q_early", 6000)):
            conn.execute(
                """
                INSERT INTO training_jobs (
                    id, dataset_id, dataset_name, trigger_word, train_mode,
                    family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                    step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                    phase, sample_prompts_json, sample_config_json,
                    samples_json, output_dir, error, fizgig_run_id, created_at
                ) VALUES (
                    ?, 'col_r', 'queue_ds', 'rmtoon', 'i2i',
                    'moss_image', ?, 'srv-fizgig-local', 'Local', 'L4', 16, 8, 0,
                    0, 192, 0.0, '1e-4', 0.0, 0,
                    'queued', '[]', '{}',
                    '[]', '', '', '', ?
                )
                """,
                (jid, jid, created),
            )
    started: list[str] = []
    monkeypatch.setattr(training_service, "_resolve_fizgig_client", lambda *a, **k: IdleRunClient())
    monkeypatch.setattr(
        training_service,
        "_start_dispatch_worker",
        lambda job_id: started.append(job_id),
    )
    assert training_service._drain_queue_for_server("srv-fizgig-local") is True
    assert started == ["tq_q_early"]
    with training_service.get_conn() as conn:
        row = conn.execute("SELECT phase FROM training_jobs WHERE id = 'tq_q_early'").fetchone()
    assert row["phase"] == "uploading"


def test_pause_training_job_calls_fizgig_pause(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.services import training_service

    pause_calls: list[bool] = []

    class PauseClient:
        def __init__(self, *args, **kwargs):
            pass

        def pause(self):
            pause_calls.append(True)
            return {"ok": True}

    monkeypatch.setattr(training_service, "FizgigClient", PauseClient)
    with training_service.get_server_conn() as conn:
        conn.execute(
            "UPDATE servers SET status = 'online', url = 'http://127.0.0.1:18081' WHERE id = 'srv-fizgig-local'"
        )
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_pause_job', 'col_p', 'pause_ds', 'rmtoon', 'i2i',
                'moss_image', 'pause_v1', 'srv-fizgig-local', 'Local', 'L4', 16, 8, 2,
                100, 192, 0.4, '1e-4', 0.14, 600,
                'training', '[]', '{}',
                '[]', '', '', 'run_pause_1', 7000
            )
            """
        )
    res = client.post("/api/training/jobs/tq_pause_job/pause")
    assert res.status_code == 200
    assert res.json()["id"] == "tq_pause_job"
    assert pause_calls == [True]

    with training_service.get_conn() as conn:
        conn.execute("UPDATE training_jobs SET phase = 'stopped' WHERE id = 'tq_pause_job'")
    res2 = client.post("/api/training/jobs/tq_pause_job/pause")
    assert res2.status_code == 400


def test_colab_session_adopt_endpoint(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.services import colab_manager, training_service

    adopted: list[tuple[str, str]] = []

    class FakeRuntime:
        def adopt_session(self, endpoint: str):
            adopted.append(("adopt", endpoint))
            return {"ok": True, "endpoint": endpoint, "name": "latent-forge"}

    monkeypatch.setattr(
        colab_manager,
        "resolve_colab_config",
        lambda srv, include_version=False: {"cli_resolved": "/fake/colab"},
    )
    monkeypatch.setattr(colab_manager, "is_running_or_starting", lambda server_id: False)
    monkeypatch.setattr(colab_manager, "get_runtime", lambda server_id: FakeRuntime())
    monkeypatch.setattr(
        colab_manager,
        "start_colab",
        lambda server_id: {"id": server_id, "status": "starting"},
    )
    with training_service.get_server_conn() as sconn:
        sconn.execute(
            """
            INSERT OR REPLACE INTO servers (
                id, kind, name, url, status, active, latency_ms, gpu,
                auto_stop_idle, token_set, config_json, created_at
            ) VALUES (
                'srv-colab-adopt', 'colab', 'colab', 'http://127.0.0.1:18082',
                'offline', 0, NULL, 'L4 (24GB)', 1, 0, '{}', 1000
            )
            """
        )
    res = client.post(
        "/api/servers/srv-colab-adopt/colab-sessions/adopt",
        json={"endpoint": "gpu-l4-s-ass1a0-65on2rbqrhaz"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "starting"
    assert body["runtime"]["adoptedEndpoint"] == "gpu-l4-s-ass1a0-65on2rbqrhaz"
    assert adopted == [("adopt", "gpu-l4-s-ass1a0-65on2rbqrhaz")]

    missing = client.post(
        "/api/servers/srv-colab-adopt/colab-sessions/adopt", json={"endpoint": ""}
    )
    assert missing.status_code == 400


def test_training_system_stats_enriches_ssh_sensors(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.services import training_service

    class StatsClient:
        def stats(self):
            return {
                "vram": [1, 2],
                "ram": [3, 4],
                "device_name": "RTX 4070 SUPER",
                "disk": {"used": 1, "total": 2, "free": 1},
            }

    monkeypatch.setattr(
        training_service,
        "_ssh_sensor_metrics_for_job",
        lambda job_id: {
            "gpu_temp": 65.0,
            "gpu_fan": 57.0,
            "gpu_util": 100.0,
            "gpu_power": 201.5,
            "gpu_power_limit": 220.0,
            "cpu_temp": 94.0,
        },
    )
    training_service._reset_job_log_state("tq_sensor_stats")
    norm = training_service._fetch_and_store_system_stats(
        "tq_sensor_stats", StatsClient()
    )
    assert norm is not None
    assert norm["gpuTemp"] == 65.0
    assert norm["cpuTemp"] == 94.0
    assert norm["gpuFan"] == 57.0
    assert norm["gpuUtil"] == 100.0
    assert norm["gpuPower"] == 201.5
    assert norm["gpuPowerLimit"] == 220.0


def test_cross_machine_continue_requires_hf_state_and_restores(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time
    from backend.services import modal_manager, training_service

    # Register a second online Fizgig target host
    target = client.post(
        "/api/servers",
        json={
            "kind": "fizgig",
            "name": "TargetHost",
            "url": "http://127.0.0.1:19999",
            "gpu": "RTX 4090",
            "activate": False,
        },
    ).json()
    target_id = target["id"]
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, hf_backup_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_xc_1', 'col_xc', 'xc_ds', 'rmtoon', 'i2i',
                'moss_image', 'xc_v1', 'srv-fizgig-local', 'SourceHost', 'L4', 16, 12, 12,
                288, 288, 0.35, '1e-4', 0.2, 0,
                'completed', '[]', '{"megapixels": "1.0"}',
                '[]', '{}', '', '', 'run_orig_1', 3000
            )
            """
        )

    # 1. Reject offline target server
    r_off = client.post(
        "/api/training/jobs/tq_xc_1/continue",
        json={"extraEpochs": 6, "serverId": target_id},
    )
    assert r_off.status_code == 400

    # Mark target online
    with training_service.get_server_conn() as conn:
        conn.execute("UPDATE servers SET status = 'online' WHERE id = ?", (target_id,))

    # 2. Reject when job has no HF-archived state
    r_nostate = client.post(
        "/api/training/jobs/tq_xc_1/continue",
        json={"extraEpochs": 6, "serverId": target_id},
    )
    assert r_nostate.status_code == 400
    assert "State" in r_nostate.json()["detail"]

    # Attach HF backup manifest containing two state snapshots + dataset
    hf_manifest = {
        "state": "done",
        "repo": "poke7887/rmstyle",
        "prefix": "v1",
        "files": [
            {"kind": "state", "name": "xc_v1-000010-state.tar.gz", "repoPath": "v1/states/xc_v1-000010-state.tar.gz"},
            {"kind": "state", "name": "xc_v1-000012-state.tar.gz", "repoPath": "v1/states/xc_v1-000012-state.tar.gz"},
            {"kind": "dataset", "name": "xc_ds.tar.gz", "repoPath": "v1/dataset/xc_ds.tar.gz"},
        ],
    }
    with training_service.get_conn() as conn:
        conn.execute(
            "UPDATE training_jobs SET hf_backup_json = ? WHERE id = 'tq_xc_1'",
            (json.dumps(hf_manifest),),
        )

    calls: list[tuple[str, object]] = []

    class TargetClient:
        def _bootstrap(self):
            return None

        def run(self):
            return {"state": "idle"}

        def restore_hf(self, payload: dict):
            calls.append(("restore_hf", payload))
            return {
                "ok": True,
                "state": "done",
                "runId": "run_restored_1",
                "datasetDir": "/mnt/target/datasets/xc_ds",
            }

        def continue_run(self, run_id: str, *, more_epochs: int):
            calls.append(("continue_run", (run_id, more_epochs)))
            return {"ok": True}

        def samples(self, *_a, **_kw):
            return {"samples": []}

    monkeypatch.setattr(training_service, "_ENABLE_LIVE_DISPATCH", True)
    monkeypatch.setattr(training_service, "_POLL_INTERVAL", 0.05)
    monkeypatch.setattr(training_service, "_resolve_fizgig_client", lambda *_a, **_kw: TargetClient())
    monkeypatch.setattr(modal_manager, "find_modal_server_for_training", lambda _sid: None)

    resp = client.post(
        "/api/training/jobs/tq_xc_1/continue",
        json={"extraEpochs": 6, "serverId": target_id},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["serverId"] == target_id
    assert body["serverName"] == "TargetHost"
    assert body["epochs"] == 18

    deadline = time.time() + 3.0
    while time.time() < deadline and len(calls) < 2:
        time.sleep(0.05)
    assert calls[0][0] == "restore_hf"
    assert calls[0][1]["state_repo_path"] == "v1/states/xc_v1-000012-state.tar.gz"
    assert calls[0][1]["dataset_repo_paths"] == ["v1/dataset/xc_ds.tar.gz"]
    assert calls[1] == ("continue_run", ("run_restored_1", 18))

    # Stop background poll loop cleanly
    client.post("/api/training/jobs/tq_xc_1/stop")


def test_sync_hf_token_to_host_via_ssh_stdin(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    from backend.services import training_service

    # Configure token in Studio
    assert client.patch("/api/training/hf-config", json={"token": "hf_test_secret_123456"}).status_code == 200

    # Reject Modal server
    modal_srv = client.post(
        "/api/servers",
        json={"kind": "modal", "name": "ModalNode", "url": "https://demo--modal-fizgig.modal.run", "activate": False},
    ).json()
    bad = client.post("/api/training/hf-config/sync-token", json={"serverId": modal_srv["id"]})
    assert bad.status_code == 400

    # Reject unsafe SSH host
    bad_host = client.post("/api/training/hf-config/sync-token", json={"sshHost": "host;rm -rf /"})
    assert bad_host.status_code == 400

    # Sync to self-hosted server cleanly over stdin (never in argv)
    captured: dict = {}

    class FakeProc:
        returncode = 0
        stdout = "600 21\n"
        stderr = ""

    def fake_run(cmd, input=None, **_kw):
        captured["cmd"] = cmd
        captured["input"] = input
        return FakeProc()

    monkeypatch.setattr(subprocess, "run", fake_run)
    my_srv = client.post(
        "/api/servers",
        json={"kind": "fizgig", "name": "myhost", "url": "http://127.0.0.1:18081", "activate": False},
    ).json()
    res = client.post("/api/training/hf-config/sync-token", json={"serverId": my_srv["id"]})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["host"] == "myhost"
    assert body["mode"] == "600"
    assert "hf_test_secret_123456" not in " ".join(captured["cmd"])
    assert captured["input"].strip() == "hf_test_secret_123456"

    cfg = client.get("/api/training/hf-config").json()
    assert cfg["tokenSync"]["ok"] is True
    assert cfg["tokenSync"]["host"] == "myhost"
    assert "hf_test_secret_123456" not in json.dumps(cfg)


def test_reconcile_stale_hf_uploads_on_startup(client: TestClient) -> None:
    from backend.services import training_service

    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, hf_backup_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_stale_hf', 'col_sh', 'sh_ds', 'rmtoon', 'i2i',
                'moss_image', 'sh_v1', 'srv-fizgig-local', 'Modal', 'L4', 16, 12, 12,
                288, 288, 0.35, '1e-4', 0.2, 0,
                'completed', '[]', '{}',
                '[]', '{"state": "running", "executor": "modal-cpu", "repo": "poke7887/rmstyle"}',
                '', '', 'sh_run_1', 4000
            )
            """
        )

    count = training_service.reconcile_stale_hf_uploads_on_startup()
    assert count == 1
    jobs = client.get("/api/training/jobs").json()
    found = next(j for j in jobs if j["id"] == "tq_stale_hf")
    assert found["hfBackup"]["state"] == "error"
    assert found["hfBackup"]["ok"] is False
    assert "中断" in found["hfBackup"]["error"]


def test_poll_idle_without_progress_marks_failed_and_skips_hf_upload(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    from backend.services import training_service

    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, hf_backup_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (
                'tq_premature_idle', 'col_pi', 'pi_ds', 'rmtoon', 'i2i',
                'moss_image', 'pi_v3', 'srv-fizgig-local', 'myhost', 'RTX 4070 SUPER', 16, 12, 0,
                0, 288, 0.0, '1e-4', 0.0, 0,
                'training', '[]', '{}',
                '[]', '{}', '', '', 'hist_pi_1', 5000
            )
            """
        )

    hf_called: list[str] = []
    monkeypatch.setattr(training_service, "upload_job_to_hf", lambda jid: hf_called.append(jid))

    class IdleAbortClient:
        def run(self):
            return {"state": "idle", "history_id": "hist_pi_1", "progress": {"epoch": 0, "step": 0, "total_steps": 288}}

        def runs(self):
            return {"runs": [{"id": "hist_pi_1", "result": "stopped"}]}

        def samples(self, *_a, **_kw):
            return {"samples": []}

    training_service._poll_fizgig_run(
        job_id="tq_premature_idle",
        client=IdleAbortClient(),
        server_id="srv-fizgig-local",
        lora_name="pi_v3",
        rank=16,
        target_epochs=12,
        remote_dataset_path="",
        stop_ev=threading.Event(),
    )

    jobs = client.get("/api/training/jobs").json()
    found = next(j for j in jobs if j["id"] == "tq_premature_idle")
    assert found["phase"] == "stopped"
    assert found["currentEpoch"] == 0
    assert hf_called == []


def test_upload_zip_if_changed_dedupes_across_rename_and_versions_on_change(
    client: TestClient, tmp_path: Path
) -> None:
    import zipfile
    from backend.services import training_service

    zip_a = tmp_path / "a.zip"
    with zipfile.ZipFile(zip_a, "w") as zf:
        zf.writestr("0000.png", b"img-a")
        zf.writestr("0000.txt", "rmtoon, a")

    zip_b = tmp_path / "b.zip"
    with zipfile.ZipFile(zip_b, "w") as zf:
        zf.writestr("0000.jpg", b"img-b-different")
        zf.writestr("0000.txt", "rmtoon, b")

    uploads: list[str] = []
    remote_dirs: dict[str, str] = {}

    class UploadStub:
        def upload_dataset(self, _zp: Path, folder: str, *, nested: bool = False):
            uploads.append(folder)
            path = f"/remote/training_data/{folder}"
            remote_dirs[folder] = path
            return {"path": path}

        def datasets(self):
            return {"datasets": [{"name": k, "path": v} for k, v in remote_dirs.items()]}

        def samples(self, path: str):
            return {"items": ["0000.png"]} if path in remote_dirs.values() else {"items": []}

    stub = UploadStub()
    srv_url = "http://127.0.0.1:18081"

    # 1. Initial upload
    p1, reused1 = training_service._upload_zip_if_changed(stub, srv_url, zip_a, "ds_old")
    assert reused1 is False
    assert uploads == ["ds_old"]

    # 2. Same bytes under a renamed folder -> reused without re-uploading!
    p2, reused2 = training_service._upload_zip_if_changed(stub, srv_url, zip_a, "ds_renamed")
    assert reused2 is True
    assert p2 == p1
    assert uploads == ["ds_old"]

    # 3. Different bytes under the same logical folder -> uploaded to isolated versioned folder!
    p3, reused3 = training_service._upload_zip_if_changed(stub, srv_url, zip_b, "ds_old")
    assert reused3 is False
    assert p3 != p1
    assert uploads[1].startswith("ds_old_")
    assert len(uploads) == 2


def test_training_upload_zips_convert_images_to_hq_jpg(
    client: TestClient, tmp_path: Path
) -> None:
    import io
    import zipfile
    from PIL import Image
    from backend.db import get_conn
    from backend.services import training_service

    # Prepare RGBA PNG, WebP, EXIF-rotated JPEG, and valid upright RGB JPEG sources
    src_dir = tmp_path / "src_imgs"
    src_dir.mkdir()

    png_rgba = src_dir / "a.png"
    im_rgba = Image.new("RGBA", (32, 24), (20, 120, 220, 128))
    im_rgba.save(png_rgba, format="PNG")

    webp_path = src_dir / "b.webp"
    Image.new("RGB", (40, 30), (200, 50, 80)).save(webp_path, format="WEBP")

    jpg_path = src_dir / "c.jpg"
    Image.new("RGB", (28, 20), (30, 180, 60)).save(jpg_path, format="JPEG", quality=92)
    raw_jpg_bytes = jpg_path.read_bytes()

    exif_jpg_path = src_dir / "rot.jpg"
    im_rot = Image.new("RGB", (30, 16), (240, 180, 20))
    exif = im_rot.getexif()
    exif[274] = 6  # Rotate 90 CW -> upright size becomes (16, 30)
    im_rot.save(exif_jpg_path, format="JPEG", quality=95, exif=exif.tobytes())

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO collections (id, name, dataset_type, trigger_word, date_group, trashed, created_at)
            VALUES ('col_jpg_i2i', 'jpg_i2i_ds', 'i2i', 'rmtoon', '2026-12-19', 0, 1797640000),
                   ('col_jpg_t2i', 'jpg_t2i_ds', 't2i', 'rmtoon', '2026-12-19', 0, 1797640000)
            """
        )
        for aid, col_id, title, path in [
            ("as_start_0", "col_jpg_i2i", "a.png", png_rgba),
            ("as_end_0", "col_jpg_i2i", "b.webp", webp_path),
            ("as_start_1", "col_jpg_i2i", "c.jpg", jpg_path),
            ("as_end_1", "col_jpg_i2i", "c_end.jpg", jpg_path),
            ("as_t2i_0", "col_jpg_t2i", "a.png", png_rgba),
            ("as_t2i_1", "col_jpg_t2i", "b.webp", webp_path),
            ("as_t2i_2", "col_jpg_t2i", "c.jpg", jpg_path),
            ("as_t2i_3", "col_jpg_t2i", "rot.jpg", exif_jpg_path),
        ]:
            conn.execute(
                """
                INSERT INTO assets (
                    id, title, kind, origin, aspect_ratio, numeric_ratio,
                    orig_path, current_path, collection_id, date_group,
                    created_at, trashed, caption
                )
                VALUES (?, ?, 'image', 'import', '4:3', 1.33, ?, ?, ?, '2026-12-19', 1797640000, 0, 'sample cap')
                """,
                (aid, title, str(path), str(path), col_id),
            )
        conn.execute(
            """
            INSERT INTO i2i_pairs (id, collection_id, pair_index, start_asset_id, end_asset_id, created_at)
            VALUES ('pr_0', 'col_jpg_i2i', 0, 'as_start_0', 'as_end_0', 1797640000),
                   ('pr_1', 'col_jpg_i2i', 1, 'as_start_1', 'as_end_1', 1797640001)
            """
        )
        conn.execute(
            """
            INSERT INTO i2i_end_instructions (collection_id, asset_id, instruction, updated_at)
            VALUES ('col_jpg_i2i', 'as_end_0', 'style edit 0', 1797640000),
                   ('col_jpg_i2i', 'as_end_1', 'style edit 1', 1797640001)
            """
        )

    out_dir = tmp_path / "zips"
    out_dir.mkdir()

    # 1. I2I target + control ZIPs
    target_zip, control_zip, _, _, _ = training_service._build_fizgig_dataset_zips(
        "col_jpg_i2i", "i2i", True, out_dir
    )
    assert control_zip is not None
    with zipfile.ZipFile(control_zip) as zf_s, zipfile.ZipFile(target_zip) as zf_e:
        assert sorted(zf_s.namelist()) == ["0000.jpg", "0001.jpg"]
        assert sorted(zf_e.namelist()) == ["0000.jpg", "0000.txt", "0001.jpg", "0001.txt"]
        # Valid RGB JPEG copied verbatim (no double compression)
        assert zf_s.read("0001.jpg") == raw_jpg_bytes
        assert zf_e.read("0001.jpg") == raw_jpg_bytes
        with Image.open(io.BytesIO(zf_s.read("0000.jpg"))) as im:
            assert im.format == "JPEG" and im.mode == "RGB" and im.size == (32, 24)
        with Image.open(io.BytesIO(zf_e.read("0000.jpg"))) as im:
            assert im.format == "JPEG" and im.mode == "RGB" and im.size == (40, 30)

    # 2. T2I ZIP (includes EXIF-rotated JPEG normalized upright)
    t2i_zip, t2i_ctrl, _, _, _ = training_service._build_fizgig_dataset_zips(
        "col_jpg_t2i", "t2i", True, out_dir
    )
    assert t2i_ctrl is None
    with zipfile.ZipFile(t2i_zip) as zf:
        assert sorted(zf.namelist()) == [
            "0000.jpg", "0000.txt", "0001.jpg", "0001.txt",
            "0002.jpg", "0002.txt", "0003.jpg", "0003.txt",
        ]
        assert zf.read("0002.jpg") == raw_jpg_bytes
        with Image.open(io.BytesIO(zf.read("0003.jpg"))) as im:
            assert im.format == "JPEG" and im.mode == "RGB" and im.size == (16, 30)

    # 3. Sample refs ZIP
    refs_zip, arc_names = training_service._build_sample_refs_zip(
        ["as_t2i_0", "as_t2i_1", "as_t2i_2", "as_t2i_3"], out_dir
    )
    assert refs_zip is not None
    assert arc_names == ["00_a.jpg", "01_b.jpg", "02_c.jpg", "03_rot.jpg"]
    with zipfile.ZipFile(refs_zip) as zf:
        assert sorted(zf.namelist()) == arc_names
        for name, expected_size in [
            ("00_a.jpg", (32, 24)),
            ("01_b.jpg", (40, 30)),
            ("02_c.jpg", (28, 20)),
            ("03_rot.jpg", (16, 30)),
        ]:
            with Image.open(io.BytesIO(zf.read(name))) as im:
                assert im.format == "JPEG" and im.mode == "RGB" and im.size == expected_size

    # Original source files untouched
    assert png_rgba.is_file() and webp_path.is_file() and jpg_path.is_file() and exif_jpg_path.is_file()


def test_colab_runtime_provision_stop_and_probe(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.services import colab_manager
    from ldp import colab_runtime

    # 1. Catalog endpoint exposes real google-colab-cli accelerators and CU/h rates
    cat = client.get("/api/servers/colab-catalog")
    assert cat.status_code == 200
    cat_items = cat.json()
    cat_ids = {item["id"] for item in cat_items}
    assert {"T4", "L4", "G4", "A100", "H100", "V5E1", "V6E1", "CPU"} <= cat_ids
    for item in cat_items:
        assert isinstance(item.get("cu_per_hour"), (int, float))
        assert item["cu_per_hour"] > 0

    fake_cli = tmp_path / "colab"
    fake_cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_cli.chmod(0o755)

    state = {
        "authenticated": False,
        "running": False,
        "device": "NVIDIA L4",
        "create_calls": [],
        "stop_calls": [],
    }

    def fake_create(config: dict, on_line):
        state["create_calls"].append(
            {"session": config["session_name"], "accelerator": config["accelerator"]}
        )
        state["authenticated"] = True
        state["running"] = True
        on_line("Provisioning VM ya29.should-be-redacted")
        return 0, "ok"

    def fake_stop(config: dict):
        state["stop_calls"].append(config["session_name"])
        state["running"] = False
        return 0, "stopped"

    def fake_probe(config: dict):
        if not state["authenticated"]:
            return 1, "To authorize colab-cli, visit this URL\nAborted."
        if not state["running"]:
            return 1, f"No session named {config['session_name']}"
        payload = {
            "device": state["device"],
            "gpu_name": state["device"],
            "gpu_count": 1,
            "vram_used_mb": 512,
            "vram_total_mb": 23034,
            "ram_used_mb": 1400,
            "ram_total_mb": 53000,
            "disk_used_gb": 24.5,
            "disk_total_gb": 112.6,
            "disk_free_gb": 88.1,
            "cuda_version": "12.4",
            "hostname": "colab-l4-vm",
            "python_version": "3.11.10",
            "accelerator_kind": "gpu",
        }
        return 0, "LATENT_FORGE_COLAB_PROBE:" + json.dumps(payload)

    def fake_sessions(config: dict):
        if not state["authenticated"]:
            return 1, "To authorize colab-cli, visit this URL\nEnter the authorization code:\nAborted."
        if state["running"]:
            return 0, f"{config['session_name']}  {state['device']}  running\n"
        return 0, "[colab] No active sessions found on server.\n"

    monkeypatch.setattr(
        colab_manager,
        "_RUNTIME_KWARGS",
        {
            "create_session": fake_create,
            "stop_session": fake_stop,
            "probe_session": fake_probe,
            "list_sessions": fake_sessions,
            "get_usage": lambda _c: (
                0,
                "Current balance: 88.00 compute units\nUsage rate: 1.71/hr\nActive assignments: 1\n"
                if state["running"]
                else "Current balance: 88.00 compute units\nUsage rate: 0.00/hr\nActive assignments: 0\n",
            ),
            "get_url": lambda _c: (
                0,
                "https://colab.research.google.com/notebooks/empty.ipynb?dbu=%2Ftun%2Fm%2Fxyz",
            ),
            "autostart": False,
            "probe_interval": 0.02,
            "auto_interval": 0.05,
        },
    )
    monkeypatch.setattr(colab_manager, "_WATCH_INTERVAL", 0.02)
    monkeypatch.setattr(colab_runtime, "detect_cli_version", lambda _p: "0.8.1")

    try:
        # 2. Unconfigured Colab server (missing CLI) rejects power toggle with 400
        real_resolve_cli = colab_runtime.resolve_cli
        monkeypatch.setattr(colab_runtime, "resolve_cli", lambda _cfg=None: None)
        unconf = client.post(
            "/api/servers",
            json={
                "kind": "colab",
                "name": "Colab Unconfigured",
                "url": "https://colab.research.google.com",
                "config": {"session_name": "no-cli", "accelerator": "L4"},
            },
        )
        assert unconf.status_code == 200
        assert unconf.json()["runtime"]["configured"] is False
        bad_power = client.post(f"/api/servers/{unconf.json()['id']}/power")
        assert bad_power.status_code == 400
        assert "Colab 启动配置不完整" in bad_power.json()["detail"]

        # 3. Configured Colab server
        monkeypatch.setattr(colab_runtime, "resolve_cli", real_resolve_cli)
        created = client.post(
            "/api/servers",
            json={
                "kind": "colab",
                "name": "Colab L4 Test",
                "url": "https://colab.research.google.com",
                "config": {
                    "cli_path": str(fake_cli),
                    "session_name": "lf-l4",
                    "accelerator": "L4",
                    "auth_mode": "oauth2",
                },
            },
        )
        assert created.status_code == 200
        srv = created.json()
        sid = srv["id"]
        assert srv["runtime"]["configured"] is True

        # 4. Probe while unauthenticated
        unauth_res = client.post(f"/api/servers/{sid}/test")
        assert unauth_res.status_code == 200
        unauth_data = unauth_res.json()
        assert unauth_data["status"] == "offline"
        assert unauth_data["runtime"]["authenticated"] is False
        assert unauth_data["runtime"]["authHint"]

        # 5. Probe while authenticated & idle
        state["authenticated"] = True
        idle_res = client.post(f"/api/servers/{sid}/test")
        assert idle_res.status_code == 200
        idle_data = idle_res.json()
        assert idle_data["status"] == "offline"
        assert idle_data["runtime"]["authenticated"] is True
        assert "88.00" in idle_data["runtime"]["usage"]
        assert idle_data["runtime"]["usageInfo"]["balance"] == pytest.approx(88.0)
        assert idle_data["runtime"]["usageInfo"]["rateHourly"] == pytest.approx(0.0)
        assert idle_data["runtime"]["usageInfo"]["activeAssignments"] == 0

        # 6. Power on -> provisions session, probes resources, reaches online
        started = client.post(f"/api/servers/{sid}/power")
        assert started.status_code == 200
        assert started.json()["status"] in ("starting", "online")

        ready_srv = None
        for _ in range(100):
            servers = client.get("/api/servers").json()
            cur = next(s for s in servers if s["id"] == sid)
            if cur["status"] == "online" and cur["runtime"]["phase"] == "ready":
                ready_srv = cur
                break
            time.sleep(0.03)

        assert ready_srv is not None
        assert state["create_calls"] == [{"session": "lf-l4", "accelerator": "L4"}]
        assert ready_srv["runtime"]["device"] == "NVIDIA L4"
        assert ready_srv["runtime"]["deviceMatches"] is True
        assert ready_srv["runtime"]["resources"]["vram_total_mb"] == 23034
        assert ready_srv["runtime"]["usageInfo"]["balance"] == pytest.approx(88.0)
        assert ready_srv["runtime"]["usageInfo"]["rateHourly"] == pytest.approx(1.71)
        assert ready_srv["runtime"]["usageInfo"]["activeAssignments"] == 1
        assert ready_srv["runtime"]["sessionUrl"].startswith("https://colab.research.google.com/")
        assert "ya29.should-be-redacted" not in json.dumps(ready_srv)

        # 7. Device mismatch on /test flags deviceMatches=False
        state["device"] = "Tesla T4"
        mismatch = client.post(f"/api/servers/{sid}/test")
        assert mismatch.status_code == 200
        assert mismatch.json()["status"] == "online"
        assert mismatch.json()["runtime"]["deviceMatches"] is False

        # 8. Session stopped externally -> /test marks offline
        state["running"] = False
        down = client.post(f"/api/servers/{sid}/test")
        assert down.status_code == 200
        assert down.json()["status"] == "offline"

        # 9. Power back up then stop cleanly
        state["device"] = "NVIDIA L4"
        client.post(f"/api/servers/{sid}/power")
        for _ in range(100):
            servers = client.get("/api/servers").json()
            cur = next(s for s in servers if s["id"] == sid)
            if cur["status"] == "online":
                break
            time.sleep(0.03)

        stopped = client.post(f"/api/servers/{sid}/power")
        assert stopped.status_code == 200
        offline_srv = None
        for _ in range(100):
            servers = client.get("/api/servers").json()
            cur = next(s for s in servers if s["id"] == sid)
            if cur["status"] == "offline" and cur["runtime"]["phase"] == "stopped":
                offline_srv = cur
                break
            time.sleep(0.03)

        assert offline_srv is not None
        assert state["stop_calls"] == ["lf-l4"]

        # 10. Workspace reset clears the workspace domain; global server nodes
        # are workspace-shared assets, so they survive the reset. Remove the two
        # Colab nodes this test created first, then assert the registry is back
        # to the four default placeholders.
        for leftover in (unconf.json()["id"], sid):
            client.delete(f"/api/servers/{leftover}")
        rst = client.post("/api/workspace/reset")
        assert rst.status_code == 200
        assert len(rst.json()["servers"]) == 4
    finally:
        colab_manager.reset_all()


def test_modal_probe_uses_control_plane_and_avoids_cold_start(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    from backend.services import modal_manager, server_service
    from ldp import modal_runtime

    # 1. Parser test: handles both snake_case and Title-Case JSON without waking containers
    cli = tmp_path / "modal"
    cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    cli.chmod(0o755)

    app_json = [
        [
            {"app_id": "ap-old", "description": "modal-fizgig", "state": "stopped", "tasks": "0"},
            {"app_id": "ap-live", "description": "modal-fizgig", "state": "deployed", "tasks": "0"},
        ]
    ]
    container_json = [[]]

    def fake_run(cmd, *args, **kwargs):
        assert kwargs.get("stdin") is subprocess.DEVNULL
        if "app" in cmd and "list" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(app_json[0]), stderr="")
        if "container" in cmd and "list" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(container_json[0]), stderr="")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(modal_runtime.subprocess, "run", fake_run)
    cfg = {"cli_resolved": str(cli), "app_name": "modal-fizgig", "project_dir": str(tmp_path)}

    hibernated = modal_runtime.inspect_app_activity(cfg)
    assert hibernated["checked"] is True
    assert hibernated["app_id"] == "ap-live"
    assert hibernated["app_state"] == "deployed"
    assert hibernated["tasks"] == 0
    assert hibernated["has_active_containers"] is False

    # Title-Case JSON with active container
    app_json[0] = [{"App ID": "ap-live", "Description": "modal-fizgig", "State": "deployed", "Tasks": "1"}]
    container_json[0] = [{"Container ID": "ta-123", "App ID": "ap-live", "State": "running"}]
    active = modal_runtime.inspect_app_activity(cfg)
    assert active["has_active_containers"] is True
    assert active["tasks"] == 1
    assert active["active_containers"] == 1

    # 2. Server probe gate: 0 containers => ZERO HTTP calls to *.modal.run
    http_calls: list[str] = []
    fz_http_calls: list[str] = []
    activity_state = {
        "checked": True,
        "cli_found": True,
        "app_name": "modal-fizgig",
        "app_id": "ap-live",
        "app_state": "deployed",
        "tasks": 0,
        "active_containers": 0,
        "has_active_containers": False,
        "error": "",
        "detail": "Modal App 已部署，当前 0 个活跃容器（休眠待机、未计费）；已跳过 HTTP 探测以免唤醒 GPU",
    }

    monkeypatch.setattr(modal_manager, "inspect_modal_activity", lambda _sid: dict(activity_state))
    monkeypatch.setattr(
        server_service,
        "_probe_modal_endpoint",
        lambda url, token, timeout=8.0, *, server_id="": (
            http_calls.append(url),
            (True, 95, "NVIDIA L4", "Fizgig 已就绪 · NVIDIA L4"),
        )[1],
    )

    class OkResp:
        status_code = 200

    monkeypatch.setattr(
        server_service.modal_bridge,
        "http_get",
        lambda url, **kw: (fz_http_calls.append(url), OkResp())[1],
    )

    modal_url = "https://zero-wake--modal-fizgig.modal.run"
    modal_srv = client.post(
        "/api/servers",
        json={
            "kind": "modal",
            "name": "Modal Zero Wake",
            "url": modal_url,
            "gpu": "L4 (24GB)",
            "config": {"cli_path": str(cli), "app_name": "modal-fizgig"},
        },
    ).json()
    mid = modal_srv["id"]

    # Create Fizgig server pointing to same *.modal.run URL
    fz_srv = client.post(
        "/api/servers",
        json={
            "kind": "fizgig",
            "name": "Fizgig Modal Link",
            "url": modal_url,
            "activate": False,
        },
    ).json()
    fid = fz_srv["id"]
    # Creation of Fizgig server should NOT have hit *.modal.run because Modal has 0 containers
    assert fz_http_calls == []
    assert fz_srv["status"] == "offline"

    # Explicit test on hibernated Modal server -> skipped HTTP probe
    t_idle = client.post(f"/api/servers/{mid}/test").json()
    assert t_idle["status"] == "offline"
    assert t_idle["runtime"]["appState"] == "deployed"
    assert t_idle["runtime"]["activeContainers"] == 0
    assert t_idle["runtime"]["skippedHttpProbe"] is True
    assert http_calls == []

    # Explicit test on linked Fizgig server -> also skipped HTTP probe
    t_fz_idle = client.post(f"/api/servers/{fid}/test").json()
    assert t_fz_idle["status"] == "offline"
    assert fz_http_calls == []

    # When control plane reports 1 warm container -> HTTP probe runs normally
    activity_state["tasks"] = 1
    activity_state["active_containers"] = 1
    activity_state["has_active_containers"] = True
    t_warm = client.post(f"/api/servers/{mid}/test").json()
    assert t_warm["status"] == "online"
    assert t_warm["runtime"]["activeContainers"] == 1
    assert t_warm["runtime"]["skippedHttpProbe"] is False
    assert http_calls == [modal_url]

    t_fz_warm = client.post(f"/api/servers/{fid}/test").json()
    assert t_fz_warm["status"] == "online"
    assert len(fz_http_calls) == 1

    # Fail closed when control plane fails / CLI missing
    activity_state["checked"] = False
    activity_state["cli_found"] = False
    activity_state["has_active_containers"] = False
    activity_state["tasks"] = 0
    activity_state["active_containers"] = 0
    t_fail = client.post(f"/api/servers/{mid}/test").json()
    assert t_fail["status"] == "offline"
    assert t_fail["runtime"]["activeContainers"] is None
    assert t_fail["runtime"]["skippedHttpProbe"] is True
    assert http_calls == [modal_url]


def test_colab_fizgig_server_schema_and_auto_release(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.services import colab_manager, training_service
    from ldp import colab_runtime

    fake_cli = tmp_path / "colab"
    fake_cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_cli.chmod(0o755)

    stop_calls: list[str] = []
    probe_payload = {
        "device": "NVIDIA L4",
        "gpu_name": "NVIDIA L4",
        "vram_total_mb": 23034,
        "vram_used_mb": 256,
        "ram_total_mb": 53000,
        "ram_used_mb": 1024,
    }

    class DummyTunnel:
        def poll(self):
            return None

        def terminate(self):
            return None

    monkeypatch.setattr(
        colab_manager,
        "_RUNTIME_KWARGS",
        {
            "create_session": lambda _c, _on_line: (0, "ok"),
            "probe_session": lambda _c: (0, "LATENT_FORGE_COLAB_PROBE:" + json.dumps(probe_payload)),
            "mount_drive": lambda _c, _on_line: (0, "mounted"),
            "bootstrap_fizgig": lambda _c, _on_line: (0, "ok"),
            "start_fizgig_service": lambda _c, _on_line: (0, "ok"),
            "open_tunnel": lambda _c, _on_line: DummyTunnel(),
            "probe_fizgig": lambda _url: (True, "ok"),
            "stop_session": lambda c: (stop_calls.append(c["session_name"]), (0, "stopped"))[1],
            "list_sessions": lambda c: (0, f"{c['session_name']}  L4  running\n"),
            "get_usage": lambda _c: (0, "Current balance: 90.00 compute units\nUsage rate: 1.71/hr\nActive assignments: 1\n"),
            "get_url": lambda _c: (0, "https://colab.research.google.com/notebooks/empty.ipynb"),
            "autostart": False,
            "probe_interval": 0.02,
            "auto_interval": 0.05,
        },
    )
    monkeypatch.setattr(colab_manager, "_WATCH_INTERVAL", 0.02)
    monkeypatch.setattr(colab_runtime, "detect_cli_version", lambda _p: "0.8.1")

    try:
        created = client.post(
            "/api/servers",
            json={
                "kind": "colab",
                "name": "Colab Fizgig L4",
                "url": "https://colab.research.google.com",
                "config": {
                    "cli_path": str(fake_cli),
                    "session_name": "lf-fz-e2e",
                    "accelerator": "L4",
                    "fizgig_enabled": True,
                    "local_port": 18082,
                    "remote_port": 8081,
                    "drive_mount": True,
                    "auto_stop_after_train": True,
                },
            },
        ).json()
        sid = created["id"]
        assert created["url"] == "http://127.0.0.1:18082"
        assert created["runtime"]["fizgigEnabled"] is True

        # Start Colab + Fizgig -> reaches online with local tunnel URL
        client.post(f"/api/servers/{sid}/power")
        ready = None
        for _ in range(100):
            servers = client.get("/api/servers").json()
            cur = next(s for s in servers if s["id"] == sid)
            if cur["status"] == "online" and cur["runtime"]["fizgigReady"]:
                ready = cur
                break
            time.sleep(0.03)
        assert ready is not None
        assert ready["url"] == "http://127.0.0.1:18082"
        assert ready["runtime"]["driveMounted"] is True

        # /api/training/schema routes to the Colab Fizgig tunnel client
        class StubFzClient:
            def __init__(self, url: str, proxy_token: str = "", password: str = "", timeout: float = 15.0):
                self.url = url

            def schema(self):
                assert self.url == "http://127.0.0.1:18082"
                return {
                    "families": [
                        {
                            "key": "moss_image",
                            "display_name": "MOSS-Image",
                            "supports_edit": True,
                            "default_mode": "i2i",
                        }
                    ]
                }

        monkeypatch.setattr(training_service, "_resolve_fizgig_client", lambda srv, **_kw: StubFzClient(srv["url"]))
        schema_res = client.get(f"/api/training/schema?server_id={sid}")
        assert schema_res.status_code == 200
        assert schema_res.json()["online"] is True
        assert schema_res.json()["families"][0]["key"] == "moss_image"

        # Auto-release is blocked while an HF upload or training job is active on this Colab server
        monkeypatch.setattr(training_service, "_ENABLE_LIVE_DISPATCH", True)
        with training_service.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO training_jobs (
                    id, dataset_id, dataset_name, trigger_word, train_mode,
                    family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                    step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                    phase, sample_prompts_json, sample_config_json,
                    samples_json, hf_backup_json, created_at
                ) VALUES (
                    'tq_colab_1', 'col1', 'ds1', 'trig', 't2i',
                    'moss_image', 'cb_v1', ?, 'Colab Fizgig L4', 'L4', 16, 10, 10,
                    100, 100, 0.2, '1e-4', 1.0, 0,
                    'completed', '[]', '{}',
                    '[]', '{"state":"running"}', 1000
                )
                """,
                (sid,),
            )
        assert training_service._release_colab_if_idle(sid) is False
        assert stop_calls == []

        # Once HF upload finishes -> _release_colab_if_idle triggers stop_colab cleanly
        with training_service.get_conn() as conn:
            conn.execute(
                """UPDATE training_jobs SET hf_backup_json = '{"state":"done"}' WHERE id = 'tq_colab_1'"""
            )
        assert training_service._release_colab_if_idle(sid) is True
        for _ in range(100):
            servers = client.get("/api/servers").json()
            cur = next(s for s in servers if s["id"] == sid)
            if cur["status"] == "offline":
                break
            time.sleep(0.03)
        assert stop_calls == ["lf-fz-e2e"]
    finally:
        colab_manager.reset_all()


def test_colab_job_shutdown_after_train_overrides_server_auto_stop(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.services import colab_manager, training_service

    stop_calls: list[str] = []

    class StubRuntime:
        def status(self):
            return {"active_sessions": ["latent-forge"], "tunnel_active": True}

    monkeypatch.setattr(training_service, "_ENABLE_LIVE_DISPATCH", True)
    monkeypatch.setattr(
        colab_manager,
        "find_colab_server_for_training",
        lambda _sid: {"id": "srv-colab-job", "kind": "colab", "status": "offline"},
    )
    monkeypatch.setattr(
        colab_manager,
        "resolve_colab_config",
        lambda _srv: {
            "auto_stop_after_train": False,
            "auto_stop": True,
            "cli_resolved": "/usr/bin/colab",
        },
    )
    monkeypatch.setattr(colab_manager, "is_running_or_starting", lambda _cid: False)
    monkeypatch.setattr(colab_manager, "get_runtime", lambda _cid: StubRuntime())
    monkeypatch.setattr(
        colab_manager,
        "stop_colab",
        lambda cid: (stop_calls.append(cid), {})[1],
    )

    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, hf_backup_json, created_at
            ) VALUES (
                'tq_colab_shutdown', 'col1', 'ds1', 'trig', 't2i',
                'moss_image', 'cb_v1', 'srv-fizgig-job', 'Colab Fizgig', 'L4', 16, 10, 10,
                100, 100, 0.2, '1e-4', 1.0, 0,
                'completed', '[]', '{"shutdownAfterTrain": true}',
                '[]', '{"state":"done"}', 1000
            )
            """
        )
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, hf_backup_json, created_at
            ) VALUES (
                'tq_colab_no_shutdown', 'col1', 'ds1', 'trig', 't2i',
                'moss_image', 'cb_v1', 'srv-fizgig-job', 'Colab Fizgig', 'L4', 16, 10, 10,
                100, 100, 0.2, '1e-4', 1.0, 0,
                'completed', '[]', '{}',
                '[]', '{"state":"done"}', 1001
            )
            """
        )

    # Job-level shutdownAfterTrain must release Colab even when server auto_stop_after_train is off,
    # and even when a probe timed out and runtime phase is not online but active_sessions exist.
    assert training_service._release_colab_if_idle("srv-fizgig-job", job_id="tq_colab_shutdown") is True
    assert stop_calls == ["srv-colab-job"]

    # Without job flag or server setting, nothing is stopped.
    assert training_service._release_colab_if_idle("srv-fizgig-job", job_id="tq_colab_no_shutdown") is False
    assert stop_calls == ["srv-colab-job"]

    # A running HF upload must still block auto-release.
    with training_service.get_conn() as conn:
        conn.execute(
            "UPDATE training_jobs SET hf_backup_json = ? WHERE id = ?",
            ('{"state":"running"}', "tq_colab_shutdown"),
        )
    assert training_service._release_colab_if_idle("srv-fizgig-job", job_id="tq_colab_shutdown") is False
    assert stop_calls == ["srv-colab-job"]


def test_stop_job_keep_colab_blocks_auto_release_and_manual_release_clears_keepalive(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.services import colab_manager, training_service

    monkeypatch.setattr(training_service, "_ENABLE_LIVE_DISPATCH", True)
    keep_calls: list[tuple[str, bool, str]] = []
    stop_calls: list[str] = []

    class StubRuntime:
        def __init__(self, keepalive: bool = True) -> None:
            self.keepalive = keepalive

        def status(self):
            return {
                "keepalive": self.keepalive,
                "auto_release_blocked": self.keepalive,
                "active_sessions": ["[lf] gpu-l4 | Hardware: L4"],
                "tunnel_active": True,
            }

    runtime_holder = {"rt": StubRuntime(True)}
    monkeypatch.setattr(
        colab_manager,
        "find_colab_server_for_training",
        lambda sid: (
            {"id": "srv-colab-keep", "kind": "colab", "status": "online"}
            if sid == "srv-fizgig-keep"
            else None
        ),
    )
    monkeypatch.setattr(
        colab_manager,
        "set_colab_keepalive",
        lambda cid, enabled, reason="": (
            keep_calls.append((cid, enabled, reason)) or {}
        ),
    )
    monkeypatch.setattr(
        colab_manager,
        "stop_colab",
        lambda cid, **kw: (stop_calls.append(cid), {})[1],
    )
    monkeypatch.setattr(
        colab_manager,
        "resolve_colab_config",
        lambda _srv: {
            "auto_stop_after_train": True,
            "auto_stop": True,
            "cli_resolved": "/usr/bin/colab",
        },
    )
    monkeypatch.setattr(colab_manager, "get_runtime", lambda _cid: runtime_holder["rt"])
    monkeypatch.setattr(colab_manager, "is_running_or_starting", lambda _cid: True)

    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json,
                samples_json, hf_backup_json, created_at
            ) VALUES (
                'tq_colab_keep', 'col1', 'ds1', 'trig', 't2i',
                'moss_image', 'cb_keep_v1', 'srv-fizgig-keep', 'Colab Fizgig', 'L4', 16, 10, 1,
                10, 100, 0.2, '1e-4', 1.0, 10,
                'training', '[]', '{"shutdownAfterTrain": true}',
                '[]', '{}', 1000
            )
            """
        )

    res = client.post(
        "/api/training/jobs/tq_colab_keep/stop",
        json={"releaseColab": False},
    )
    assert res.status_code == 200
    assert res.json()["phase"] == "stopped"
    assert keep_calls and keep_calls[-1][0] == "srv-colab-keep"
    assert keep_calls[-1][1] is True
    assert "保留" in keep_calls[-1][2]
    assert stop_calls == []

    # Even a completed/stopped job with shutdownAfterTrain must not auto-release while kept alive.
    assert (
        training_service._release_colab_if_idle(
            "srv-fizgig-keep", job_id="tq_colab_keep"
        )
        is False
    )
    assert stop_calls == []

    # Choosing explicit release clears keepalive and forces release when idle.
    res2 = client.post(
        "/api/training/jobs/tq_colab_keep/stop",
        json={"releaseColab": True},
    )
    assert res2.status_code == 200
    assert keep_calls[-1][0:2] == ("srv-colab-keep", False)
    assert stop_calls == ["srv-colab-keep"]


def test_probe_hysteresis_keeps_node_online_until_threshold(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """A single probe blip must not flip a healthy node to offline.

    Colab tunnels time out while the VM bootstraps or while a dataset upload
    saturates the tunnel; each blip used to persist ``offline`` and make the UI
    flicker. Recovery on the first success must stay immediate.
    """
    from backend.services import server_service

    created = client.post(
        "/api/servers",
        json={
            "kind": "fizgig",
            "name": "probe-flap",
            "url": "http://127.0.0.1:9",
            "gpu": "L4",
            "activate": False,
        },
    )
    assert created.status_code == 200
    sid = str(created.json()["id"])
    server_service._PROBE_FAILURES.pop(sid, None)

    toasts: list[str] = []
    real_publish = server_service.event_bus.publish

    def capture_publish(kind: str, payload=None):
        if kind == "toast" and isinstance(payload, dict):
            toasts.append(str(payload.get("message") or ""))
        return real_publish(kind, payload)

    monkeypatch.setattr(server_service.event_bus, "publish", capture_publish)

    class BlipResp:
        status_code = 503

    # The node starts online; force that status so the first blip is measured
    # against a healthy baseline instead of the freshly created default.
    with server_service.get_server_conn() as conn:
        conn.execute("UPDATE servers SET status = 'online' WHERE id = ?", (sid,))

    monkeypatch.setattr(server_service.modal_bridge, "http_get", lambda *a, **k: BlipResp())

    threshold = server_service._PROBE_FAIL_THRESHOLD
    for idx in range(threshold - 1):
        toasts.clear()
        res = client.post(f"/api/servers/{sid}/test").json()
        assert res["status"] == "online", f"blip {idx + 1} flipped the node offline"
        assert any("探测抖动" in item for item in toasts), f"blip {idx + 1} had no toast"

    # The threshold'th failure is what actually marks the node offline.
    toasts.clear()
    res = client.post(f"/api/servers/{sid}/test").json()
    assert res["status"] == "offline"
    assert any("HTTP 503" in item for item in toasts)

    # One success clears the counter and brings the node straight back online.
    class OkResp:
        status_code = 200

    monkeypatch.setattr(server_service.modal_bridge, "http_get", lambda *a, **k: OkResp())
    res = client.post(f"/api/servers/{sid}/test").json()
    assert res["status"] == "online"
    assert res["latencyMs"] is not None
    assert sid not in server_service._PROBE_FAILURES

    server_service._PROBE_FAILURES.pop(sid, None)


def test_delete_job_does_not_stop_another_jobs_live_run(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """Deleting a stopped job must not stop the run another job owns.

    ``client.stop()`` stops whatever run is CURRENT on the node. Two jobs that
    share a LoRA name (re-queueing a dataset) used to kill each other, because
    the delete path fell back to matching on the LoRA name alone.
    """
    from backend.services import server_service, training_service

    # delete_job only touches the remote when its server row reads online.
    with server_service.get_server_conn() as sconn:
        sconn.execute(
            """
            INSERT INTO servers (
                id, kind, name, url, status, active, latency_ms, gpu,
                auto_stop_idle, token_set, config_json, created_at
            ) VALUES ('srv-fizgig-colab-colab', 'fizgig', 'Colab Fizgig',
                      'http://127.0.0.1:18099', 'online', 0, 12, 'L4', 1, 0, '{}', 1)
            """
        )

    calls: list[str] = []
    live_run = {"state": "running", "history_id": "run-new", "lora": "merged_dataset"}

    class FakeClient:
        def run(self):
            return dict(live_run)

        def stop(self):
            calls.append("stop")

        def delete_run(self, run_id):
            calls.append(f"delete:{run_id}")
            return {"ok": True}

    monkeypatch.setattr(
        training_service, "_resolve_fizgig_client", lambda *a, **k: FakeClient()
    )
    monkeypatch.setattr(training_service, "_ENABLE_LIVE_DISPATCH", True)

    with training_service.get_conn() as conn:
        for job_id, phase, run_id in (
            ("tq_old_deleted", "stopped", "run-old"),
            ("tq_new_running", "training", "run-new"),
        ):
            conn.execute(
                """
                INSERT INTO training_jobs (
                    id, dataset_id, dataset_name, trigger_word, train_mode,
                    family, lora_name, target_lora, server_id, server_name, gpu,
                    rank, epochs, current_epoch, step, total_steps, loss, lr,
                    speed_it_per_sec, eta_sec, phase, sample_prompts_json,
                    sample_config_json, samples_json, output_dir, error,
                    fizgig_run_id, created_at
                ) VALUES (?, 'col-x', 'merged_dataset', '', 'i2i', 'moss_image',
                          'merged_dataset', '', ?, 'Colab', 'L4', 32, 14, 0, 0,
                          1498, 0.0, '2.0e-4', 0.0, 0, ?, '[]', '{}', '[]', '',
                          '', ?, 1)
                """,
                (job_id, "srv-fizgig-colab-colab", phase, run_id),
            )

    # Deleting the OLD stopped job while the NEW job's run is live must not stop
    # that run; it may only delete the old job's own remote result.
    training_service.delete_job("tq_old_deleted")
    assert calls == ["delete:run-old"], calls

    # Deleting the job that IS running still stops its run.
    calls.clear()
    training_service.delete_job("tq_new_running")
    assert calls == ["stop", "delete:run-new"], calls


def test_hf_upload_sends_studio_job_context_for_the_model_card(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """The HF archive must carry Studio-side provenance, not just the weights.

    The safetensors embed Fizgig's own metadata; the job id, the submitted form
    overrides and the sampling plan only exist in Studio, so they have to be
    passed to the uploader for it to render the repo's README.
    """
    from backend.services import modal_manager, server_service, training_service

    # upload_job_to_hf refuses to run without a repo template.
    cfg_res = client.patch(
        "/api/training/hf-config",
        json={"enabled": True, "repo": "poke7887/{target}", "path": "{version}", "private": True},
    )
    assert cfg_res.status_code == 200

    with server_service.get_server_conn() as sconn:
        sconn.execute(
            """
            INSERT INTO servers (
                id, kind, name, url, status, active, latency_ms, gpu,
                auto_stop_idle, token_set, config_json, created_at
            ) VALUES ('srv-fizgig-colab-colab', 'fizgig', 'Colab Fizgig',
                      'http://127.0.0.1:18098', 'online', 0, 12, 'L4', 1, 0, '{}', 1)
            """
        )

    captured: list[dict] = []

    class StubClient:
        def __init__(self, *args, **kwargs):
            pass

        def upload_hf(self, payload: dict) -> dict:
            captured.append(payload)
            return {"state": "running", "executor": "fizgig-host", "repo": "o/r", "done": 0, "total": 0}

        def hf_status(self, lora: str = "", run_id: str = "") -> dict:
            return {"ok": True, "state": "done", "executor": "fizgig-host", "repo": "o/r",
                    "prefix": "ds/lora", "files": [], "done": 1, "total": 1, "bytes": 1, "error": ""}

    monkeypatch.setattr(training_service, "FizgigClient", StubClient)
    monkeypatch.setattr(training_service, "_POLL_INTERVAL", 0.02)

    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode, family,
                lora_name, target_lora, server_id, server_name, gpu, rank, epochs,
                current_epoch, step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json, samples_json,
                output_dir, error, fizgig_run_id, created_at
            ) VALUES ('tq_hf_card', 'col-y', 'demo_ds', '', 'i2i', 'moss_image',
                      'demo_lora', '', 'srv-fizgig-colab-colab', 'Colab Fizgig', 'L4',
                      32, 14, 0, 10, 1498, 0.3, '1.0e-4', 0.0, 0, 'completed',
                      '[]', ?, '[]', '', '', 'run_card', 1)
            """,
            (
                json.dumps(
                    {
                        "megapixels": "1.05",
                        "overrides": {"MOSS_LORA_SFT": True, "NETWORK_ALPHA": 32},
                        "samplePrompts": ["Remove the mosaic."],
                        "valCollectionName": "val_set",
                        "remoteDatasetPath": "/content/fizgig/datasets/demo_ds",
                    },
                    ensure_ascii=False,
                ),
            ),
        )

    res = client.post("/api/training/jobs/tq_hf_card/upload-hf", json={"executor": "fizgig-host"})
    assert res.status_code == 200

    for _ in range(100):
        if captured:
            break
        time.sleep(0.02)
    assert len(captured) == 1
    job = captured[0]["job"]
    assert job["jobId"] == "tq_hf_card"
    assert job["loraName"] == "demo_lora"
    assert job["overrides"] == {"MOSS_LORA_SFT": True, "NETWORK_ALPHA": 32}
    assert job["samplePrompts"] == ["Remove the mosaic."]
    assert job["sampling"]["验证集"] == "val_set"
    # No secrets or local paths cross to the training machine.
    assert "token" not in json.dumps(job).lower()
    assert "/Users/" not in json.dumps(job)


def test_colab_checkpoint_auto_archive_updates_training_card(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Auto-archived Colab checkpoints must show up on the training card while running."""
    from types import SimpleNamespace

    import huggingface_hub
    from backend.services import training_service

    cfg_res = client.patch(
        "/api/training/hf-config",
        json={
            "enabled": True,
            "repo": "SurpassHR/{target}",
            "path": "{version}",
            "private": True,
            "token": "hf_checkpoint_card_token",
        },
    )
    assert cfg_res.status_code == 200

    with training_service.get_server_conn() as sconn:
        sconn.execute(
            """
            INSERT OR REPLACE INTO servers (
                id, kind, name, url, status, active, latency_ms, gpu,
                auto_stop_idle, token_set, config_json, created_at
            ) VALUES ('srv-colab-card', 'fizgig', 'Colab Fizgig', 'http://127.0.0.1:18099',
                      'online', 0, 10, 'NVIDIA L4', 1, 0,
                      '{"launcher_mode": "colab"}', 1000)
            """
        )
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, target_lora, server_id, server_name, gpu, rank, epochs,
                current_epoch, step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json, samples_json,
                output_dir, error, fizgig_run_id, hf_backup_json, created_at
            ) VALUES (
                'tq_colab_card', 'col_m', 'merged_dataset', '', 'i2i',
                'moss_image', 'merged_dataset_v3', 'merged_dataset', 'srv-colab-card',
                'Colab Fizgig', 'NVIDIA L4', 16, 14,
                2, 10, 336, 0.1, '1e-4', 1.0, 0,
                'training', '[]', '{}', '[]',
                '/content/fizgig/output_loras', '', 'run_card', '{}', 1000
            )
            """
        )

    base = "/content/fizgig/output_loras/merged_dataset_v3"
    payloads = {
        f"{base}-000001.safetensors": b"checkpoint-one",
        f"{base}-000002.safetensors": b"checkpoint-two-longer",
    }
    uploads: list[str] = []
    body_reads: list[str] = []
    remote_files: dict[str, int] = {}

    class FakeResp:
        def __init__(self, remote_path: str, payload: bytes) -> None:
            self._remote_path = remote_path
            self.status_code = 200
            self.headers = {"Content-Length": str(len(payload))}

        def raise_for_status(self) -> None:
            return None

        def iter_content(self, chunk_size: int = 1024):
            body_reads.append(self._remote_path)
            payload = payloads.get(self._remote_path, b"")
            for idx in range(0, len(payload), chunk_size):
                yield payload[idx : idx + chunk_size]

        def close(self) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            self.close()

    class FakeClient:
        def open_download(self, remote_path: str):
            return FakeResp(remote_path, payloads.get(remote_path, b""))

    class FakeHfApi:
        def __init__(self, token=None):
            self.token = token

        def create_repo(self, repo, repo_type="model", private=True, exist_ok=True):
            return None

        def get_paths_info(self, repo, paths, repo_type="model"):
            return [
                SimpleNamespace(path=str(path), size=remote_files[path])
                for path in paths
                if path in remote_files
            ]

        def upload_file(self, path_or_fileobj, path_in_repo, repo_id, repo_type="model"):
            uploads.append(path_in_repo)
            remote_files[path_in_repo] = Path(path_or_fileobj).stat().st_size

    monkeypatch.setattr(huggingface_hub, "HfApi", FakeHfApi)
    training_service._reset_job_log_state("tq_colab_card")
    st = training_service._ensure_job_log_state("tq_colab_card")
    st["savedCheckpoints"] = [f"{base}-000001.safetensors"]

    def _wait_job(predicate, timeout: float = 3.0) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            jobs = client.get("/api/training/jobs").json()
            row = next((j for j in jobs if j["id"] == "tq_colab_card"), None)
            if row and predicate(row):
                return row
            time.sleep(0.02)
        raise AssertionError("timed out waiting for training card HF state")

    try:
        training_service._maybe_upload_colab_checkpoints_to_hf(
            "tq_colab_card",
            "srv-colab-card",
            FakeClient(),
            lora_name="merged_dataset_v3",
            cur_epoch=1,
            run={"output_dir": "/content/fizgig/output_loras"},
        )
        first = _wait_job(
            lambda j: len((j.get("hfBackup") or {}).get("files") or []) == 1
        )
        hf1 = first["hfBackup"]
        assert hf1["state"] == "done"
        assert hf1["executor"] == "colab-auto"
        assert hf1["repo"] == "SurpassHR/merged_dataset"
        assert hf1["prefix"] == "v3"
        assert hf1["repoUrl"] == "https://huggingface.co/SurpassHR/merged_dataset/tree/main/v3/loras"
        assert hf1["finalDownloadUrl"].endswith(
            "/v3/loras/merged_dataset_v3-000001.safetensors"
        )
        assert hf1["files"][0]["repoPath"] == "v3/loras/merged_dataset_v3-000001.safetensors"
        assert hf1["files"][0]["downloadUrl"] == hf1["finalDownloadUrl"]
        assert uploads == ["v3/loras/merged_dataset_v3-000001.safetensors"]

        # The next checkpoint merges into the same card and promotes the newest
        # archived LoRA to finalDownloadUrl.
        st["savedCheckpoints"].append(f"{base}-000002.safetensors")
        training_service._maybe_upload_colab_checkpoints_to_hf(
            "tq_colab_card",
            "srv-colab-card",
            FakeClient(),
            lora_name="merged_dataset_v3",
            cur_epoch=2,
            run={"output_dir": "/content/fizgig/output_loras"},
        )
        second = _wait_job(
            lambda j: len((j.get("hfBackup") or {}).get("files") or []) == 2
        )
        hf2 = second["hfBackup"]
        assert [f["name"] for f in hf2["files"]] == [
            "merged_dataset_v3-000001.safetensors",
            "merged_dataset_v3-000002.safetensors",
        ]
        assert hf2["finalDownloadUrl"].endswith(
            "/v3/loras/merged_dataset_v3-000002.safetensors"
        )
        assert uploads == [
            "v3/loras/merged_dataset_v3-000001.safetensors",
            "v3/loras/merged_dataset_v3-000002.safetensors",
        ]

        # Simulate a backend restart: the in-memory done set is gone, but HF
        # already holds both checkpoints. They must be re-attached to the card
        # without downloading the bodies again.
        with training_service._DISPATCH_LOCK:
            training_service._COLAB_CKPT_UPLOAD_DONE.discard(
                ("tq_colab_card", f"{base}-000001.safetensors")
            )
            training_service._COLAB_CKPT_UPLOAD_DONE.discard(
                ("tq_colab_card", f"{base}-000002.safetensors")
            )
        with training_service.get_conn() as conn:
            conn.execute(
                "UPDATE training_jobs SET hf_backup_json = '{}' WHERE id = 'tq_colab_card'"
            )
        reads_before = list(body_reads)
        training_service._maybe_upload_colab_checkpoints_to_hf(
            "tq_colab_card",
            "srv-colab-card",
            FakeClient(),
            lora_name="merged_dataset_v3",
            cur_epoch=2,
            run={"output_dir": "/content/fizgig/output_loras"},
        )
        rebuilt = _wait_job(
            lambda j: len((j.get("hfBackup") or {}).get("files") or []) == 2
        )
        assert [f["name"] for f in rebuilt["hfBackup"]["files"]] == [
            "merged_dataset_v3-000001.safetensors",
            "merged_dataset_v3-000002.safetensors",
        ]
        assert body_reads == reads_before
    finally:
        with training_service._DISPATCH_LOCK:
            for store in (
                training_service._COLAB_CKPT_UPLOAD_DONE,
                training_service._COLAB_CKPT_UPLOAD_INFLIGHT,
            ):
                for key in [item for item in store if item[0] == "tq_colab_card"]:
                    store.discard(key)


def test_auto_archive_skips_nonexistent_checkpoint_candidates(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.services import training_service
    from backend.events import event_bus

    cfg_res = client.patch(
        "/api/training/hf-config",
        json={
            "enabled": True,
            "repo": "SurpassHR/{target}",
            "path": "{version}",
            "private": True,
            "token": "hf_test_archive_token",
        },
    )
    assert cfg_res.status_code == 200
    with training_service.get_server_conn() as conn:
        conn.execute(
            """
            UPDATE servers SET status = 'online', url = 'http://127.0.0.1:18081',
                config_json = '{"launcher_mode": "ssh"}'
            WHERE id = 'srv-fizgig-local'
            """
        )
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, target_lora, server_id, server_name, gpu, rank, epochs,
                current_epoch, step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json, samples_json,
                output_dir, error, fizgig_run_id, hf_backup_json, created_at
            ) VALUES (
                'tq_archive_404', 'col_c', 'a2r_v3', '', 'i2i',
                'moss_image', 'a2r_v3_v4', '', 'srv-fizgig-local', 'myhost',
                'RTX 4070', 16, 10, 0, 0, 1920, 0.0, '3e-5', 0.0, 0,
                'training', '[]', '{}', '[]',
                '/output_loras', '', 'run_v4', '{}', 1000
            )
            """
        )

    opened: list[str] = []

    class MissingClient:
        def open_download(self, remote_path: str):
            opened.append(remote_path)
            raise training_service.FizgigError("HTTP 404: not a checkpoint")

    class FakeHfApi:
        def __init__(self, token=None):
            pass

        def create_repo(self, *args, **kwargs):
            return None

        def get_paths_info(self, *args, **kwargs):
            return []

    import huggingface_hub

    monkeypatch.setattr(huggingface_hub, "HfApi", FakeHfApi)
    toasts: list[str] = []
    monkeypatch.setattr(
        event_bus,
        "publish",
        lambda evt, payload=None: toasts.append(str((payload or {}).get("message") or ""))
        if evt == "toast"
        else None,
    )
    training_service._reset_job_log_state("tq_archive_404")
    st = training_service._ensure_job_log_state("tq_archive_404")
    try:
        # No real [save] line yet: cur_epoch from a stale progress snapshot must
        # not synthesize epoch 1..N candidate paths.
        training_service._maybe_upload_colab_checkpoints_to_hf(
            "tq_archive_404",
            "srv-fizgig-local",
            MissingClient(),
            lora_name="a2r_v3_v4",
            cur_epoch=12,
            run={"output_dir": "/output_loras"},
        )
        deadline = time.time() + 0.5
        while time.time() < deadline:
            with training_service._DISPATCH_LOCK:
                inflight = [
                    item for item in training_service._COLAB_CKPT_UPLOAD_INFLIGHT
                    if item[0] == "tq_archive_404"
                ]
            if not inflight:
                break
            time.sleep(0.02)
        assert opened == []

        st["savedCheckpoints"] = ["/output_loras/a2r_v3_v4-000001.safetensors"]
        training_service._maybe_upload_colab_checkpoints_to_hf(
            "tq_archive_404",
            "srv-fizgig-local",
            MissingClient(),
            lora_name="a2r_v3_v4",
            cur_epoch=12,
            run={"output_dir": "/output_loras"},
        )
        deadline = time.time() + 1.0
        while time.time() < deadline:
            with training_service._DISPATCH_LOCK:
                inflight = [
                    item for item in training_service._COLAB_CKPT_UPLOAD_INFLIGHT
                    if item[0] == "tq_archive_404"
                ]
            if not inflight:
                break
            time.sleep(0.02)
        assert opened == ["/output_loras/a2r_v3_v4-000001.safetensors"]
        assert not any("自动备份 HF 失败" in msg for msg in toasts)
    finally:
        with training_service._DISPATCH_LOCK:
            for store in (
                training_service._COLAB_CKPT_UPLOAD_DONE,
                training_service._COLAB_CKPT_UPLOAD_INFLIGHT,
            ):
                for key in [item for item in store if item[0] == "tq_archive_404"]:
                    store.discard(key)


def test_local_fizgig_checkpoint_auto_archive_updates_training_card(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    import huggingface_hub
    from backend.services import training_service

    cfg_res = client.patch(
        "/api/training/hf-config",
        json={
            "enabled": True,
            "repo": "SurpassHR/{target}",
            "path": "{version}",
            "private": True,
            "token": "hf_local_checkpoint_token",
        },
    )
    assert cfg_res.status_code == 200
    with training_service.get_server_conn() as sconn:
        sconn.execute(
            """
            INSERT OR REPLACE INTO servers (
                id, kind, name, url, status, active, latency_ms, gpu,
                auto_stop_idle, token_set, config_json, created_at
            ) VALUES ('srv-fizgig-card', 'fizgig', 'myhost', 'http://127.0.0.1:18081',
                      'online', 0, 10, 'RTX 4070 SUPER', 0, 0,
                      '{"launcher_mode": "ssh"}', 1000)
            """
        )
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, target_lora, server_id, server_name, gpu, rank, epochs,
                current_epoch, step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json, samples_json,
                output_dir, error, fizgig_run_id, hf_backup_json, created_at
            ) VALUES (
                'tq_fizgig_card', 'col_m', 'merged_dataset', '', 'i2i',
                'moss_image', 'merged_dataset_v3', 'merged_dataset', 'srv-fizgig-card',
                'myhost', 'RTX 4070 SUPER', 16, 14,
                1, 80, 336, 0.1, '5e-5', 1.0, 0,
                'training', '[]', '{}', '[]',
                '/media/hr/Data/ai-models/Fizgig/output_loras', '', 'run_local', '{}', 1000
            )
            """
        )

    base = "/media/hr/Data/ai-models/Fizgig/output_loras/merged_dataset_v3"
    payload = b"local-checkpoint"
    uploads: list[str] = []

    class FakeResp:
        def __init__(self) -> None:
            self.status_code = 200
            self.headers = {"Content-Length": str(len(payload))}

        def raise_for_status(self) -> None:
            return None

        def iter_content(self, chunk_size: int = 1024):
            yield payload

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            return None

    class FakeClient:
        def open_download(self, _remote_path: str):
            return FakeResp()

    class FakeHfApi:
        def __init__(self, token=None):
            self.token = token

        def create_repo(self, repo, repo_type="model", private=True, exist_ok=True):
            return None

        def get_paths_info(self, repo, paths, repo_type="model"):
            return []

        def upload_file(self, path_or_fileobj, path_in_repo, repo_id, repo_type="model"):
            uploads.append(path_in_repo)

    monkeypatch.setattr(huggingface_hub, "HfApi", FakeHfApi)
    training_service._reset_job_log_state("tq_fizgig_card")
    st = training_service._ensure_job_log_state("tq_fizgig_card")
    st["savedCheckpoints"] = [f"{base}-000001.safetensors"]
    try:
        training_service._maybe_upload_colab_checkpoints_to_hf(
            "tq_fizgig_card",
            "srv-fizgig-card",
            FakeClient(),
            lora_name="merged_dataset_v3",
            cur_epoch=1,
            run={"output_dir": "/media/hr/Data/ai-models/Fizgig/output_loras"},
        )
        deadline = time.time() + 3.0
        row = None
        while time.time() < deadline:
            rows = client.get("/api/training/jobs").json()
            row = next((j for j in rows if j["id"] == "tq_fizgig_card"), None)
            if row and len((row.get("hfBackup") or {}).get("files") or []) == 1:
                break
            time.sleep(0.02)
        assert row is not None
        hf = row["hfBackup"]
        assert hf["state"] == "done"
        assert hf["executor"] == "fizgig-auto"
        assert hf["finalDownloadUrl"].endswith(
            "/v3/loras/merged_dataset_v3-000001.safetensors"
        )
        assert uploads == ["v3/loras/merged_dataset_v3-000001.safetensors"]
    finally:
        with training_service._DISPATCH_LOCK:
            for store in (
                training_service._COLAB_CKPT_UPLOAD_DONE,
                training_service._COLAB_CKPT_UPLOAD_INFLIGHT,
            ):
                for key in [item for item in store if item[0] == "tq_fizgig_card"]:
                    store.discard(key)


def test_colab_checkpoint_archive_keeps_running_full_upload_state(
    client: TestClient,
) -> None:
    from backend.services import training_service
    from backend.services.training_telemetry import _record_colab_checkpoint_hf_archive

    running_payload = {
        "state": "running",
        "executor": "fizgig-host",
        "repo": "SurpassHR/merged_dataset",
        "prefix": "v3",
        "done": 0,
        "total": 3,
        "files": [],
        "finalDownloadUrl": "",
        "error": "",
    }
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, target_lora, server_id, server_name, gpu, rank, epochs,
                current_epoch, step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json, samples_json,
                output_dir, error, fizgig_run_id, hf_backup_json, created_at
            ) VALUES (
                'tq_full_running', 'col_m', 'merged_dataset', '', 'i2i',
                'moss_image', 'merged_dataset_v3', 'merged_dataset', 'srv-colab-card',
                'Colab Fizgig', 'NVIDIA L4', 16, 14,
                14, 336, 336, 0.1, '1e-4', 1.0, 0,
                'completed', '[]', '{}', '[]',
                '/content/fizgig/output_loras', '', 'run_full', ?, 1000
            )
            """,
            (json.dumps(running_payload),),
        )

    _record_colab_checkpoint_hf_archive(
        "tq_full_running",
        repo="SurpassHR/merged_dataset",
        prefix="v3",
        filename="merged_dataset_v3-000006.safetensors",
        repo_path="v3/loras/merged_dataset_v3-000006.safetensors",
        size=42,
    )

    jobs = client.get("/api/training/jobs").json()
    found = next(j for j in jobs if j["id"] == "tq_full_running")
    hf = found["hfBackup"]
    assert hf["state"] == "running"
    assert hf["executor"] == "fizgig-host"
    assert hf["done"] == 0
    assert hf["total"] == 3
    assert hf["finalDownloadUrl"] == ""
    assert hf["files"][0]["name"] == "merged_dataset_v3-000006.safetensors"


def test_colab_auto_archive_ignores_checkpoints_from_previous_run(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new job must never upload the previous run's checkpoints to its prefix.

    Fizgig's console log is shared across runs, so a freshly dispatched job can
    briefly see the old run's [save] lines. The uploader must only consider
    checkpoints whose filename matches the current job's LoRA name.
    """
    from pathlib import Path
    from types import SimpleNamespace

    import huggingface_hub
    from backend.services import training_service

    cfg_res = client.patch(
        "/api/training/hf-config",
        json={
            "enabled": True,
            "repo": "SurpassHR/{target}",
            "path": "{version}",
            "private": True,
            "token": "hf_checkpoint_card_token",
        },
    )
    assert cfg_res.status_code == 200

    with training_service.get_server_conn() as sconn:
        sconn.execute(
            """
            INSERT OR REPLACE INTO servers (
                id, kind, name, url, status, active, latency_ms, gpu,
                auto_stop_idle, token_set, config_json, created_at
            ) VALUES ('srv-colab-stale', 'fizgig', 'Colab Fizgig', 'http://127.0.0.1:18097',
                      'online', 0, 10, 'NVIDIA L4', 1, 0,
                      '{"launcher_mode": "colab"}', 1000)
            """
        )
    with training_service.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, target_lora, server_id, server_name, gpu, rank, epochs,
                current_epoch, step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                phase, sample_prompts_json, sample_config_json, samples_json,
                output_dir, error, fizgig_run_id, hf_backup_json, created_at
            ) VALUES (
                'tq_colab_stale', 'col_m', 'merged_dataset', '', 'i2i',
                'moss_image', 'merged_dataset_v4', 'merged_dataset', 'srv-colab-stale',
                'Colab Fizgig', 'NVIDIA L4', 16, 14,
                0, 0, 1498, 0.0, '2e-4', 0.0, 0,
                'training', '[]', '{}', '[]',
                '/content/fizgig/output_loras', '', 'run_stale', '{}', 1000)
            """
        )

    stale = "/content/fizgig/output_loras/merged_dataset_v3-000001.safetensors"
    fresh = "/content/fizgig/output_loras/merged_dataset_v4-000001.safetensors"
    uploads: list[str] = []

    class FakeResp:
        def __init__(self, payload: bytes) -> None:
            self.status_code = 200
            self.headers = {"Content-Length": str(len(payload))}
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def iter_content(self, chunk_size: int = 1024):
            yield self._payload

        def close(self) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            self.close()

    class FakeClient:
        def open_download(self, remote_path: str):
            if remote_path == stale:
                return FakeResp(b"old-v3")
            return FakeResp(b"new-v4")

    class FakeHfApi:
        def __init__(self, token=None):
            self.token = token

        def create_repo(self, repo, repo_type="model", private=True, exist_ok=True):
            return None

        def get_paths_info(self, repo, paths, repo_type="model"):
            return []

        def upload_file(self, path_or_fileobj, path_in_repo, repo_id, repo_type="model"):
            uploads.append(path_in_repo)

    monkeypatch.setattr(huggingface_hub, "HfApi", FakeHfApi)
    training_service._reset_job_log_state("tq_colab_stale")
    st = training_service._ensure_job_log_state("tq_colab_stale")
    # Both the stale previous-run save and the current run's save are present.
    st["savedCheckpoints"] = [stale, fresh]

    try:
        training_service._maybe_upload_colab_checkpoints_to_hf(
            "tq_colab_stale",
            "srv-colab-stale",
            FakeClient(),
            lora_name="merged_dataset_v4",
            cur_epoch=1,
            run={"output_dir": "/content/fizgig/output_loras"},
        )
        deadline = time.time() + 3.0
        row = None
        while time.time() < deadline:
            jobs = client.get("/api/training/jobs").json()
            row = next((j for j in jobs if j["id"] == "tq_colab_stale"), None)
            if row and (row.get("hfBackup") or {}).get("files"):
                break
            time.sleep(0.02)
        assert row is not None
        files = (row.get("hfBackup") or {}).get("files") or []
        assert [f["name"] for f in files] == ["merged_dataset_v4-000001.safetensors"]
        assert uploads == ["v4/loras/merged_dataset_v4-000001.safetensors"]
        assert row["hfBackup"]["prefix"] == "v4"
    finally:
        with training_service._DISPATCH_LOCK:
            for store in (
                training_service._COLAB_CKPT_UPLOAD_DONE,
                training_service._COLAB_CKPT_UPLOAD_INFLIGHT,
            ):
                for key in [item for item in store if item[0] == "tq_colab_stale"]:
                    store.discard(key)


def test_incremental_log_pull_drops_stale_previous_run_lines(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new run's log must not inherit the previous run's [save] lines."""
    from backend.services import training_service

    class FakeClient:
        def log_lines(self, since: int = 0, wait: float = 1.0):
            return {
                "lines": [
                    {"line": 1, "text": "[save] /content/fizgig/output_loras/old-000001.safetensors"},
                    {"line": 2, "text": "steps: 10%| 10/100 [00:10<01:30, 1.0s/it, avr_loss=0.3]"},
                    {"line": 3, "text": "=== Fizgig run, 2026-12-21 23:53:33 ==="},
                    {"line": 4, "text": "[save] /content/fizgig/output_loras/new-000001.safetensors"},
                ],
                "next": 4,
            }

    training_service._reset_job_log_state("tq_stale_log")
    err = training_service._pull_job_logs_incremental("tq_stale_log", FakeClient(), wait=0.1)
    assert err == ""
    st = training_service._ensure_job_log_state("tq_stale_log")
    texts = [item["text"] for item in st["lines"]]
    assert texts[0].startswith("=== Fizgig run,")
    assert all("old-000001" not in t for t in texts)
    assert st["savedCheckpoints"] == ["/content/fizgig/output_loras/new-000001.safetensors"]


def test_resume_stream_holds_log_loss_until_next_epoch(client: TestClient) -> None:
    """A clean epoch-boundary resume also holds local avr_loss (no step rewind)."""
    from backend.services import training_service

    class ResumeClient:
        def log_lines(self, since: int = 0, wait: float = 1.0):
            return {
                "lines": [
                    {"line": 1, "text": "\x00clear\n"},
                    {"line": 2, "text": "=== Continuing demo_v1 from demo_v1-000009-state: to 12 epochs ===\n"},
                    {"line": 3, "text": "=== Fizgig run, 2026-12-21 23:10:00 ===\n"},
                    {"line": 4, "text": "step line 720/960 [00:00<?]INFO:epoch incremented: 0 -> 10\n"},
                    {"line": 5, "text": "steps: 76%| 728/960 [00:56<27:23, 7.0s/it, avr_loss=0.6397]"},
                ],
                "next": 5,
            }

    training_service._reset_job_log_state("tq_resume_hold")
    st = training_service._ensure_job_log_state("tq_resume_hold")
    st["lastEpoch"] = 9
    st["latestLogPoint"] = {"step": 720, "epoch": 9, "loss": 0.61}
    st["lossHistory"] = [{"step": 720, "epoch": 9, "loss": 0.61}]
    err = training_service._pull_job_logs_incremental(
        "tq_resume_hold", ResumeClient(), wait=0.1
    )
    assert err == ""
    assert st["logLossHoldEpoch"] == 10
    assert st["latestLogPoint"] == {"step": 728, "epoch": 10, "loss": 0.6397}
    assert [(p["step"], p["epoch"], p["loss"]) for p in st["lossHistory"]] == [
        (720, 9, 0.61)
    ]


def test_resume_rewind_updates_latest_step_and_trims_future_loss(client: TestClient) -> None:
    """Continuing from an earlier state rewinds step/loss and drops the abandoned epoch."""
    from backend.services import training_service

    training_service._reset_job_log_state("tq_rewind_log")
    st = training_service._ensure_job_log_state("tq_rewind_log")
    st["lastEpoch"] = 2
    st["latestLogPoint"] = {"step": 100, "epoch": 2, "loss": 0.45}
    st["lossHistory"] = [
        {"step": 70, "epoch": 1, "loss": 0.6},
        {"step": 90, "epoch": 2, "loss": 0.5},
        {"step": 100, "epoch": 2, "loss": 0.45},
    ]

    training_service._parse_loss_from_log_line(
        st,
        "steps: 90%| 90/100 [01:00<00:10, 1.0s/it, avr_loss=0.70]",
    )
    assert st["latestLogPoint"]["step"] == 90
    assert st["latestLogPoint"]["loss"] == 0.7
    assert [p["step"] for p in st["lossHistory"]] == [70]
    assert st["logLossHoldEpoch"] == 2

    training_service._parse_loss_from_log_line(
        st, "INFO:epoch incremented: 2 -> 3"
    )
    assert st["logLossHoldEpoch"] == 0
    training_service._parse_loss_from_log_line(
        st,
        "steps: 91%| 91/100 [01:10<00:09, 1.0s/it, avr_loss=0.48]",
    )
    assert st["latestLogPoint"]["step"] == 91
    assert [(p["step"], p["loss"]) for p in st["lossHistory"]] == [(70, 0.6), (91, 0.48)]


def test_sync_job_loss_replaces_process_local_avr_loss(client: TestClient) -> None:
    """Fizgig's persistent running average overrides a resumed process's avr_loss."""
    from backend.services import training_service

    class LossClient:
        def run_loss(self, run_id: str = "", *, live: bool = False):
            return {
                "points": [[1, 1, 0.8], [2, 1, 0.7], [3, 2, 0.6]],
                "running_avg": [[1, 0.8], [2, 0.75], [3, 0.7]],
            }

    training_service._reset_job_log_state("tq_loss_sync")
    st = training_service._ensure_job_log_state("tq_loss_sync")
    st["lossHistory"] = [
        {"step": 1, "epoch": 1, "loss": 0.8},
        {"step": 2, "epoch": 1, "loss": 0.65},
        {"step": 3, "epoch": 2, "loss": 0.55},
    ]
    st["latestLogPoint"] = {"step": 3, "epoch": 2, "loss": 0.55}
    changed = training_service._sync_job_loss_from_fizgig(
        "tq_loss_sync", LossClient(), run_id="run_resume"
    )
    assert changed is True
    assert [
        (p["step"], p["epoch"], p["loss"]) for p in st["lossHistory"]
    ] == [(1, 1, 0.8), (2, 1, 0.75), (3, 2, 0.7)]


def test_resume_log_pull_preserves_old_lines_and_loss_curve(
    client: TestClient,
) -> None:
    """Continue/Resume restarts Fizgig line numbers but keeps the job's history."""
    from backend.services import training_service

    class BeforeClient:
        def log_lines(self, since: int = 0, wait: float = 1.0):
            return {
                "lines": [
                    {"line": 1, "text": "\x00clear\n"},
                    {"line": 2, "text": "=== Fizgig run, 2026-12-21 23:00:00 ===\n"},
                    {"line": 3, "text": "[save] /output/old-000001.safetensors\n"},
                    {"line": 4, "text": "steps: 10%| 10/100 [00:10<01:30, 1.0s/it, avr_loss=0.5]"},
                ],
                "next": 4,
            }

    class AfterResumeClient:
        def log_lines(self, since: int = 0, wait: float = 1.0):
            return {
                "lines": [
                    {"line": 1, "text": "\x00clear\n"},
                    {"line": 2, "text": "=== Continuing demo_v1 from demo_v1-000001-state: to 12 epochs ===\n"},
                    {"line": 3, "text": "=== Fizgig run, 2026-12-21 23:10:00 ===\n"},
                    {"line": 4, "text": "steps: 50%| 50/100 [01:00<01:00, 1.2s/it, avr_loss=0.4]"},
                ],
                "next": 4,
            }

    training_service._reset_job_log_state("tq_resume_log")
    training_service._pull_job_logs_incremental("tq_resume_log", BeforeClient(), wait=0.1)
    before = training_service._ensure_job_log_state("tq_resume_log")
    assert [p["step"] for p in before["lossHistory"]] == [10]

    training_service._reset_job_log_stream_cursor("tq_resume_log")
    err = training_service._pull_job_logs_incremental("tq_resume_log", AfterResumeClient(), wait=0.1)
    assert err == ""
    st = training_service._ensure_job_log_state("tq_resume_log")
    texts = [item["text"] for item in st["lines"]]
    assert any("old-000001" in t for t in texts)
    assert any("=== Continuing demo_v1" in t for t in texts) is False
    assert any("50/100" in t for t in texts)
    line_nums = [int(item["line"]) for item in st["lines"]]
    assert len(line_nums) == len(set(line_nums))
    assert line_nums == sorted(line_nums)
    assert [(p["step"], p["loss"]) for p in st["lossHistory"]] == [(10, 0.5), (50, 0.4)]
    assert st["savedCheckpoints"] == ["/output/old-000001.safetensors"]


def test_paste_i2i_pairs_into_i2i_collection(client: TestClient) -> None:
    src = client.post(
        "/api/collections",
        json={"name": "Paste Source I2I", "datasetType": "i2i"},
    ).json()
    start_up = client.post(
        f"/api/pairing/{src['id']}/pool/upload",
        data={"side": "start"},
        files=[
            (
                "files",
                ("paste_start.png", _make_png_bytes(160, 120, (11, 22, 33)), "image/png"),
            )
        ],
    )
    assert start_up.status_code == 200
    start_id = start_up.json()["uploaded"][0]["id"]
    end_up = client.post(
        f"/api/pairing/{src['id']}/pool/upload",
        data={"side": "end"},
        files=[
            (
                "files",
                ("paste_end.png", _make_png_bytes(160, 120, (44, 55, 66)), "image/png"),
            )
        ],
    )
    assert end_up.status_code == 200
    end_id = end_up.json()["uploaded"][0]["id"]
    created = client.post(
        f"/api/pairing/{src['id']}/pairs",
        json={
            "startAssetId": start_id,
            "endAssetId": end_id,
            "instruction": "paste this pair",
        },
    )
    assert created.status_code == 200

    dst = client.post(
        "/api/collections",
        json={"name": "Paste Target I2I", "datasetType": "i2i"},
    ).json()
    pasted = client.post(
        f"/api/pairing/{dst['id']}/paste-pairs",
        json={
            "pairs": [
                {
                    "startAssetId": start_id,
                    "endAssetId": end_id,
                    "instruction": "paste this pair",
                }
            ]
        },
    )
    assert pasted.status_code == 200
    body = pasted.json()
    assert body["created"] == 1
    assert body["skipped"] == 0
    assert body["failures"] == []
    assert len(body["createdAssets"]) == 2
    assert len(body["pairRefs"]) == 1

    state = client.get(f"/api/pairing/{dst['id']}").json()
    assert state["counts"]["paired"] == 1
    assert state["pairs"][0]["instruction"] == "paste this pair"
    target_pair = state["pairs"][0]
    assert target_pair["startAsset"]["id"] != start_id
    assert target_pair["endAsset"]["id"] != end_id
    assert target_pair["startAsset"]["collectionId"] == dst["id"]
    assert target_pair["endAsset"]["collectionId"] == dst["id"]

    # Pasting the same pair again reuses the cloned assets and skips the duplicate pair.
    again = client.post(
        f"/api/pairing/{dst['id']}/paste-pairs",
        json={
            "pairs": [
                {
                    "startAssetId": start_id,
                    "endAssetId": end_id,
                    "instruction": "paste this pair",
                }
            ]
        },
    )
    assert again.status_code == 200
    again_body = again.json()
    assert again_body["created"] == 0
    assert again_body["skipped"] == 1
    assert again_body["createdAssets"] == []
    assert len(client.get(f"/api/pairing/{dst['id']}").json()["pairs"]) == 1

    normal = client.post(
        "/api/collections",
        json={"name": "Paste Target Normal", "datasetType": "normal"},
    ).json()
    rejected = client.post(
        f"/api/pairing/{normal['id']}/paste-pairs",
        json={
            "pairs": [
                {
                    "startAssetId": start_id,
                    "endAssetId": end_id,
                    "instruction": "paste this pair",
                }
            ]
        },
    )
    assert rejected.status_code == 400
    assert "I2I" in rejected.json()["detail"]


def test_i2i_rejects_single_asset_insertion(client: TestClient) -> None:
    normal = client.post(
        "/api/collections",
        json={"name": "Single Asset Source", "datasetType": "normal"},
    ).json()
    uploaded = client.post(
        "/api/assets/upload",
        data={"collectionId": normal["id"]},
        files=[
            (
                "files",
                ("single.png", _make_png_bytes(120, 120, (7, 8, 9)), "image/png"),
            )
        ],
    )
    assert uploaded.status_code == 200
    asset_id = uploaded.json()["assets"][0]["id"]

    i2i = client.post(
        "/api/collections",
        json={"name": "Pairing Only I2I", "datasetType": "i2i"},
    ).json()

    # Direct upload to an i2i collection is rejected.
    direct_upload = client.post(
        "/api/assets/upload",
        data={"collectionId": i2i["id"]},
        files=[
            (
                "files",
                ("direct.png", _make_png_bytes(120, 120, (1, 2, 3)), "image/png"),
            )
        ],
    )
    assert direct_upload.status_code == 400
    assert "I2I 数据集不允许直接放入单张图像" in direct_upload.json()["detail"]

    # Copying or moving a single asset into an i2i collection is rejected.
    copied = client.post(
        "/api/assets/copy",
        json={"assetIds": [asset_id], "collectionId": i2i["id"]},
    )
    assert copied.status_code == 400
    assert "I2I 数据集不允许直接放入单张图像" in copied.json()["detail"]

    moved = client.post(
        "/api/assets/move",
        json={"assetIds": [asset_id], "collectionId": i2i["id"]},
    )
    assert moved.status_code == 400
    assert "I2I 数据集不允许直接放入单张图像" in moved.json()["detail"]

    patched = client.patch(
        f"/api/assets/{asset_id}", json={"collectionId": i2i["id"]}
    )
    assert patched.status_code == 400
    assert "I2I 数据集不允许直接放入单张图像" in patched.json()["detail"]

    transferred = client.post(
        f"/api/collections/{normal['id']}/transfer",
        json={"targetCollectionId": i2i["id"], "mode": "copy"},
    )
    assert transferred.status_code == 400
    assert "I2I 数据集不允许直接放入单张图像" in transferred.json()["detail"]

    from_selection = client.post(
        "/api/collections/from-selection",
        json={
            "name": "Bad I2I From Selection",
            "datasetType": "i2i",
            "assetIds": [asset_id],
        },
    )
    assert from_selection.status_code == 400
    assert "I2I 数据集不允许直接放入单张图像" in from_selection.json()["detail"]

    # Pairing pool upload into the i2i collection is still allowed.
    pair_upload = client.post(
        f"/api/pairing/{i2i['id']}/pool/upload",
        data={"side": "start"},
        files=[
            (
                "files",
                ("pair_start.png", _make_png_bytes(120, 120, (9, 8, 7)), "image/png"),
            )
        ],
    )
    assert pair_upload.status_code == 200
