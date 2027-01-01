"""The chat draws a delegated harness run's diff (delegate_to_harness) as a diff view: the files whose hunks arrived
whole, also after a failed run; the cut last file is left to the plain output."""

from __future__ import annotations

import json

from engine.coding.harnesses.runner import HarnessResult
from engine.tools.code.harness_delegation import render
from tests.interface.test_review_interface import needs_node
from tests.interface.test_ui_coderender_interface import CORE, VSCODE, run_pure

DIFF = ("diff --git a/calc.py b/calc.py\n--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def div(a, b):\n"
        "-    return a / b\n+    return a / b if b else 0\n"
        "diff --git a/new.py b/new.py\nnew file mode 100644\n--- /dev/null\n+++ b/new.py\n@@ -0,0 +1,40 @@\n+x = 1\n")


def _output(ok: bool) -> str:
    result = HarnessResult("opencode", "m", "/p", 0 if ok else 1, False, "Fixed the division.",
                           ["calc.py", "new.py"], DIFF, output_tail="boom")
    return render(result, 12000)


@needs_node
def test_the_complete_files_of_a_harness_diff_are_drawn_even_after_a_failure():
    out = run_pure(f"""
const ok = C.resultDiff("delegate_to_harness", {json.dumps(_output(True))}, true);
const failed = C.resultDiff("delegate_to_harness", {json.dumps(_output(False))}, false);
const view = C.resultDiffView(ok);
const nothing = C.resultDiff("delegate_to_harness", "opencode finished: 0 file(s) changed", true);
const edit = C.resultDiff("edit_file", {json.dumps(DIFF)}, false);
console.log(JSON.stringify({{ ok: ok.map((f) => f.path), failed: failed.map((f) => f.path), kind: view.kind,
  path: view.path, numbered: view.numbered, nothing, edit,
  lines: ok[0].hunks[0].lines.map((l) => [l.type[0], l.oldNo, l.newNo]) }}));
""")
    assert out["ok"] == out["failed"] == ["calc.py"]        # new.py's hunk is cut (40 lines announced, 1 sent)
    assert out["kind"] == "diff" and out["path"] == "calc.py" and out["numbered"] is True
    assert out["lines"] == [["c", 1, 1], ["r", 2, None], ["a", None, 2]]
    assert out["nothing"] is None and out["edit"] is None     # a failed edit keeps the diff of its arguments


def test_the_vscode_copy_of_the_core_is_the_same_file():
    assert (VSCODE / "lib" / "code_render.js").read_text() == CORE.read_text()
