"""MCP server tests.

The MCP layer exists so an agent can drive this project, so the important
tests speak the real thing: a `python -m ldp.mcp_server` child process,
newline-delimited JSON-RPC over stdio, tools/list + tools/call. The Python
functions behind the tools are covered where they are cheap to reach
(workspace inventory, studio client, config/doc wiring).
"""

import json
import os
import re
import select
import socket
import subprocess
import sys
import threading
import time

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

from ldp.studio import StudioClient, StudioError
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


class StubStudio:
    """A stand-in for the studio API: records every call, answers canned JSON."""

    def __init__(self):
        self.calls: list[dict] = []
        self.override = None  # set to (method, path, body) -> (json, status)
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep pytest output clean
                pass

            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = None
                if length:
                    body = json.loads(self.rfile.read(length))
                stub.calls.append({"method": self.command, "path": self.path, "body": body})
                answer = stub.override or stub.response
                data = answer(self.command, self.path, body)
                status = 200
                if isinstance(data, tuple):
                    data, status = data
                raw = json.dumps(data, ensure_ascii=False).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = _handle
            do_POST = _handle
            do_DELETE = _handle
            do_PATCH = _handle

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def response(self, method: str, path: str, body):
        if path.startswith("/api/version"):
            return {"version": "9.9.9"}
        if path.startswith("/api/server"):
            return {"caption": "ready"}
        if path == "/api/workflows" and method == "GET":
            return []
        if path == "/api/jobs" and method == "POST":
            return {"job_id": "job123"}
        if path.startswith("/api/jobs"):
            return {"id": "job123", "status": "review", "stage": "review",
                    "progress": 0.3, "events": [], "next": 0}
        if "/stages/" in path:
            return {"ok": True, "stage": path.rsplit("/", 1)[-1], "job_id": "job9"}
        if path.startswith("/api/datasets"):
            return {"name": "demo", "images": 3, "items": []}
        return {"ok": True}

    def paths(self) -> list[str]:
        return [c["path"] for c in self.calls]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def studio():
    stub = StubStudio()
    try:
        yield stub
    finally:
        stub.close()


@pytest.fixture
def server(tmp_path):
    srv = StdioServer(tmp_path / "data")
    try:
        yield srv
    finally:
        srv.close()


@pytest.fixture
def studio_server(tmp_path, studio):
    srv = StdioServer(tmp_path / "data", studio_url=studio.url)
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
        client.version()


def test_studio_client_surfaces_the_servers_own_error_message():
    stub = StubStudio()
    stub.override = lambda method, path, body: ({"error": "该数据集有进行中的任务"}, 400)
    try:
        client = StudioClient(stub.url, timeout=2.0)
        with pytest.raises(StudioError) as exc:
            client.dataset("demo")
        assert "该数据集有进行中的任务" in str(exc.value)
    finally:
        stub.close()


def test_studio_client_posts_json_and_returns_the_body(studio):
    client = StudioClient(studio.url, timeout=2.0)
    assert client.version() == {"version": "9.9.9"}
    assert client.create_job({"name": "miku"}) == {"job_id": "job123"}
    call = studio.calls[-1]
    assert call["method"] == "POST" and call["path"] == "/api/jobs"
    assert call["body"] == {"name": "miku"}


# ---------------------------------------------------- MCP over stdio (real)

def test_handshake_and_offline_tools(server):
    info = server.connect()
    assert info["serverInfo"]["name"] == "latent-forge"
    names = server.names()
    assert {"ldp_list_datasets", "ldp_fetch", "ldp_caption", "ldp_normalize",
            "ldp_build", "ldp_pack", "ldp_upscale", "ldp_presets",
            "ldp_dataset_detail", "ldp_caption_status", "ldp_comfyui_status",
            "studio_status"} <= set(names)
    # the studio is not running in this fixture: its job tools stay hidden
    assert "studio_create_job" not in names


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
    assert {"studio_create_job", "studio_review", "studio_reject_review",
            "studio_restore_review", "studio_refetch_review",
            "studio_fizgig_status", "studio_fizgig_upload",
            "studio_fizgig_instance_list", "studio_fizgig_instance_activate",
            "studio_fizgig_instance_update",
            "studio_fizgig_run", "studio_fizgig_run_logs",
            "studio_fizgig_stop", "studio_fizgig_outputs",
            "studio_train_queue", "studio_train_enqueue",
            "studio_train_approve", "studio_train_continue", "studio_train_stop",
            "studio_train_retry", "studio_train_samples",
            "studio_modal_status", "studio_modal_start", "studio_modal_stop",
            "studio_modal_config_update",
            "studio_workflow_list", "studio_workflow_plan", "studio_workflow_start",
            "studio_workflow_status",
            "studio_workflow_resume", "studio_workflow_approve_test",
            "studio_workflow_cancel", "studio_workflow_retry",
            "studio_workflow_node_gate", "studio_workflow_node_retry",
            "studio_dataset_rebuild", "studio_dataset_export",
            "studio_train_download_outputs",
            "studio_i2i_from_collections", "studio_i2i_add_collections",
            "studio_i2i_add_pair", "studio_i2i_remove_inbox", "studio_i2i_remove_pair",
            "studio_i2i_state", "studio_i2i_finalize", "studio_i2i_caption",
            "studio_i2i_build"} <= names
    # The human gate is not an agent-callable tool: the agent can inspect and
    # refetch, but only the browser may mark the crop done and approve.
    assert "studio_mark_crop_done" not in names
    assert "studio_submit_review" not in names


def test_studio_create_job_sends_the_recorded_fetch_config(studio_server, studio):
    studio_server.connect()
    result = studio_server.call_ok("studio_create_job", {
        "name": "miku", "sources": ["danbooru", "bing"], "tags": "hatsune_miku",
        "tags_by_source": {"bing": "hatsune miku wallpaper"},
        "limit": 40, "trigger": "miku", "preset": "sdxl", "upscale": True,
    })
    assert result["job_id"] == "job123"
    body = [c for c in studio.calls if c["method"] == "POST"
            and c["path"] == "/api/jobs"][0]["body"]
    assert body["name"] == "miku"
    assert body["limit"] == 40
    assert body["upscale"] is True and body["preset"] == "sdxl"
    assert body["sources"] == [
        {"name": "danbooru", "tags": "hatsune_miku"},
        {"name": "bing", "tags": "hatsune miku wallpaper"},
    ]


def test_studio_review_flow_hits_the_gate_endpoints(studio_server, studio):
    studio_server.connect()
    todo = studio_server.call_ok("studio_review", {"job_id": "job123"})
    assert todo["status"] == "review"
    assert "/api/jobs/job123/review" in studio.paths()

    studio_server.call_ok("studio_refetch_review", {"job_id": "job123"})
    body = [c for c in studio.calls if c["path"] == "/api/jobs/job123/review"
            and c["method"] == "POST"][0]["body"]
    assert body == {"rejected": [], "action": "refetch"}


def test_studio_i2i_tools_hit_collection_finalize_and_build_endpoints(
        studio_server, studio):
    studio_server.connect()
    result = studio_server.call_ok("studio_i2i_from_collections", {
        "name": "paired", "start": "demo_start", "end": "demo_end",
        "trigger": "demo", "source": "hr", "reuse_captions": True,
        "finalize": True, "build": True,
    })
    assert result["name"] == "paired" and result["built"] is True
    create = [c for c in studio.calls if c["path"] == "/api/datasets/i2i/from-collections"][0]
    assert create["body"]["source"] == "hr"
    assert create["body"]["reuse_captions"] is True
    assert "/api/datasets/paired/i2i/finalize" in studio.paths()
    assert "/api/datasets/paired/i2i/build" in studio.paths()

    studio_server.call_ok("studio_i2i_caption", {
        "name": "paired", "side": "end", "mode": "long", "force": True,
    })
    caption = [c for c in studio.calls
               if c["path"] == "/api/datasets/paired/i2i/caption"][0]
    assert caption["body"] == {"side": "end", "mode": "long", "force": True}

    studio_server.call_ok("studio_i2i_caption", {
        "name": "paired", "mode": "instruction", "analyze": True,
        "dry_run": True, "skip_degenerate": True,
        "template_pool": ["Remove the censor."],
        "assignment": {"0001": "bar"}, "seed": 7,
    })
    instruction = [c for c in studio.calls
                   if c["path"] == "/api/datasets/paired/i2i/caption"][-1]
    assert instruction["body"]["mode"] == "instruction"
    assert instruction["body"]["analyze"] is True
    assert instruction["body"]["dry_run"] is True
    assert instruction["body"]["skip_degenerate"] is True
    assert instruction["body"]["template_pool"] == ["Remove the censor."]
    assert instruction["body"]["assignment"] == {"0001": "bar"}

    studio_server.call_ok("studio_i2i_instruction_rollback", {"name": "paired"})
    assert "/api/datasets/paired/i2i/instruction/rollback" in studio.paths()

    studio_server.call_ok("studio_i2i_add_collections", {
        "name": "paired", "start": "demo_start", "end": "demo_end",
        "source": "raw", "reuse_captions": False,
    })
    add = [c for c in studio.calls
           if c["path"] == "/api/datasets/paired/i2i/from-collections"][0]
    assert add["body"]["source"] == "raw"
    assert add["body"]["reuse_captions"] is False

    studio_server.call_ok("studio_i2i_add_pair", {
        "name": "paired", "start": "demo_start/0018_1.png", "end": "demo_end/0018.png",
        "finalize": True,
    })
    pair = [c for c in studio.calls if c["path"] == "/api/datasets/paired/i2i/pairs"][0]
    assert pair["body"] == {"start": "demo_start/0018_1.png", "end": "demo_end/0018.png"}
    assert "/api/datasets/paired/i2i/finalize" in studio.paths()

    studio_server.call_ok("studio_i2i_remove_inbox", {
        "name": "paired", "side": "start", "file": "0018.png",
    })
    assert "/api/datasets/paired/i2i/inbox/start/0018.png" in studio.paths()

    studio_server.call_ok("studio_i2i_remove_pair", {
        "name": "paired", "pair_id": "0001",
    })
    assert "/api/datasets/paired/i2i/pairs/0001" in studio.paths()


def test_studio_fizgig_tools_hit_the_training_endpoints(studio_server, studio):
    studio_server.connect()
    studio_server.call_ok("studio_fizgig_status")
    assert "/api/fizgig" in studio.paths()

    studio_server.call_ok("studio_fizgig_upload", {"name": "demo"})
    upload = [c for c in studio.calls if c["path"] == "/api/fizgig/upload"][0]
    assert upload["body"] == {"name": "demo"}

    studio_server.call_ok("studio_fizgig_stop")
    assert "/api/fizgig/stop" in studio.paths()


def test_studio_train_queue_tools_hit_the_queue_endpoints(studio_server, studio):
    studio_server.connect()
    studio_server.call_ok("studio_train_queue")
    assert "/api/train/queue" in studio.paths()

    studio_server.call_ok("studio_train_enqueue", {
        "name": "demo", "strategy": "test", "family": "krea2",
        "epochs": 6, "megapixels": "1.0", "on_conflict": "suffix",
    })
    enqueue = [c for c in studio.calls if c["path"] == "/api/train/queue"
               and c["method"] == "POST"][0]
    assert enqueue["body"]["name"] == "demo"
    assert enqueue["body"]["strategy"] == "test"
    assert enqueue["body"]["epochs"] == 6
    assert enqueue["body"]["on_conflict"] == "suffix"

    studio_server.call_ok("studio_train_approve", {
        "job_id": "tq_1", "epochs": 8, "on_conflict": "overwrite",
        "confirm_user_approval": True,
    })
    approve = [c for c in studio.calls if c["path"] == "/api/train/queue/tq_1/approve"][0]
    assert approve["body"]["epochs"] == 8
    assert approve["body"]["on_conflict"] == "overwrite"

    studio_server.call_ok("studio_train_samples", {"job_id": "tq_1"})
    assert "/api/train/queue/tq_1/samples" in studio.paths()


def test_studio_train_enqueue_sends_mode_and_control_dataset(studio_server, studio):
    studio_server.connect()
    studio_server.call_ok("studio_train_enqueue", {
        "name": "pairs", "train_mode": "i2i",
        "control_dataset": "pairs_start",
        "edit_instruction": "remove censorship",
    })
    body = [c for c in studio.calls if c["path"] == "/api/train/queue"
            and c["method"] == "POST"][0]["body"]
    assert body["train_mode"] == "i2i"
    assert body["control_dataset"] == "pairs_start"
    assert body["edit_instruction"] == "remove censorship"


def test_studio_train_enqueue_sends_overrides(studio_server, studio):
    studio_server.connect()
    studio_server.call_ok("studio_train_enqueue", {
        "name": "demo", "overrides": {"NETWORK_DIM": 16, "FOO": 1},
    })
    body = [c for c in studio.calls if c["path"] == "/api/train/queue"
            and c["method"] == "POST"][0]["body"]
    assert body["overrides"] == {"NETWORK_DIM": 16, "FOO": 1}


def test_studio_train_enqueue_sends_sample_reference_options(studio_server, studio):
    studio_server.connect()
    studio_server.call_ok("studio_train_enqueue", {
        "name": "demo",
        "sample_reference_dataset": "decensor_sample_refs",
        "sample_references": ["1.jpg", "2.jpg"],
        "sample_pairing": "matrix",
        "sample_use_ref_captions": True,
        "sample_max_outputs": 8,
    })
    body = [c for c in studio.calls if c["path"] == "/api/train/queue"
            and c["method"] == "POST"][0]["body"]
    assert body["sample_reference_dataset"] == "decensor_sample_refs"
    assert body["sample_references"] == ["1.jpg", "2.jpg"]
    assert body["sample_pairing"] == "matrix"
    assert body["sample_use_ref_captions"] is True
    assert body["sample_max_outputs"] == 8


def test_studio_train_continue_sends_sample_overrides(studio_server, studio):
    studio_server.connect()
    studio_server.call_ok("studio_train_continue", {
        "job_id": "tq_1", "target_epochs": 18,
        "sample_reference_dataset": "decensor_sample_refs",
        "sample_reference_dir": "/tmp/refs",
        "sample_references": ["1.jpg", "2.jpg"],
        "sample_pairing": "matrix",
        "sample_use_ref_captions": False,
        "sample_max_outputs": 8,
        "sample_prompts": ["first", "second"],
        "sample_prompts_exact": ["first", "second"],
        "sample_every_n_epochs": 2,
    })
    body = [c for c in studio.calls
            if c["path"] == "/api/train/queue/tq_1/continue"][0]["body"]
    assert body["target_epochs"] == 18
    assert body["sample_reference_dataset"] == "decensor_sample_refs"
    assert body["sample_reference_dir"] == "/tmp/refs"
    assert body["sample_references"] == ["1.jpg", "2.jpg"]
    assert body["sample_pairing"] == "matrix"
    assert body["sample_use_ref_captions"] is False
    assert body["sample_max_outputs"] == 8
    assert body["sample_prompts"] == ["first", "second"]
    assert body["sample_prompts_exact"] == ["first", "second"]
    assert body["sample_every_n_epochs"] == 2


def test_studio_train_continue_omits_unset_sample_fields(studio_server, studio):
    studio_server.connect()
    studio_server.call_ok("studio_train_continue", {
        "job_id": "tq_1", "target_epochs": 18,
    })
    body = [c for c in studio.calls
            if c["path"] == "/api/train/queue/tq_1/continue"][0]["body"]
    assert body == {
        "target_epochs": 18, "mode": "after_current", "confirm_stop": False,
    }


def test_studio_train_enqueue_sends_dry_run(studio_server, studio):
    studio_server.connect()
    studio_server.call_ok("studio_train_enqueue", {
        "name": "demo", "dry_run": True,
    })
    body = [c for c in studio.calls if c["path"] == "/api/train/queue"
            and c["method"] == "POST"][0]["body"]
    assert body["dry_run"] is True


def test_studio_fizgig_instance_tools_list_activate_and_update(studio_server, studio):
    instances = {
        "active_id": "fz_a",
        "instances": [
            {"id": "fz_a", "name": "modal", "url": "https://a.modal.run",
             "has_proxy_token": True},
            {"id": "fz_b", "name": "myhost", "url": "http://127.0.0.1:18081",
             "has_proxy_token": False},
        ],
    }

    def answer(method, path, body):
        base = path.split("?", 1)[0]
        if base == "/api/version":
            return {"version": "9.9.9"}
        if base == "/api/fizgig/instances" and method == "GET":
            return instances
        if base.endswith("/test"):
            if "fz_b" in base:
                return {"reachable": False, "url": "http://127.0.0.1:18081",
                        "detail": "Connection refused", "device": ""}
            return {"reachable": True, "url": "https://a.modal.run",
                    "detail": "Fizgig 可达 · NVIDIA L4", "device": "NVIDIA L4"}
        if base.endswith("/select"):
            return {**instances, "active_id": base.split("/")[-2]}
        if method == "PATCH":
            target = next(item for item in instances["instances"]
                          if base.endswith(item["id"]))
            updated = {**target, **(body or {})}
            if "proxy_token" in (body or {}):
                updated["has_proxy_token"] = bool(body["proxy_token"])
            return {"active_id": instances["active_id"],
                    "instances": [updated if item["id"] == target["id"] else item
                                  for item in instances["instances"]]}
        return {"ok": True}

    studio.override = answer
    studio_server.connect()
    listed = studio_server.call_ok("studio_fizgig_instance_list")
    assert listed["active_id"] == "fz_a"
    assert listed["instances"][0]["device"] == "NVIDIA L4"
    assert listed["instances"][1]["reachable"] is False
    assert listed["instances"][1]["error"] == "Connection refused"
    assert "wk-" not in json.dumps(listed)

    failed = studio_server.call_ok("studio_fizgig_instance_activate", {
        "instance_id": "fz_b",
    })
    assert failed["ok"] is False and failed["active_id"] == "fz_a"
    assert not any(call["path"].endswith("/fz_b/select") for call in studio.calls)

    invalid = studio_server.call_ok("studio_fizgig_instance_update", {
        "instance_id": "fz_b", "url": "https://127.0.0.1:18081",
    })
    assert invalid["ok"] is False and invalid["error"] == "invalid_url"
    assert not any(call["method"] == "PATCH" for call in studio.calls)

    updated = studio_server.call_ok("studio_fizgig_instance_update", {
        "instance_id": "fz_b", "url": "http://127.0.0.1:18082",
        "clear_proxy_token": True,
    })
    patch = next(call for call in studio.calls if call["method"] == "PATCH")
    assert patch["body"] == {"url": "http://127.0.0.1:18082", "proxy_token": ""}
    assert updated["ok"] is True
    assert updated["url"] == "http://127.0.0.1:18082"


def test_studio_modal_config_update_hits_the_agent_endpoint(studio_server, studio):
    def answer(method, path, body):
        if path == "/api/version":
            return {"version": "9.9.9"}
        if path == "/api/modal/config" and method == "POST":
            return {
                "ok": True,
                "config": {"gpu": body.get("gpu", "L4"), "vram_gb": 24,
                           "usd_per_hour": 0.8, "auto_stop": body.get("auto_stop", True),
                           "min_containers": body.get("min_containers", 0),
                           "scaledown_seconds": body.get("scaledown_seconds", 300)},
                "requires_redeploy": True,
                "cost_note": "min_containers=1 且 auto_stop=false：容器常驻计费 $0.80/hr（即使无任务）",
            }
        return {"ok": True}

    studio.override = answer
    studio_server.connect()
    result = studio_server.call_ok("studio_modal_config_update", {
        "gpu": "L4", "auto_stop": False, "min_containers": 1,
    })
    body = next(call for call in studio.calls
                if call["path"] == "/api/modal/config")["body"]
    assert body == {"gpu": "L4", "auto_stop": False, "min_containers": 1}
    assert result["ok"] is True
    assert result["cost_note"]


def test_studio_train_enqueue_schema_exposes_edit_instruction(studio_server):
    studio_server.connect()
    tools = {t["name"]: t for t in studio_server.tools()}
    schema = tools["studio_train_enqueue"]["inputSchema"]
    assert schema["properties"]["edit_instruction"]["type"] == "string"
    on_conflict = schema["properties"]["on_conflict"]
    assert on_conflict["type"] == "string"
    assert on_conflict["default"] == "fail"
    approve_schema = tools["studio_train_approve"]["inputSchema"]
    assert approve_schema["properties"]["on_conflict"]["default"] == "fail"


def test_studio_rerun_stage_posts_the_stage_body(studio_server, studio):
    studio_server.connect()
    studio_server.call_ok("studio_rerun_stage", {"name": "demo", "stage": "upscale",
                                                 "preset": "sdxl", "force": True})
    body = [c for c in studio.calls
            if c["path"] == "/api/datasets/demo/stages/upscale"][0]["body"]
    assert body["preset"] == "sdxl" and body["force"] is True


def test_studio_workflow_and_modal_tools(studio_server, studio):
    studio_server.connect()
    started = studio_server.call_ok("studio_workflow_start", {
        "name": "demo", "mode": "collect", "sources": ["danbooru"],
        "tags": "miku", "confirm_spend": False,
    })
    assert started["ok"] is True
    create = next(call for call in studio.calls if call["path"] == "/api/workflows")
    assert create["body"]["sources"] == [{"name": "danbooru", "tags": "miku"}]
    studio_server.call_ok("studio_workflow_plan", {
        "goal": "检查并验证", "name": "demo", "template": "dataset_pipeline",
    })
    assert any(call["path"] == "/api/workflows/plan" for call in studio.calls)
    studio_server.call_ok("studio_workflow_plan", {
        "goal": "只读检查", "name": "custom_demo",
        "nodes": [{"key": "inspect", "role": "inspect"}],
    })
    plan_call = next(call for call in studio.calls
                     if call["path"] == "/api/workflows/plan"
                     and (call.get("body") or {}).get("name") == "custom_demo")
    assert plan_call["body"]["nodes"][0]["key"] == "inspect"
    studio_server.call_ok("studio_workflow_list")
    studio_server.call_ok("studio_workflow_status", {"workflow_id": "wf_1"})
    studio_server.call_ok("studio_workflow_resume", {"workflow_id": "wf_1", "confirm_spend": True})
    refused_approval = studio_server.call("studio_workflow_approve_test", {"workflow_id": "wf_1"})
    assert refused_approval["result"]["isError"] is True
    studio_server.call_ok("studio_workflow_approve_test", {
        "workflow_id": "wf_1", "confirm_user_approval": True,
    })
    studio_server.call_ok("studio_workflow_cancel", {"workflow_id": "wf_1"})
    studio_server.call_ok("studio_workflow_retry", {"workflow_id": "wf_1"})
    studio_server.call_ok("studio_workflow_node_gate", {
        "workflow_id": "wfg_1", "node_id": "n_1", "decision": "approve",
    })
    studio_server.call_ok("studio_workflow_node_retry", {
        "workflow_id": "wfg_1", "node_id": "n_1",
    })

    before = len(studio.calls)
    refused = studio_server.call("studio_modal_start", {})
    assert refused["result"]["isError"] is True
    assert len(studio.calls) == before
    studio_server.call_ok("studio_modal_start", {"confirm_spend": True})
    assert any(call["path"] == "/api/modal/start" for call in studio.calls)
    studio_server.call_ok("studio_modal_stop")


def test_studio_download_and_export_tools(studio_server, studio):
    studio_server.connect()
    studio_server.call_ok("studio_train_download_outputs", {"job_id": "tq_1"})
    studio_server.call_ok("studio_dataset_rebuild", {"name": "demo", "trigger": "miku"})
    exported = studio_server.call_ok("studio_dataset_export", {"name": "demo"})
    assert exported["path"].endswith("exports/demo.zip")
    assert any(call["path"] == "/api/datasets/demo/export" for call in studio.calls)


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
        assert "ldp_fetch" in names and "studio_create_job" not in names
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
