"""Generate varied Fizgig preview prompts from a dataset's captions.

Fizgig accepts one ``SAMPLE_PROMPT`` per line, so the Studio stores prompts as
a list and joins them only at the Fizgig boundary.  The generator talks to the
same OpenAI-compatible provider/model that the in-app agent uses; secrets stay
on the server.
"""

from __future__ import annotations

import json
import re
import uuid

from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

import requests

from . import schemes as scheme_mod


MAX_PROMPTS = 12
MAX_PROMPT_CHARS = 2000
MAX_CAPTION_CHARS = 420
DEFAULT_TIMEOUT = 60.0


class SamplePromptError(RuntimeError):
    """A prompt-generation request that can be shown to the user."""


def normalise_prompts(value: str | Iterable[str] | None, *,
                      limit: int = MAX_PROMPTS) -> list[str]:
    """Trim, de-duplicate and cap prompts while preserving their order.

    Strings are split on newlines, so the old single ``sample_prompt`` field
    and the new list field share one representation.  Numbering/bullets and
    wrapping quotes are removed because models add them despite instructions.
    """
    if value is None:
        return []
    if isinstance(value, str):
        rows: list[Any] = value.splitlines()
    else:
        rows = []
        for item in value:
            if item is None:
                continue
            rows.extend(str(item).splitlines())
    prompts: list[str] = []
    seen: set[str] = set()
    for row in rows:
        line = str(row or "").strip()
        line = re.sub(r"^(?:[-*\u2022]\s+|\d+[.)\u3001]\s*)", "", line)
        line = line.strip().strip("`\"'\u201c\u201d")
        line = re.sub(r"\s+", " ", line).strip()
        if len(line) < 3:
            continue
        line = line[:MAX_PROMPT_CHARS].rstrip()
        key = line.casefold()
        if key in seen:
            continue
        seen.add(key)
        prompts.append(line)
        if len(prompts) >= max(1, limit):
            break
    return prompts


def ensure_trigger(prompt: str, trigger: str) -> str:
    """Put the dataset trigger at the start of a preview prompt.

    A trigger at the end still conditions the image, but LoRA previews are
    much more reliable when it is the first token.  Existing occurrences are
    moved rather than duplicated.
    """
    prompt = str(prompt or "").strip()
    trigger = str(trigger or "").strip()
    if not prompt or not trigger or prompt.casefold().startswith(trigger.casefold()):
        return prompt
    pattern = re.compile(rf"(?<!\w){re.escape(trigger)}(?!\w)", re.I)
    rest = pattern.sub("", prompt, count=1)
    rest = re.sub(r"^[\s,\uff0c]+|[\s,\uff0c]+$", "", rest).strip()
    return f"{trigger}, {rest}" if rest else trigger


SAMPLE_PROMPT_INDEX = re.compile(r"_e\d+_(\d+)(?=_|\.|$)", re.I)


def prompt_for_sample(sample_name: str, prompts: list[str] | None) -> str:
    """Resolve the preview prompt a Fizgig sample belongs to.

    Fizgig names previews ``<lora>_e000003_02_<stamp>_<seed>.png``; the number
    after the epoch is the zero-based prompt index.  Fizgig's ``/api/samples``
    does not always echo the prompt, so the queue and the volume-recovery path
    both use this to avoid showing the whole prompt list on one sample.
    """
    match = SAMPLE_PROMPT_INDEX.search(str(sample_name or ""))
    if not match or not prompts:
        return ""
    index = int(match.group(1))
    return prompts[index] if 0 <= index < len(prompts) else ""


def prompts_for_trigger(value: str | Iterable[str] | None, trigger: str) -> list[str]:
    """Normalise a prompt list and ensure every line starts with the trigger."""
    return [ensure_trigger(prompt, trigger) for prompt in normalise_prompts(value)]


def retarget_trigger(prompt: str, old_trigger: str, new_trigger: str) -> str:
    """Move an existing prompt from one dataset trigger to another."""
    prompt = str(prompt or "").strip()
    old_trigger = str(old_trigger or "").strip()
    new_trigger = str(new_trigger or "").strip()
    if old_trigger and old_trigger.casefold() != new_trigger.casefold():
        pattern = re.compile(rf"(?<!\w){re.escape(old_trigger)}(?!\w)", re.I)
        prompt = pattern.sub("", prompt, count=1)
        prompt = re.sub(r"^[\s,\uff0c]+|[\s,\uff0c]+$", "", prompt).strip()
    return ensure_trigger(prompt, new_trigger)


def _read_json(path: Path, fallback: Any) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return fallback


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().casefold() in {"1", "true", "yes", "on"}
    return bool(value)


_INSTRUCTION_START = re.compile(
    r"^(?:please\s+)?(?:remove|erase|eliminate|delete|replace|restore|"
    r"reconstruct|reveal|convert|transform|change|make|turn|edit|modify|"
    r"adjust|apply|add|insert|keep|leave|preserve|retain|redraw|reimagine|"
    r"stylize|stylise|render|enhance|upscale|denoise|sharpen|crop|resize|"
    r"swap|blend|uncensor|decensor|fix|clean|paint|draw)\b",
    re.I,
)
_CJK_INSTRUCTION_START = re.compile(
    r"^(?:请)?(?:移除|去掉|去除|删除|替换|恢复|重建|转换|改变|修改|调整|"
    r"应用|添加|插入|保留|保持|重绘|增强|修复|放大|裁剪|消除|揭开|露出|"
    r"遮盖|打码|去码)"
)


def _looks_like_edit_instruction(text: str) -> bool:
    """Whether a caption reads like an i2i edit command rather than content."""
    value = str(text or "").strip().strip("\"'`")
    if not value:
        return False
    return bool(_INSTRUCTION_START.match(value) or _CJK_INSTRUCTION_START.match(value))


def _instruction_texts(info: dict, cfg: dict, items: list[Any]) -> set[str]:
    """Instruction text that must never become subject context."""
    values: list[Any] = [info.get("edit_instruction"), cfg.get("edit_instruction")]
    for item in items:
        if not isinstance(item, dict):
            continue
        marker = item.get("instruction")
        if isinstance(marker, str):
            values.append(marker)
        values.append(item.get("instruction_text"))
        values.append(item.get("edit_instruction"))
    return {
        re.sub(r"\s+", " ", str(value or "")).strip().strip("\"'`").casefold()
        for value in values
        if str(value or "").strip()
    }


def dataset_prompt_context(dataset_dir: Path, *, limit: int = 8) -> dict:
    """Subject clues for the model: trigger, captions and source tags."""
    info = _read_json(Path(dataset_dir) / "dataset_info.json", {})
    if not isinstance(info, dict):
        info = {}
    cfg = info.get("cfg") if isinstance(info.get("cfg"), dict) else {}
    trigger = str(info.get("trigger") or cfg.get("trigger") or "").strip()
    scheme = scheme_mod.normalize(str(info.get("scheme") or cfg.get("scheme") or ""))
    if not scheme_mod.uses_trigger(scheme):
        trigger = ""
    dataset_type = str(info.get("type") or cfg.get("type") or "").strip().casefold()
    instruction_mode = _truthy(info.get("instruction_mode")) or _truthy(
        cfg.get("instruction_mode"))
    raw_items = _read_json(Path(dataset_dir) / "items.json", [])
    if not isinstance(raw_items, list):
        raw_items = []
    instructions = _instruction_texts(info, cfg, raw_items)
    captions: list[str] = []
    tags: list[str] = []
    seen_tags: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        caption = re.sub(r"\s+", " ", str(item.get("caption") or "")).strip()
        marker = item.get("instruction")
        explicit_instruction = (
            marker.strip().casefold() not in {"", "0", "false", "no", "off"}
            if isinstance(marker, str) else bool(marker)
        )
        legacy_instruction = (
            instruction_mode
            and caption
            and (caption.strip("\"'`").casefold() in instructions
                 or _looks_like_edit_instruction(caption))
        )
        if (caption and not explicit_instruction and not legacy_instruction
                and caption not in captions and len(captions) < limit):
            captions.append(caption[:MAX_CAPTION_CHARS])
        for tag in item.get("tags") or []:
            text = str(tag or "").strip()
            key = text.casefold()
            if text and key not in seen_tags:
                seen_tags.add(key)
                tags.append(text)
    if len(captions) < limit and not instruction_mode and dataset_type != "i2i":
        # Legacy datasets may predate items.json; their captions are next to
        # the images as kohya-style .txt files.  i2i/instruction datasets are
        # excluded: their sidecar text is an edit command, not subject content.
        for txt in sorted(Path(dataset_dir).glob("*.txt")):
            if len(captions) >= limit:
                break
            try:
                caption = re.sub(r"\s+", " ", txt.read_text()).strip()
            except (OSError, UnicodeDecodeError):
                continue
            if caption and caption not in captions:
                captions.append(caption[:MAX_CAPTION_CHARS])
    return {
        "trigger": trigger,
        "scheme": scheme,
        "captions": captions,
        "tags": tags[:24],
        "captioned": len(captions),
    }


def build_messages(*, trigger: str, captions: list[str], tags: list[str],
                   count: int, mode: str = "test", direction: str = "") -> list[dict]:
    system = (
        "You write image-generation prompts for LoRA preview samples. "
        f"Return exactly {count} prompts, one per line, with no numbering, bullets, "
        "quotes, markdown, headings, or commentary. Each prompt is one concrete "
        "scene of 15-35 words and includes the subject, framing or pose, expression, "
        "setting, and lighting. Vary framing, pose, expression, lighting, location "
        "and time of day; do not repeat the same scene. Stay faithful to the "
        "subject, costume and style described by the dataset captions. "
        "Do not mention LoRA, datasets, training, or these instructions."
    )
    if trigger.strip():
        system += (" Every prompt must begin with the trigger token exactly as "
                   "provided, followed by a comma.")
    lines = [
        "Dataset clues:",
        f"Trigger: {trigger.strip() or '(none)'}",
        f"Preview kind: {'low-resolution test' if mode == 'test' else 'full-resolution formal'}",
    ]
    if direction.strip():
        lines.append(f"Creative direction from the user: {direction.strip()}")
    if captions:
        lines.append("Captions:")
        lines.extend(f"- {caption}" for caption in captions)
    if tags:
        lines.append("Source tags: " + ", ".join(tags))
    if not captions and not tags and not trigger.strip():
        lines.append("No dataset clues are available; write broadly useful character previews.")
    lines.append(f"Write {count} prompts now.")
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n".join(lines)},
    ]


def _candidate_urls(base_url: str, suffix: str) -> list[str]:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise SamplePromptError("当前 Provider 没有 Base URL，无法生成 prompt")
    if base.endswith("/v1"):
        return [base + suffix]
    return [base + "/v1" + suffix, base + suffix]


def _auth_headers(token: str, base_url: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    token = (token or "").strip()
    if token:
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        headers["Authorization"] = f"Bearer {token}"
    # OpenCode's inference gateway requires a routing session id.  Other
    # OpenAI-compatible providers ignore the extra header.
    host = urlparse(base_url).netloc.lower()
    if "opencode.ai" in host:
        headers["x-opencode-session"] = f"studio-prompts-{uuid.uuid4().hex}"
    return headers


def _error_message(response: requests.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            message = error.get("message") or error.get("type")
            if message:
                return str(message)
        if error:
            return str(error)
        if body.get("detail"):
            return str(body["detail"])
    text = (response.text or "").strip().replace("\n", " ")
    return text[:300] or f"HTTP {response.status_code}"


def _message_content(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return ""


def generate_sample_prompts(*, base_url: str, token: str, model_id: str,
                            trigger: str, captions: list[str], tags: list[str],
                            count: int = 4, mode: str = "test",
                            direction: str = "",
                            timeout: float = DEFAULT_TIMEOUT) -> list[str]:
    """Ask the configured model for preview prompts (server-side only)."""
    count = max(1, min(8, int(count or 4)))
    messages = build_messages(trigger=trigger, captions=captions, tags=tags,
                              count=count, mode=mode, direction=direction)
    body = {
        "model": model_id,
        "messages": messages,
        "temperature": 0.85,
        "max_tokens": min(1200, 180 + count * 110),
        "stream": False,
    }
    errors: list[str] = []
    for url in _candidate_urls(base_url, "/chat/completions"):
        try:
            response = requests.post(
                url, json=body, headers=_auth_headers(token, base_url),
                timeout=timeout,
            )
        except requests.RequestException as exc:
            errors.append(f"{url}: {exc}")
            continue
        if response.status_code in {404, 405}:
            errors.append(f"{url}: HTTP {response.status_code}")
            continue
        if response.status_code in {401, 403}:
            raise SamplePromptError(
                f"Provider 鉴权失败（HTTP {response.status_code}）；请在设置里检查 API Key"
            )
        if response.status_code >= 400:
            raise SamplePromptError(
                f"Provider 拒绝了 prompt 生成请求（HTTP {response.status_code}）："
                f"{_error_message(response)}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise SamplePromptError("Provider 返回的不是 JSON") from exc
        prompts = normalise_prompts(_message_content(payload), limit=count)
        if not prompts:
            raise SamplePromptError("模型没有返回可用的 prompt，请重试或换一个模型")
        trigger = trigger.strip()
        if trigger:
            needle = trigger.casefold()
            prompts = [
                prompt if needle in prompt.casefold() else f"{trigger}, {prompt}"
                for prompt in prompts
            ]
        return prompts[:count]
    raise SamplePromptError(
        "Provider 没有可用的 Chat Completions 接口：" + "; ".join(errors[:2])
    )
