"""Caption input is downscaled without touching training pixels."""

import base64
import io

from PIL import Image

from ldp.caption import CaptionClient


def test_caption_input_is_downscaled_and_keeps_aspect(tmp_path):
    path = tmp_path / "large.png"
    Image.new("RGB", (1600, 900), (10, 20, 30)).save(path)
    client = CaptionClient("http://127.0.0.1:9", max_edge=768)
    uri = client._data_uri(path)
    raw = base64.b64decode(uri.split(",", 1)[1])
    with Image.open(io.BytesIO(raw)) as image:
        assert image.size == (768, 432)
        assert abs(image.width / image.height - 1600 / 900) < 0.002
    with Image.open(path) as original:
        assert original.size == (1600, 900)
