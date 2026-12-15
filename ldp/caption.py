"""Caption stage: local VLM captioning through an OpenAI-compatible server.

Works with `ldp serve` (llama.cpp llama-server), LM Studio, and OpenAI-compatible
providers exposing Chat Completions or Responses with image input support.
"""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import time

from pathlib import Path
from typing import Any

import requests

from PIL import Image
from tqdm import tqdm

from .media import IMAGE_EXTS
from .normalize import variant_for
from .schemes import caption_prompt_for, short_style_caption

# JoyCaption Beta One official usage: system "You are a helpful image captioner.",
# temperature 0.6, top_p 0.9 (fancyfeast/llama-joycaption-beta-one-hf-llava model card).
SYSTEM_PROMPT = "You are a helpful image captioner."
DEFAULT_MAX_EDGE = max(256, int(os.environ.get("LDS_CAPTION_MAX_EDGE", "768")))
# Reasoning tokens share the completion budget with the final caption.  A
# 512-token setting can otherwise finish with reasoning only and no text.
REASONING_MIN_TOKENS = 2048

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
        scheme: str = "",
        api_key: str = "",
        wire_api: str = "chat-completions",
        request_headers: dict[str, str] | None = None,
        reasoning_effort: str = "",
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.scheme = scheme
        self.prompt = (custom_prompt
                       or caption_prompt_for(scheme, mode)
                       or CAPTION_MODES.get(mode, CAPTION_MODES["long"]))
        self.reasoning_effort = str(reasoning_effort or "").strip()
        self.max_tokens = max(int(max_tokens), REASONING_MIN_TOKENS) \
            if self.reasoning_effort else int(max_tokens)
        self.temperature = temperature
        self.top_p = top_p
        self.timeout = timeout
        self.max_edge = max(0, int(max_edge))
        self.api_key = str(api_key or "").strip()
        self.wire_api = "responses" if str(wire_api or "").lower() == "responses" \
            else "chat-completions"
        self.request_headers = {
            str(key): str(value) for key, value in (request_headers or {}).items()
            if str(key).strip() and str(value).strip()
        }

    def _headers(self) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        headers.update(self.request_headers)
        return headers

    def check_server(self) -> str:
        """Verify the server is up; resolve model id if not given."""
        resp = requests.get(f"{self.base_url}/models", timeout=10,
                            headers=self._headers())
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

    @staticmethod
    def _response_text(payload: Any) -> str:
        """Read both Chat Completions and Responses API result shapes."""
        if not isinstance(payload, dict):
            return ""
        direct = payload.get("output_text")
        if isinstance(direct, str) and direct.strip():
            return direct
        choices = payload.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message") if isinstance(choices[0], dict) else None
            content = message.get("content") if isinstance(message, dict) else None
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                return "\n".join(
                    str(item.get("text") or "") for item in content
                    if isinstance(item, dict) and item.get("text")
                )
        output = payload.get("output")
        if not isinstance(output, list):
            return ""
        parts: list[str] = []
        for item in output:
            if not isinstance(item, dict):
                continue
            content = item.get("content")
            if not isinstance(content, list):
                continue
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") in {"output_text", "text"} and part.get("text"):
                    parts.append(str(part["text"]))
        return "\n".join(parts)

    def caption_image(self, image_path: Path) -> str:
        try:
            data_uri = self._data_uri(image_path)
        except Exception as exc:  # noqa: BLE001 - a broken file must not kill the batch
            raise RuntimeError(
                f"cannot read image {image_path.name}: {exc}") from exc
        if self.wire_api == "responses":
            endpoint = f"{self.base_url}/responses"
            payload = {
                "model": self.model,
                "instructions": SYSTEM_PROMPT,
                "input": [{
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": self.prompt},
                        {"type": "input_image", "image_url": data_uri},
                    ],
                }],
                "max_output_tokens": self.max_tokens,
                "stream": False,
            }
            if self.reasoning_effort:
                payload["reasoning"] = {"effort": self.reasoning_effort}
        else:
            endpoint = f"{self.base_url}/chat/completions"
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
            if self.reasoning_effort:
                payload["reasoning_effort"] = self.reasoning_effort
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                resp = requests.post(
                    endpoint, json=payload, timeout=self.timeout,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                text = self._response_text(resp.json())
                text = " ".join(text.split())  # collapse newlines/extra spaces
                if self.scheme == "style":
                    # content only: the shared look must live in the adapter,
                    # and the place has to stay so white art does not become
                    # "the style" (#see ldp/schemes short_style_caption)
                    text = short_style_caption(
                        text, background=_background_hint(image_path))
                if not text.strip():
                    # a degraded server can answer 200 with nothing usable;
                    # treat it as a failed attempt instead of writing a blank row
                    raise ValueError("empty caption in response")
                return text
            except Exception as exc:  # noqa: BLE001 - network/model errors are retryable
                last_exc = exc
                time.sleep(3.0 * (attempt + 1))
        raise RuntimeError(f"captioning failed for {image_path.name}: {last_exc}")


def _background_hint(image_path: Path) -> str:
    """"plain white background" for an overwhelmingly white picture.

    A style set dominated by white-background art teaches the adapter that
    white *is* the style unless the caption says the background is a thing,
    so the caption stage states it explicitly.
    """
    try:
        with Image.open(image_path) as source:
            image = source.convert("RGB")
            image.thumbnail((96, 96), Image.Resampling.BILINEAR)
            pixels = image.load()
            white = 0
            for y in range(image.height):
                for x in range(image.width):
                    r, g, b = pixels[x, y]
                    if r >= 240 and g >= 240 and b >= 240:
                        white += 1
            total = image.width * image.height
    except OSError:
        return ""
    return "plain white background" if total and white / total >= 0.45 else ""


def caption_dir(
    raw_dir: Path,
    base_url: str,
    model: str = "",
    mode: str = "long",
    max_tokens: int = 512,
    overwrite: bool = False,
    variant: str = "auto",
    max_edge: int = DEFAULT_MAX_EDGE,
    scheme: str = "",
    api_key: str = "",
    wire_api: str = "chat-completions",
    request_headers: dict[str, str] | None = None,
    reasoning_effort: str = "",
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

    options = {
        "model": model, "mode": mode, "max_tokens": max_tokens,
    }
    options["max_edge"] = max_edge
    if api_key:
        options["api_key"] = api_key
    options["wire_api"] = wire_api
    if request_headers:
        options["request_headers"] = request_headers
    if reasoning_effort:
        options["reasoning_effort"] = reasoning_effort
    if scheme:
        options["scheme"] = scheme
    client = CaptionClient(base_url, **options)
    resolved_model = client.check_server()
    print(f"[caption] server {base_url} model={resolved_model} mode={mode}")

    raw_images = sorted(
        p for p in raw_dir.iterdir()
        if p.suffix.lower() in IMAGE_EXTS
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
                  "server": base_url, "model": resolved_model, "mode": mode,
                  "scheme": scheme or ""})

    failed = 0
    failed_files: list[dict] = []
    iterator = tqdm(todo, desc="caption", unit="img") if progress is None else todo
    for idx, (name, path) in enumerate(iterator, 1):
        if progress:
            progress({"type": "caption_begin", "file": name, "index": idx,
                      "total": len(todo)})
        try:
            text = client.caption_image(path)
            results[name] = {"caption": text, "mode": mode, "model": resolved_model}
        except Exception as exc:  # noqa: BLE001 - one bad image must not abort the rest
            print(f"\n  {exc}", file=sys.stderr)
            failed += 1
            failed_files.append({"file": name, "path": path, "error": str(exc)})
            if progress:
                progress({"type": "caption_error", "file": name,
                          "error": str(exc)})
            continue
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
        if progress:
            progress({"type": "caption_image", "done": idx, "total": len(todo),
                      "file": name, "caption": text})

    # A model server can hiccup on the last request after a long batch. Retry
    # failed files once with the same warmed client before declaring them lost.
    for item in list(failed_files):
        time.sleep(1.5)
        name, path = item["file"], item["path"]
        if progress:
            progress({"type": "caption_retry", "file": name})
        try:
            text = client.caption_image(path)
        except Exception as exc:  # noqa: BLE001
            item["error"] = str(exc)
            continue
        results[name] = {"caption": text, "mode": mode, "model": resolved_model}
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
        failed_files.remove(item)
        failed = max(0, failed - 1)
        if progress:
            progress({"type": "caption_image", "done": len(todo) - len(failed_files),
                      "total": len(todo), "file": name, "caption": text})
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(f"[caption] done: {len(results)} captions, {failed} failed -> {out_path}")
    if progress:
        progress({"type": "caption_done", "ok": len(todo) - failed, "failed": failed,
                  "failed_files": failed_files, "total_captions": len(results)})
    return out_path
