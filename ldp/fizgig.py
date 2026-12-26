"""Client for a Modal-hosted Fizgig LoRA training server.

Modal's authenticated proxy (``requires_proxy_auth=True``) is the only
authentication layer: requests carry a workspace proxy token in the
``Authorization: Bearer wk-…ws-…`` header.  Fizgig no longer has its own web
password; the ``fizgig-token`` meta value in the page is just the per-process
CSRF token that every API call must repeat in ``X-Fizgig-Token``.

This module keeps that handshake in one place for the Studio backend and the
MCP server.  It deliberately knows nothing about the local dataset layout: the
server zips a built dataset and passes the archive here.
"""

from __future__ import annotations

import json
import math
import re
import tempfile
import time
import zipfile

from pathlib import Path
from typing import Any

import requests

from .atomicio import read_json, write_private_json
from .media import IMAGE_EXTS
from .sample_prompts import normalise_prompts
from . import backend_instances


CONFIG_FILE = "fizgig.json"
DEFAULT_TIMEOUT = 30.0
DATASET_SUFFIXES = IMAGE_EXTS | {".txt"}


class FizgigError(RuntimeError):
    """A Fizgig request that could not be completed (readable in the UI)."""


INSTANCE_PREFIX = "fz"
PROCESS_FILE = "fizgig_process.json"
CONNECTION_KEYS = ("url", "proxy_token", "password")
LAUNCHER_KEYS = ("host", "workdir", "start_command", "stop_command", "health_url",
                 "startup_timeout_seconds", "stop_timeout_seconds")


def _config_path(data_dir: Path) -> Path:
    return Path(data_dir) / CONFIG_FILE


def _as_int(value: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        number = default if value in (None, "") else int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _coerce_launcher(raw: dict[str, Any]) -> dict[str, Any]:
    launcher = raw.get("launcher") if isinstance(raw.get("launcher"), dict) else raw
    return {
        "host": str(launcher.get("host") or "").strip(),
        "workdir": str(launcher.get("workdir") or "").strip(),
        "start_command": str(launcher.get("start_command") or "").strip(),
        "stop_command": str(launcher.get("stop_command") or "").strip(),
        "health_url": str(launcher.get("health_url") or "").strip(),
        "startup_timeout_seconds": _as_int(
            launcher.get("startup_timeout_seconds"), 600, minimum=30, maximum=7200),
        "stop_timeout_seconds": _as_int(
            launcher.get("stop_timeout_seconds"), 60, minimum=5, maximum=600),
    }


def _coerce_instance(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "url": str(raw.get("url") or "").strip().rstrip("/"),
        "proxy_token": str(raw.get("proxy_token") or "").strip(),
        "password": str(raw.get("password") or "").strip(),
        "launcher": _coerce_launcher(raw),
    }


def _legacy_instance(data_dir: Path, raw: dict[str, Any]) -> dict[str, Any]:
    """The old flat fizgig.json (plus the separate launcher file) as one instance."""
    launcher = {key: raw.get(key) for key in LAUNCHER_KEYS}
    if all(value in (None, "") for value in launcher.values()):
        stored = read_json(Path(data_dir) / PROCESS_FILE, {}, expected_type=dict)
        launcher = {key: stored.get(key) for key in LAUNCHER_KEYS}
    return {
        "url": raw.get("url"),
        "proxy_token": raw.get("proxy_token"),
        "password": raw.get("password"),
        "launcher": launcher,
    }


def _document(data_dir: Path) -> dict[str, Any]:
    raw = read_json(_config_path(data_dir), {}, expected_type=dict)
    return backend_instances.document(raw, prefix=INSTANCE_PREFIX,
                                      coerce=_coerce_instance,
                                      legacy=_legacy_instance(data_dir, raw))


def _write_document(data_dir: Path, document: dict[str, Any],
                    extra: dict[str, Any] | None = None) -> None:
    raw = read_json(_config_path(data_dir), {}, expected_type=dict)
    keep = {key: value for key, value in raw.items()
            if key not in {"active_id", "instances"}
            and key not in CONNECTION_KEYS and key not in LAUNCHER_KEYS}
    keep.update(extra or {})
    path = _config_path(data_dir)
    payload = {"active_id": document["active_id"],
               "instances": document["instances"], **keep}
    write_private_json(path, payload, indent=2)


def load_config(data_dir: Path) -> dict[str, Any]:
    """The active instance plus the global training defaults, as flat keys."""
    raw = read_json(_config_path(data_dir), {}, expected_type=dict)
    instance = backend_instances.active(_document(data_dir))
    raw_prompts = raw.get("sample_prompts")
    if not isinstance(raw_prompts, list):
        raw_prompts = raw.get("sample_prompt")
    prompts = normalise_prompts(raw_prompts) or ["A high quality photo"]
    return {
        "instance_id": instance["id"],
        "instance_name": instance["name"],
        "url": instance["url"],
        "proxy_token": instance["proxy_token"],
        "password": instance["password"],
        "family": str(raw.get("family") or "krea2"),
        "preset": str(raw.get("preset") or ""),
        "epochs": _as_int(raw.get("epochs"), 12, minimum=1, maximum=500),
        "megapixels": str(raw.get("megapixels") or "0.25"),
        "lora_name": str(raw.get("lora_name") or ""),
        "sample_prompt": "\n".join(prompts),
        "sample_prompts": prompts,
    }


def save_config(data_dir: Path, patch: dict[str, Any]) -> dict[str, Any]:
    """Merge a patch into the active instance and the training defaults.

    ``None`` means "keep the current value" for the connection secrets, so the
    settings panel can leave the proxy token untouched.  An empty string clears
    it.
    """
    document = _document(data_dir)
    connection = {key: patch[key] for key in CONNECTION_KEYS
                  if patch.get(key) is not None}
    if connection:
        backend_instances.update(document, document["active_id"],
                                 coerce=_coerce_instance, patch=connection)
    prompts: list[str] | None = None
    if patch.get("sample_prompts") is not None:
        prompts = normalise_prompts(patch.get("sample_prompts"))
    elif patch.get("sample_prompt") is not None:
        prompts = normalise_prompts(patch.get("sample_prompt"))
    extra: dict[str, Any] = {}
    for key in ("family", "preset", "megapixels", "lora_name"):
        if patch.get(key) is not None:
            extra[key] = str(patch[key]).strip()
    if patch.get("epochs") is not None:
        extra["epochs"] = _as_int(patch["epochs"], 12, minimum=1, maximum=500)
    if prompts:
        extra["sample_prompts"] = prompts
        extra["sample_prompt"] = "\n".join(prompts)
    _write_document(data_dir, document, extra)
    return load_config(data_dir)


def public_instance(instance: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": instance["id"],
        "name": instance["name"],
        "url": instance["url"],
        "has_proxy_token": bool(instance["proxy_token"]),
        "has_password": bool(instance["password"]),
        "launcher": dict(instance["launcher"]),
        "created": instance["created"],
        "updated": instance["updated"],
    }


def public_instances(data_dir: Path) -> dict[str, Any]:
    document = _document(data_dir)
    return {
        "active_id": document["active_id"],
        "instances": [public_instance(item) for item in document["instances"]],
    }


def create_instance(data_dir: Path, values: dict[str, Any] | None = None,
                    *, name: str = "") -> dict[str, Any]:
    document = _document(data_dir)
    values = values or {}
    if backend_instances.is_placeholder(document) and str(values.get("url") or "").strip():
        # A fresh install starts with one empty instance; the first saved
        # connection configures it instead of leaving a stray 默认 behind.
        backend_instances.update(
            document, document["active_id"], coerce=_coerce_instance,
            patch={**values, "name": name or backend_instances.fallback_name(values)})
    else:
        backend_instances.create(document, prefix=INSTANCE_PREFIX,
                                 coerce=_coerce_instance, values=values, name=name)
    _write_document(data_dir, document)
    return public_instances(data_dir)


def update_instance(data_dir: Path, instance_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    document = _document(data_dir)
    merged = dict(patch)
    if isinstance(patch.get("launcher"), dict):
        # The launcher is a block: a partial patch must not drop the commands.
        current = backend_instances.require(document, instance_id)["launcher"]
        merged["launcher"] = {**current, **patch["launcher"]}
    backend_instances.update(document, instance_id, coerce=_coerce_instance, patch=merged)
    _write_document(data_dir, document)
    return public_instances(data_dir)

def delete_instance(data_dir: Path, instance_id: str) -> dict[str, Any]:
    document = _document(data_dir)
    backend_instances.delete(document, instance_id)
    _write_document(data_dir, document)
    return public_instances(data_dir)


def select_instance(data_dir: Path, instance_id: str) -> dict[str, Any]:
    document = _document(data_dir)
    backend_instances.select(document, instance_id)
    _write_document(data_dir, document)
    return public_instances(data_dir)


def load_launcher(data_dir: Path) -> dict[str, Any]:
    """The active instance's launch commands (``ldp.fizgig_process`` owns them)."""
    return dict(backend_instances.active(_document(data_dir))["launcher"])


def save_launcher(data_dir: Path, patch: dict[str, Any]) -> dict[str, Any]:
    document = _document(data_dir)
    launcher = dict(backend_instances.active(document)["launcher"])
    for key, value in (patch or {}).items():
        if value is not None and key in LAUNCHER_KEYS:
            launcher[key] = value
    backend_instances.update(document, document["active_id"],
                             coerce=_coerce_instance, patch={"launcher": launcher})
    _write_document(data_dir, document)
    return load_launcher(data_dir)


def public_config(config: dict[str, Any],
                  instances: dict[str, Any] | None = None) -> dict[str, Any]:
    """The safe half of the config for the browser and MCP tools."""
    prompts = normalise_prompts(config.get("sample_prompts")
                                or config.get("sample_prompt"))
    if not prompts:
        prompts = ["A high quality photo"]
    public = {
        "url": config.get("url", ""),
        "has_proxy_token": bool(config.get("proxy_token")),
        "family": config.get("family", "krea2"),
        "preset": config.get("preset", ""),
        "epochs": config.get("epochs", 12),
        "megapixels": config.get("megapixels", "0.25"),
        "lora_name": config.get("lora_name", ""),
        "sample_prompt": "\n".join(prompts),
        "sample_prompts": prompts,
    }
    if instances is not None:
        public["active_id"] = instances["active_id"]
        public["instances"] = instances["instances"]
    return public


def _normalise_proxy_token(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    return value if value.lower().startswith("bearer ") else f"Bearer {value}"


def instance_connection(data_dir: Path, instance_id: str) -> dict[str, Any]:
    """Connection fields of one instance, for a probe that must not switch to it."""
    instance = backend_instances.require(_document(data_dir), instance_id)
    return {"url": instance["url"], "proxy_token": instance["proxy_token"],
            "password": instance["password"]}


def _http_error(response: requests.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        message = body.get("error") or body.get("detail")
        if message:
            return f"HTTP {response.status_code}: {message}"
    text = (response.text or "").strip().replace("\n", " ")
    return f"HTTP {response.status_code}: {text[:300]}"


class FizgigClient:
    """Small client for one Fizgig/Modal deployment."""

    def __init__(self, url: str, proxy_token: str = "",
                 *, password: str = "", timeout: float = DEFAULT_TIMEOUT):
        self.base_url = (url or "").strip().rstrip("/")
        if not self.base_url:
            raise FizgigError("尚未填写 Fizgig 地址")
        self.proxy_token = _normalise_proxy_token(proxy_token)
        self.password = password or ""
        self.timeout = timeout
        self.session = requests.Session()
        self._page_token = ""
        self._ready = False

    # -- handshake -------------------------------------------------------
    def _proxy_headers(self) -> dict[str, str]:
        return {"Authorization": self.proxy_token} if self.proxy_token else {}

    def _reset(self) -> None:
        self._page_token = ""
        self._ready = False
        self.session.cookies.clear()

    def _bootstrap(self) -> None:
        headers = self._proxy_headers()
        try:
            page = self.session.get(self.base_url + "/", headers=headers,
                                    timeout=self.timeout)
        except requests.RequestException as exc:
            raise FizgigError(
                f"连不上 Fizgig（{self.base_url}）：{exc}"
            ) from exc
        if page.status_code in (401, 403):
            raise FizgigError(
                "Modal 代理认证失败（HTTP 401/403）。请在连接设置里填入 Modal proxy token；"
                "可用 `modal workspace proxy-tokens create --name lora-studio` 生成。"
            )
        if page.status_code == 404 and "modal-http" in (page.text or ""):
            raise FizgigError(
                "Modal endpoint 返回 invalid function call：确认 modal-fizgig 仍在运行，"
                "并检查连接设置里的 Web URL（重新 deploy 后 URL 可能变化）。"
            )
        if page.status_code >= 400:
            raise FizgigError(f"Fizgig 页面返回错误：{_http_error(page)}")
        match = re.search(r'<meta\s+name="fizgig-token"\s+content="([^"]+)"', page.text)
        if not match:
            raise FizgigError("Fizgig 页面没有返回请求令牌（fizgig-token）")
        self._page_token = match.group(1)
        if self.password:
            # A password-protected Fizgig (public tunnel) wants a session
            # cookie; the page token above is the handshake it checks first.
            try:
                login = self.session.post(
                    self.base_url + "/api/login", json={"password": self.password},
                    headers={**headers, "X-Fizgig-Token": self._page_token},
                    timeout=self.timeout)
            except requests.RequestException as exc:
                raise FizgigError(f"Fizgig 登录失败：{exc}") from exc
            if login.status_code in (401, 403):
                raise FizgigError(f"Fizgig 网页密码不对（HTTP {login.status_code}）")
            if login.status_code >= 400:
                raise FizgigError(f"Fizgig 登录失败：{_http_error(login)}")
        self._ready = True

    def _request(self, method: str, path: str, *, retry: bool = True,
                 headers: dict[str, str] | None = None,
                 timeout: float | None = None,
                 json_body: Any = None, **kwargs):
        if not self._ready:
            self._bootstrap()
        request_headers = {**self._proxy_headers(), **(headers or {})}
        if self._page_token:
            request_headers["X-Fizgig-Token"] = self._page_token
        if json_body is not None:
            kwargs["json"] = json_body
            request_headers.setdefault("Content-Type", "application/json")
        try:
            response = self.session.request(
                method, self.base_url + path, headers=request_headers,
                timeout=timeout or self.timeout, **kwargs,
            )
        except requests.RequestException as exc:
            raise FizgigError(f"Fizgig 请求失败（{path}）：{exc}") from exc
        if response.status_code in (401, 403) and retry:
            if kwargs.get("stream"):
                response.close()
            self._reset()
            return self._request(method, path, retry=False, headers=headers,
                                 timeout=timeout, json_body=json_body, **kwargs)
        if response.status_code in (401, 403):
            error = _http_error(response)
            if kwargs.get("stream"):
                response.close()
            raise FizgigError(
                "Fizgig/Modal 拒绝了请求（HTTP 401/403）。请确认 Modal proxy token "
                "有效，并且 Web URL 指向启用 requires_proxy_auth 的部署；"
                f"{error}"
            )
        if response.status_code >= 400:
            error = _http_error(response)
            if kwargs.get("stream"):
                response.close()
            raise FizgigError(error)
        return response

    def json(self, method: str, path: str, **kwargs) -> Any:
        return self._request(method, path, **kwargs).json()

    # -- reads -----------------------------------------------------------
    def schema(self) -> dict:
        return self.json("GET", "/api/schema")

    def datasets(self) -> dict:
        return self.json("GET", "/api/datasets")

    def stats(self) -> dict:
        return self.json("GET", "/api/stats")

    def probe(self) -> dict[str, Any]:
        """Page-level reachability; /api/stats is best-effort.

        A busy training container can take longer than the status probe's
        timeout to answer /api/stats while the Fizgig page itself is already
        openable.  Treat the page as online and leave the device unknown.
        """
        self._bootstrap()
        try:
            # Give the page the full probe budget, but do not wait that long
            # for a busy training container's stats endpoint.
            stats = self.json("GET", "/api/stats", timeout=min(self.timeout, 5.0))
        except Exception as exc:  # noqa: BLE001 - the page already answered
            return {"reachable": True, "device": "",
                    "detail": f"Fizgig 页面可达；状态接口未返回：{exc}"}
        device = str(stats.get("device_name") or "")
        return {"reachable": True, "device": device,
                "detail": f"Fizgig 可达 · {device or 'GPU'}"}

    def run(self) -> dict:
        return self.json("GET", "/api/run")

    def outputs(self) -> dict:
        return self.json("GET", "/api/outputs")

    def delete_run(self, run_id: str) -> dict:
        """Delete one run's checkpoints, states and previews (never its folder)."""
        return self.json("POST", "/api/runs/delete",
                         json_body={"id": str(run_id), "confirm": True})

    def samples(self, folder: str, run: str = "") -> dict:
        """Training previews under an output folder's ``sample/`` directory."""
        return self.json("GET", "/api/samples",
                         params={"dir": folder, "run": run})

    def runs(self) -> dict:
        """Fizgig's run history, including each run's Continue point."""
        return self.json("GET", "/api/runs")

    def upload_hf(self, payload: dict) -> dict:
        """Start training-side Hugging Face upload directly from Fizgig disk."""
        return self.json("POST", "/api/runs/upload_hf", json_body=payload)

    def hf_status(self, lora: str = "", run_id: str = "") -> dict:
        """Read status of training-side Hugging Face upload."""
        return self.json("GET", "/api/runs/hf_status",
                         params={"lora": lora, "run_id": run_id})

    def restore_hf(self, payload: dict) -> dict:
        """Start training-side Hugging Face state/dataset restore for cross-machine resume."""
        return self.json("POST", "/api/runs/restore_hf", json_body=payload)

    def hf_restore_status(self, lora: str = "", run_id: str = "") -> dict:
        """Read status of training-side Hugging Face restore."""
        return self.json("GET", "/api/runs/hf_restore_status",
                         params={"lora": lora, "run_id": run_id})

    def run_loss(self, run_id: str = "", *, live: bool = False) -> dict:
        """Read per-run step loss curve from Fizgig (/api/runs/loss)."""
        params = {"live": "1"} if (live and not run_id) else {"id": run_id}
        return self.json("GET", "/api/runs/loss", params=params)

    def continue_run(self, run_id: str, *, more_epochs: int) -> dict:
        """Continue a run from its newest saved state to ``more_epochs`` total.

        Fizgig's Continue endpoint keeps the current run untouched until it
        finishes and then resumes from its newest ``-state`` directory; the
        target is the total epoch count, not an increment.
        """
        return self.json("POST", "/api/runs/continue", json_body={
            "id": str(run_id),
            "more": str(max(1, int(more_epochs))),
        })

    def set_sample_override(self, prompts: list[str], **options) -> dict:
        """Set the live preview prompts/settings for the run training now.

        POST /api/run/sample_override accepts: ``on`` (true applies the
        override; false reverts the run to its own prompts/cadence),
        ``prompts`` (newline-joined), ``seed``, ``width``, ``height``,
        ``steps``, ``cfg``, ``turbo`` (Turbo strength), ``every`` (preview
        cadence in epochs), ``until`` / ``after`` (optional later cadence),
        ``look`` (SFT look LoRA) and ``checkpoint``.  To cancel previews for
        the rest of a run, keep ``on: true`` and set ``every`` to a value
        larger than the remaining epochs (e.g. 9999); ``on: false`` alone
        only restores the run's original sampling settings.
        """
        body = {
            "on": True,
            "prompts": "\n".join(str(prompt).strip() for prompt in prompts if str(prompt).strip()),
        }
        body.update({key: value for key, value in options.items() if value is not None})
        return self.json("POST", "/api/run/sample_override", json_body=body)

    # -- writes ----------------------------------------------------------
    def plan(self, family: str, values: dict, image_folder: str) -> dict:
        return self.json("POST", "/api/plan", json_body={
            "family": family, "values": values, "image_folder": image_folder,
        })

    def start(self, family: str, values: dict, image_folder: str,
              *, anyway: bool = False) -> dict:
        return self.json("POST", "/api/start", json_body={
            "family": family, "values": values, "image_folder": image_folder,
            "anyway": bool(anyway),
        })

    def stop(self) -> dict:
        return self.json("POST", "/api/stop", json_body={})

    def pause(self) -> dict:
        """Request Fizgig to pause cleanly at the end of the current epoch."""
        return self.json("POST", "/api/pause", json_body={})

    def upload_dataset(self, zip_path: Path, folder: str, *, nested: bool = False) -> dict:
        """Upload one dataset zip; Fizgig unpacks it into its training folder."""
        folder = ("/".join(_safe_name(part) for part in str(folder).split("/") if part)
                  if nested else _safe_name(folder))
        if not folder:
            raise FizgigError("数据集名不能为空")
        for attempt in range(2):
            if not self._ready:
                self._bootstrap()
            try:
                with Path(zip_path).open("rb") as handle:
                    response = self.session.post(
                        self.base_url + "/api/upload",
                        params={"folder": folder,
                                "name": f"{folder.rsplit('/', 1)[-1]}.zip"},
                        headers={**self._proxy_headers(),
                                 "X-Fizgig-Token": self._page_token,
                                 "Content-Type": "application/zip"},
                        data=handle,
                        timeout=max(self.timeout, 600.0),
                    )
            except requests.RequestException as exc:
                raise FizgigError(f"上传数据集失败：{exc}") from exc
            if response.status_code in (401, 403) and attempt == 0:
                self._reset()
                continue
            if response.status_code in (401, 403):
                raise FizgigError(
                    "Fizgig/Modal 拒绝了上传（HTTP 401/403）。请确认 Modal proxy token "
                    f"有效；{_http_error(response)}"
                )
            if response.status_code >= 400:
                raise FizgigError(_http_error(response))
            return response.json()
        raise FizgigError("上传数据集时请求令牌失效，请重试")

    def log_lines(self, since: int = 0, wait: float = 2.0) -> dict:
        """Read a short slice of Fizgig's SSE console stream (non-blocking-ish)."""
        out: list[dict] = []
        last = int(since or 0)
        event_id = last
        slice_sec = max(0.5, wait)
        try:
            response = self._request(
                "GET",
                "/api/log",
                params={"since": last},
                stream=True,
                timeout=(8, max(3.0, slice_sec + 1.5)),
            )
            try:
                # Start the read budget after the response arrives: a slow Colab
                # tunnel otherwise consumes the whole slice before the first
                # data line is parsed.
                deadline = time.monotonic() + slice_sec
                for raw in response.iter_lines(chunk_size=1, decode_unicode=True):
                    if raw is not None:
                        if raw.startswith("id: "):
                            try:
                                event_id = int(raw[4:].strip())
                            except ValueError:
                                pass
                        elif raw.startswith("data: "):
                            payload = raw[6:]
                            try:
                                text = json.loads(payload)
                            except ValueError:
                                text = payload
                            out.append({"line": event_id, "text": text})
                            last = event_id
                    if time.monotonic() >= deadline:
                        break
            finally:
                response.close()
        except (requests.Timeout, TimeoutError):
            pass
        except requests.RequestException as exc:
            # urllib3 wraps streaming read timeouts inside ConnectionError
            # during iter_lines(); treat that as a normal end-of-slice.
            if "read timed out" in str(exc).lower() or "timed out" in str(exc).lower():
                pass
            else:
                raise FizgigError(f"读取 Fizgig 日志失败：{exc}") from exc
        return {"lines": out, "next": last}

    def open_download(self, path: str) -> requests.Response:
        """Open a checkpoint download (the caller streams and closes it)."""
        return self._request("GET", "/api/download", params={"path": path},
                             stream=True, timeout=(10, 600))

    def media(self, path: str) -> requests.Response:
        """Open one generated preview image (the caller streams and closes it)."""
        return self._request("GET", "/api/media", params={"path": path},
                             stream=True, timeout=(10, 120))


def _safe_name(value: str) -> str:
    name = str(value or "").strip()
    name = re.sub(r'[\\/:*?"<>|]+', "_", name).strip(". ")
    return name[:96]


def build_dataset_zip(dataset_dir: Path, zip_path: Path) -> int:
    """Zip the paired image/.txt files at the dataset root (Fizgig's format)."""
    files = [p for p in sorted(Path(dataset_dir).iterdir())
             if p.is_file() and p.suffix.lower() in DATASET_SUFFIXES]
    images = [p for p in files if p.suffix.lower() != ".txt"]
    if not images:
        raise FizgigError("数据集里没有可上传的图片")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as archive:
        for path in files:
            archive.write(path, arcname=path.name)
    return len(images)


def family_by_key(schema: dict, key: str) -> dict | None:
    return next((family for family in schema.get("families", [])
                 if family.get("key") == key), None)


def default_values(family: dict) -> dict:
    """Flatten the form defaults the web UI would show on first open."""
    values: dict[str, Any] = {}
    form = family.get("form") or {}
    for section in form.get("sections") or []:
        for row in section.get("rows") or []:
            key = row.get("key")
            if key and row.get("kind") not in ("note", "shown"):
                values[key] = row.get("default", "")
    return values


def form_row(family: dict, key: str) -> dict:
    for section in (family.get("form") or {}).get("sections") or []:
        for row in section.get("rows") or []:
            if row.get("key") == key:
                return row
    return {}


def sample_size_for_megapixels(megapixels: str | float | None, family: dict | None = None) -> str:
    """Pick the preview long side closest to the chosen training megapixels.

    Fizgig previews otherwise keep their own default (1024 px) even when the
    dataset is trained at 0.25 MP.  Returning an empty string means the
    megapixels value is unusable and callers should keep the schema default.
    """
    try:
        mp = float(str(megapixels or "").strip())
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(mp) or mp <= 0:
        return ""
    target = math.sqrt(mp * 1_000_000)
    choices: list[tuple[float, str]] = []
    row = form_row(family, "SAMPLE_WIDTH") if family else {}
    for choice in row.get("choices") or []:
        text = str(choice).strip()
        try:
            val = float(text)
        except ValueError:
            continue
        if val > 0:
            choices.append((val, text))
    if not choices:
        choices = [(float(v), str(v)) for v in (512, 640, 768, 1024, 1280, 1536, 2048)]
    return min(choices, key=lambda item: abs(item[0] - target))[1]


def _family_value_keys(family: dict) -> set[str]:
    """Every setting the family's schema names, including preset-only ones."""
    keys = set(default_values(family))
    for preset in family.get("presets") or []:
        values = preset.get("values") if isinstance(preset, dict) else None
        if isinstance(values, dict):
            keys.update(str(key) for key in values)
    return keys


_INT_OVERRIDE_KEYS = {
    "NETWORK_DIM", "SAVE_EVERY_N_EPOCHS", "GRADIENT_ACCUMULATION",
    "SAMPLE_EVERY_N_EPOCHS", "MAX_TRAIN_EPOCHS", "SAMPLE_STEPS",
    "SAMPLE_HEIGHT", "SAMPLE_WIDTH", "SAMPLE_SEED", "SEED", "BATCH_SIZE",
    "KEEP_LAST_N_STATES", "LORA_LR_RATIO", "LOKR_FACTOR",
}
_FLOAT_OVERRIDE_KEYS = {
    "LEARNING_RATE", "NETWORK_ALPHA", "SAMPLE_CFG_SCALE",
    "FAMILY_TURBO_STRENGTH", "MAX_GRAD_NORM",
}
_BOOL_OVERRIDE_KEYS = {
    "ADAPTIVE_LR", "BUCKET_NO_UPSCALE", "ENABLE_BUCKET", "ENABLE_CACHE",
    "FACE_BOOST", "FAMILY_CONCEPT_BALANCE", "FAMILY_EDIT", "FAMILY_FAST_ID",
    "FAMILY_FT_FUSED", "FAMILY_MP_FACECROPS_FIRST", "FAMILY_MP_MANUAL",
    "FAMILY_PREVIEW_LOOK", "FAMILY_PREVIEW_SMALL", "FAMILY_REG_ON",
    "FAMILY_SLIDER_ULTRA", "FAMILY_SUBJECT_FIX", "FAMILY_TRAINING_ADAPTER",
    "FAMILY_TURBO_ON", "H3_CLIP_STILL", "H3_DISTILL", "H3_TRAIN_REFINER",
    "H3_TREAD", "KREA2_AUTO_RECAPTION", "KREA2_LOSS_WATCH",
    "KREA2_PER_IMAGE_LR", "KREA2_WARMUP_LOOK", "MASKED_TRAINING",
    "MINIMAX_IMAGE_LIKENESS_OPT", "MOSS_LORA_SFT", "MULTI_CAPTION",
    "RECAPTION_REVISE", "SAMPLE_AT_FIRST", "SAMPLE_CHECKPOINT",
    "SAMPLE_ENABLED", "SAMPLE_STRENGTHS", "SAVE_STATE",
    "SAVE_STATE_ON_TRAIN_END", "TRAINING_MAPS", "TRAIN_ATTENTION_ONLY",
    "ATTENTION_ONLY", "TRAIN_SUBFOLDERS",
    "TRAIN_SUBFOLDER_REPEATS",
}
# These are handled outside the form's numeric casts in Fizgig's own
# ``form.inputs``; accepting them even on a schema that omits the row keeps the
# existing sample-cadence behaviour intact.
_SPECIAL_OVERRIDE_KEYS = {"SAMPLE_EVERY_N_EPOCHS"}
# Presets can carry stale keys a family's driver does not actually expose
# (ACE-Step's presets still name precision and block swap, but its form has no
# such rows). These keys only apply when the family's form shows them.
_FORM_ONLY_OVERRIDE_KEYS = {
    "FAMILY_PRECISION", "COMPILE_BLOCKS", "BLOCKS_SWAP", "STAGE_MP",
    "MASKED_TRAINING",
}
_TRUE_WORDS = {"true", "1", "yes", "on", "y"}
_FALSE_WORDS = {"false", "0", "no", "off", "n"}


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _TRUE_WORDS:
            return True
        if text in _FALSE_WORDS:
            return False
    raise ValueError(f"应为布尔值，收到 {value!r}")


def _coerce_int(value: Any, *, minimum: int | None = None) -> int:
    if isinstance(value, bool):
        raise ValueError(f"应为整数，收到 {value!r}")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise ValueError(f"应为整数，收到 {value!r}")
        number = int(value)
    else:
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            # JSON sends 8.0 for an integral float often enough to accept it,
            # but never silently truncate 8.5.
            try:
                as_float = float(str(value).strip())
            except (TypeError, ValueError):
                raise ValueError(f"应为整数，收到 {value!r}") from None
            if not as_float.is_integer():
                raise ValueError(f"应为整数，收到 {value!r}")
            number = int(as_float)
    if minimum is not None and number < minimum:
        raise ValueError(f"不能小于 {minimum}，收到 {value!r}")
    return number


def _coerce_float(value: Any, *, minimum: float | None = None,
                  exclusive: bool = False) -> float:
    if isinstance(value, bool):
        raise ValueError(f"应为数字，收到 {value!r}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"应为数字，收到 {value!r}") from None
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"应为有限数字，收到 {value!r}")
    if minimum is not None and (number <= minimum if exclusive else number < minimum):
        relation = "大于" if exclusive else "不小于"
        raise ValueError(f"应{relation} {minimum}，收到 {value!r}")
    return number


def _precision_key(family: dict, choice: Any) -> str:
    """The trainer key a family's Base precision label stands for."""
    label = str(choice or "").strip()
    explicit = family.get("precision_labels")
    if isinstance(explicit, dict):
        for key, value in explicit.items():
            if label.casefold() == str(value).casefold():
                return str(key).lower()
    lowered = label.casefold()
    if lowered.startswith("auto") or "auto" in lowered:
        return "auto"
    if "hqq" in lowered:
        return "hqq"
    if "bf16" in lowered:
        return "bf16"
    if "int8" in lowered:
        return "int8"
    if "nf4" in lowered or "4-bit" in lowered or "4bit" in lowered:
        return "nf4"
    return ""


def _coerce_precision(family: dict, row: dict, value: Any) -> str:
    choices = [str(choice) for choice in (row.get("choices") or [])]
    raw = str(value or "").strip()
    for choice in choices:
        if raw.casefold() == choice.casefold():
            return choice
    aliases = {
        "auto": "auto", "bf16": "bf16", "fp8": "bf16",
        "int8": "int8", "8bit": "int8", "8-bit": "int8",
        "nf4": "nf4", "4bit": "nf4", "4-bit": "nf4",
        "hqq": "hqq",
    }
    wanted = aliases.get(raw.casefold(), "")
    if wanted:
        for choice in choices:
            if _precision_key(family, choice) == wanted:
                return choice
    raise ValueError(f"不是该系列支持的精度，收到 {value!r}")


def _coerce_choice(family: dict, key: str, row: dict, value: Any) -> str:
    choices = [str(choice) for choice in (row.get("choices") or [])]
    if not choices:
        return str(value).strip()
    if key == "FAMILY_PRECISION":
        return _coerce_precision(family, row, value)
    if key == "COMPILE_BLOCKS":
        if isinstance(value, bool):
            wanted = "on" if value else "off"
        else:
            wanted = str(value).strip().casefold()
        for choice in choices:
            if choice.casefold() == wanted:
                return choice
        raise ValueError(f"只能是 {' / '.join(choices)}，收到 {value!r}")
    if key == "STAGE_MP":
        text = str(value).strip()
        if isinstance(value, bool):
            text = "off" if not value else text
        if text.casefold() in {"off", "none", "false", "0", "0.0"}:
            off = next((choice for choice in choices if choice.casefold() == "off"), None)
            if off is not None:
                return off
        for choice in choices:
            if text.casefold() == choice.casefold():
                return choice
        try:
            wanted = float(text)
        except ValueError:
            wanted = None
        if wanted is not None:
            for choice in choices:
                try:
                    if float(choice) == wanted:
                        return choice
                except ValueError:
                    continue
        raise ValueError(f"只能是 {' / '.join(choices)}，收到 {value!r}")
    if key == "BLOCKS_SWAP":
        text = str(value).strip()
        if isinstance(value, bool):
            raise ValueError(f"应为 Auto 或 0-{max(0, int(family.get('n_blocks') or 0) - 2)} 的整数，收到 {value!r}")
        for choice in choices:
            if text.casefold() == choice.casefold():
                return choice
        if text.casefold().startswith("auto"):
            auto = next((choice for choice in choices
                         if choice.casefold().startswith("auto")), None)
            if auto is not None:
                return auto
        match = re.match(r"\d+", text)
        try:
            wanted = _coerce_int(match.group() if match else text, minimum=0)
        except ValueError as exc:
            raise ValueError(str(exc)) from None
        n_blocks = int(family.get("n_blocks") or 0)
        if n_blocks and wanted > max(0, n_blocks - 2):
            raise ValueError(f"不能超过 {max(0, n_blocks - 2)}，收到 {value!r}")
        exact = next((choice for choice in choices if choice == str(wanted)), None)
        if exact is not None:
            return exact
        labelled = next((choice for choice in choices if choice.startswith(f"{wanted} ")), None)
        if labelled is not None:
            return labelled
        # ``swap_blocks`` in Fizgig's launch reads a bare number even when the
        # combo's long label is not present in this schema revision.
        return str(wanted)
    raw = str(value).strip()
    for choice in choices:
        if raw == choice:
            return choice
    folded = raw.casefold()
    for choice in choices:
        if folded == choice.casefold():
            return choice
    raise ValueError(f"只能是 {' / '.join(choices)}，收到 {value!r}")


def _normalize_override(family: dict, key: str, value: Any) -> Any:
    row = form_row(family, key)
    kind = str(row.get("kind") or "")
    if kind == "check":
        return _coerce_bool(value)
    if kind in ("choice", "radio", "combo"):
        return _coerce_choice(family, key, row, value)
    if kind == "cadence" or key in _INT_OVERRIDE_KEYS:
        minimum = 0 if key == "SAMPLE_EVERY_N_EPOCHS" else 1
        return _coerce_int(value, minimum=minimum)
    if key in _FLOAT_OVERRIDE_KEYS:
        if key == "LEARNING_RATE":
            return _coerce_float(value, minimum=0.0, exclusive=True)
        return _coerce_float(value, minimum=0.0)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    return str(value).strip()


def normalize_known_override(key: str, value: Any) -> Any:
    """Best-effort typing when no family schema is reachable.

    The real schema is authoritative for enums and bounds; this keeps the
    obvious booleans and numbers from being echoed as truthy strings while
    offline.
    """
    if key in _BOOL_OVERRIDE_KEYS:
        return _coerce_bool(value)
    if key in _INT_OVERRIDE_KEYS:
        minimum = 0 if key == "SAMPLE_EVERY_N_EPOCHS" else 1
        return _coerce_int(value, minimum=minimum)
    if key in _FLOAT_OVERRIDE_KEYS:
        if key == "LEARNING_RATE":
            return _coerce_float(value, minimum=0.0, exclusive=True)
        return _coerce_float(value, minimum=0.0)
    return value


def resolve_train_overrides(family: dict, overrides: dict[str, Any] | None) -> tuple[dict, list[str], list[str]]:
    """Validate overrides against one family's form schema.

    Returns ``(applied, ignored, warnings)``. A key the family does not show
    is ignored, as is a value whose type or enum token the family cannot take.
    """
    applied: dict[str, Any] = {}
    unknown: list[str] = []
    invalid: list[str] = []
    warnings: list[str] = []
    supported = _family_value_keys(family)
    for raw_key, value in (overrides or {}).items():
        key = str(raw_key)
        row = form_row(family, key)
        if not row and key in _FORM_ONLY_OVERRIDE_KEYS:
            unknown.append(key)
            continue
        if not row and key not in supported and key not in _SPECIAL_OVERRIDE_KEYS:
            unknown.append(key)
            continue
        if value is None:
            continue
        try:
            applied[key] = _normalize_override(family, key, value)
        except ValueError as exc:
            invalid.append(key)
            warnings.append(f"overrides 取值无效，已忽略：{key}（{exc}）")
    ignored = unknown + invalid
    if unknown:
        warnings.insert(0, f"未知 overrides 已忽略：{', '.join(unknown)}")
    return applied, ignored, warnings


def edit_kind_label(family: dict) -> str:
    """The family's FAMILY_KIND label that means Edit LoRA, or ""."""
    row = form_row(family, "FAMILY_KIND")
    choices = [choice for choice in (row.get("choices") or []) if isinstance(choice, str)]
    sets = row.get("sets") or {}
    for choice in choices:
        if isinstance(sets.get(choice), dict) and sets[choice].get("FAMILY_EDIT"):
            return choice
    for choice in choices:
        if "edit" in choice.lower():
            return choice
    return ""


def build_train_values(schema: dict, family_key: str, *, lora_name: str,
                       epochs: int, megapixels: str = "", preset: str = "",
                       sample_prompt: str | list[str] = "",
                       train_mode: str = "t2i", edit_instruction: str = "",
                       edit_dir: str = "",
                       overrides: dict[str, Any] | None = None) -> tuple[dict, dict]:
    family = family_by_key(schema, family_key)
    if family is None:
        choices = ", ".join(f.get("key", "?") for f in schema.get("families", []))
        raise FizgigError(f"未知训练系列 {family_key!r}；可选：{choices}")
    values = default_values(family)
    presets = family.get("presets") or []
    chosen = next((item for item in presets if item.get("name") == preset), None)
    if chosen is None and presets:
        chosen = presets[0]
    if chosen:
        values.update(chosen.get("values") or {})
    values.update({
        "LORA_NAME": _safe_name(lora_name) or "lora",
        "MAX_TRAIN_EPOCHS": str(max(1, int(epochs))),
        "FAMILY_KIND": "standard",
        "TRAIN_SUBFOLDERS": False,
        "DATASET_CAPTION_EXT": ".txt",
        "ENABLE_BUCKET": True,
        "SAMPLE_ENABLED": False,
    })
    if train_mode == "i2i":
        label = edit_kind_label(family)
        if not label:
            raise FizgigError(f"{family.get('display_name') or family_key} 不支持 Edit LoRA")
        if not edit_dir:
            raise FizgigError("i2i 训练缺少 originals 控制目录")
        values.update({
            "FAMILY_KIND": label,
            "FAMILY_EDIT": True,
            "FAMILY_EDIT_DIR": str(edit_dir),
            "FAMILY_EDIT_CAPTION": str(edit_instruction or ""),
        })
        if "FAMILY_EDIT_PICTURES" in values:
            values["FAMILY_EDIT_PICTURES"] = "The photo only"
    if megapixels:
        values["DATASET_MEGAPIXELS"] = str(megapixels)
        sample_side = sample_size_for_megapixels(megapixels, family)
        if sample_side and (form_row(family, "SAMPLE_WIDTH") or "SAMPLE_WIDTH" in values):
            values["SAMPLE_WIDTH"] = sample_side
            if form_row(family, "SAMPLE_HEIGHT") or "SAMPLE_HEIGHT" in values:
                values["SAMPLE_HEIGHT"] = sample_side
    prompts = normalise_prompts(sample_prompt, dedupe=(train_mode != "i2i"))
    if prompts:
        values["SAMPLE_PROMPT"] = "\n".join(prompts)
    applied, _ignored, _warnings = resolve_train_overrides(family, overrides)
    values.update(applied)
    return family, values


def plan_train_cmd(plan: dict | None) -> str:
    """The training stage's command line, for previews and assertions.

    Fizgig answers ``/api/plan`` with ``stages[].cmd``; some builds also
    expose a flat ``train_cmd``. Keep whichever is present.
    """
    if not isinstance(plan, dict):
        return ""
    flat = plan.get("train_cmd")
    if isinstance(flat, str) and flat.strip():
        return flat.strip()
    for stage in plan.get("stages") or []:
        if not isinstance(stage, dict):
            continue
        name = str(stage.get("name") or "").casefold()
        if name not in {"training", "train"} and "training" not in name:
            continue
        cmd = stage.get("cmd")
        if isinstance(cmd, str):
            return cmd.strip()
        if isinstance(cmd, (list, tuple)):
            return " ".join(str(part) for part in cmd).strip()
    return ""


def make_upload_zip(dataset_dir: Path) -> Path:
    """Create a temporary zip for an upload; caller removes it."""
    handle = tempfile.NamedTemporaryFile(prefix="fizgig-", suffix=".zip", delete=False)
    handle.close()
    path = Path(handle.name)
    try:
        build_dataset_zip(dataset_dir, path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path
