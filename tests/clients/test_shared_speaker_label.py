"""
One speaker label for the two chats (chat spaces, the owner 2026-11-21): interface/js/utils/speaker_label.js is the
canonical file, the VS Code extension ships a byte-identical copy (integrations/vscode-carlegid/lib/speaker_label.js,
loaded by its webview before the chat scripts): packaged separately, it cannot import it.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CANONICAL = ROOT / "interface" / "js" / "utils" / "speaker_label.js"
COPY = ROOT / "integrations" / "vscode-carlegid" / "lib" / "speaker_label.js"


def test_the_copy_is_byte_identical():
    assert COPY.read_bytes() == CANONICAL.read_bytes(), f"{COPY} differs from {CANONICAL}: copy it again"


def test_both_chats_use_it():
    web = (ROOT / "interface" / "js" / "components" / "chat_view.js").read_text(encoding="utf-8")
    assert 'import "../utils/speaker_label.js";' in web and "CarlEgidSpeakerLabel" in web
    scripts = (ROOT / "integrations" / "vscode-carlegid" / "lib" / "webview_scripts.js").read_text(encoding="utf-8")
    assert '["lib", "speaker_label.js"]' in scripts
    base = (ROOT / "integrations" / "vscode-carlegid" / "media" / "chat_base.js").read_text(encoding="utf-8")
    assert "window.CarlEgidSpeakerLabel" in base
