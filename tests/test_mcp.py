"""MCP server tests.

The MCP layer exists so an agent can drive this project, so the important
tests speak the real thing: a `python -m ldp.mcp_server` child process,
newline-delimited JSON-RPC over stdio, tools/list + tools/call. The Python
functions behind the tools are covered where they are cheap to reach
(workspace inventory, studio client, config/doc wiring).
"""

import hashlib
import json
import os
import re
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time

from pathlib import Path

import pytest
import requests
import uvicorn
from PIL import Image

from backend.db import init_db
from backend.main import app
from ldp.studio import StudioClient, StudioError
from ldp.mcp_server import _job_epoch_summary, _template_effective_epochs
from ldp.workspace import overview, overview_all, safe_name
from tests.test_filters import make_png

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- helpers

def free_port() -> int:
    """A loopback port nothing is listening on (for "studio is down" tests)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def write_collection(raw: Path, names, captions=None, tags=("1girl",)) -> Path:
    """A raw collection on disk: images + meta.jsonl (+ captions.json)."""
    raw.mkdir(parents=True, exist_ok=True)
    with (raw / "meta.jsonl").open("a") as fh:
        for i, name in enumerate(names):
            (raw / name).write_bytes(make_png(color=(i * 20 + 5, 40, 60)))
            fh.write(json.dumps({
                "post_id": f"danbooru:{name}", "file": name, "url": "",
                "tags": list(tags), "rating": "g", "md5": f"m_{name}",
                "width": 640, "height": 600, "source": "danbooru",
            }) + "\n")
    if captions is not None:
        (raw / "captions.json").write_text(json.dumps(
            {n: {"caption": captions.get(n, ""), "mode": "long", "model": "stub"}
             for n in names}, ensure_ascii=False))
    return raw


class StdioServer:
    """The real MCP server, driven the way an MCP client drives it."""

    def __init__(self, data_dir: Path, env=None, studio_url: str = "",
                 no_studio: bool = False):
        environ = {
            **os.environ,
            "PYTHONPATH": str(ROOT),
            "LDP_DATA_DIR": str(data_dir),
            "LDP_STUDIO_URL": studio_url or f"http://127.0.0.1:{free_port()}",
            "LDP_CAPTION_URL": f"http://127.0.0.1:{free_port()}/v1",
        }
        environ.update(env or {})
        argv = [sys.executable, "-m", "ldp.mcp_server"]
        if no_studio:
            argv.append("--no-studio")
        self.proc = subprocess.Popen(
            argv, cwd=ROOT, env=environ,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1)
        self._id = 0

    # -- transport -------------------------------------------------------
    def send(self, method, params=None, *, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if notify:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()
            return None
        self._id += 1
        msg["id"] = self._id
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        return self._id

    def _drain_stderr(self, wait: float = 2.0) -> str:
        """Whatever the server has written to stderr so far (never blocks).

        Read the raw fd: a TextIOWrapper .read() waits for EOF, and the server
        stays alive until we close it.
        """
        fd = self.proc.stderr.fileno()
        buf = b""
        deadline = time.time() + wait
        while time.time() < deadline and not buf:
            ready, _, _ = select.select([fd], [], [], 0.05)
            if ready:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                buf += chunk
        return buf.decode(errors="replace")

    def _read_line(self, timeout: float) -> str:
        deadline = time.time() + timeout
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise AssertionError(
                    f"MCP server silent for {timeout}s (rc={self.proc.poll()});"
                    f" stderr:\n{self._drain_stderr()}")
            ready, _, _ = select.select([self.proc.stdout], [], [], remaining)
            if not ready:
                continue
            line = self.proc.stdout.readline()
            if not line:
                raise AssertionError(
                    f"MCP server closed stdout (rc={self.proc.poll()});"
                    f" stderr:\n{self._drain_stderr()}")
            if not line.lstrip().startswith("{"):
                raise AssertionError(
                    "stdout 上出现了不是 JSON-RPC 帧的行（stdio 下 stdout 就是协议通道，"
                    f"引擎的 print 不能写这里）：{line.rstrip()!r}")
            return line

    def _response(self, want_id, timeout: float = 60.0) -> dict:
        while True:
            msg = json.loads(self._read_line(timeout))
            if msg.get("id") == want_id:
                return msg
            if msg.get("id") is None and "method" in msg:
                continue  # server notification/log

    def connect(self) -> dict:
        rid = self.send("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "0.0"}})
        result = self._response(rid)["result"]
        self.send("notifications/initialized", notify=True)
        return result

    def tools(self) -> list[dict]:
        rid = self.send("tools/list", {})
        return self._response(rid)["result"]["tools"]

    def names(self) -> list[str]:
        return sorted(t["name"] for t in self.tools())

    def call(self, name: str, arguments: dict | None = None, timeout: float = 60.0) -> dict:
        rid = self.send("tools/call", {"name": name, "arguments": arguments or {}})
        return self._response(rid, timeout)

    def call_ok(self, name: str, arguments: dict | None = None, timeout: float = 60.0):
        return payload(self.call(name, arguments, timeout))

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)


def payload(msg: dict) -> dict:
    """The JSON a tool returned, or an assertion that it did not error."""
    result = msg["result"]
    assert not result.get("isError"), result
    if result.get("structuredContent") is not None:
        return result["structuredContent"]
    return json.loads(result["content"][0]["text"])


def error_text(msg: dict) -> str:
    result = msg["result"]
    assert result.get("isError"), result
    return " ".join(block.get("text", "") for block in result.get("content", []))


class LiveStudio:
    """Real dev FastAPI backend running over loopback HTTP in tmp_path."""

    def __init__(self, tmp_path: Path):
        self.workspace_dir = tmp_path / "workspace"
        self.raw_data_dir = tmp_path / "data"
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.raw_data_dir.mkdir(parents=True, exist_ok=True)
        self._prev_workspace = os.environ.get("LATENT_FORGE_DATA_DIR")
        self._prev_import = os.environ.get("LATENT_FORGE_IMPORT_SOURCE_DIR")
        os.environ["LATENT_FORGE_DATA_DIR"] = str(self.workspace_dir)
        os.environ["LATENT_FORGE_IMPORT_SOURCE_DIR"] = str(self.raw_data_dir)
        init_db()

        port = free_port()
        self.url = f"http://127.0.0.1:{port}"
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        self.server = uvicorn.Server(config)
        self.server.install_signal_handlers = lambda: None
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()

        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                resp = requests.get(f"{self.url}/api/health", timeout=0.5)
                if resp.status_code == 200:
                    break
            except requests.RequestException:
                time.sleep(0.05)
        else:
            raise RuntimeError("LiveStudio failed to become healthy within 10s")

    def close(self):
        self.server.should_exit = True
        self.thread.join(timeout=5.0)
        if self._prev_workspace is None:
            os.environ.pop("LATENT_FORGE_DATA_DIR", None)
        else:
            os.environ["LATENT_FORGE_DATA_DIR"] = self._prev_workspace
        if self._prev_import is None:
            os.environ.pop("LATENT_FORGE_IMPORT_SOURCE_DIR", None)
        else:
            os.environ["LATENT_FORGE_IMPORT_SOURCE_DIR"] = self._prev_import


@pytest.fixture
def studio(tmp_path):
    live = LiveStudio(tmp_path)
    try:
        yield live
    finally:
        live.close()


@pytest.fixture
def server(tmp_path):
    srv = StdioServer(tmp_path / "data")
    try:
        yield srv
    finally:
        srv.close()


@pytest.fixture
def studio_server(studio):
    srv = StdioServer(studio.raw_data_dir, studio_url=studio.url)
    try:
        yield srv
    finally:
        srv.close()


@pytest.fixture
def privacy_studio(monkeypatch):
    """A live Studio whose privacy weights are fake, so detection needs no GPU/network.

    The fixture writes pinned-SHA bbox weights and a seg weight into a private
    model cache and patches the inference factory; the MCP child process reads the
    same cache through ``LATENT_FORGE_PRIVACY_MODEL_DIR``.
    """
    from backend.services import privacy_detection_service as service

    root = Path(tempfile.mkdtemp(prefix="lf-privacy-"))
    model_root = root / "privacy_models"
    specs: list[dict] = []
    for name, filename in (("vagina", "vagina-v2.6.pt"), ("penis", "penis.pt")):
        content = f"fake-{name}-model".encode()
        target = model_root / "bbox" / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        specs.append({
            "name": name, "label": name, "repo_id": service.BBOX_REPO_ID,
            "revision": service.BBOX_REVISION, "repo_path": f"bbox/{filename}",
            "filename": filename,
            "sha256": hashlib.sha256(content).hexdigest(), "size": len(content),
        })
    monkeypatch.setattr(service, "BBOX_MODEL_SPECS", tuple(specs))
    (model_root / "seg").mkdir(parents=True, exist_ok=True)
    (model_root / "seg" / "privacy-seg.pt").write_bytes(b"fake-seg-model")
    monkeypatch.setenv("LATENT_FORGE_PRIVACY_MODEL_DIR", str(model_root))
    monkeypatch.setenv("LATENT_FORGE_PRIVACY_AUTO_DOWNLOAD", "0")
    monkeypatch.setenv("LATENT_FORGE_PRIVACY_DEVICE", "cpu")
    monkeypatch.setattr(service, "create_backend", lambda: FakePrivacyBackend())
    live = LiveStudio(root)
    try:
        yield live, model_root
    finally:
        live.close()


@pytest.fixture
def privacy_server(privacy_studio):
    live, model_root = privacy_studio
    srv = StdioServer(
        live.raw_data_dir,
        studio_url=live.url,
        env={
            "LATENT_FORGE_PRIVACY_MODEL_DIR": str(model_root),
            "LATENT_FORGE_PRIVACY_DEVICE": "cpu",
        },
    )
    try:
        yield srv
    finally:
        srv.close()


# ------------------------------------------------------- workspace inventory

def test_overview_counts_every_stage_of_the_pipeline(tmp_path):
    data = tmp_path / "data"
    write_collection(data / "raw" / "demo", ["a.png", "b.png"],
                     captions={"a.png": "a teal girl", "b.png": ""})
    (data / "raw" / "demo" / "_norm").mkdir()
    (data / "raw" / "demo" / "_norm" / "a.png").write_bytes(make_png())
    (data / "raw" / "demo" / "_hr").mkdir()
    (data / "raw" / "demo" / "_hr" / "a.png").write_bytes(make_png())
    (data / "raw" / "demo" / "_rejected").mkdir()
    (data / "raw" / "demo" / "_rejected" / "c.png").write_bytes(make_png())
    write_collection(data / "raw" / "demo" / "nested", ["x.png"])  # must not count
    ds = data / "dataset" / "demo"
    ds.mkdir(parents=True)
    (ds / "0000.png").write_bytes(make_png())
    (ds / "0000.txt").write_text("miku, a teal girl\n")
    (ds / "dataset_info.json").write_text(json.dumps(
        {"images": 1, "trigger": "miku", "cfg": {"trigger": "miku", "preset": "sdxl"}}))

    card = overview(data, "demo")
    assert card["name"] == "demo"
    assert card["images"] == 2          # top level only
    assert card["captioned"] == 1
    assert card["rejected"] == 1
    assert card["normalized"] == 1
    assert card["upscaled"] == 1
    assert card["built"] == 1           # image + .txt pair
    assert card["trigger"] == "miku"
    assert card["preset"] == "sdxl"
    assert card["stage"] == "已组装"


def test_overview_reports_a_collection_awaiting_review(tmp_path):
    data = tmp_path / "data"
    raw = write_collection(data / "raw" / "miku", ["a.png"])
    (raw / "job.json").write_text(json.dumps(
        {"name": "miku", "status": "review", "stage": "review", "round": 1,
         "crop_done": False, "cfg": {"trigger": "miku", "preset": "sd15"}}))

    card = overview(data, "miku")
    assert card["stage"] == "待审核"
    assert card["job_status"] == "review"
    assert card["crop_done"] is False
    assert card["built"] == 0
    assert card["trigger"] == "miku"
    assert card["preset"] == "sd15"
    assert card["cover"] == "raw/miku/a.png"


def test_overview_all_lists_both_trees_once_each(tmp_path):
    data = tmp_path / "data"
    write_collection(data / "raw" / "miku", ["a.png"])
    write_collection(data / "raw" / "other", ["b.png"])
    (data / "dataset" / "miku").mkdir(parents=True)

    cards = {c["name"]: c for c in overview_all(data)}
    assert sorted(cards) == ["miku", "other"]
    assert cards["miku"]["dataset_dir"] is not None
    assert cards["other"]["dataset_dir"] is None


def test_safe_name_rejects_path_traversal():
    assert safe_name("miku_01") == "miku_01"
    assert safe_name("初音-2") == "初音-2"
    for bad in ("", "../etc/passwd", "a/b", "a\\b", ".", "x.png"):
        with pytest.raises(ValueError):
            safe_name(bad)


# ------------------------------------------------------------ studio client

def test_studio_client_reports_a_readable_error_when_nothing_listens():
    client = StudioClient(f"http://127.0.0.1:{free_port()}", timeout=1.0)
    ok, detail = client.reachable(timeout=1.0)
    assert ok is False
    assert "Studio" in detail and "uvicorn" in detail
    with pytest.raises(StudioError):
        client.health()


def test_studio_client_surfaces_the_servers_own_error_message(studio):
    client = StudioClient(studio.url, timeout=2.0)
    with pytest.raises(StudioError) as exc:
        client.patch_collection("col-does-not-exist", {"name": "nope"})
    assert "404" in str(exc.value) and "Collection not found" in str(exc.value)


def test_studio_client_talks_to_real_backend(studio):
    client = StudioClient(studio.url, timeout=2.0)
    health = client.health()
    assert health["ok"] is True and health["api"] == "v2"
    created = client.create_collection({"name": "miku", "datasetType": "t2i"})
    assert created["name"] == "miku"
    assert created["datasetType"] == "t2i"
    listed = client.list_collections()
    assert [c["id"] for c in listed] == [created["id"]]


# ---------------------------------------------------- MCP over stdio (real)

def test_handshake_and_offline_tools(server):
    info = server.connect()
    assert info["serverInfo"]["name"] == "latent-forge"
    names = server.names()
    assert {"ldp_list_datasets", "ldp_fetch", "ldp_caption", "ldp_normalize",
            "ldp_build", "ldp_pack", "ldp_upscale", "ldp_presets",
            "ldp_dataset_detail", "ldp_caption_status", "ldp_comfyui_status",
            "studio_status"} <= set(names)
    # the studio is not running in this fixture: its v2 tools stay hidden
    assert "studio_workspace_summary" not in names


def test_tools_are_self_describing_for_an_agent(server):
    """An agent picks tools from name + description + schema, so all three
    must be there and the schema must mark the real inputs as required."""
    server.connect()
    tools = {t["name"]: t for t in server.tools()}
    for name, spec in tools.items():
        assert spec["description"].strip(), f"{name} has no description"
        assert spec["inputSchema"]["type"] == "object"
    assert {"sources", "tags", "name"} <= set(
        tools["ldp_fetch"]["inputSchema"]["required"])
    assert tools["ldp_upscale"]["inputSchema"]["properties"]["plan_only"]["type"] == "boolean"


def test_list_datasets_reads_the_disk(tmp_path):
    data = tmp_path / "data"
    write_collection(data / "raw" / "miku", ["a.png", "b.png"])
    srv = StdioServer(data)
    try:
        srv.connect()
        result = srv.call_ok("ldp_list_datasets")
    finally:
        srv.close()
    assert result["data_dir"] == str(data)
    assert [c["name"] for c in result["datasets"]] == ["miku"]
    assert result["datasets"][0]["images"] == 2


def test_ldp_build_assembles_a_kohya_dataset(tmp_path):
    data = tmp_path / "data"
    write_collection(data / "raw" / "miku", ["a.png", "b.png"],
                     captions={"a.png": "a teal haired girl", "b.png": "a sword"})
    srv = StdioServer(data)
    try:
        srv.connect()
        result = srv.call_ok("ldp_build", {"name": "miku", "trigger": "miku"})
    finally:
        srv.close()

    ds = data / "dataset" / "miku"
    assert result["images"] == 2
    assert sorted(p.name for p in ds.glob("*.png")) == ["0000.png", "0001.png"]
    txt = (ds / "0000.txt").read_text().strip()
    assert txt.startswith("miku,") and "teal haired girl" in txt
    assert result["dataset_dir"] == str(ds)
    assert result["dataset"]["stage"] == "已组装"


def test_engine_progress_never_reaches_the_protocol_channel(tmp_path):
    """引擎各阶段（build/fetch/caption/upscale）都 print 进度。stdio 下 stdout 是
    协议通道，这些行必须全部走 stderr——否则真客户端会看到「不是 JSON 的帧」。"""
    data = tmp_path / "data"
    write_collection(data / "raw" / "miku", ["a.png"], captions={"a.png": "a girl"})
    srv = StdioServer(data)
    try:
        srv.connect()
        srv.call_ok("ldp_build", {"name": "miku", "trigger": "miku"})  # print [build] ...
        # 再走两轮请求，把可能残留的脏行顶出来（严格的 _read_line 会直接报错）
        srv.call_ok("ldp_list_datasets")
        srv.names()
        assert "build]" in srv._drain_stderr()  # 进度确实产生了，只是走了 stderr
    finally:
        srv.close()


def test_bad_dataset_name_is_refused_before_touching_the_disk(server):
    server.connect()
    msg = server.call("ldp_normalize", {"name": "../escape"})
    assert "非法数据集名" in error_text(msg)


def test_unknown_source_is_refused_with_the_valid_list(server):
    server.connect()
    msg = server.call("ldp_fetch", {"name": "miku", "tags": "miku",
                                    "sources": ["notasource"]})
    text = error_text(msg)
    assert "notasource" in text and "danbooru" in text


def test_ldp_caption_status_reports_the_builtin_service(caption_stub, tmp_path):
    """`ldp_caption_status` 要能回答「现在能不能打标、模型在哪、llama-server 有没有」。"""
    srv = StdioServer(tmp_path / "data", env={"LDP_CAPTION_URL": caption_stub.url})
    try:
        srv.connect()
        status = srv.call_ok("ldp_caption_status")
    finally:
        srv.close()
    assert status["reachable"] is True
    assert status["url"] == caption_stub.url
    assert status["model"] == "joycaption-stub"
    assert "models_dir" in status and "llama_server" in status


def test_ldp_caption_status_says_what_is_missing_instead_of_starting_a_model(server):
    server.connect()
    status = server.call_ok("ldp_caption_status")
    assert status["reachable"] is False
    assert status["model"] in (None, "")
    assert status["models_dir"]           # 模型目录解析顺序是内置规则，agent 该看得到
    assert status["running"] is False     # 只是报告状态，不起服务（起了会加载 6GB 模型）
    assert status["error"]


def test_ldp_caption_refuses_a_dead_explicit_endpoint_without_loading_a_model(tmp_path):
    """指了外部端点（LM Studio 之类）就不再自己拉起本地模型。"""
    data = tmp_path / "data"
    write_collection(data / "raw" / "miku", ["a.png"])
    srv = StdioServer(data)
    try:
        srv.connect()
        dead = f"http://127.0.0.1:{free_port()}/v1"
        msg = srv.call("ldp_caption", {"name": "miku", "base_url": dead})
    finally:
        srv.close()
    text = error_text(msg)
    assert dead in text and "LM Studio" in text


def test_ldp_caption_service_reports_and_stops(tmp_path):
    srv = StdioServer(tmp_path / "data")
    try:
        srv.connect()
        status = srv.call_ok("ldp_caption_service", {"action": "status"})
        assert status["running"] is False and status["started_by_us"] is False
        assert status["port"]  # 默认 8765，可用环境变量改
        stopped = srv.call_ok("ldp_caption_service", {"action": "stop"})
        assert stopped["stopped"] is False  # 没有由本会话启动的服务可停，幂等
    finally:
        srv.close()


def test_ldp_caption_service_rejects_an_unknown_action(server):
    server.connect()
    msg = server.call("ldp_caption_service", {"action": "restart"})
    assert "start" in error_text(msg) and "stop" in error_text(msg)


def test_ldp_upscale_plan_only_needs_no_comfyui(tmp_path):
    data = tmp_path / "data"
    write_collection(data / "raw" / "miku", ["a.png", "b.png"])
    srv = StdioServer(data)
    try:
        srv.connect()
        result = srv.call_ok("ldp_upscale", {"name": "miku", "plan_only": True})
    finally:
        srv.close()
    assert result["plan"]["total"] == 2
    assert not (data / "raw" / "miku" / "_hr").exists()


def test_ldp_import_include_txt_copies_captions(tmp_path):
    data = tmp_path / "data"
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.png").write_bytes(make_png())
    (source / "a.txt").write_text("edit a", encoding="utf-8")
    srv = StdioServer(data)
    try:
        srv.connect()
        result = srv.call_ok("ldp_import", {
            "name": "refs", "source_dir": str(source), "include_txt": True,
        })
    finally:
        srv.close()
    assert result["txt_files"] == 1
    assert (data / "raw" / "refs" / "a.txt").read_text(encoding="utf-8") == "edit a"


def test_ldp_import_schema_exposes_include_txt_default_false(server):
    server.connect()
    tools = {tool["name"]: tool for tool in server.tools()}
    include_txt = tools["ldp_import"]["inputSchema"]["properties"]["include_txt"]
    assert include_txt["type"] == "boolean"
    assert include_txt["default"] is False


def test_studio_tools_appear_when_the_api_answers(studio_server):
    studio_server.connect()
    names = set(studio_server.names())
    assert {
        "studio_status",
        "studio_workspace_summary",
        "studio_list_collections",
        "studio_create_collection",
        "studio_update_collection",
        "studio_delete_collection",
        "studio_transfer_collection",
        "studio_export_collection",
        "studio_list_assets",
        "studio_upload_assets",
        "studio_update_asset",
        "studio_move_assets",
        "studio_trash_assets",
        "studio_crop_asset",
        "studio_ops_upscale",
        "studio_ops_caption",
        "studio_ops_auto_crop",
        "studio_pairing_list",
        "studio_pairing_state",
        "studio_pairing_add_pool",
        "studio_pairing_remove_pool",
        "studio_pairing_create_pair",
        "studio_pairing_update_pair",
        "studio_pairing_delete_pair",
        "studio_i2i_caption_pairs",
        "studio_servers_list",
        "studio_server_create",
        "studio_server_update",
        "studio_server_test",
        "studio_server_select",
        "studio_server_power",
        "studio_server_delete",
        "studio_train_queue",
        "studio_train_job",
        "studio_train_save_template",
        "studio_train_enqueue",
        "studio_train_continue",
        "studio_train_resume",
        "studio_train_control",
        "studio_import_scan",
        "studio_import_execute",
    } <= names
    # Destructive whole-workspace reset and empty-trash remain browser-only.
    assert "studio_workspace_reset" not in names
    assert "studio_empty_trash" not in names


def test_studio_collections_assets_ops_and_export_flow(studio_server, studio, tmp_path):
    studio_server.connect()
    img1 = tmp_path / "one.png"
    img2 = tmp_path / "two.png"
    Image.new("RGB", (320, 180), (40, 80, 120)).save(img1)
    Image.new("RGB", (320, 180), (80, 120, 40)).save(img2)

    col = studio_server.call_ok("studio_create_collection", {
        "name": "mcp_t2i_set",
        "dataset_type": "t2i",
    })
    updated_col = studio_server.call_ok("studio_update_collection", {
        "collection_id": col["id"],
        "trigger_word": "miku_style",
        "scheme": "style",
        "caption_mode": "short",
    })
    assert updated_col["triggerWord"] == "miku_style"

    uploaded = studio_server.call_ok("studio_upload_assets", {
        "files": [str(img1), str(img2)],
        "collection_id": col["id"],
    })["assets"]
    assert len(uploaded) == 2

    patched = studio_server.call_ok("studio_update_asset", {
        "asset_id": uploaded[0]["id"],
        "caption": "side profile portrait",
        "favorite": True,
    })
    assert patched["caption"] == "side profile portrait"
    assert patched["favorite"] is True

    cropped = studio_server.call_ok("studio_crop_asset", {
        "asset_id": uploaded[0]["id"],
        "action": "crop",
        "x": 10.0,
        "y": 10.0,
        "w": 80.0,
        "h": 80.0,
    })
    assert cropped["dimensions"] != "320x180"
    restored = studio_server.call_ok("studio_crop_asset", {
        "asset_id": uploaded[0]["id"],
        "action": "restore",
    })
    assert restored["dimensions"] == "320x180"

    auto_cropped = studio_server.call_ok("studio_ops_auto_crop", {
        "collection_id": col["id"],
    })
    assert len(auto_cropped["updated"]) == 2

    upscaled = studio_server.call_ok("studio_ops_upscale", {
        "collection_id": col["id"],
        "scale": "2x",
        "allow_local_fallback": True,
    })
    assert len(upscaled["updated"]) == 2

    listed = studio_server.call_ok("studio_list_assets", {
        "collection_id": col["id"],
        "only_uncaptioned": True,
    })
    assert listed["total"] == 1

    col_copy = studio_server.call_ok("studio_create_collection", {
        "name": "mcp_t2i_copy",
        "dataset_type": "t2i",
    })
    transferred = studio_server.call_ok("studio_transfer_collection", {
        "source_collection_id": col["id"],
        "target_collection_id": col_copy["id"],
        "mode": "copy",
    })
    assert len(transferred["assets"]) == 2

    moved = studio_server.call_ok("studio_move_assets", {
        "asset_ids": [transferred["assets"][1]["id"]],
        "collection_id": None,
        "mode": "move",
    })
    assert moved["assets"][0]["collectionId"] is None

    trashed = studio_server.call_ok("studio_trash_assets", {
        "asset_ids": [transferred["assets"][0]["id"]],
        "restore": False,
    })
    assert trashed["assets"][0]["trashed"] is True
    untrashed = studio_server.call_ok("studio_trash_assets", {
        "asset_ids": [transferred["assets"][0]["id"]],
        "restore": True,
    })
    assert untrashed["assets"][0]["trashed"] is False

    exported = studio_server.call_ok("studio_export_collection", {
        "collection_id": col["id"],
        "prepend_trigger": True,
    })
    assert exported["layout"] == "flat"
    assert exported["itemCount"] == 2
    assert (studio.workspace_dir / "exports" / exported["filename"]).is_file()
    assert Path(exported["manifestPath"]).is_file()

    summary = studio_server.call_ok("studio_workspace_summary")
    assert any(c["id"] == col["id"] and c["assetCount"] == 2 for c in summary["collections"])

    cols = studio_server.call_ok("studio_list_collections", {"dataset_type": "t2i"})
    assert cols["count"] >= 2

    deleted = studio_server.call_ok("studio_delete_collection", {"collection_id": col_copy["id"]})
    assert col_copy["id"] in deleted["trashedIds"]


def test_studio_i2i_pairing_and_start_end_export_flow(studio_server, studio, tmp_path):
    studio_server.connect()
    start_img = tmp_path / "start_a.png"
    end_img = tmp_path / "end_a.png"
    Image.new("RGB", (600, 400), (20, 20, 20)).save(start_img)
    Image.new("RGB", (600, 400), (200, 120, 40)).save(end_img)

    i2i_col = studio_server.call_ok("studio_create_collection", {
        "name": "mcp_i2i_pairs",
        "dataset_type": "i2i",
    })
    studio_server.call_ok("studio_pairing_add_pool", {
        "collection_id": i2i_col["id"],
        "side": "start",
        "files": [str(start_img)],
    })
    end_res = studio_server.call_ok("studio_pairing_add_pool", {
        "collection_id": i2i_col["id"],
        "side": "end",
        "files": [str(end_img)],
    })
    start_id = end_res["state"]["startPool"][0]["id"]
    end_id = end_res["state"]["endPool"][0]["id"]

    paired_state = studio_server.call_ok("studio_pairing_create_pair", {
        "collection_id": i2i_col["id"],
        "start_asset_id": start_id,
        "end_asset_id": end_id,
        "instruction": "Convert monochrome sketch to warm cel style.",
    })
    assert len(paired_state["pairs"]) == 1
    pair_id = paired_state["pairs"][0]["id"]

    updated_state = studio_server.call_ok("studio_pairing_update_pair", {
        "collection_id": i2i_col["id"],
        "pair_id": pair_id,
        "instruction": "Turn monochrome lineart into vibrant cel shading.",
    })
    assert "vibrant cel shading" in updated_state["pairs"][0]["instruction"]

    listed = studio_server.call_ok("studio_pairing_list")
    assert any(p["collection"]["id"] == i2i_col["id"] and p["pairCount"] == 1 for p in listed["projects"])

    exported = studio_server.call_ok("studio_export_collection", {
        "collection_id": i2i_col["id"],
        "prepend_trigger": False,
    })
    assert exported["layout"] == "start-end"
    assert exported["itemCount"] == 1
    assert Path(exported["manifestPath"]).is_file()

    unpaired_state = studio_server.call_ok("studio_pairing_delete_pair", {
        "collection_id": i2i_col["id"],
        "pair_id": pair_id,
    })
    assert len(unpaired_state["pairs"]) == 0
    assert len(unpaired_state["startPool"]) == 1

    removed = studio_server.call_ok("studio_pairing_remove_pool", {
        "collection_id": i2i_col["id"],
        "side": "start",
        "asset_id": start_id,
    })
    assert len(removed["startPool"]) == 0

    state = studio_server.call_ok("studio_pairing_state", {"collection_id": i2i_col["id"]})
    assert len(state["endPool"]) == 1


def test_studio_i2i_caption_pairs_writes_agent_instructions(studio_server, studio, tmp_path):
    studio_server.connect()
    starts = []
    for i, color in enumerate([(30, 30, 30), (90, 60, 40)]):
        img = tmp_path / f"pair_start_{i}.png"
        Image.new("RGB", (600, 400), color).save(img)
        starts.append(img)
    end = tmp_path / "pair_end.png"
    Image.new("RGB", (600, 400), (220, 200, 180)).save(end)

    i2i_col = studio_server.call_ok("studio_create_collection", {
        "name": "mcp_i2i_caption",
        "dataset_type": "i2i",
    })
    studio_server.call_ok("studio_pairing_add_pool", {
        "collection_id": i2i_col["id"],
        "side": "start",
        "files": [str(p) for p in starts],
    })
    end_res = studio_server.call_ok("studio_pairing_add_pool", {
        "collection_id": i2i_col["id"],
        "side": "end",
        "files": [str(end)],
    })
    end_id = end_res["state"]["endPool"][0]["id"]
    pair_ids = []
    for start_img in starts:
        assets = studio_server.call_ok("studio_list_assets", {
            "collection_id": i2i_col["id"]})["assets"]
        start_id = next(a["id"] for a in assets if a["title"] == start_img.name)
        paired = studio_server.call_ok("studio_pairing_create_pair", {
            "collection_id": i2i_col["id"],
            "start_asset_id": start_id,
            "end_asset_id": end_id,
        })
        new_pair = next(p for p in paired["pairs"]
                        if p["startAsset"]["id"] == start_id)
        pair_ids.append(new_pair["id"])

    # dict form with one unknown pair id (skipped) plus a list form for the rest.
    result = studio_server.call_ok("studio_i2i_caption_pairs", {
        "collection_id": i2i_col["id"],
        "instructions": {
            pair_ids[0]: "Remove the mosaic over her pussy.",
            "pair_bogus": "Remove the bar over nothing.",
            pair_ids[1]: "Remove the black censor bars over his penis.",
        },
    })
    assert result["collectionId"] == i2i_col["id"]
    assert result["counts"] == {"updated": 2, "skipped": 1}
    assert [u["pairId"] for u in result["updated"]] == pair_ids
    assert result["skipped"] == [
        {"pairId": "pair_bogus", "reason": "unknown_pair"}]

    state = studio_server.call_ok("studio_pairing_state", {
        "collection_id": i2i_col["id"]})
    by_id = {p["id"]: p for p in state["pairs"]}
    assert by_id[pair_ids[0]]["instruction"] == "Remove the mosaic over her pussy."
    assert by_id[pair_ids[1]]["instruction"] == "Remove the black censor bars over his penis."

    # only_uncaptioned now skips both pairs; the list form rewrites pair 1 only.
    rerun = studio_server.call_ok("studio_i2i_caption_pairs", {
        "collection_id": i2i_col["id"],
        "instructions": [{"pairId": pair_ids[0], "instruction": "first"},
                         {"pairId": pair_ids[1], "instruction": "second"}],
        "only_uncaptioned": True,
    })
    assert rerun["counts"] == {"updated": 0, "skipped": 2}
    assert {s["reason"] for s in rerun["skipped"]} == {"already_captioned"}

    scoped = studio_server.call_ok("studio_i2i_caption_pairs", {
        "collection_id": i2i_col["id"],
        "instructions": {pair_ids[0]: "Remove the mosaic and restore the detail."},
        "pair_ids": [pair_ids[0]],
    })
    assert [u["pairId"] for u in scoped["updated"]] == [pair_ids[0]]
    state = studio_server.call_ok("studio_pairing_state", {
        "collection_id": i2i_col["id"]})
    by_id = {p["id"]: p for p in state["pairs"]}
    assert by_id[pair_ids[0]]["instruction"] == "Remove the mosaic and restore the detail."
    assert by_id[pair_ids[1]]["instruction"] == "Remove the black censor bars over his penis."

    # empty instructions and non-i2i collections are rejected outright.
    empty = studio_server.call("studio_i2i_caption_pairs", {
        "collection_id": i2i_col["id"], "instructions": {pair_ids[0]: "   "}})
    assert empty["result"]["isError"] is True
    t2i_col = studio_server.call_ok("studio_create_collection", {
        "name": "mcp_i2i_caption_t2i", "dataset_type": "t2i"})
    wrong = studio_server.call("studio_i2i_caption_pairs", {
        "collection_id": t2i_col["id"],
        "instructions": {pair_ids[0]: "Remove the mosaic."}})
    assert wrong["result"]["isError"] is True
    assert "不是 i2i" in error_text(wrong)


class FakePrivacyBackend:
    """Deterministic stand-in for Ultralytics: one seg detection per image."""

    def resolve_device(self, requested: str | None) -> str:
        return "cpu"

    def load(self, path: Path, *, kind: str, device: str, label: str = ""):
        from backend.services import privacy_detection_service as service
        return service.LoadedModel(
            kind=kind, path=path, version=f"fake-{kind}:{path.name}",
            device=device, label=label,
        )

    def predict(self, loaded, image, *, confidence: float):
        from backend.services import privacy_detection_service as service
        width, height = image.size
        return [service.RawDetection(
            label="face", confidence=0.91,
            bbox=(0.1 * width, 0.2 * height, 0.4 * width, 0.6 * height),
            mask=[(0.1 * width, 0.2 * height), (0.4 * width, 0.2 * height),
                  (0.4 * width, 0.6 * height), (0.1 * width, 0.6 * height)],
        )]


def test_studio_privacy_detection_flow(privacy_server, tmp_path):
    """MCP 隐私检测闭环：模型状态 → 异步检测 → 轮询到完成 → 保存标注数据集。"""
    privacy_server.connect()
    models = privacy_server.call_ok("studio_privacy_models")
    assert models["models"], "没有列出任何隐私检测模型"

    image = tmp_path / "privacy_source.png"
    Image.new("RGB", (320, 180), (40, 80, 120)).save(image)
    col = privacy_server.call_ok("studio_create_collection", {
        "name": "mcp_privacy_set",
        "dataset_type": "t2i",
    })
    asset = privacy_server.call_ok("studio_upload_assets", {
        "files": [str(image)],
        "collection_id": col["id"],
    })["assets"][0]

    # 没有指定任何来源时必须给出可读错误，而不是把空批次交给后端。
    refused = privacy_server.call("studio_privacy_detect", {})
    assert refused["result"]["isError"] is True
    assert "asset_ids" in error_text(refused)

    job = privacy_server.call_ok("studio_privacy_detect", {
        "collection_id": col["id"],
        "confidence": 0.4,
    })
    job_id = job["job"]["id"]
    assert job["job"]["status"] in {"queued", "running"}

    finished = None
    for _ in range(200):
        status = privacy_server.call_ok("studio_privacy_job_status", {
            "job_id": job_id,
        })["job"]["job"]
        if status["status"] in {"completed", "partial", "failed", "canceled",
                                "interrupted"}:
            finished = status
            break
        time.sleep(0.05)
    assert finished is not None, "检测任务没有在超时内结束"
    assert finished["status"] == "completed", finished.get("error")
    assert finished["processed"] == 1
    assert len(finished["results"]) == 1
    detection = finished["results"][0]["detections"][0]
    assert detection["label"] == "face"

    listed = privacy_server.call_ok("studio_privacy_list_jobs", {"limit": 5})
    assert job_id in [row["id"] for row in listed["jobs"]]

    saved = privacy_server.call_ok("studio_privacy_save_annotations", {
        "asset_id": asset["id"],
        "collection_id": col["id"],
        "name": "mcp_privacy_annotations",
        "job_id": job_id,
        "annotations": [{
            "label": "face",
            "geometry": {"kind": "bbox", "x": 0.1, "y": 0.2,
                         "width": 0.3, "height": 0.4},
            "confidence": 0.9,
        }],
    })
    assert saved["addedAnnotations"] == 1
    assert saved["totalAnnotations"] == 1
    assert saved["dataset"]["annotations"][0]["geometry"] == {
        "kind": "bbox", "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4,
    }


def test_studio_mask_desk_flow(studio_server, tmp_path):
    """MCP 遮一下闭环：列集合 → 打开素材 → 加区域并看预览 → 导回为新集合 → 幂等 → 关闭。"""
    studio_server.connect()
    names = studio_server.names()
    assert {
        "studio_mask_desk_collections",
        "studio_mask_desk_open_asset",
        "studio_mask_desk_apply_masks",
        "studio_mask_desk_preview",
        "studio_mask_desk_export_workspace",
        "studio_mask_desk_close",
    } <= set(names)

    image_path = tmp_path / "mask_source.png"
    image = Image.new("RGB", (240, 160))
    pixels = image.load()
    for y in range(160):
        for x in range(240):
            pixels[x, y] = ((x * 2) % 256, (y * 3) % 256, ((x + y) * 2) % 256)
    image.save(image_path)

    col = studio_server.call_ok("studio_create_collection", {"name": "mcp_mask_set"})
    asset = studio_server.call_ok(
        "studio_upload_assets",
        {"files": [str(image_path)], "collection_id": col["id"]},
    )["assets"][0]

    listed = studio_server.call_ok("studio_mask_desk_collections")
    assert any(row["id"] == col["id"] and row["imageCount"] == 1
               for row in listed["collections"])

    opened = studio_server.call_ok("studio_mask_desk_open_asset", {
        "asset_id": asset["id"],
        "max_dimension": 160,
    })
    session_id = opened["sessionId"]
    assert "previewBase64" not in opened
    assert opened["original"]["width"] == 240
    assert opened["original"]["height"] == 160
    assert opened["preview"]["width"] == 160
    assert opened["preview"]["height"] == 107

    applied = studio_server.call_ok("studio_mask_desk_apply_masks", {
        "session_id": session_id,
        "regions": [
            {"mode": "mosaic", "shape": "rect", "x": 8, "y": 8,
             "width": 30, "height": 24, "pixelSize": 10},
            {"mode": "bar", "shape": "rect", "x": 50, "y": 10,
             "width": 48, "height": 12, "color": "#123456"},
            {"mode": "heart", "x": 100, "y": 30, "width": 36, "height": 36,
             "color": "#ff0000"},
        ],
    })
    assert len(applied["addedMasks"]) == 3
    assert len(applied["addedMaskIds"]) == 3
    assert applied["maskCount"] == 3
    assert "previewBase64" not in applied

    preview_resp = studio_server.call("studio_mask_desk_preview", {
        "session_id": session_id,
        "inline": True,
    })
    preview_result = preview_resp["result"]
    assert not preview_result.get("isError"), preview_result
    content_types = [block.get("type") for block in preview_result["content"]]
    assert "image" in content_types
    preview_payload = payload(preview_resp)
    assert preview_payload["maskCount"] == 3
    assert "previewBase64" not in preview_payload

    exported = studio_server.call_ok("studio_mask_desk_export_workspace", {
        "session_id": session_id,
        "collection_name": "mcp_masked_set",
        "dataset_type": "t2i",
        "format": "png",
        "operation_id": "mcp-mask-op-1",
    })
    assert exported["complete"] is True
    assert exported["createdCollection"] is True
    assert exported["collection"]["datasetType"] == "t2i"
    assert exported["collectionPath"] == "根 / mcp_masked_set"
    assert len(exported["uploaded"]) == 1
    uploaded = exported["uploaded"][0]
    assert uploaded["filename"] == "mask_source-masked.png"
    assert uploaded["assetId"] != asset["id"]
    assert not exported["failed"]

    retried = studio_server.call_ok("studio_mask_desk_export_workspace", {
        "session_id": session_id,
        "collection_name": "mcp_masked_set",
        "dataset_type": "t2i",
        "format": "png",
        "operation_id": "mcp-mask-op-1",
    })
    assert retried["alreadyCompleted"] is True
    assert retried["collection"]["id"] == exported["collection"]["id"]
    assert retried["uploaded"][0]["assetId"] == uploaded["assetId"]

    single = studio_server.call_ok("studio_mask_desk_export_workspace", {
        "session_id": session_id,
        "target_collection_id": col["id"],
        "format": "jpeg",
        "operation_id": "mcp-mask-single-1",
    })
    assert single["complete"] is True
    assert single["reusedExistingCollection"] is True
    assert single["collection"]["id"] == col["id"]
    assert single["uploaded"][0]["filename"] == "mask_source-masked.jpg"

    local_out = tmp_path / "mcp_local_masked.png"
    file_export = studio_server.call_ok("studio_mask_desk_export_image", {
        "session_id": session_id,
        "output_path": str(local_out),
        "format": "png",
    })
    assert file_export["width"] == 240 and file_export["height"] == 160
    assert local_out.exists()

    closed = studio_server.call_ok("studio_mask_desk_close", {
        "session_id": session_id,
    })
    assert closed["closed"] is True
    missing = studio_server.call("studio_mask_desk_preview", {
        "session_id": session_id,
    })
    assert missing["result"]["isError"] is True


def test_studio_servers_and_modal_spend_gate(studio_server, tmp_path):
    studio_server.connect()
    listed = studio_server.call_ok("studio_servers_list", {"include_gpu_catalog": True})
    assert listed["count"] >= 4
    assert listed["gpuCatalog"]

    modal_srv = next(s for s in listed["servers"] if s["kind"] == "modal" and s["status"] == "offline")
    refused = studio_server.call("studio_server_power", {"server_id": modal_srv["id"]})
    assert refused["result"]["isError"] is True
    assert "confirm_spend=true" in error_text(refused)

    # Configure a local fake modal project + CLI so real ModalRuntime invokes `MODAL_GPU=L4 modal deploy`
    proj = tmp_path / "fake_modal_fizgig"
    proj.mkdir(parents=True)
    (proj / "app.py").write_text("# stub modal app\n", encoding="utf-8")
    gpu_log = tmp_path / "modal_invocations.log"
    fake_cli = tmp_path / "modal"
    fake_cli.write_text(
        f"#!/bin/sh\n"
        f"echo \"$1|$MODAL_GPU\" >> \"{gpu_log}\"\n"
        f"echo \"https://demo--modal-fizgig.modal.run\"\n"
        f"exit 0\n",
        encoding="utf-8",
    )
    fake_cli.chmod(0o755)

    studio_server.call_ok("studio_server_update", {
        "server_id": modal_srv["id"],
        "gpu": "L4 (24GB)",
        "token": "wk-test.ws-mcp",
        "config": {
            "project_dir": str(proj),
            "cli_path": str(fake_cli),
            "app_name": "modal-fizgig",
            "auto_proxy_token": False,
        },
    })

    woke = studio_server.call_ok("studio_server_power", {
        "server_id": modal_srv["id"],
        "confirm_spend": True,
    })
    assert woke["status"] in ("starting", "online")

    deadline = time.time() + 5.0
    recorded = ""
    while time.time() < deadline:
        if gpu_log.is_file():
            recorded = gpu_log.read_text(encoding="utf-8")
            if "deploy|L4" in recorded:
                break
        time.sleep(0.05)
    assert "deploy|L4" in recorded

    stopped = studio_server.call_ok("studio_server_power", {
        "server_id": modal_srv["id"],
        "confirm_spend": True,
    })
    assert stopped["status"] in ("stopping", "offline")

    created = studio_server.call_ok("studio_server_create", {
        "kind": "fizgig",
        "name": "mcp_test_fizgig",
        "url": f"http://127.0.0.1:{free_port()}",
        "token": "secret-token-value",
        "activate": False,
    })
    assert created["tokenSet"] is True
    assert "secret-token-value" not in json.dumps(created)

    patched = studio_server.call_ok("studio_server_update", {
        "server_id": created["id"],
        "name": "mcp_test_fizgig_v2",
        "clear_token": True,
    })
    assert patched["name"] == "mcp_test_fizgig_v2"
    assert patched["tokenSet"] is False

    tested = studio_server.call_ok("studio_server_test", {"server_id": created["id"]})
    assert tested["status"] == "offline"

    selected = studio_server.call_ok("studio_server_select", {"server_id": created["id"]})
    assert any(s["id"] == created["id"] and s["active"] for s in selected["servers"])

    after_del = studio_server.call_ok("studio_server_delete", {"server_id": created["id"]})
    assert all(s["id"] != created["id"] for s in after_del["servers"])


def test_training_job_epoch_summary_prefers_actual_epochs():
    stopped = {
        "phase": "stopped",
        "epochs": 24,
        "currentEpoch": 15,
        "loraFilename": "decensor_doujin_v2_r16_e14.safetensors",
    }
    summary = _job_epoch_summary(stopped)
    assert summary["configuredEpochs"] == 24
    assert summary["actualEpochs"] == 14
    assert summary["currentEpoch"] == 15
    assert summary["completed"] is False
    assert "14" in summary["warning"] and "24" in summary["warning"]
    assert _template_effective_epochs(summary, None) == 14
    assert _template_effective_epochs(summary, 24) == 24

    done = {
        "phase": "completed",
        "epochs": 27,
        "currentEpoch": 27,
        "loraFilename": "decensor_doujin_v1_r16_e27.safetensors",
    }
    done_summary = _job_epoch_summary(done)
    assert done_summary["actualEpochs"] == 27
    assert done_summary["completed"] is True
    assert done_summary["warning"] == ""
    assert _template_effective_epochs(done_summary, None) == 27

    no_filename = {
        "phase": "stopped",
        "epochs": 24,
        "currentEpoch": 15,
        "loraFilename": None,
    }
    assert _job_epoch_summary(no_filename)["actualEpochs"] == 14


def test_studio_training_queue_flow(studio_server, tmp_path):
    studio_server.connect()
    img = tmp_path / "train_sample.png"
    Image.new("RGB", (256, 256), (90, 60, 140)).save(img)
    col = studio_server.call_ok("studio_create_collection", {
        "name": "mcp_train_set",
        "dataset_type": "t2i",
    })
    studio_server.call_ok("studio_upload_assets", {
        "files": [str(img)],
        "collection_id": col["id"],
    })

    servers = studio_server.call_ok("studio_servers_list", {"kind": "fizgig"})["servers"]
    offline_fizgig = next(s for s in servers if s["status"] == "offline")

    job = studio_server.call_ok("studio_train_enqueue", {
        "dataset_id": col["id"],
        "server_id": offline_fizgig["id"],
        "rank": 16,
        "epochs": 6,
        "sample_prompts": ["studio portrait"],
    })
    assert job["phase"] == "queued"

    queue = studio_server.call_ok("studio_train_queue")
    assert any(j["id"] == job["id"] for j in queue["jobs"])

    cont = studio_server.call_ok("studio_train_continue", {
        "job_id": job["id"],
        "extra_epochs": 4,
    })
    assert cont["epochs"] == 10

    stopped = studio_server.call_ok("studio_train_control", {
        "job_id": job["id"],
        "action": "stop",
    })
    assert stopped["phase"] == "stopped"

    resumed = studio_server.call_ok("studio_train_resume", {"job_id": job["id"]})
    assert resumed["phase"] == "training"
    assert resumed["epochs"] == 10

    retried = studio_server.call_ok("studio_train_control", {
        "job_id": job["id"],
        "action": "retry",
    })
    assert retried["step"] == 0

    deleted = studio_server.call_ok("studio_train_control", {
        "job_id": job["id"],
        "action": "delete",
    })
    assert deleted == {"deleted": job["id"]}


def test_studio_training_job_detail_and_template_clone(studio_server, tmp_path):
    studio_server.connect()
    img = tmp_path / "clone_sample.png"
    Image.new("RGB", (256, 256), (30, 120, 90)).save(img)
    col = studio_server.call_ok("studio_create_collection", {
        "name": "mcp_clone_set",
        "dataset_type": "t2i",
    })
    studio_server.call_ok("studio_upload_assets", {
        "files": [str(img)],
        "collection_id": col["id"],
    })
    servers = studio_server.call_ok("studio_servers_list", {"kind": "fizgig"})["servers"]
    offline = next(s for s in servers if s["status"] == "offline")
    tmpl = studio_server.call_ok("studio_train_enqueue", {
        "dataset_id": col["id"],
        "server_id": offline["id"],
        "family": "krea2",
        "lora_name": "mcp_clone_v1",
        "target_lora": "mcp_clone",
        "rank": 32,
        "epochs": 9,
        "megapixels": "0.5",
        "preset": "custom-preset",
        "overrides": {"LEARNING_RATE": 0.0001},
        "sample_prompts": ["p1"],
        "sample_every_n_epochs": 0,
        "sample_max_outputs": 3,
        "shutdown_after_train": False,
    })
    assert tmpl["loraName"] == "mcp_clone_v1"
    assert tmpl["targetLora"] == "mcp_clone"
    assert tmpl["family"] == "krea2"
    assert tmpl["rank"] == 32 and tmpl["epochs"] == 9

    detail = studio_server.call_ok("studio_train_job", {
        "dataset_name": "mcp_clone_set",
    })
    job = detail["job"]
    assert detail["job"]["id"] == tmpl["id"]
    assert detail["job"]["sampleConfig"]["preset"] == "custom-preset"
    assert detail["job"]["sampleConfig"]["overrides"]["LEARNING_RATE"] == 0.0001

    saved_template = studio_server.call_ok("studio_train_save_template", {
        "job_id": tmpl["id"],
        "name": "MCP 复刻模板",
        "description": "从训练队列任务保存",
    })
    assert saved_template["name"] == "MCP 复刻模板"
    assert saved_template["family"] == "krea2"
    assert saved_template["trainMode"] == "t2i"
    assert saved_template["rank"] == 32 and saved_template["epochs"] == 9
    assert saved_template["megapixels"] == "0.5"
    assert saved_template["loraBase"] == "mcp_clone"
    assert saved_template["loraVersion"] == "v1"
    assert saved_template["preset"] == "custom-preset"
    assert saved_template["overrides"]["LEARNING_RATE"] == 0.0001
    assert saved_template["sampleMaxOutputs"] == 3

    latest_template = studio_server.call_ok("studio_train_save_template", {})
    assert latest_template["name"].startswith("mcp_clone_v1")
    assert latest_template["overrides"]["LEARNING_RATE"] == 0.0001


    img2 = tmp_path / "clone_sample2.png"
    Image.new("RGB", (256, 256), (200, 80, 40)).save(img2)
    col2 = studio_server.call_ok("studio_create_collection", {
        "name": "mcp_clone_target",
        "dataset_type": "t2i",
    })
    studio_server.call_ok("studio_upload_assets", {
        "files": [str(img2)],
        "collection_id": col2["id"],
    })
    cloned = studio_server.call_ok("studio_train_enqueue", {
        "dataset_id": col2["id"],
        "template_job_id": tmpl["id"],
        "sample_enabled": False,
    })
    assert cloned["datasetName"] == "mcp_clone_target"
    assert cloned["loraName"] == "mcp_clone_target_v1"
    assert cloned["targetLora"] == "mcp_clone_target"
    assert cloned["rank"] == 32 and cloned["epochs"] == 9
    assert cloned["family"] == "krea2"
    assert cloned["serverId"] == offline["id"]
    sc = cloned["sampleConfig"]
    assert sc["megapixels"] == "0.5"
    assert sc["preset"] == "custom-preset"
    assert sc["everyNEpochs"] == 0
    assert sc["sampleAtFirst"] is False
    assert sc["overrides"]["LEARNING_RATE"] == 0.0001
    assert sc["overrides"]["SAMPLE_ENABLED"] is False
    assert sc["overrides"]["SAMPLE_EVERY_N_EPOCHS"] == 0
    assert sc["overrides"]["SAMPLE_AT_FIRST"] is False


def test_studio_import_bridge_from_offline_ldp_collection(studio_server, studio):
    studio_server.connect()
    write_collection(
        studio.raw_data_dir / "raw" / "offline_demo",
        ["01.png", "02.png"],
        captions={"01.png": "teal hair", "02.png": "concert stage"},
    )
    scanned = studio_server.call_ok("studio_import_scan")
    assert any(f["kind"] == "raw" and f["name"] == "offline_demo" for f in scanned["folders"])

    imported = studio_server.call_ok("studio_import_execute", {
        "sources": [{"kind": "raw", "name": "offline_demo"}],
    })
    assert imported["collectionsCreated"] == 1
    assert imported["assetsImported"] == 2
    assert "workspace" not in imported
    assert imported["workspaceAssetCount"] >= 2

    cols = studio_server.call_ok("studio_list_collections")["collections"]
    col = next(c for c in cols if c["name"] == "offline_demo")
    assets = studio_server.call_ok("studio_list_assets", {"collection_id": col["id"]})
    assert assets["total"] == 2


def test_studio_status_explains_how_to_get_the_job_tools(server):
    server.connect()
    status = server.call_ok("studio_status")
    assert status["reachable"] is False
    assert status["tools_registered"] is False
    assert "uvicorn" in status["hint"]


def test_no_studio_skips_the_probe_entirely(tmp_path):
    """`--no-studio` 是「我知道没有 web 服务」，不该还在启动时去连一下、
    再往 stderr 吐一屏连接失败。"""
    srv = StdioServer(tmp_path / "data", no_studio=True)
    try:
        srv.connect()
        names = srv.names()
        assert "ldp_fetch" in names and "studio_workspace_summary" not in names
        stderr = srv._drain_stderr()
        assert "只注册" in stderr and "未探测" in stderr
        assert "Connect" not in stderr and "Connection" not in stderr
        status = srv.call_ok("studio_status")
        assert status["reachable"] is False
        assert status["tools_registered"] is False
    finally:
        srv.close()


# ------------------------------------------------- config + docs wiring

def test_mcp_json_launches_this_module_with_the_project_venv():
    cfg = json.loads((ROOT / ".mcp.json").read_text())
    entry = cfg["mcpServers"]["latent-forge"]
    assert entry["args"] == ["-m", "ldp.mcp_server"]
    assert entry["command"].endswith("python")
    assert (ROOT / "ldp" / "mcp_server.py").is_file()
    # the configured interpreter must be the one that has the SDK installed
    interpreter = ROOT / entry["command"].lstrip("./")
    if interpreter.exists():
        probe = subprocess.run([str(interpreter), "-c", "import mcp"],
                               capture_output=True, text=True)
        assert probe.returncode == 0, probe.stderr


def test_docs_and_config_only_name_real_tools(studio_server):
    studio_server.connect()
    registered = set(studio_server.names())
    text = (ROOT / "docs" / "mcp.md").read_text()
    documented = set(re.findall(r"\b((?:ldp|studio)_[a-z0-9_]+)\b", text))
    assert documented, "docs/mcp.md documents no tools"
    assert documented <= registered, f"documented but not registered: {documented - registered}"
    # every tool the server exposes is documented somewhere in the reference
    assert registered <= documented, f"registered but undocumented: {registered - documented}"


# ------------------------------------------------ local video route (frames)
def test_frame_route_tools_are_registered(server):
    server.connect()
    names = set(server.names())
    assert {"ldp_frames", "ldp_import", "ldp_label",
            "ldp_contact_sheet", "ldp_curate", "ldp_reject",
            "ldp_restore"} <= names


def test_reject_and_restore_are_single_step_mcp_calls(tmp_path, server):
    server.connect()
    data = tmp_path / "data"
    write_collection(data / "raw" / "demo", ["a.jpg", "b.jpg", "c.jpg"])
    rejected = server.call_ok("ldp_reject", {"name": "demo", "files": ["b.jpg"]})
    assert rejected["moved"] == ["b.jpg"]
    assert not (data / "raw" / "demo" / "b.jpg").exists()
    assert (data / "raw" / "demo" / "_rejected" / "b.jpg").is_file()

    restored = server.call_ok("ldp_restore", {"name": "demo", "files": ["b.jpg"]})
    assert restored["restored"] == ["b.jpg"]
    assert (data / "raw" / "demo" / "b.jpg").is_file()
    assert not (data / "raw" / "demo" / "_rejected" / "b.jpg").exists()


def test_label_curate_and_sheet_round_trip(tmp_path, server):
    server.connect()
    data = tmp_path / "data"
    write_collection(data / "raw" / "demo", [f"a{i}.jpg" for i in range(6)])
    labels = {f"a{i}.jpg": {"framing": "full_body", "angle": "front",
                            "background": "scene", "verdict": "keep"}
              for i in range(6)}
    labelled = server.call_ok("ldp_label", {"name": "demo", "labels": labels})
    assert labelled["labeled"] == 6
    assert labelled["coverage"]["framing"]["full_body"] == 6

    curated = server.call_ok("ldp_curate", {
        "name": "demo", "target": 2, "min_short_edge": 500, "dry_run": True})
    assert len(curated["selected"]) == 2
    assert curated["quotas"]["framing"]["upper_body"] >= 1

    sheet = server.call_ok("ldp_contact_sheet", {"name": "demo", "per_page": 12})
    assert sheet["total"] == 6 and len(sheet["files"]) == 6
    assert sheet["url"].endswith(".html")


def test_contact_sheet_can_inline_the_rendered_image(tmp_path, server):
    """A vision-capable agent can receive the sheet itself, not just its path."""
    server.connect()
    write_collection(tmp_path / "data" / "raw" / "demo", ["a.jpg", "b.jpg"])
    msg = server.call("ldp_contact_sheet", {
        "name": "demo", "per_page": 12, "inline": True,
    })
    result = msg["result"]
    assert not result.get("isError"), result
    blocks = result.get("content", [])
    images = [block for block in blocks if block.get("type") == "image"]
    assert len(images) == 1
    assert images[0]["mimeType"] == "image/jpeg"
    texts = [block for block in blocks if block.get("type") == "text"]
    assert texts
    payload = json.loads(texts[0]["text"])
    assert payload["total"] == 2
    assert payload["files"] == ["a.jpg", "b.jpg"]


def test_curate_refuses_a_missing_collection(server):
    server.connect()
    msg = server.call("ldp_curate", {"name": "nope"})
    assert "没有采集目录" in error_text(msg)


def test_ldp_crop_removes_a_subtitle_band_and_can_undo_it(tmp_path, server):
    server.connect()
    data = tmp_path / "data"
    write_collection(data / "raw" / "demo", ["a.jpg"])
    args = {"name": "demo", "files": ["a.jpg"], "bottom": 0.11}

    preview = server.call_ok("ldp_crop", {**args, "dry_run": True})["crops"][0]
    assert preview["size"][1] < preview["from_size"][1]
    assert preview["size"][0] == preview["from_size"][0]   # width untouched

    entry = server.call_ok("ldp_crop", args)["crops"][0]
    assert entry["size"] == preview["size"]
    assert entry["orig_size"] == preview["from_size"]

    back = server.call_ok("ldp_crop", {"name": "demo", "files": ["a.jpg"],
                                       "restore": True})["restored"][0]
    assert back["size"] == preview["from_size"]


def test_ldp_crop_refuses_an_empty_file_list(tmp_path, server):
    server.connect()
    write_collection(tmp_path / "data" / "raw" / "demo", ["a.jpg"])
    msg = server.call("ldp_crop", {"name": "demo", "files": [], "bottom": 0.11})
    assert "files 不能为空" in error_text(msg)


def _write_sized_png(raw: Path, name: str, width: int, height: int) -> None:
    Image.new("RGB", (width, height), (20, 40, 80)).save(raw / name)


def _image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as im:
        return im.width, im.height


def test_ldp_crop_auto_matches_each_file_and_restores_cleanly(tmp_path, server):
    from ldp.crop import read_journal

    server.connect()
    raw = tmp_path / "data" / "raw" / "demo"
    write_collection(raw, ["wide.png", "wide2.png", "square.png", "tall.png",
                           "tall2.png", "ultra.png", "skyscraper.png"])
    _write_sized_png(raw, "wide.png", 1800, 1000)
    _write_sized_png(raw, "wide2.png", 2000, 1000)
    _write_sized_png(raw, "square.png", 1024, 1024)
    _write_sized_png(raw, "tall.png", 1080, 1920)
    _write_sized_png(raw, "tall2.png", 1000, 2000)
    _write_sized_png(raw, "ultra.png", 800, 100)
    _write_sized_png(raw, "skyscraper.png", 100, 800)
    files = ["wide.png", "wide2.png", "square.png", "tall.png", "tall2.png",
             "ultra.png", "skyscraper.png"]
    args = {"name": "demo", "files": files, "aspect": "auto"}

    preview = server.call_ok("ldp_crop", {**args, "dry_run": True})["crops"]
    by_file = {entry["file"]: entry for entry in preview}
    assert by_file["wide.png"]["from_size"] == [1800, 1000]
    assert by_file["wide.png"]["matched_aspect"] == "16:9"
    assert by_file["wide.png"]["size"] == [1778, 1000]
    assert by_file["wide.png"]["box"] == [11, 0, 1789, 1000]
    assert by_file["wide.png"]["ratio"] == pytest.approx(16 / 9)
    assert by_file["wide2.png"]["matched_aspect"] == "2:1"
    assert by_file["wide2.png"]["size"] == [2000, 1000]
    assert by_file["wide2.png"]["box"] == [0, 0, 2000, 1000]
    assert by_file["wide2.png"]["ratio"] == pytest.approx(2)
    assert by_file["square.png"]["matched_aspect"] == "1:1"
    assert by_file["square.png"]["size"] == [1024, 1024]
    assert by_file["tall.png"]["matched_aspect"] == "9:16"
    assert by_file["tall.png"]["size"] == [1080, 1920]
    assert by_file["tall2.png"]["matched_aspect"] == "1:2"
    assert by_file["tall2.png"]["size"] == [1000, 2000]
    assert by_file["tall2.png"]["box"] == [0, 0, 1000, 2000]
    assert by_file["tall2.png"]["ratio"] == pytest.approx(1 / 2)
    assert by_file["ultra.png"]["matched_aspect"] == "8:1"
    assert by_file["ultra.png"]["size"] == [800, 100]
    assert by_file["skyscraper.png"]["matched_aspect"] == "1:8"
    assert by_file["skyscraper.png"]["size"] == [100, 800]
    assert not (raw / "_original").exists()
    assert not (raw / "crops.json").exists()
    assert _image_size(raw / "wide.png") == (1800, 1000)

    for sub in ("_norm", "_hr"):
        (raw / sub).mkdir()
        (raw / sub / "wide.png").write_bytes(b"stale")

    crops = server.call_ok("ldp_crop", args)["crops"]
    cropped = {entry["file"]: entry for entry in crops}
    assert cropped["wide.png"]["size"] == [1778, 1000]
    assert cropped["wide.png"]["aspect"] == "auto"
    assert cropped["wide.png"]["matched_aspect"] == "16:9"
    assert cropped["wide.png"]["ratio"] == pytest.approx(16 / 9)
    assert _image_size(raw / "wide.png") == (1778, 1000)
    assert _image_size(raw / "_original" / "wide.png") == (1800, 1000)
    assert cropped["wide2.png"]["aspect"] == "auto"
    assert cropped["wide2.png"]["matched_aspect"] == "2:1"
    assert cropped["wide2.png"]["ratio"] == pytest.approx(2)
    assert cropped["tall2.png"]["matched_aspect"] == "1:2"
    assert cropped["tall2.png"]["ratio"] == pytest.approx(1 / 2)
    assert _image_size(raw / "tall.png") == (1080, 1920)
    journal = read_journal(raw)
    assert journal["wide.png"]["matched_aspect"] == "16:9"
    assert journal["wide.png"]["ratio"] == pytest.approx(16 / 9)
    assert journal["wide2.png"]["matched_aspect"] == "2:1"
    assert journal["tall2.png"]["matched_aspect"] == "1:2"
    assert not (raw / "_norm" / "wide.png").exists()
    assert not (raw / "_hr" / "wide.png").exists()

    back = server.call_ok("ldp_crop", {
        "name": "demo", "files": ["wide.png"], "restore": True,
    })["restored"][0]
    assert back["size"] == [1800, 1000]
    assert _image_size(raw / "wide.png") == (1800, 1000)
    assert "wide.png" not in read_journal(raw)


def test_ldp_crop_supports_an_explicit_aspect_and_keeps_box_compatible(tmp_path, server):
    from ldp.crop import read_journal

    server.connect()
    raw = tmp_path / "data" / "raw" / "demo"
    write_collection(raw, ["a.png", "b.png"])
    _write_sized_png(raw, "a.png", 1600, 900)
    _write_sized_png(raw, "b.png", 640, 600)

    entry = server.call_ok("ldp_crop", {
        "name": "demo", "files": ["a.png"], "aspect": "4:3",
    })["crops"][0]
    assert entry["aspect"] == "4:3"
    assert entry["matched_aspect"] == "4:3"
    assert entry["size"] == [1200, 900]
    assert entry["box"] == [200, 0, 1400, 900]
    assert _image_size(raw / "a.png") == (1200, 900)
    assert read_journal(raw)["a.png"]["matched_aspect"] == "4:3"

    boxed = server.call_ok("ldp_crop", {
        "name": "demo", "files": ["b.png"], "box": [0.25, 0.0, 0.5, 1.0],
    })["crops"][0]
    assert boxed["size"] == [320, 600]
    assert _image_size(raw / "b.png") == (320, 600)


def test_ldp_crop_centers_and_journals_two_to_one_and_one_to_two(tmp_path, server):
    from ldp.crop import read_journal

    server.connect()
    raw = tmp_path / "data" / "raw" / "demo"
    write_collection(raw, ["wide.png", "tall.png"])
    _write_sized_png(raw, "wide.png", 1600, 900)
    _write_sized_png(raw, "tall.png", 900, 1600)

    wide = server.call_ok("ldp_crop", {
        "name": "demo", "files": ["wide.png"], "aspect": "2:1",
    })["crops"][0]
    assert wide["aspect"] == "2:1"
    assert wide["matched_aspect"] == "2:1"
    assert wide["ratio"] == pytest.approx(2)
    assert wide["size"] == [1600, 800]
    assert wide["box"] == [0, 50, 1600, 850]
    assert _image_size(raw / "wide.png") == (1600, 800)

    tall = server.call_ok("ldp_crop", {
        "name": "demo", "files": ["tall.png"], "aspect": "1:2",
    })["crops"][0]
    assert tall["aspect"] == "1:2"
    assert tall["matched_aspect"] == "1:2"
    assert tall["ratio"] == pytest.approx(1 / 2)
    assert tall["size"] == [800, 1600]
    assert tall["box"] == [50, 0, 850, 1600]
    assert _image_size(raw / "tall.png") == (800, 1600)

    journal = read_journal(raw)
    assert journal["wide.png"]["matched_aspect"] == "2:1"
    assert journal["wide.png"]["ratio"] == pytest.approx(2)
    assert journal["wide.png"]["box"] == [0, 50, 1600, 850]
    assert journal["tall.png"]["matched_aspect"] == "1:2"
    assert journal["tall.png"]["ratio"] == pytest.approx(1 / 2)
    assert journal["tall.png"]["box"] == [50, 0, 850, 1600]


def test_ldp_crop_rejects_aspect_conflicts_invalid_ratios_and_tiny_results(tmp_path, server):
    server.connect()
    raw = tmp_path / "data" / "raw" / "demo"
    write_collection(raw, ["good.png", "tiny.png"])
    _write_sized_png(raw, "good.png", 800, 100)
    _write_sized_png(raw, "tiny.png", 20, 20)

    for extra, message in (
        ({"box": [0.0, 0.0, 0.5, 1.0]}, "aspect 与 box"),
        ({"bottom": 0.11}, "aspect 与 bottom"),
    ):
        msg = server.call("ldp_crop", {
            "name": "demo", "files": ["good.png"], "aspect": "auto", **extra,
        })
        assert message in error_text(msg)

    msg = server.call("ldp_crop", {
        "name": "demo", "files": ["good.png"], "aspect": "7:3",
    })
    assert "未知裁剪比例" in error_text(msg)

    # All plans are validated before the first file is touched.
    msg = server.call("ldp_crop", {
        "name": "demo", "files": ["good.png", "tiny.png"], "aspect": "8:1",
    })
    assert "短边至少 8 像素" in error_text(msg)
    assert _image_size(raw / "good.png") == (800, 100)
    assert _image_size(raw / "tiny.png") == (20, 20)
    assert not (raw / "_original").exists()
    assert not (raw / "crops.json").exists()


def test_ldp_import_dataset_turns_a_pair_folder_into_a_dataset(tmp_path, server):
    server.connect()
    src = tmp_path / "anime2real_v2_start"
    src.mkdir()
    (src / "01.jpg").write_bytes(make_png())
    (src / "01.txt").write_text("a2r, a girl standing in a field")
    (src / "02.jpg").write_bytes(make_png())
    (src / "02.txt").write_text("")  # present but empty: uncaptioned

    out = server.call_ok("ldp_import_dataset", {
        "name": "a2r", "source_dir": str(src), "trigger": "a2r"})
    assert out["imported"] == 2 and out["captioned"] == 1
    data = tmp_path / "data"
    assert (data / "raw" / "a2r" / "01.jpg").is_file()
    # the trigger is stored once and re-composed on build: the .txt is unchanged
    assert (data / "dataset" / "a2r" / "0000.txt").read_text().strip() \
        == "a2r, a girl standing in a field"
    assert (data / "dataset" / "a2r" / "0001.txt").read_text().strip() == "a2r"

    detail = server.call_ok("ldp_dataset_detail", {"name": "a2r"})
    assert detail["built"] == 2 and detail["captioned"] == 1


def test_ldp_import_dataset_refuses_an_existing_name(tmp_path, server):
    server.connect()
    src = tmp_path / "start"
    src.mkdir()
    (src / "a.jpg").write_bytes(make_png())
    (src / "a.txt").write_text("x")
    assert server.call_ok("ldp_import_dataset",
                          {"name": "a2r", "source_dir": str(src)})["imported"] == 1
    msg = server.call("ldp_import_dataset", {"name": "a2r", "source_dir": str(src)})
    assert "已存在" in error_text(msg)
