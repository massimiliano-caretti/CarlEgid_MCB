"""
The visible AI disclosure of the web interface (interface/js/components/ai_disclosure.js; TODO_PERSONALITY GR11,
EU AI Act Art. 50(1)), with the small fake DOM of the r11 review:

  - the owner (access.ai_disclosure false or missing): nothing is added, no dialog;
  - a network user: a line under the message box (before the disclaimer, once) and a first-use dialog that cannot be
    dismissed by Esc and is remembered per account after "I understand"; the next start shows the line only.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

TOUCHED_JS = ["components/ai_disclosure.js", "main.js"]


@needs_node
@pytest.mark.parametrize("name", TOUCHED_JS)
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@needs_node
def test_the_owner_sees_nothing_and_a_network_user_sees_the_line_and_the_first_use_dialog():
    out = run_node("""
const stored = {};
globalThis.localStorage = { getItem: (k) => stored[k] ?? null, setItem: (k, v) => { stored[k] = String(v); }, removeItem() {} };
const { appState } = await import("__JS__/state/app_state.js");
const { showAiDisclosure } = await import("__JS__/components/ai_disclosure.js");
const layer = document.getElementById("dialog-layer");
const footer = mount("composer-area", "footer");
footer.className = "composer-area";
footer.append(new Node("div"));
const disclaimer = new Node("p"); disclaimer.className = "disclaimer"; footer.append(disclaimer);
const owner = [showAiDisclosure({ access: { owner: true, ai_disclosure: false } }, footer),
               showAiDisclosure({ access: { owner: true } }, footer)];
const ownerState = { lines: footer.querySelectorAll("p.ai-disclosure").length, dialogs: layer.children.length };
appState.set({ user: { id: "u-mario", role: "user" } });
const line = showAiDisclosure({ access: { owner: false, ai_disclosure: true } }, footer);
const order = footer.children.map((c) => c.className);
const dialogText = layer.textContent;
const shown = layer.children.length;
const before = Object.keys(stored).length;
buttonWithText(layer, "I understand").click();
const again = showAiDisclosure({ access: { owner: false, ai_disclosure: true } }, footer);
console.log(JSON.stringify({ owner, ownerState, lineText: line.textContent, role: line.getAttribute("role"), order,
  dialogText, shown, before, stored, afterClose: layer.children.length, sameLine: again === line,
  lines: footer.querySelectorAll("p.ai-disclosure").length }));
""")
    assert out["owner"] == [None, None] and out["ownerState"] == {"lines": 0, "dialogs": 0}
    assert out["lineText"].startswith("You are talking to CarlEgid, an AI system") and out["role"] == "note"   # no person yet
    assert out["order"] == ["", "ai-disclosure", "disclaimer"]
    assert out["shown"] == 1 and "No person writes them." in out["dialogText"] and out["before"] == 0
    assert out["stored"] == {"carlegid.aiDisclosure.seen.u-mario": "1"}
    assert out["afterClose"] == 0 and out["sameLine"] is True and out["lines"] == 1
