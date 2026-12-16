"""
The pictures a whiteboard or a design places on its canvas: where one may come from, and how an export carries it.

A picture added in the page goes to the AppliCE's asset store through the bridge (files.add: runtime/files.py checks
its type and bytes) and is named by its address there, /a/<id>/[@<key>/]_assets/<asset id>; where the page has no
asset store (a download outside CarlEgid) it rides in the source as a data: address of a PNG, JPEG, GIF or WebP.
Nothing else is ever drawn: no outside address, no SVG (which could carry script), no other data: type.

  clean_src(value)        the address when it is one of those, else ""
  inline(src, source)     the address an export can carry by itself: a data: address as it is, an asset of the
                          store as a data: address of its bytes (the export is given them as _assets/<id>:
                          service._export_assets), "" when the bytes are not there
"""

from __future__ import annotations

import base64
import re

from engine.assistant.artifacts.kinds.base import Source

ASSET = re.compile(r"^/a/[A-Za-z0-9_-]{1,64}/(?:@[A-Za-z0-9_-]{16,200}/)?_assets/([A-Za-z0-9_-]{1,64})$")
DATA = re.compile(r"^data:image/(?:png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+$")
MAX_DATA_CHARS = 6 * 1024 * 1024
SIGNATURES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF87a", "image/gif"),
              (b"GIF89a", "image/gif"))


def clean_src(value) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if ASSET.match(text) or (len(text) <= MAX_DATA_CHARS and DATA.match(text)):
        return text
    return ""


def _media_type(data: bytes) -> str:
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return next((kind for head, kind in SIGNATURES if data.startswith(head)), "")


def inline(src: str, source: Source) -> str:
    if DATA.match(src):
        return src
    found = ASSET.match(src)
    data = source.get(f"_assets/{found.group(1)}") if found else None
    kind = _media_type(data) if isinstance(data, bytes) else ""
    return f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}" if kind else ""
