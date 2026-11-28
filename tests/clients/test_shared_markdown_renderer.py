"""
One Markdown renderer for the clients that draw an answer as an HTML string (VS Code chat, browser extension panel):
integrations/vscode-carlegid/lib/markdown_lite.js is the canonical file, the browser extension ships a byte-identical
copy (the two are packaged separately and cannot import each other). Both pages load it before the script that
uses it. The web interface renders with marked + DOMPurify (interface/js/utils/markdown.js).
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CANONICAL = ROOT / "integrations" / "vscode-carlegid" / "lib" / "markdown_lite.js"
COPIES = [ROOT / "integrations" / "browser-carlegid" / "markdown_lite.js"]


def test_the_copies_are_byte_identical():
    for copy in COPIES:
        assert copy.read_bytes() == CANONICAL.read_bytes(), f"{copy} differs from {CANONICAL}: copy it again"


def test_the_pages_load_the_renderer_before_its_users():
    panel = (ROOT / "integrations" / "browser-carlegid" / "panel.html").read_text(encoding="utf-8")
    assert panel.index('src="markdown_lite.js"') < panel.index('src="markdown.js"') < panel.index('src="panel.js"')
    webview = (ROOT / "integrations" / "vscode-carlegid" / "lib" / "webview_scripts.js").read_text(encoding="utf-8")
    assert webview.index('"markdown_lite.js"') < webview.index('"render.js"') < webview.index('"chat.js"')
