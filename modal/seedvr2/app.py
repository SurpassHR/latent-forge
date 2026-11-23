"""Dedicated headless ComfyUI + SeedVR2 worker for Studio.

Deploy with:
    modal deploy modal/seedvr2/app.py

Then create a proxy token and save its URL/token in Studio's upscale settings.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time

from pathlib import Path

import modal


APP_NAME = "lora-seedvr2"
COMFY_DIR = "/opt/ComfyUI"
MODEL_DIR = "/models/SEEDVR2"
COMFY_COMMIT = "b15932a526cc935e81ac021feecaa906d42b3cbc"
SEEDVR2_COMMIT = "4490bd1f482e026674543386bb2a4d176da245b9"

workspace = modal.Volume.from_name("lora-seedvr2-models", create_if_missing=True)

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("git", "git-lfs", "libgl1", "libglib2.0-0", "ffmpeg", "build-essential")
    .pip_install(
        "torch==2.7.1",
        "torchvision==0.22.1",
        index_url="https://download.pytorch.org/whl/cu126",
    )
    .run_commands(
        f"git clone https://github.com/SurpassHR/ComfyUI-Playground.git {COMFY_DIR}",
        f"cd {COMFY_DIR} && git checkout {COMFY_COMMIT}",
        f"cd {COMFY_DIR} && python -m pip install -r requirements.txt",
        f"git clone https://github.com/numz/ComfyUI-SeedVR2_VideoUpscaler.git "
        f"{COMFY_DIR}/custom_nodes/seedvr2_videoupscaler",
        f"cd {COMFY_DIR}/custom_nodes/seedvr2_videoupscaler && git checkout {SEEDVR2_COMMIT}",
        f"cd {COMFY_DIR} && python -m pip install -r custom_nodes/seedvr2_videoupscaler/requirements.txt",
    )
)


def download_models():
    from huggingface_hub import hf_hub_download

    target = Path(MODEL_DIR)
    target.mkdir(parents=True, exist_ok=True)
    files = [
        ("numz/SeedVR2_comfyUI", "seedvr2_ema_3b_fp8_e4m3fn.safetensors"),
        ("Comfy-Org/SeedVR2", "vae/seedvr2_ema_vae_fp16.safetensors"),
    ]
    for repo_id, filename in files:
        path = hf_hub_download(
            repo_id=repo_id, filename=filename, local_dir=str(target),
            token=os.environ.get("HF_TOKEN"),
        )
        dest = target / Path(filename).name
        if Path(path).resolve() != dest.resolve() and Path(path).is_file():
            shutil.copy2(path, dest)
    workspace.commit()


image = image.run_function(download_models, volumes={"/models": workspace})
app = modal.App(APP_NAME, image=image)


def _wait_port(port: int, timeout: float = 600.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket() as sock:
            sock.settimeout(1.0)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.5)
    raise TimeoutError(f"ComfyUI did not become ready on port {port}")


@app.cls(gpu="T4", max_containers=1, scaledown_window=300, startup_timeout=900,
         volumes={"/models": workspace})
class ComfyUI:
    @modal.enter()
    def start(self):
        model_link = Path(COMFY_DIR) / "models" / "SEEDVR2"
        model_link.parent.mkdir(parents=True, exist_ok=True)
        if model_link.is_symlink() or model_link.exists():
            if model_link.is_symlink():
                model_link.unlink()
            elif model_link.is_dir():
                shutil.rmtree(model_link)
        model_link.symlink_to(MODEL_DIR, target_is_directory=True)
        self.proc = subprocess.Popen(
            ["python", "main.py", "--listen", "0.0.0.0", "--port", "8000",
             "--disable-auto-launch"],
            cwd=COMFY_DIR,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        _wait_port(8000, timeout=600.0)

    @modal.web_server(8000, startup_timeout=600, requires_proxy_auth=True)
    def ui(self):
        pass

    @modal.exit()
    def stop(self):
        proc = getattr(self, "proc", None)
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
