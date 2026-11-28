"""Review r12: static checks of the JetBrains plugin fixes (Kotlin cannot be compiled in the test environment)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
KOTLIN = ROOT / "integrations" / "jetbrains-carlegid" / "src" / "main" / "kotlin" / "dev" / "carlegid" / "jetbrains"


def test_upto_replacement_keeps_the_exclusive_end_like_the_vscode_port():
    source = (KOTLIN / "review" / "LiveEdits.kt").read_text(encoding="utf-8")
    # uptoSpan returns `start until end`: IntRange.last is end - 1, so the text after the span starts at last + 1
    assert "return start until afterHead + rest.indexOf(tail) + tail.length" in source
    assert "content.substring(span.last + 1)" in source
    assert "content.substring(span.last)\n" not in source
    if not shutil.which("node"):
        return
    # what the VS Code port (the reference) produces for the same edit
    script = ("const L = require(process.argv[1]);"
              "process.stdout.write(JSON.stringify(L.replaceOnce('a\\nHEAD\\nmid\\nTAIL\\nz\\n', 'HEAD\\n[upto]\\nTAIL', 'NEW', false)));")
    out = subprocess.run(["node", "-e", script, str(ROOT / "integrations" / "vscode-carlegid" / "lib" / "live_edits.js")],
                         capture_output=True, text=True, check=True, timeout=30).stdout
    content, head, tail = "a\nHEAD\nmid\nTAIL\nz\n", "HEAD\n", "TAIL"
    start = content.index(head)
    end = start + len(head) + content[start + len(head):].index(tail) + len(tail)     # exclusive
    last = end - 1                                                                       # Kotlin IntRange.last
    assert json.loads(out) == content[:start] + "NEW" + content[last + 1:]


def test_an_unusable_engine_address_becomes_an_engine_error():
    source = (KOTLIN / "engine" / "EngineClient.kt").read_text(encoding="utf-8")
    # request() and streamChat() both turn URI / builder errors into EngineError (the callers catch only that)
    assert len(re.findall(r"catch \(error: IllegalArgumentException\) \{\s*throw invalidAddress\(error\)", source)) == 2


def test_late_review_and_history_of_a_previous_chat_are_dropped():
    review = (KOTLIN / "review" / "ReviewService.kt").read_text(encoding="utf-8")
    assert "if (carlegid.conversationId != id) return@background" in review
    chat = (KOTLIN / "toolwindow" / "SwingChatPanel.kt").read_text(encoding="utf-8")
    assert "if (carlegid.conversationId != id) return@invokeLater" in chat


def test_fence_rule_matches_the_vscode_prompts():
    source = (KOTLIN / "engine" / "Prompts.kt").read_text(encoding="utf-8")
    assert 'val ticks = "`".repeat(maxOf(3, longest + 1))' in source
