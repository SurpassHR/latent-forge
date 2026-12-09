"""AI-assisted Fizgig sample prompts: parsing, generation and HTTP contract."""

from __future__ import annotations

import json
import threading

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.sample_prompts import (SamplePromptError, dataset_prompt_context,
                                build_messages, ensure_trigger,
                                generate_sample_prompts, normalise_prompts,
                                prompt_for_sample, prompts_for_trigger)


def test_prompt_for_sample_uses_the_preview_index():
    prompts = ["blue hair", "pink hair", "dark hair", "elf"]
    assert prompt_for_sample("lora_e000003_02_20261125_1236.png", prompts) == "dark hair"
    assert prompt_for_sample("lora_e000001_00_1.jpg", prompts) == "blue hair"
    assert prompt_for_sample("lora_e000001_09_1.jpg", prompts) == ""
    assert prompt_for_sample("sample.png", prompts) == ""


class PromptStub:
    """Minimal OpenAI-compatible provider (models + chat completions)."""

    def __init__(self, reply: str = "portrait in soft light\nfull body at dusk"):
        self.reply = reply
        self.requests: list[dict] = []
        self.headers: list[dict] = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _json(self, value, status=200):
                raw = json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.path.split("?", 1)[0].endswith("/models"):
                    self._json({"data": [{"id": "prompt-stub"}]})
                else:
                    self._json({"error": "not found"}, 404)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                stub.requests.append(body)
                stub.headers.append(dict(self.headers))
                if self.path.split("?", 1)[0].endswith("/chat/completions"):
                    self._json({"choices": [{"message": {
                        "role": "assistant", "content": stub.reply,
                    }}]})
                else:
                    self._json({"error": "not found"}, 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def prompt_stub():
    stub = PromptStub()
    try:
        yield stub
    finally:
        stub.close()


def test_normalise_prompts_strips_bullets_and_deduplicates():
    assert normalise_prompts(
        "1. miku, portrait\n- miku, portrait\n\n  miku, night street  \n"
    ) == ["miku, portrait", "miku, night street"]
    assert normalise_prompts(["ayaka, garden", "", "ayaka, garden"]) == ["ayaka, garden"]


def test_trigger_is_moved_to_the_front_not_duplicated():
    assert ensure_trigger("portrait, soft light", "miku") == "miku, portrait, soft light"
    assert ensure_trigger("A scream, aq_scream", "aq_scream") == "aq_scream, A scream"
    assert ensure_trigger("aq_scream, portrait", "aq_scream") == "aq_scream, portrait"
    assert prompts_for_trigger(["portrait", "night street"], "miku") == [
        "miku, portrait", "miku, night street",
    ]


def test_dataset_context_reads_legacy_txt_captions(tmp_path):
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "dataset_info.json").write_text(json.dumps({"trigger": "miku"}))
    (dataset / "0000.txt").write_text("miku, 1girl, school uniform\n")
    context = dataset_prompt_context(dataset)
    assert context["trigger"] == "miku"
    assert context["captions"] == ["miku, 1girl, school uniform"]


def test_instruction_mode_dataset_excludes_edit_text_from_captions(tmp_path):
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    instruction = "Remove the mosaic pixelation on the genitals."
    content = "A silver-haired woman standing in a dim workshop."
    (dataset / "dataset_info.json").write_text(json.dumps({
        "type": "i2i",
        "instruction_mode": True,
        "edit_instruction": "Remove the censorship and keep the rest unchanged.",
    }))
    (dataset / "items.json").write_text(json.dumps([
        {"file": "0000.png", "caption": instruction, "tags": ["1girl"]},
        {"file": "0001.png", "caption": "Remove the black bar.",
         "instruction": True, "tags": ["1girl", "bar"]},
        {"file": "0002.png", "caption": content, "tags": ["night"]},
    ]))
    (dataset / "0000.txt").write_text(instruction + "\n")
    (dataset / "0001.txt").write_text("Remove the black bar.\n")

    context = dataset_prompt_context(dataset)

    assert context["captions"] == [content]
    assert all("Remove the" not in caption for caption in context["captions"])
    assert context["tags"] == ["1girl", "bar", "night"]
    messages = build_messages(
        trigger="", captions=context["captions"], tags=context["tags"], count=2,
    )
    user_message = messages[1]["content"]
    assert instruction not in user_message
    assert "Remove the black bar." not in user_message
    assert content in user_message


def test_i2i_dataset_does_not_use_sidecar_txt_as_caption(tmp_path):
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "dataset_info.json").write_text(json.dumps({"type": "i2i"}))
    (dataset / "0000.txt").write_text("Remove the mosaic pixelation.\n")

    context = dataset_prompt_context(dataset)

    assert context["captions"] == []


def test_generate_prompts_adds_trigger_and_parses_chat_reply(prompt_stub):
    prompt_stub.reply = "1. portrait in soft light\n2. `miku, night street`\n3. portrait in soft light"
    prompts = generate_sample_prompts(
        base_url=prompt_stub.url, token="test-key", model_id="prompt-stub",
        trigger="miku", captions=["A teal-haired girl."], tags=["1girl"],
        count=4,
    )
    assert prompts == ["miku, portrait in soft light", "miku, night street"]
    assert prompt_stub.requests[0]["model"] == "prompt-stub"
    assert prompt_stub.headers[0].get("Authorization") == "Bearer test-key"
    messages = prompt_stub.requests[0]["messages"]
    assert "trigger token" in messages[0]["content"]
    assert "miku" in messages[1]["content"]
    assert "A teal-haired girl." in messages[1]["content"]


def test_generate_prompts_reports_an_empty_reply(prompt_stub):
    prompt_stub.reply = "   "
    with pytest.raises(SamplePromptError, match="没有返回可用"):
        generate_sample_prompts(
            base_url=prompt_stub.url, token="", model_id="prompt-stub",
            trigger="", captions=[], tags=[], count=3,
        )


def _write_provider(tmp_path, stub: PromptStub, model_id: str = "prompt-stub"):
    (tmp_path / "model_providers.json").write_text(json.dumps({
        "providers": [{
            "id": "studio_test", "name": "stub", "base_url": stub.url,
            "api_key": "test-key",
            "manual_models": [], "allow_unverified": False,
        }],
    }))
    (tmp_path / "model_provider_settings.json").write_text(json.dumps({
        "provider_id": "studio_test", "model_id": model_id,
    }))


def _write_dataset(tmp_path):
    dataset = tmp_path / "dataset" / "demo"
    dataset.mkdir(parents=True)
    (dataset / "dataset_info.json").write_text(json.dumps({
        "trigger": "miku",
        "cfg": {"trigger": "miku"},
    }))
    (dataset / "items.json").write_text(json.dumps([
        {"file": "0000.jpg", "tags": ["1girl", "teal hair"],
         "caption": "A teal-haired girl in a school uniform."},
        {"file": "0001.jpg", "tags": ["night"],
         "caption": "The same girl under neon lights."},
    ]))
    return dataset


def test_endpoint_generates_with_the_configured_model(tmp_path, monkeypatch, prompt_stub):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    _write_provider(tmp_path, prompt_stub)
    _write_dataset(tmp_path)
    prompt_stub.reply = "portrait in soft light\nfull body on a rooftop"
    server_mod.model_provider_registry._cache.clear()
    client = TestClient(server_mod.app)

    response = client.post("/api/train/sample-prompts", json={
        "dataset": "demo", "count": 2, "mode": "test",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["prompts"] == [
        "miku, portrait in soft light", "miku, full body on a rooftop",
    ]
    assert body["provider_id"] == "studio_test"
    assert body["model_id"] == "prompt-stub"


def test_endpoint_instruction_dataset_uses_generic_clues(
        tmp_path, monkeypatch, prompt_stub):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    _write_provider(tmp_path, prompt_stub)
    dataset = tmp_path / "dataset" / "edit"
    dataset.mkdir(parents=True)
    instruction = "Remove the mosaic pixelation on the genitals."
    (dataset / "dataset_info.json").write_text(json.dumps({
        "type": "i2i", "instruction_mode": True,
    }))
    (dataset / "items.json").write_text(json.dumps([
        {"file": "0000.png", "caption": instruction, "tags": []},
    ]))
    (dataset / "0000.txt").write_text(instruction + "\n")
    prompt_stub.reply = "portrait in soft light"
    server_mod.model_provider_registry._cache.clear()
    client = TestClient(server_mod.app)

    response = client.post("/api/train/sample-prompts", json={
        "dataset": "edit", "count": 1, "mode": "test",
    })

    assert response.status_code == 200, response.text
    assert response.json()["prompts"] == ["portrait in soft light"]
    user_message = prompt_stub.requests[0]["messages"][1]["content"]
    assert "No dataset clues are available" in user_message
    assert instruction not in user_message
    assert "Captions:" not in user_message


def test_endpoint_reports_an_unavailable_model(tmp_path, monkeypatch, prompt_stub):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    _write_provider(tmp_path, prompt_stub, model_id="missing-model")
    _write_dataset(tmp_path)
    server_mod.model_provider_registry._cache.clear()
    client = TestClient(server_mod.app)

    response = client.post("/api/train/sample-prompts", json={"dataset": "demo"})
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "model_unavailable"
    assert "prompt-stub" in body["suggestions"]
    assert prompt_stub.requests == []


def test_endpoint_rejects_an_unknown_dataset(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    client = TestClient(server_mod.app)
    response = client.post("/api/train/sample-prompts", json={"dataset": "missing"})
    assert response.status_code == 404
