"""
Exact matching of apply_patch and of the "... existing code ..." sketches (agent.edit_matching: exact, the default;
engine/tools/files/patch/applying.py locate_exact, engine/tools/files/edit_match.py):

  - a hunk goes only where its context + removed lines occur exactly and once, anywhere in the file; the @@ line number
    only breaks a tie between several exact occurrences (never two at the same distance);
  - no whitespace-tolerant, fuzz or near-match placement, no apply model: a miss names the closest region, numbered,
    with its first differing line ("only whitespace" when so), and no file changes (all or nothing, as before);
  - a sketch for write_file / replace_symbol is refused instead of merged by the apply model;
  - tolerant gives back the behaviour of before (tests/unit/coding/assist/test_apply_patch.py and test_fast_apply.py).
"""

import asyncio

import pytest

from engine.coding.strategies import fast_apply
from engine.tools.files.patch import ApplyPatchTool, PatchError, apply_hunks, parse_patch

SOURCE = "def a():\n    x = 1\n    return x\n\n\ndef b():\n    y = 2\n    return y\n"
TWICE = "def a():\n    count = 1\n    return count\n\n\ndef b():\n    count = 1\n    return count\n"


def hunks(patch: str, path: str = "m.py"):
    return parse_patch(patch, path)[0].hunks


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def no_apply_model(monkeypatch):
    """Records every call of the apply model (exact mode must make none)."""
    calls = []

    async def merge_edit(context, path, before, request):
        calls.append(path)
        return None

    monkeypatch.setattr(fast_apply, "merge_edit", merge_edit)
    return calls


def make_context(services, project_root, matching=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    if matching is not None:
        services.settings.agent.edit_matching = matching
    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="main:32b", services=services, emit=emit,
                       project_root=project_root)


def read(context, name):
    from engine.tools.files.files import ReadFileTool
    assert run(ReadFileTool().run({"path": name}, context)).ok


# --------------------------------------------------------------------------- #
# apply_hunks: exact by default
# --------------------------------------------------------------------------- #

def test_an_exact_hunk_is_placed_anywhere_and_the_offset_noted():
    patch = "--- a/m.py\n+++ b/m.py\n@@ -40,3 +40,3 @@\n def b():\n-    y = 2\n+    y = 3\n     return y\n"
    text, notes = apply_hunks(SOURCE, hunks(patch), "m.py")
    assert text == SOURCE.replace("y = 2", "y = 3")
    assert notes == ["hunk 1 applied at line 6 (exact, offset -34 lines)"]


def test_the_line_number_only_breaks_a_tie_between_exact_occurrences():
    second = "--- a/m.py\n+++ b/m.py\n@@ -7,2 +7,2 @@\n-    count = 1\n+    count = 2\n     return count\n"
    text, _ = apply_hunks(TWICE, hunks(second), "m.py")
    assert text == "def a():\n    count = 1\n    return count\n\n\ndef b():\n    count = 2\n    return count\n"
    no_line = "--- a/m.py\n+++ b/m.py\n@@\n-    count = 1\n+    count = 2\n     return count\n"
    with pytest.raises(PatchError) as error:
        apply_hunks(TWICE, hunks(no_line), "m.py")
    assert "hunk 1 of 1 for m.py matches the file exactly 2 times (at lines 2, 7)" in str(error.value)
    assert "has no @@ line number" in str(error.value)
    middle = "--- a/m.py\n+++ b/m.py\n@@ -5,2 +5,2 @@\n-    count = 1\n+    count = 2\n     return count\n"
    with pytest.raises(PatchError, match="the header's line 5 is as near to two of them"):
        apply_hunks("x\n    count = 1\n    return count\nx\nx\nx\nx\n    count = 1\n    return count\n", hunks(middle))


def test_a_whitespace_only_difference_is_named_and_not_applied():
    patch = "--- a/m.py\n+++ b/m.py\n@@ -6,3 +6,3 @@\n def b():\n-  y = 2\n+  y = 3\n   return y\n"
    with pytest.raises(PatchError) as error:
        apply_hunks(SOURCE, hunks(patch), "m.py")
    text = str(error.value)
    assert text.startswith("hunk 1 of 1 for m.py does not match the file (searched the whole file; the header said "
                           "line 6): its context (' ') and removed ('-') lines must be copied as in the file")
    assert "Only whitespace differs from lines 6-8" in text
    assert "only whitespace (indentation: the file has 4 spaces, the hunk 2 spaces)" in text
    assert "Closest lines 6-8 (current content, numbered; copy the hunk exactly from here):" in text
    assert "    7      y = 2" in text and text.endswith("repeat the patch with the exact current lines.")
    # tolerant: placed with the file's indentation, as before
    text, notes = apply_hunks(SOURCE, hunks(patch), "m.py", tolerant=True)
    assert "    y = 3\n" in text and any("indentation" in note for note in notes)


def test_a_miss_shows_the_closest_region_and_never_fuzzes():
    # the first context line is wrong: tolerant drops it (fuzz); exact refuses with the first differing line
    patch = "--- a/m.py\n+++ b/m.py\n@@ -6,3 +6,3 @@\n def bb():\n-    y = 2\n+    y = 3\n     return y\n"
    assert apply_hunks(SOURCE, hunks(patch), "m.py", tolerant=True)[0] == SOURCE.replace("y = 2", "y = 3")
    with pytest.raises(PatchError) as error:
        apply_hunks(SOURCE, hunks(patch), "m.py")
    text = str(error.value)
    assert "First difference at line 6: the file has 'def b():', the hunk has 'def bb():'." in text
    assert "Closest lines 6-8, the most similar region" in text and "Nearest lines" not in text


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #

def test_apply_patch_changes_no_file_on_a_miss_and_never_asks_the_apply_model(services, tmp_path, no_apply_model):
    (tmp_path / "m.py").write_text(SOURCE)
    (tmp_path / "n.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    read(context, "n.py")
    good = "--- a/m.py\n+++ b/m.py\n@@ -2,1 +2,1 @@\n-    x = 1\n+    x = 5\n"
    bad = "--- a/n.py\n+++ b/n.py\n@@ -7,1 +7,1 @@\n-    y = 20\n+    y = 3\n"
    result = run(ApplyPatchTool().run({"patch": good + bad}, context))
    assert not result.ok and "hunk 1 of 1 for n.py does not match the file" in result.output
    assert "(no file changed)" in result.output
    assert (tmp_path / "m.py").read_text() == SOURCE and (tmp_path / "n.py").read_text() == SOURCE
    one_file = run(ApplyPatchTool().run({"patch": bad}, context))
    assert not one_file.ok and no_apply_model == []                 # one file: tolerant would ask the apply model
    tolerant = make_context(services, tmp_path, "tolerant")
    read(tolerant, "n.py")
    assert not run(ApplyPatchTool().run({"patch": bad}, tolerant)).ok and len(no_apply_model) == 1
    assert run(ApplyPatchTool().run({"patch": good}, context)).ok    # an exact patch still applies


def test_sketches_are_refused_in_exact_mode(services, tmp_path, no_apply_model):
    from engine.tools.files.files import WriteFileTool
    from engine.tools.files.symbol_edit import ReplaceSymbolTool

    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    sketch = "def a():\n    x = 1\n    return x\n\n\n# ... existing code ...\n"
    result = run(WriteFileTool().run({"path": "m.py", "content": sketch}, context))
    assert not result.ok and "placeholder lines" in result.output and "edit_file" in result.output
    new_code = "def b():\n    # ... existing code ...\n    return y + 1\n"
    result = run(ReplaceSymbolTool().run({"path": "m.py", "symbol": "b", "new_code": new_code}, context))
    assert not result.ok and "placeholder lines" in result.output and "write the complete definition" in result.output
    assert (tmp_path / "m.py").read_text() == SOURCE and no_apply_model == []
    # tolerant: the apply model is asked, as before (it declines here: the same refusal)
    tolerant = make_context(services, tmp_path, "tolerant")
    read(tolerant, "m.py")
    assert not run(WriteFileTool().run({"path": "m.py", "content": sketch}, tolerant)).ok
    assert not run(ReplaceSymbolTool().run({"path": "m.py", "symbol": "b", "new_code": new_code}, tolerant)).ok
    assert len(no_apply_model) == 2


NO_END = "\\ No newline at end of file\n"


@pytest.mark.parametrize("before, patch, after", [
    ("", f"--- /dev/null\n+++ b/m.py\n@@ -0,0 +1 @@\n+x = 1\n{NO_END}", "x = 1"),
    ("", "--- /dev/null\n+++ b/m.py\n@@ -0,0 +1 @@\n+x = 1\n", "x = 1\n"),
    ("a\nb", f"--- a/m.py\n+++ b/m.py\n@@ -1,2 +1,2 @@\n a\n-b\n{NO_END}+c\n{NO_END}", "a\nc"),
    ("a\nb", f"--- a/m.py\n+++ b/m.py\n@@ -1,2 +1,2 @@\n a\n-b\n{NO_END}+b\n", "a\nb\n"),
    ("a\nb\n", f"--- a/m.py\n+++ b/m.py\n@@ -1,2 +1,2 @@\n a\n-b\n+b\n{NO_END}", "a\nb"),
    ("a\nb", f"--- a/m.py\n+++ b/m.py\n@@ -1,2 +1,2 @@\n-a\n+z\n b\n{NO_END}", "z\nb"),
    ("a\nb", "--- a/m.py\n+++ b/m.py\n@@ -1,2 +1,2 @@\n a\n-b\n+c\n", "a\nc"),       # nothing said: as the file was
])
def test_the_patch_says_whether_the_file_ends_with_a_newline(before, patch, after):
    assert apply_hunks(before, hunks(patch))[0] == after
