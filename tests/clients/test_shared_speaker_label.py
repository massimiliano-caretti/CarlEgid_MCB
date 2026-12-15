"""
The speaker label ("First.Last:", "CarlEgid.SYSTEM:") lives only in the VS Code chat now (UI-26, 2026-12-15): the web
interface's copy (interface/js/utils/speaker_label.js) and its "First.Last:" line were deleted with the rest of the
persons code (the Entity, CLAUDE.md). The VS Code extension keeps lib/speaker_label.js, loaded by its webview before
the chat scripts, for an older or imported chat that names an interlocutor.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB_COPY = ROOT / "interface" / "js" / "utils" / "speaker_label.js"
VSCODE = ROOT / "integrations" / "vscode-carlegid"


def test_the_web_interface_has_no_speaker_label():
    assert not WEB_COPY.exists()
    web = (ROOT / "interface" / "js" / "components" / "chat_view.js").read_text(encoding="utf-8")
    assert "speaker_label" not in web and "CarlEgidSpeakerLabel" not in web and "turn-speaker" not in web


def test_the_vscode_chat_still_uses_its_own():
    assert (VSCODE / "lib" / "speaker_label.js").exists()
    scripts = (VSCODE / "lib" / "webview_scripts.js").read_text(encoding="utf-8")
    assert '["lib", "speaker_label.js"]' in scripts
    base = (VSCODE / "media" / "chat_base.js").read_text(encoding="utf-8")
    assert "window.CarlEgidSpeakerLabel" in base
