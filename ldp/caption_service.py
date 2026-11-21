"""The project's built-in local caption service (JoyCaption via llama.cpp).

Captioning is not something the user has to prepare: the web backend starts
llama-server on demand for its jobs (``server.py`` JobManager.ensure_server) and
this module is the same behaviour as a reusable object, so the MCP server and
the CLI can rely on it too:

1. an explicit endpoint (``base_url`` / ``$LDP_CAPTION_URL``) wins and is used
   verbatim — if it is down, say so instead of quietly loading a 6GB model;
2. otherwise reuse whatever answers on the local caption port (someone already
   ran ``./start.sh caption``, or another job left it up);
3. otherwise start llama-server with the local JoyCaption GGUFs and keep it for
   later calls, so a batch of stages pays the ~20s warm-up once.
"""

from __future__ import annotations

import os

from pathlib import Path

import requests

from .serve import DEFAULT_PORT, LlamaServer, find_models, models_dir

DEFAULT_CAPTION_URL = f"http://127.0.0.1:{DEFAULT_PORT}/v1"


class CaptionServiceError(RuntimeError):
    """No usable caption service, with a message that says what to do."""


def service_up(url: str, *, timeout: float = 2.0) -> tuple[bool, str]:
    """Is an OpenAI-compatible caption server answering? Returns (ok, model)."""
    try:
        resp = requests.get(f"{url.rstrip('/')}/models", timeout=timeout)
    except requests.RequestException as exc:
        return False, str(exc)
    if resp.status_code != 200:
        return False, f"HTTP {resp.status_code}"
    try:
        models = [m.get("id") for m in (resp.json() or {}).get("data", [])]
    except ValueError:
        return False, "响应不是 JSON（不是 OpenAI 兼容的推理服务？）"
    return True, (models[0] if models else "未报告模型名")


class CaptionService:
    """Reuse the local caption service, or start the built-in one.

    ``finder`` / ``factory`` are injectable so tests never load a real model.
    """

    def __init__(self, *, models_dir_path: Path | None = None, port: int = DEFAULT_PORT,
                 finder=find_models, factory=LlamaServer):
        self.models_dir = Path(models_dir_path) if models_dir_path else models_dir(
            Path(__file__).resolve().parent.parent)
        self.port = port
        self.finder = finder
        self.factory = factory
        self.server = None

    @property
    def default_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def status(self) -> dict:
        """What a user (or an agent) needs to know before captioning."""
        running = self.server is not None and self.server.proc.poll() is None
        ggufs = sorted(self.models_dir.glob("*.gguf")) if self.models_dir.is_dir() else []
        return {
            "url": self.server.url if running else self.default_url,
            "running": running,
            "started_by_us": running,
            "port": self.port,
            "models_dir": str(self.models_dir),
            "models": [p.name for p in ggufs],
            "llama_server": _llama_binary() or "",
        }

    def ensure(self, base_url: str = "") -> str:
        """Return a working caption endpoint, starting the local one if needed."""
        explicit = (base_url or os.environ.get("LDP_CAPTION_URL") or "").strip()
        if explicit:
            ok, detail = service_up(explicit)
            if not ok:
                raise CaptionServiceError(
                    f"指定的打标服务不可达（{explicit}）：{detail}。"
                    "检查服务是否启动，或把它指向 LM Studio（如 http://127.0.0.1:1234/v1）；"
                    "去掉 base_url / $LDP_CAPTION_URL 则由本项目自己拉起本地 JoyCaption")
            return explicit

        ok, _ = service_up(self.default_url)
        if ok:
            return self.default_url

        if self.server is None or self.server.proc.poll() is not None:
            self.server = self._start()
        return self.server.url

    def _start(self):
        try:
            model, mmproj = self.finder(self.models_dir)
        except FileNotFoundError as exc:
            raise CaptionServiceError(
                f"本地打标模型不可用（{self.models_dir}）：{exc}。"
                "模型目录解析顺序是 ./models → ../lora-dataset-pipeline/models，"
                "下载方式见 README「模型」") from exc
        try:
            server = self.factory(model, mmproj, port=self.port)
            server.wait_ready()
        except FileNotFoundError as exc:  # llama-server missing
            raise CaptionServiceError(
                f"起不了本地打标服务：{exc}。需要 llama.cpp（brew install llama.cpp）") from exc
        except (RuntimeError, TimeoutError, OSError) as exc:
            raise CaptionServiceError(
                f"本地打标服务启动失败：{exc}。"
                f"端口 {self.port} 可能被别的进程占用：lsof -nP -iTCP:{self.port} -sTCP:LISTEN") from exc
        return server

    def stop(self) -> bool:
        """Stop the service we started (never someone else's). Idempotent."""
        if self.server is None or self.server.proc.poll() is not None:
            self.server = None
            return False
        self.server.stop()
        self.server = None
        return True


def _llama_binary() -> str:
    import shutil

    return shutil.which("llama-server") or ""
