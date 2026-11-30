"""Serve stage: launch llama.cpp llama-server with the local JoyCaption GGUFs."""

from __future__ import annotations

import os
import shutil
import subprocess
import time

from pathlib import Path

import requests

DEFAULT_PORT = 8765


def models_dir(root: Path) -> Path:
    """Where the GGUFs live: ``<root>/models``, else a sibling pipeline checkout.

    The single copy of this rule (``server.py`` used to keep its own); the web
    backend, the MCP server and anything else that starts a local caption
    service must agree on it.

    ``LDS_MODELS_DIR`` wins when set: models often outlive the checkout that
    downloaded them (moved project, shared HuggingFace cache), and guessing from
    relative paths breaks the moment the folder moves.
    """
    root = Path(root)
    override = os.environ.get("LDS_MODELS_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    local = root / "models"
    if local.is_dir():
        return local
    sibling = root.parent / "lora-dataset-pipeline" / "models"
    return sibling if sibling.is_dir() else local


def find_models(models_dir: Path, model: str = "", mmproj: str = "") -> tuple[Path, Path]:
    """Locate (model_gguf, mmproj_gguf) in models_dir."""
    ggufs = sorted(models_dir.glob("*.gguf"))
    mmprojs = [g for g in ggufs if "mmproj" in g.name.lower()]
    mains = [g for g in ggufs if "mmproj" not in g.name.lower()]
    if model:
        main = Path(model).expanduser()
        if not main.is_absolute():
            main = models_dir / main
        if not main.exists():
            raise FileNotFoundError(f"model {model} not found in {models_dir}")
    else:
        # prefer Q4_K (best size/quality balance for 16GB Macs)
        q4 = [g for g in mains if "Q4_K" in g.name]
        main = (q4 or mains)[-1] if mains else None
        if main is None:
            raise FileNotFoundError(
                f"no .gguf model in {models_dir}; download one first (see README) "
                "or point LDS_MODELS_DIR at an existing models folder"
            )
    if mmproj:
        encoder = Path(mmproj).expanduser()
        if not encoder.is_absolute():
            encoder = models_dir / encoder
        if not encoder.exists():
            raise FileNotFoundError(f"mmproj {mmproj} not found in {models_dir}")
        return main, encoder
    if not mmprojs:
        raise FileNotFoundError(
            f"no mmproj-*.gguf (vision encoder) in {models_dir}; "
            "JoyCaption needs both the model and its mmproj file"
        )
    return main, mmprojs[0]


class LlamaServer:
    """Manage a llama-server subprocess; use as a context manager."""

    def __init__(self, model: Path, mmproj: Path, port: int = DEFAULT_PORT, ctx: int = 8192,
                 binary: str = ""):
        binary = str(binary or "").strip() or shutil.which("llama-server")
        if not binary:
            raise FileNotFoundError("llama-server not on PATH (brew install llama.cpp)")
        self.url = f"http://127.0.0.1:{port}/v1"
        self.proc = subprocess.Popen(
            [
                binary,
                "-m", str(model),
                "--mmproj", str(mmproj),
                "--host", "127.0.0.1",
                "--port", str(port),
                "-ngl", "999",  # offload everything to Metal
                "-c", str(ctx),
                # Caption batches are sequential, and llama-server's KV is
                # unified across slots: with the default -np 4 the leftovers of
                # earlier captions stay cached in one 4k-token budget until a
                # request late in a long batch gets squeezed out. One slot with
                # a roomier cache (a JoyCaption image prompt is ~900 tokens)
                # keeps the whole batch predictable.
                "-np", "1",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def wait_ready(self, timeout: float = 600.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"llama-server exited early with code {self.proc.returncode}")
            try:
                r = requests.get(f"{self.url}/models", timeout=3)
                if r.status_code == 200:
                    return
            except requests.RequestException:
                pass
            time.sleep(1.0)
        raise TimeoutError("llama-server did not become ready in time")

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def __enter__(self):
        self.wait_ready()
        return self

    def __exit__(self, *exc):
        self.stop()
