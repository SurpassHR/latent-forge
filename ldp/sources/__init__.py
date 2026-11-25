"""Source registry."""

from __future__ import annotations

from .base import BaseSource, Post
from .bing import BingSource
from .danbooru import DanbooruSource
from .gelbooru import GelbooruSource, Rule34xxxSource, Rule34WorldSource
from .google import GoogleSource
from .x import XSource

SOURCES: dict[str, type[BaseSource]] = {
    "danbooru": DanbooruSource,
    "gelbooru": GelbooruSource,
    "rule34xxx": Rule34xxxSource,
    "rule34world": Rule34WorldSource,
    "bing": BingSource,
    "google": GoogleSource,
    "x": XSource,
}


def get_source(name: str, **kwargs) -> BaseSource:
    if name not in SOURCES:
        raise ValueError(f"unknown source {name!r}; available: {', '.join(SOURCES)}")
    if name == "gelbooru":
        return GelbooruSource(base_url="https://gelbooru.com", **kwargs)
    return SOURCES[name](**kwargs)


__all__ = ["SOURCES", "get_source", "BaseSource", "Post"]
