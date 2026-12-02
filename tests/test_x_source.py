"""X source: target parsing, cookie decryption, and payload parsing (no network)."""

import hashlib
import json

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

import pytest

from ldp.sources.base import HttpError
from ldp.sources.x import (
    XSource, _decrypt_cookie, _media_url, _records_from_timeline, parse_target,
    tweet_token,
)


@pytest.mark.parametrize("tags,expected", [
    (["example_creator"], ("example_creator", "")),
    (["@example_creator"], ("example_creator", "")),
    (["https://x.com/example_creator"], ("example_creator", "")),
    (["https://x.com/example_creator/media"], ("example_creator", "")),
    (["https://x.com/example_creator/status/12345?s=20"], ("example_creator", "12345")),
    (["https://twitter.com/example_creator"], ("example_creator", "")),
    (["x.com/example_creator"], ("example_creator", "")),
])
def test_parse_target(tags, expected):
    assert parse_target(tags) == expected


def test_parse_target_rejects_non_targets():
    with pytest.raises(HttpError):
        parse_target([""])
    with pytest.raises(HttpError):
        parse_target(["https://example.com/someone"])


def test_tweet_token_matches_the_public_algorithm():
    # token used successfully against cdn.syndication.twimg.com/tweet-result
    assert tweet_token("2125226163404722416") == "55glezr79c5sul9"


def test_media_url_requests_the_original_size():
    assert _media_url({"media_url_https": "https://pbs.twimg.com/media/ABC.jpg"}) == (
        "https://pbs.twimg.com/media/ABC.jpg?name=orig"
    )
    assert _media_url({}) == ""


def test_profile_payload_keeps_available_photos_only(monkeypatch):
    payload = {"props": {"pageProps": {"timeline": {"entries": [{
        "type": "tweet",
        "entry_id": "tweet-1",
        "content": {"tweet": {"entities": {
            "hashtags": [{"text": "art"}],
            "media": [
                {"type": "photo", "id_str": "11",
                 "media_url_https": "https://pbs.twimg.com/media/A.jpg",
                 "original_info": {"width": 1000, "height": 1500}},
                {"type": "photo", "id_str": "11",
                 "media_url_https": "https://pbs.twimg.com/media/A.jpg"},
                {"type": "video", "id_str": "12",
                 "media_url_https": "https://pbs.twimg.com/amplify_video_thumb/12/img/x.jpg"},
                {"type": "photo", "id_str": "13",
                 "media_url_https": "https://pbs.twimg.com/media/B.jpg",
                 "ext_media_availability": {"status": "Unavailable"}},
            ],
        }}},
    }]}}}}
    html = ('<script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(payload) + "</script>")

    class Response:
        text = html

    source = XSource()
    monkeypatch.setattr(source, "_get", lambda *args, **kwargs: Response())
    records = source._profile_records("example_creator")

    assert [r["id"] for r in records] == ["11"]
    assert records[0]["url"] == "https://pbs.twimg.com/media/A.jpg?name=orig"
    assert records[0]["tags"] == ["x", "example_creator", "art"]
    assert (records[0]["width"], records[0]["height"]) == (1000, 1500)


def test_graphql_timeline_takes_own_photos_and_cursor():
    def entry(entry_id, legacy):
        return {"entryId": entry_id,
                "content": {"itemContent": {"tweet_results": {
                    "result": {"legacy": legacy}}}}}

    def photo(media_id, url):
        return {"type": "photo", "id_str": media_id, "media_url_https": url}

    own = {
        "id_str": "1",
        "entities": {
            "hashtags": [{"text": "art"}],
            "media": [{**photo("10", "https://pbs.twimg.com/media/A.jpg"),
                       "original_info": {"width": 100, "height": 200}}],
        },
    }
    retweet = {
        "id_str": "2",
        "retweeted_status_result": {"result": {}},
        "entities": {"media": [photo("11", "https://pbs.twimg.com/media/B.jpg")]},
    }
    entries = [
        entry("tweet-1", own),
        entry("tweet-2", retweet),
        {"entryId": "cursor-bottom",
         "content": {"cursorType": "Bottom", "value": "CURSOR"}},
    ]
    payload = {"data": {"user": {"result": {"timeline": {"timeline": {
        "instructions": [{"type": "TimelineAddEntries", "entries": entries}]
    }}}}}}

    records, cursor = _records_from_timeline(payload, "example_creator")

    assert [r["id"] for r in records] == ["10"]  # retweet skipped
    assert records[0]["tags"] == ["x", "example_creator", "art"]
    assert (records[0]["width"], records[0]["height"]) == (100, 200)
    assert cursor == "CURSOR"


def test_decrypt_cookie_strips_the_chrome_host_hash():
    key = b"\x01" * 16
    host = ".x.com"
    plain = "deadbeef" * 5  # 40 hex chars, same shape as a real auth_token
    data = hashlib.sha256(host.encode()).digest() + plain.encode()
    pad = 16 - (len(data) % 16)
    data += bytes([pad]) * pad
    encryptor = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).encryptor()
    blob = b"v10" + encryptor.update(data) + encryptor.finalize()

    assert _decrypt_cookie(blob, host, key) == plain
