"""
One Server-Sent Events parser for the JavaScript clients: interface/js/utils/sse_stream.js is the canonical file,
the VS Code extension (lib/sse_stream.js, used by lib/sse.js) and the browser extension (sse_stream.js, used by
common.js readEvents in the panel) ship byte-identical copies (packaged separately, they cannot import it).
The Python side has its own (engine/core/sse.py, tests/unit/core/test_sse.py).
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CANONICAL = ROOT / "interface" / "js" / "utils" / "sse_stream.js"
COPIES = [ROOT / "integrations" / "vscode-carlegid" / "lib" / "sse_stream.js",
          ROOT / "integrations" / "browser-carlegid" / "sse_stream.js"]


def test_the_copies_are_byte_identical():
    for copy in COPIES:
        assert copy.read_bytes() == CANONICAL.read_bytes(), f"{copy} differs from {CANONICAL}: copy it again"


def test_every_client_uses_it():
    web = (ROOT / "interface" / "js" / "api" / "engine_client.js").read_text(encoding="utf-8")
    assert 'import "../utils/sse_stream.js";' in web and "Sse.readStream(" in web
    assert 'require("./sse_stream.js")' in (ROOT / "integrations" / "vscode-carlegid" / "lib" / "sse.js").read_text(
        encoding="utf-8")
    assert "CarlEgidSse.readStream(" in (ROOT / "integrations" / "browser-carlegid" / "common.js").read_text(
        encoding="utf-8")
    panel = (ROOT / "integrations" / "browser-carlegid" / "panel.html").read_text(encoding="utf-8")
    assert panel.index('src="sse_stream.js"') < panel.index('src="panel.js"')
