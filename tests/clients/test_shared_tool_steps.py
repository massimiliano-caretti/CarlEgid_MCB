"""
One work log of the tool steps for the two chats: interface/js/utils/tool_step_text.js (what a step does, its outcome
badge, its error line, its lines and duration, the groups of reading steps) is the canonical file, the VS Code
extension ships a byte-identical copy (integrations/vscode-carlegid/lib/tool_step_text.js, loaded by its webview
before the chat scripts and drawn by media/chat_steps.js): packaged separately, it cannot import it. The activity
line's playful words are the same in both chats.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CANONICAL = ROOT / "interface" / "js" / "utils" / "tool_step_text.js"
EXTENSION = ROOT / "integrations" / "vscode-carlegid"
COPY = EXTENSION / "lib" / "tool_step_text.js"


def test_the_copy_is_byte_identical():
    assert COPY.read_bytes() == CANONICAL.read_bytes(), f"{COPY} differs from {CANONICAL}: copy it again"


def test_both_chats_use_it():
    web = (ROOT / "interface" / "js" / "components" / "tool_step.js").read_text(encoding="utf-8")
    assert 'import "../utils/tool_step_text.js";' in web and "CarlEgidToolStepText" in web
    scripts = (EXTENSION / "lib" / "webview_scripts.js").read_text(encoding="utf-8")
    assert scripts.index('["lib", "tool_step_text.js"]') < scripts.index('["media", "chat_base.js"]')
    assert scripts.index('["media", "chat_turns.js"]') < scripts.index('["media", "chat_steps.js"]') < scripts.index('["media", "chat.js"]')
    steps = (EXTENSION / "media" / "chat_steps.js").read_text(encoding="utf-8")
    assert "window.CarlEgidToolStepText" in steps


def _words(source: str, pattern: str) -> list[str]:
    block = re.search(pattern, source, re.S)
    assert block, pattern
    return [json.loads(literal) for literal in re.findall(r'"(?:[^"\\]|\\.)*"', block.group(1))]


def test_the_playful_words_are_the_same_in_both_chats():
    web = (ROOT / "interface" / "js" / "components" / "activity_line.js").read_text(encoding="utf-8")
    panel = (EXTENSION / "media" / "chat_status.js").read_text(encoding="utf-8")
    words = _words(web, r"export const PLAYFUL_WORDS = \[(.*?)\];")
    assert len(words) >= 8
    assert _words(panel, r"const PLAYFUL_WORDS = \[(.*?)\];") == words
