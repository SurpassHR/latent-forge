"""HF backup: upload, verify by size, and only then let Fizgig delete the run."""

import json

from pathlib import Path
from types import SimpleNamespace

from ldp import hf_backup


class FakeResponse:
    def __init__(self, payload: bytes):
        self.payload = payload
        self.closed = False

    def raise_for_status(self):
        return None

    def iter_content(self, size):
        yield self.payload

    def close(self):
        self.closed = True


class FakeClient:
    def __init__(self, folder="/out"):
        self.folder = folder
        self.deleted = []

    def outputs(self):
        return {"runs": [{
            "name": "demo_1", "folder": self.folder,
            "files": [
                {"name": "demo_1.safetensors", "path": f"{self.folder}/demo_1.safetensors",
                 "size": 4, "kind": "lora"},
                {"name": "demo_1-000001.safetensors",
                 "path": f"{self.folder}/demo_1-000001.safetensors", "size": 4, "kind": "lora"},
            ],
        }]}

    def samples(self, folder, run):
        return {"items": [{"name": "demo_1_e0.png", "path": f"{folder}/demo_1_e0.png"}]}

    def open_download(self, path):
        return FakeResponse(b"ABCD")

    def media(self, path):
        return FakeResponse(b"ABCD")

    def delete_run(self, run_id):
        self.deleted.append(run_id)
        return {"ok": True}


class FakeApi:
    def __init__(self, drop=None):
        self.uploaded = []
        self.drop = drop or set()
        self.created = []

    def create_repo(self, repo_id, *, repo_type, private, exist_ok):
        self.created.append((repo_id, private))

    def upload_file(self, *, path_or_fileobj, path_in_repo, repo_id, repo_type):
        data = Path(path_or_fileobj).read_bytes()
        self.uploaded.append({"name": path_in_repo, "size": len(data), "repo": repo_id})

    def get_paths_info(self, repo_id, paths, repo_type):
        by_name = {item["name"]: item for item in self.uploaded}
        return [SimpleNamespace(path=name, size=by_name[name]["size"])
                for name in paths if name not in self.drop]


def cfg(**patch):
    base = {"repo": "me/loras", "path": "{dataset}/{lora}",
            "include": {"loras": True, "samples": True},
            "delete_after_upload": False, **patch}
    return base


def test_collect_takes_loras_and_samples():
    files = hf_backup.collect(FakeClient(), "demo_1", cfg())
    kinds = [f["kind"] for f in files]
    assert kinds == ["lora", "lora", "sample"]
    assert files[-1]["path"].endswith("/sample/demo_1_e0.png")


def test_upload_puts_files_under_dataset_and_lora():
    api = FakeApi()
    result = hf_backup.upload_run(FakeClient(), "demo_1", cfg(), dataset="example_dataset",
                                  api=api)

    assert result["ok"] is True
    assert result["files"] == 3
    assert result["deleted"] is False
    names = [item["name"] for item in api.uploaded]
    assert names[0] == "example_dataset/demo_1/loras/demo_1.safetensors"
    assert names[-1] == "example_dataset/demo_1/samples/demo_1_e0.png"


def test_repo_name_can_follow_the_run():
    api = FakeApi()
    result = hf_backup.upload_run(FakeClient(), "demo_1",
                                  cfg(repo="me/{lora}", private=True), api=api)

    assert result["repo"] == "me/demo_1"
    assert api.created == [("me/demo_1", True)]
    assert all(item["repo"] == "me/demo_1" for item in api.uploaded)


def test_one_repo_per_lora_when_the_template_uses_target():
    api = FakeApi()
    result = hf_backup.upload_run(FakeClient(), "demo_1",
                                  cfg(repo="me/{target}"), dataset="example_dataset",
                                  target="demo", api=api)

    assert result["repo"] == "me/demo"          # not me/demo_1: one repo per LoRA
    assert api.created == [("me/demo", True)]
    assert api.uploaded[0]["name"] == "example_dataset/demo_1/loras/demo_1.safetensors"


def test_repo_and_prefix_accept_target_lora_and_dataset():
    repo, prefix = hf_backup.repo_and_prefix(
        {"repo": "me/{target}", "path": "{dataset}/{target}/{lora}"},
        dataset="ds", lora="run_3", target="style")
    assert (repo, prefix) == ("me/style", "ds/style/run_3")


def test_a_file_that_did_not_land_blocks_the_delete():
    api = FakeApi(drop={"example_dataset/demo_1/samples/demo_1_e0.png"})
    client = FakeClient()
    result = hf_backup.upload_run(client, "demo_1", cfg(delete_after_upload=True),
                                  dataset="example_dataset", history_id="h1", api=api)

    assert result["ok"] is False
    assert result["missing"] == ["example_dataset/demo_1/samples/demo_1_e0.png"]
    assert client.deleted == []


def test_delete_runs_only_after_verification():
    api = FakeApi()
    client = FakeClient()
    result = hf_backup.upload_run(client, "demo_1", cfg(delete_after_upload=True),
                                  dataset="example_dataset", history_id="h1", api=api)

    assert result["ok"] is True
    assert result["deleted"] is True
    assert client.deleted == ["h1"]


def test_config_defaults_and_patch_round_trip(tmp_path):
    initial = hf_backup.load(tmp_path)
    assert initial["enabled"] is False
    assert initial["include"] == {"loras": True, "samples": True, "states": False}

    saved = hf_backup.save(tmp_path, {"repo": "me/x", "include": {"samples": False}})
    assert saved["repo"] == "me/x"
    assert saved["include"]["samples"] is False
    assert json.loads((tmp_path / "hf_backup.json").read_text())["repo"] == "me/x"


def test_download_command_carries_the_local_token(monkeypatch):
    from fastapi.testclient import TestClient

    import server as server_mod

    monkeypatch.setattr(hf_backup, "token", lambda: "hf_test")
    client = TestClient(server_mod.app)

    response = client.get("/api/hf/download-command", params={
        "repo": "me/repo", "path": "ds/run/loras/run.safetensors"})

    assert response.status_code == 200
    body = response.json()
    assert body["file"] == "run.safetensors"
    assert "Authorization: Bearer hf_test" in body["command"]
    assert body["url"] == ("https://huggingface.co/me/repo/resolve/main/"
                           "ds/run/loras/run.safetensors")


def test_download_command_rejects_bad_paths(monkeypatch):
    from fastapi.testclient import TestClient

    import server as server_mod

    monkeypatch.setattr(hf_backup, "token", lambda: "hf_test")
    client = TestClient(server_mod.app)

    assert client.get("/api/hf/download-command", params={
        "repo": "me/repo", "path": "../etc/passwd"}).status_code == 400
    assert client.get("/api/hf/download-command", params={
        "repo": "no-slash", "path": "a/b.safetensors"}).status_code == 400


def test_download_command_supports_wget_and_aria2c(monkeypatch):
    from fastapi.testclient import TestClient

    import server as server_mod

    monkeypatch.setattr(hf_backup, "token", lambda: "hf_test")
    client = TestClient(server_mod.app)
    params = {"repo": "me/repo", "path": "ds/run/loras/run.safetensors"}

    wget = client.get("/api/hf/download-command", params={**params, "tool": "wget"})
    assert wget.status_code == 200
    body = wget.json()
    assert body["tool"] == "wget"
    assert body["command"].startswith("wget -c ")
    assert "Authorization: Bearer hf_test" in body["command"]

    aria = client.get("/api/hf/download-command", params={**params, "tool": "aria2c"})
    assert aria.status_code == 200
    body = aria.json()
    assert body["tool"] == "aria2c"
    assert body["command"].startswith("aria2c -c ")
    assert "Authorization: Bearer hf_test" in body["command"]

    bad = client.get("/api/hf/download-command", params={**params, "tool": "ftp"})
    assert bad.status_code == 400
