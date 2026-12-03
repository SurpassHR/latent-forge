"""内置打标服务：复用已经在跑的，没有就自己拉起（项目内置，不是「要自己准备」）。

server.py 的 JobManager 对任务做的就是这件事；这里把它做成一个可复用对象，
好让 MCP / CLI 也能用同一套行为。测试里用替身工厂，不真的加载 6GB 模型。
"""

import json

from pathlib import Path

import pytest

from ldp.caption_backend import load_config, resolve_openai, save_config
from ldp.caption_service import CaptionService, CaptionServiceError, service_up
from ldp.serve import models_dir


class _Proc:
    """`LlamaServer.proc` 的最小替身（只被 poll() 问到活着没有）。"""

    def __init__(self, owner):
        self.owner = owner

    def poll(self):
        return self.owner.returncode


class FakeLlama:
    """替身 llama-server：只记录启动/停止，不加载模型、不监听端口。"""

    started: list["FakeLlama"] = []

    def __init__(self, model, mmproj, port: int = 8765, **kwargs):
        self.model, self.mmproj, self.port = model, mmproj, port
        self.url = f"http://127.0.0.1:{port}/v1"
        self.ready = False
        self.stopped = False
        self.returncode = None
        self.proc = _Proc(self)
        FakeLlama.started.append(self)

    def wait_ready(self, timeout: float = 60.0):
        self.ready = True

    def stop(self):
        self.stopped = True
        self.returncode = 0


@pytest.fixture(autouse=True)
def _clean_starts():
    FakeLlama.started = []
    yield
    FakeLlama.started = []


def local_config(port: int = 8765) -> dict:
    """A built-in-JoyCaption config, so the tests never read the real data/."""
    return {
        "backend": "local",
        "local": {"models_dir": "", "model_file": "", "mmproj_file": "",
                  "port": port, "llama_server": ""},
        "openai": {"base_url": "", "model": "", "api_key": "", "provider_id": "",
                   "max_tokens": 512, "timeout": 180.0, "temperature": 0.6, "top_p": 0.9},
    }


def service(*, finder=None, port=8765) -> CaptionService:
    return CaptionService(
        port=port,
        config_loader=lambda: local_config(port),
        finder=finder or (lambda models_dir, model="": (Path("model.gguf"),
                                                        Path("mmproj.gguf"))),
        factory=FakeLlama,
    )


def free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ------------------------------------------------------------------ probing

def test_service_up_probes_the_openai_endpoint(caption_stub):
    ok, detail = service_up(caption_stub.url)
    assert ok and detail == "joycaption-stub"
    assert caption_stub.requests == ["/v1/models"]


def test_service_up_reports_a_dead_port():
    ok, detail = service_up(f"http://127.0.0.1:{free_port()}/v1", timeout=1.0)
    assert ok is False and detail


# ------------------------------------------------------------------- ensure

def test_an_external_service_is_reused_verbatim(caption_stub):
    """指了 base_url（LM Studio 之类）就别去起本地模型。"""
    svc = service()
    assert svc.ensure(caption_stub.url) == caption_stub.url
    assert FakeLlama.started == []
    assert svc.status()["started_by_us"] is False


def test_an_external_service_that_is_down_fails_loudly(caption_stub):
    url = f"http://127.0.0.1:{free_port()}/v1"
    svc = service()
    with pytest.raises(CaptionServiceError) as exc:
        svc.ensure(url)
    assert url in str(exc.value)
    assert FakeLlama.started == []


def test_provider_endpoint_is_resolved_before_an_openai_probe(caption_stub, tmp_path):
    """A caption instance borrowing a Provider must not look like an empty URL."""
    (tmp_path / "model_providers.json").write_text(json.dumps({"providers": [{
        "id": "studio_vision", "name": "Vision",
        "base_url": caption_stub.url, "api_key": "sk-provider",
    }]}))
    save_config(tmp_path, {
        "backend": "openai",
        "openai": {"provider_id": "studio_vision", "model": "vision-8b"},
    })
    svc = CaptionService(
        config_loader=lambda: load_config(tmp_path),
        openai_resolver=lambda config: resolve_openai(tmp_path, config),
    )

    status = svc.status()
    assert status["url"] == caption_stub.url
    assert status["openai"]["base_url"] == caption_stub.url
    assert status["openai"]["has_api_key"] is True

    target = svc.ensure_target()
    assert target == {
        "url": caption_stub.url,
        "model": "vision-8b",
        "api_key": "sk-provider",
        "backend": "openai",
        "wire_api": "chat-completions",
        "request_headers": {},
        "reasoning_effort": "",
    }
    # status() resolves model metadata, then ensure_target() probes the endpoint.
    assert caption_stub.requests == ["/v1/models", "/v1/models"]
    stored = load_config(tmp_path)["openai"]
    assert stored["base_url"] == ""
    assert stored["api_key"] == ""


def test_a_text_only_model_is_rejected_before_captioning():
    config = local_config()
    config["backend"] = "openai"
    config["openai"].update({"model": "text-only"})
    svc = CaptionService(
        config_loader=lambda: config,
        openai_resolver=lambda cfg: {
            **cfg["openai"],
            "base_url": "https://example.test/v1",
            "supports_images": False,
            "vision_models": ["vision-1", "vision-2"],
        },
    )
    with pytest.raises(CaptionServiceError) as exc:
        svc.ensure_target()
    message = str(exc.value)
    assert "不支持图片输入" in message
    assert "vision-1" in message


def test_the_builtin_service_starts_once_and_is_reused(caption_stub, monkeypatch):
    """没有可用服务时自己拉起，并在同一会话内保留（与 web 后端一致）。"""
    monkeypatch.setenv("LDP_CAPTION_URL", "")
    svc = service(port=free_port())  # 探测目标是一个确定没人的端口
    first = svc.ensure()
    second = svc.ensure()
    assert first == second == f"http://127.0.0.1:{svc.port}/v1"
    assert len(FakeLlama.started) == 1
    assert FakeLlama.started[0].ready is True
    status = svc.status()
    assert status["running"] is True and status["started_by_us"] is True
    assert status["url"] == first


def test_a_running_service_on_the_port_is_reused_not_restarted(caption_stub, monkeypatch):
    """端口上已经有打标服务（比如你手动 ./start.sh caption 过）就直接用。"""
    monkeypatch.setenv("LDP_CAPTION_URL", caption_stub.url)
    svc = service()
    assert svc.ensure() == caption_stub.url
    assert FakeLlama.started == []


def test_a_failed_start_explains_what_is_missing(monkeypatch):
    def missing(models_dir, model=""):
        raise FileNotFoundError("no .gguf model in /x/models")

    monkeypatch.setenv("LDP_CAPTION_URL", "")
    svc = service(finder=missing, port=free_port())
    with pytest.raises(CaptionServiceError) as exc:
        svc.ensure()
    text = str(exc.value)
    assert "no .gguf model" in text
    assert "README" in text or "模型" in text


def test_stop_frees_the_service(monkeypatch):
    monkeypatch.setenv("LDP_CAPTION_URL", "")
    svc = service(port=free_port())
    svc.ensure()
    assert svc.stop() is True
    assert FakeLlama.started[0].stopped is True
    assert svc.status()["running"] is False
    assert svc.stop() is False  # 幂等：没有由本会话启动的服务可停


def test_a_dead_child_is_restarted(monkeypatch):
    monkeypatch.setenv("LDP_CAPTION_URL", "")
    svc = service(port=free_port())
    svc.ensure()
    FakeLlama.started[0].returncode = 1  # 进程死了
    svc.ensure()
    assert len(FakeLlama.started) == 2


# ---------------------------------------------------------------- models dir

def test_models_dir_prefers_the_project_models_folder(tmp_path):
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "a.gguf").write_bytes(b"x")
    assert models_dir(tmp_path) == tmp_path / "models"


def test_models_dir_falls_back_to_the_sibling_checkout(tmp_path):
    sibling = tmp_path / "lora-dataset-pipeline" / "models"
    sibling.mkdir(parents=True)
    (sibling / "a.gguf").write_bytes(b"x")
    assert models_dir(tmp_path / "studio") == sibling


def test_models_dir_honours_lds_models_dir(tmp_path, monkeypatch):
    """Models outlive checkouts: an explicit path beats the relative guess."""
    shared = tmp_path / "shared-models"
    shared.mkdir()
    monkeypatch.setenv("LDS_MODELS_DIR", str(shared))
    assert models_dir(tmp_path / "studio") == shared
