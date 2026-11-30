"""One bad request or bad file must not cost the rest of a caption batch."""

import json

import pytest
from PIL import Image

import ldp.caption as caption_mod
from ldp.caption import CaptionClient, caption_dir


class FakeResponse:
    def __init__(self, content="", status=200):
        self._content = content
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(caption_mod.time, "sleep", lambda *_: None)
    monkeypatch.setattr(caption_mod.requests, "get",
                        lambda *a, **kw: FakeResponse())


def test_empty_completion_is_retried_not_saved_as_blank(tmp_path, monkeypatch):
    path = tmp_path / "a.png"
    Image.new("RGB", (64, 64), (1, 2, 3)).save(path)
    answers = [FakeResponse("   "), FakeResponse("  a red  dress ")]
    monkeypatch.setattr(caption_mod.requests, "post",
                        lambda *a, **kw: answers.pop(0))

    text = CaptionClient("http://stub/v1").caption_image(path)
    assert text == "a red dress"
    assert answers == []


def test_unreadable_file_is_skipped_instead_of_aborting_the_batch(tmp_path,
                                                                 monkeypatch):
    Image.new("RGB", (64, 64), (1, 2, 3)).save(tmp_path / "good.png")
    (tmp_path / "broken.png").write_bytes(b"not an image")
    monkeypatch.setattr(caption_mod.requests, "post",
                        lambda *a, **kw: FakeResponse("a caption"))
    events = []

    out = caption_dir(tmp_path, "http://stub/v1", progress=events.append)

    rows = json.loads(out.read_text())
    assert list(rows) == ["good.png"]
    done = [e for e in events if e["type"] == "caption_done"][-1]
    assert [f["file"] for f in done["failed_files"]] == ["broken.png"]
    assert done["failed"] == 1


def test_style_scheme_writes_short_content_captions(tmp_path, monkeypatch):
    image = tmp_path / "white.png"
    Image.new("RGB", (80, 80), (255, 255, 255)).save(image)
    verbose = (
        "This is a digital anime-style illustration of a young woman with long pink hair. "
        "She has fair skin and is posing with her arms raised, showcasing her large breasts "
        "in a tight white top. Her expression is neutral."
    )
    monkeypatch.setattr(caption_mod.requests, "post",
                        lambda *a, **kw: FakeResponse(verbose))

    out = caption_dir(tmp_path, "http://stub/v1", scheme="style")

    caption = json.loads(out.read_text())["white.png"]["caption"]
    low = caption.lower()
    assert "illustration" not in low and "anime-style" not in low
    assert "fair skin" not in low and "large breasts" not in low
    assert "plain white background" in low      # the picture is almost all white
