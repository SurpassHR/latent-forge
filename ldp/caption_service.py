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
import threading

from pathlib import Path
from typing import Any, Callable

import requests

from .caption_backend import load_config as load_caption_config
from .caption_backend import public_config as public_caption_config
from .serve import DEFAULT_PORT, LlamaServer, find_models, models_dir

DEFAULT_CAPTION_URL = f"http://127.0.0.1:{DEFAULT_PORT}/v1"


class CaptionServiceError(RuntimeError):
    """No usable caption service, with a message that says what to do."""


def service_up(url: str, *, timeout: float = 2.0, api_key: str = "") -> tuple[bool, str]:
    """Is an OpenAI-compatible caption server answering? Returns (ok, model)."""
    base = str(url or "").strip().rstrip("/")
    if not base:
        return False, "还没有配置 Base URL（手动填写，或选一个自带地址的 Provider）"
    if not base.startswith(("http://", "https://")):
        return False, f"Base URL 需要以 http:// 或 https:// 开头：{base}"
    headers = {"Authorization": f"Bearer {api_key}"} if str(api_key or "").strip() else {}
    try:
        resp = requests.get(f"{base}/models", timeout=timeout, headers=headers)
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

    def __init__(self, *, models_dir_path: Path | None = None, port: int | None = None,
                 finder=find_models, factory=LlamaServer,
                 config_loader: Callable[[], dict[str, Any]] | None = None,
                 openai_resolver: Callable[[dict[str, Any]], dict[str, Any]] | None = None):
        self._models_dir_override = Path(models_dir_path) if models_dir_path else None
        self._port_override = port
        self.finder = finder
        self.factory = factory
        self.config_loader = config_loader or (lambda: load_caption_config(
            Path(__file__).resolve().parent.parent / "data"))
        # A caption instance may borrow a Studio Provider instead of storing
        # its own URL/key. Resolve that at call time so the credential never
        # has to be copied into caption.json.
        self.openai_resolver = openai_resolver
        self.server = None
        self._lock = threading.Lock()
        self._refcount = 0
        self._manual = False

    def _config(self) -> dict[str, Any]:
        return self.config_loader()

    def _openai_endpoint(self, config: dict[str, Any]) -> dict[str, Any]:
        """Effective OpenAI endpoint for this config, including a Provider."""
        endpoint = dict(config.get("openai") or {})
        if config.get("backend") != "openai" or self.openai_resolver is None:
            return endpoint
        try:
            resolved = self.openai_resolver(config)
        except Exception:  # noqa: BLE001 - keep the stored fields as fallback
            return endpoint
        if not isinstance(resolved, dict):
            return endpoint
        return {**endpoint, **resolved}

    @property
    def models_dir(self) -> Path:
        if self._models_dir_override is not None:
            return self._models_dir_override
        configured = str(self._config()["local"].get("models_dir") or "").strip()
        if configured:
            return Path(configured).expanduser()
        return models_dir(Path(__file__).resolve().parent.parent)

    @property
    def port(self) -> int:
        if self._port_override is not None:
            return int(self._port_override)
        return int(self._config()["local"]["port"])

    @property
    def default_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def status(self) -> dict:
        """What a user (or an agent) needs to know before captioning."""
        config = self._config()
        running = self.server is not None and self.server.proc.poll() is None
        endpoint = self._openai_endpoint(config) if config["backend"] == "openai" else {}
        url = self.server.url if running else (
            str(endpoint.get("base_url") or "") if config["backend"] == "openai"
            else self.default_url)
        ggufs = sorted(self.models_dir.glob("*.gguf")) if self.models_dir.is_dir() else []
        return {
            "backend": config["backend"],
            "url": url,
            "running": running,
            "started_by_us": running,
            "port": self.port,
            "models_dir": str(self.models_dir),
            "models": [p.name for p in ggufs],
            "llama_server": str(config["local"].get("llama_server") or "") or (_llama_binary() or ""),
            "refcount": self._refcount,
            "manual": self._manual,
            "openai": public_caption_config(
                {**config, "openai": endpoint} if endpoint else config)["openai"],
        }

    def ensure(self, base_url: str = "") -> str:
        """Return a working caption endpoint, starting the local one if needed."""
        return str(self.ensure_target(base_url)["url"])

    def ensure_target(self, base_url: str = "") -> dict[str, Any]:
        """Resolve URL + model + key for the configured caption backend."""
        config = self._config()
        openai = self._openai_endpoint(config)
        explicit = (base_url or os.environ.get("LDP_CAPTION_URL") or "").strip()
        if explicit:
            key = str(openai.get("api_key") or "") \
                if explicit.rstrip("/") == str(openai.get("base_url") or "").rstrip("/") else ""
            ok, detail = service_up(explicit, api_key=key)
            if not ok:
                raise CaptionServiceError(
                    f"指定的打标服务不可达（{explicit}）：{detail}。"
                    "检查服务是否启动，或把它指向 LM Studio（如 http://127.0.0.1:1234/v1）；"
                    "去掉 base_url / $LDP_CAPTION_URL 则由本项目自己拉起本地 JoyCaption")
            model = str(openai.get("model") or "") if key else ""
            return {"url": explicit, "model": model, "api_key": key,
                    "backend": "openai" if key else "external"}

        if config["backend"] == "openai":
            url = str(openai.get("base_url") or "").strip()
            if not url:
                raise CaptionServiceError("打标后端设为 OpenAI 兼容 LLM，但还没有填写 Base URL")
            if openai.get("supports_images") is False:
                suggestions = [str(item) for item in openai.get("vision_models") or []]
                hint = f"；可用视觉模型：{', '.join(suggestions)}" if suggestions else ""
                raise CaptionServiceError(
                    f"模型 {openai.get('model') or '(未选择)'} 不支持图片输入，"
                    f"打标需要视觉语言模型{hint}")
            key = str(openai.get("api_key") or "")
            ok, detail = service_up(url, api_key=key)
            if not ok:
                raise CaptionServiceError(f"指定的打标服务不可达（{url}）：{detail}")
            return {"url": url, "model": str(openai.get("model") or ""),
                    "api_key": key, "backend": "openai",
                    "wire_api": str(openai.get("wire_api") or "chat-completions"),
                    "request_headers": dict(openai.get("request_headers") or {}),
                    "reasoning_effort": str(openai.get("reasoning_effort") or "")}

        ok, _ = service_up(self.default_url)
        if ok:
            return {"url": self.default_url, "model": "", "api_key": "", "backend": "local"}

        with self._lock:
            if self.server is None or self.server.proc.poll() is not None:
                self.server = self._start(config)
            return {"url": self.server.url, "model": "", "api_key": "", "backend": "local"}

    def _start(self, config: dict[str, Any] | None = None):
        config = config or self._config()
        local = config["local"]
        model_file = str(local.get("model_file") or "")
        mmproj_file = str(local.get("mmproj_file") or "")
        try:
            if self.finder is find_models:
                model, mmproj = find_models(self.models_dir, model_file, mmproj_file)
            else:
                model, mmproj = (self.finder(self.models_dir, model_file)
                                 if model_file else self.finder(self.models_dir))
        except FileNotFoundError as exc:
            raise CaptionServiceError(
                f"本地打标模型不可用（{self.models_dir}）：{exc}。"
                "模型目录解析顺序是 ./models → ../lora-dataset-pipeline/models，"
                "下载方式见 README「模型」") from exc
        try:
            kwargs = {"port": self.port}
            binary = str(local.get("llama_server") or "")
            if binary:
                kwargs["binary"] = binary
            try:
                server = self.factory(model, mmproj, **kwargs)
            except TypeError:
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

    # -- manual lifecycle (backend-control page) -------------------------
    def acquire(self, base_url: str = "") -> dict[str, Any]:
        """Hold the service for one job; release() stops it when idle."""
        with self._lock:
            self._refcount += 1
        try:
            return self.ensure_target(base_url)
        except Exception:
            with self._lock:
                self._refcount = max(0, self._refcount - 1)
            raise

    def release(self) -> None:
        with self._lock:
            self._refcount = max(0, self._refcount - 1)
            should_stop = self._refcount == 0 and not self._manual
        if should_stop:
            self.stop()

    def start_manual(self) -> dict[str, Any]:
        with self._lock:
            self._manual = True
        try:
            return self.ensure_target()
        except Exception:
            with self._lock:
                self._manual = False
            raise

    def stop_manual(self, *, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._refcount > 0 and not force:
                raise CaptionServiceError("还有打标任务在使用本地服务；完成后再停止")
            self._manual = False
            should_stop = self._refcount == 0
        if should_stop:
            self.stop()
        return self.status()


def _llama_binary() -> str:
    import shutil

    return shutil.which("llama-server") or ""
