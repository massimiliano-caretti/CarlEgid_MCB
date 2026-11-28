"""
Fritzing reading (code review): a long character run is joined once (appending to the node text at every expat
chunk was quadratic), and the parts-library cache keeps a bounded number of libraries.
"""

from __future__ import annotations

import time

from engine.formats.fritzing import parts
from engine.formats.fritzing.xmlsafe import parse


def test_long_text_is_read_in_linear_time_and_tails_are_kept():
    text = "x" * 20_000_000
    data = f"<module><title>{text}</title><a>one<b/>two</a></module>".encode()
    started = time.monotonic()
    root = parse(data)
    assert time.monotonic() - started < 10
    assert root.child_text("title") == text and root.child("a").text == "onetwo"


def test_library_cache_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(parts, "_CACHE", {})
    for number in range(parts.MAX_CACHED_LIBRARIES + 3):
        folder = tmp_path / f"lib{number}"
        folder.mkdir()
        parts.load_library([folder])
    assert len(parts._CACHE) == parts.MAX_CACHED_LIBRARIES
