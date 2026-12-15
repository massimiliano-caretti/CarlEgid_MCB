"""
No speaker label ("First.Last:", "CarlEgid.SYSTEM:") in any client: the web interface's copy went with UI-26 and the
VS Code chat's lib/speaker_label.js with the owner's answer of 2026-12-15 ("Sì, toglila"), the last of the persons
code (the Entity, CLAUDE.md).
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB_COPY = ROOT / "interface" / "js" / "utils" / "speaker_label.js"
VSCODE = ROOT / "integrations" / "vscode-carlegid"
MARKS = ("speaker_label", "CarlEgidSpeakerLabel", "speaker-label", "speakerLabels", "chatLabels", "turn-speaker")


def test_the_web_interface_has_no_speaker_label():
    assert not WEB_COPY.exists()
    web = (ROOT / "interface" / "js" / "components" / "chat_view.js").read_text(encoding="utf-8")
    assert not [mark for mark in MARKS if mark in web]


def test_the_vscode_chat_has_none_either():
    assert not (VSCODE / "lib" / "speaker_label.js").exists()
    for name in ("lib/webview_scripts.js", "media/chat_base.js", "media/chat_turns.js", "media/chat.js",
                 "media/chat.css", "src/chat_panel.js"):
        text = (VSCODE / name).read_text(encoding="utf-8")
        assert not [mark for mark in MARKS if mark in text], name
