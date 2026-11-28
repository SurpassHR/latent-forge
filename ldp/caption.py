"""Caption stage: local VLM captioning through an OpenAI-compatible server.

Works with `ldp serve` (llama.cpp llama-server) and with LM Studio's local
server — anything exposing POST /v1/chat/completions with image_url support.
No cloud APIs, no multimodal LLM services: everything runs on this machine.
"""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import time

from pathlib import Path

import requests

from PIL import Image
from tqdm import tqdm

from .normalize import variant_for

# JoyCaption Beta One official usage: system "You are a helpful image captioner.",
# temperature 0.6, top_p 0.9 (fancyfeast/llama-joycaption-beta-one-hf-llava model card).
SYSTEM_PROMPT = "You are a helpful image captioner."
DEFAULT_MAX_EDGE = max(256, int(os.environ.get("LDS_CAPTION_MAX_EDGE", "768")))

CAPTION_MODES = {
    "long": "Write a long descriptive caption for this image in a formal tone.",
    "casual": "Write a descriptive caption for this image in a casual tone.",
    "booru": "Write a list of Booru tags for this image.",
    "sd": "Write a short Stable Diffusion prompt for this image.",
}


class CaptionClient:
    def __init__(
        self,
        base_url: str,
        model: str = "",
        mode: str = "long",
        max_tokens: int = 512,
        temperature: float = 0.6,
        top_p: float = 0.9,
        timeout: float = 180.0,
        custom_prompt: str = "",
        max_edge: int = DEFAULT_MAX_EDGE,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.prompt = custom_prompt or CAPTION_MODES.get(mode, CAPTION_MODES["long"])
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.top_p = top_p
        self.timeout = timeout
        self.max_edge = max(0, int(max_edge))

    def check_server(self) -> str:
        """Verify the server is up; resolve model id if not given."""
        resp = requests.get(f"{self.base_url}/models", timeout=10)
        resp.raise_for_status()
        models = [m["id"] for m in resp.json().get("data", [])]
        if self.model:
            if models and self.model not in models:
                print(f"[caption] warning: {self.model!r} not in server models {models}")
            return self.model
        if models:
            return models[0]
        return "local-vlm"

    def _data_uri(self, image_path: Path) -> str:
        """Downscale the VLM input; the training pixels stay untouched."""
        with Image.open(image_path) as source:
            image = source.convert("RGB")
            if image.width > self.max_edge or image.height > self.max_edge:
                image.thumbnail((self.max_edge, self.max_edge), Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=92, subsampling=0)
        return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()

    def caption_image(self, image_path: Path) -> str:
        data_uri = self._data_uri(image_path)
        payload = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "stream": False,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": data_uri}},
                        {"type": "text", "text": self.prompt},
                    ],
                },
            ],
        }
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                resp = requests.post(
                    f"{self.base_url}/chat/completions", json=payload, timeout=self.timeout
                )
                resp.raise_for_status()
                text = resp.json()["choices"][0]["message"]["content"]
                return " ".join(text.split())  # collapse newlines/extra spaces
            except Exception as exc:  # noqa: BLE001 - network/model errors are retryable
                last_exc = exc
                time.sleep(3.0 * (attempt + 1))
        raise RuntimeError(f"captioning failed for {image_path.name}: {last_exc}")


def caption_dir(
    raw_dir: Path,
    base_url: str,
    model: str = "",
    mode: str = "long",
    max_tokens: int = 512,
    overwrite: bool = False,
    variant: str = "auto",
    max_edge: int = DEFAULT_MAX_EDGE,
    progress=None,
) -> Path:
    """Caption every image in raw_dir, writing captions.json incrementally.

    ``variant="auto"`` captions the pixels build will actually ship:
    ``_hr`` > ``_norm`` > raw.  This keeps captions aligned after upscaling and
    cropping instead of describing the pre-crop source.
    """
    out_path = raw_dir / "captions.json"
    results: dict[str, dict] = {}
    if out_path.exists() and not overwrite:
        results = json.loads(out_path.read_text())

    client = CaptionClient(base_url, model=model, mode=mode, max_tokens=max_tokens,
                           max_edge=max_edge)
    resolved_model = client.check_server()
    print(f"[caption] server {base_url} model={resolved_model} mode={mode}")

    raw_images = sorted(
        p for p in raw_dir.iterdir()
        if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
    )
    images: list[tuple[str, Path]] = []
    for p in raw_images:
        if variant == "auto":
            path, _ = variant_for(raw_dir, p.name)
        elif variant in {"hr", "norm"}:
            candidate = raw_dir / f"_{variant}" / p.name
            path = candidate if candidate.is_file() else p
        else:
            path = p
        images.append((p.name, path))
    todo = [(name, path) for name, path in images
            if overwrite or name not in results]
    print(f"[caption] {len(todo)} to caption ({len(images) - len(todo)} already done)")
    if progress:
        progress({"type": "caption_start", "total": len(todo),
                  "already_done": len(images) - len(todo),
                  "server": base_url, "model": resolved_model, "mode": mode})

    failed = 0
    iterator = tqdm(todo, desc="caption", unit="img") if progress is None else todo
    for idx, (name, path) in enumerate(iterator, 1):
        if progress:
            progress({"type": "caption_begin", "file": name, "index": idx,
                      "total": len(todo)})
        try:
            text = client.caption_image(path)
            results[name] = {"caption": text, "mode": mode, "model": resolved_model}
        except RuntimeError as exc:
            print(f"\n  {exc}", file=sys.stderr)
            failed += 1
            continue
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
        if progress:
            progress({"type": "caption_image", "done": idx, "total": len(todo),
                      "file": name, "caption": text})
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(f"[caption] done: {len(results)} captions, {failed} failed -> {out_path}")
    if progress:
        progress({"type": "caption_done", "ok": len(todo) - failed, "failed": failed,
                  "total_captions": len(results)})
    return out_path
