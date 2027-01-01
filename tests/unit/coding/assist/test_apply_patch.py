"""
apply_patch (engine/tools/files/patch.py): tolerant unified-diff application (agent.edit_matching tolerant; the
exact default: tests/unit/tools/files/test_exact_patch.py), multi-file atomicity, failure messages, and the
model-adaptive edit format (engine/coding/assist/edit_format.py).
"""

import asyncio
from types import SimpleNamespace

import pytest

from engine.tools.files.patch import ApplyPatchTool, PatchError, apply_hunks, parse_patch

SOURCE = "def a():\n    x = 1\n    return x\n\n\ndef b():\n    y = 2\n    return y\n"


def apply(patch: str, content: str = SOURCE, path: str = "m.py") -> tuple[str, list[str]]:
    files = parse_patch(patch, path)
    assert len(files) == 1
    return apply_hunks(content, files[0].hunks, path, tolerant=True)


# --------------------------------------------------------------------------- #
# Parsing and tolerant application
# --------------------------------------------------------------------------- #

def test_exact_patch_and_wrong_line_numbers_are_located_by_context():
    patch = "--- a/m.py\n+++ b/m.py\n@@ -40,3 +40,3 @@\n def b():\n-    y = 2\n+    y = 3\n     return y\n"
    text, notes = apply(patch)
    assert text == SOURCE.replace("y = 2", "y = 3")
    assert notes and "offset" in notes[0]                       # found far from the header's line


def test_missing_context_space_bare_header_and_wrong_indentation():
    # "@@" without numbers, context lines that lost their leading space, hunk indented with 2 spaces
    patch = "--- m.py\n+++ m.py\n@@\ndef a():\n-  x = 1\n+  x = 10\n+  if x:\n+      x += 1\n   return x\n"
    text, notes = apply(patch)
    assert "    x = 10\n    if x:\n        x += 1\n    return x\n" in text   # the file's indentation wins
    assert any("indentation" in note for note in notes)


def test_fuzz_drops_a_wrong_edge_context_line():
    patch = "@@ -1,4 +1,4 @@\n def a():\n-    x = 1\n+    x = 5\n     return x\n # a comment that is not there\n"
    text, notes = apply(patch)
    assert "x = 5" in text and "context line(s) ignored" in notes[0]


def test_near_match_tolerates_a_slightly_wrong_context_line():
    patch = "@@ -1,3 +1,3 @@\n def a():\n-    x = 1\n+    x = 7\n     return  x  # value\n"
    text, notes = apply(patch)
    assert "x = 7" in text and "return x\n" in text                # the file's context line is kept as it is


def test_hunks_in_order_trailing_newline_and_pure_insertion():
    patch = ("@@ -2,1 +2,1 @@\n-    x = 1\n+    x = 2\n@@ -7,0 +8,1 @@\n+    y += 1\n")
    text, _ = apply(patch)
    assert text.startswith("def a():\n    x = 2\n") and "    y = 2\n    y += 1\n    return y\n" in text
    no_newline = apply("@@ -1 +1 @@\n-a\n+b\n\\ No newline at end of file\n", "a")[0]
    assert no_newline == "b"


def test_ambiguous_hunk_uses_the_header_line():
    content = "x = 1\nprint(x)\n\nx = 1\nprint(x)\n"
    text, _ = apply("@@ -4,2 +4,2 @@\n x = 1\n-print(x)\n+print(x + 1)\n", content)
    assert text == "x = 1\nprint(x)\n\nx = 1\nprint(x + 1)\n"


def test_unlocatable_hunk_shows_the_nearest_lines():
    with pytest.raises(PatchError) as error:
        apply("@@ -6,2 +6,2 @@\n def b_renamed():\n-    y = 22\n+    y = 3\n")
    message = str(error.value)
    assert "hunk 1 of 1" in message and "Nearest lines in the file" in message and "def b():" in message


def test_parse_multi_file_git_diff_with_fences_and_new_file():
    patch = ("```diff\ndiff --git a/one.py b/one.py\nindex 1..2 100644\n--- a/one.py\n+++ b/one.py\n@@ -1 +1 @@\n-a\n+b\n"
             "diff --git a/two.py b/two.py\nnew file mode 100644\n--- /dev/null\n+++ b/two.py\n@@ -0,0 +1,2 @@\n+c\n+d\n```\n")
    files = parse_patch(patch)
    assert [f.path for f in files] == ["one.py", "two.py"] and files[1].creates
    assert apply_hunks("", files[1].hunks)[0] == "c\nd\n"
    with pytest.raises(PatchError, match="no hunk"):
        parse_patch("just some text")
    with pytest.raises(PatchError, match="no file header"):
        parse_patch("@@ -1 +1 @@\n-a\n+b\n")


def test_removed_line_starting_with_dashes_is_not_a_header():
    content = "-- comment\nSELECT 1;\n"
    text, _ = apply("--- q.sql\n+++ q.sql\n@@ -1,2 +1,2 @@\n--- comment\n+-- new comment\n SELECT 1;\n", content, "q.sql")
    assert text == "-- new comment\nSELECT 1;\n"


# --------------------------------------------------------------------------- #
# The tool on real files
# --------------------------------------------------------------------------- #

def make_context(services, project_root):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    services.settings.agent.edit_matching = "tolerant"
    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def test_multi_file_patch_is_atomic_and_keeps_crlf(services, tmp_path):
    from engine.tools.files.files import ReadFileTool

    project = tmp_path / "proj"
    project.mkdir()
    (project / "one.py").write_bytes(b"def one():\r\n    return 1\r\n")
    (project / "two.py").write_text("def two():\n    return 2\n")
    context = make_context(services, project)
    tool = ApplyPatchTool()
    patch = ("--- a/one.py\n+++ b/one.py\n@@ -1,2 +1,2 @@\n def one():\n-    return 1\n+    return 10\n"
             "--- a/two.py\n+++ b/two.py\n@@ -1,2 +1,2 @@\n def two():\n-    return 2\n+    return 20\n"
             "--- /dev/null\n+++ b/three.py\n@@ -0,0 +1,2 @@\n+def three():\n+    return 3\n")
    refused = run(tool, {"patch": patch}, context)
    assert not refused.ok and "read the file first" in refused.output and "no file changed" in refused.output
    for name in ("one.py", "two.py"):
        assert run(ReadFileTool(), {"path": name}, context).ok
    checkpoint = services.checkpoints.begin(context.conversation_id, "patch turn")
    # One hunk does not match: nothing is written anywhere
    broken = patch.replace(" def two():\n-    return 2", " def two():\n-    return 99")
    failed = run(tool, {"patch": broken}, context)
    assert not failed.ok and "two.py" in failed.output and "Nearest lines" in failed.output
    assert (project / "one.py").read_bytes() == b"def one():\r\n    return 1\r\n" and not (project / "three.py").exists()
    # A syntax error in one file refuses the whole patch before writing
    bad = patch.replace("+    return 20", "+    return (20")
    assert not run(tool, {"patch": bad}, context).ok and "return 2\n" in (project / "two.py").read_text()
    done = run(tool, {"patch": patch}, context)
    assert done.ok, done.output
    assert "Patch applied: 3 files" in done.output
    assert (project / "one.py").read_bytes() == b"def one():\r\n    return 10\r\n"        # CRLF preserved
    assert (project / "two.py").read_text() == "def two():\n    return 20\n"
    assert (project / "three.py").read_text() == "def three():\n    return 3\n"
    assert sorted(done.changed_files) == sorted(str(project / n) for n in ("one.py", "three.py", "two.py"))
    from engine.agents.modes.edits import changed_paths, is_file_change
    assert is_file_change("apply_patch", done) and len(changed_paths("apply_patch", {}, done)) == 3
    # The restore point of the turn covers every file (undo restores the originals, removes the new file)
    assert {p.name for p, _ in services.checkpoints.turn_changes(context.conversation_id)} >= {"one.py", "two.py",
                                                                                              "three.py"}
    services.checkpoints.restore(context.conversation_id, checkpoint)
    assert (project / "one.py").read_bytes() == b"def one():\r\n    return 1\r\n" and not (project / "three.py").exists()
    for name in ("one.py", "two.py"):
        assert run(ReadFileTool(), {"path": name}, context).ok
    assert run(tool, {"patch": patch}, context).ok
    # Outside the project the tool asks; deletions and existing files as "new" are refused
    assert not tool.requires_confirmation({"patch": patch}, context)
    assert tool.requires_confirmation({"patch": "--- /tmp/x.py\n+++ /tmp/x.py\n@@ -1 +1 @@\n-a\n+b\n"}, context)
    deletion = run(tool, {"patch": "--- a/two.py\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-def two():\n-    return 20\n"}, context)
    assert not deletion.ok and "does not delete" in deletion.output and (project / "two.py").exists()
    again = run(tool, {"patch": "--- /dev/null\n+++ b/three.py\n@@ -0,0 +1 @@\n+x = 1\n"}, context)
    assert not again.ok and "already exists" in again.output
    assert [p.name for p in tool.target_paths({"patch": patch}, context)] == ["one.py", "two.py", "three.py"]


def test_a_new_file_created_meanwhile_is_never_overwritten(services, tmp_path, monkeypatch):
    from engine.tools.files import patch as patch_tools

    context = make_context(services, tmp_path)
    target = tmp_path / "late.py"

    async def guard(path, before, after, context):
        target.write_text("user = 'data'\n")              # someone creates the file between the plan and the write
        return None

    monkeypatch.setattr(patch_tools.tool, "guard_async", guard)
    result = run(ApplyPatchTool(), {"patch": "--- /dev/null\n+++ b/late.py\n@@ -0,0 +1 @@\n+x = 1\n"}, context)
    assert not result.ok and "created while patching" in result.output
    assert target.read_text() == "user = 'data'\n"


def test_single_file_patch_reports_edit_texts_and_placement(services, tmp_path):
    from engine.tools.files.files import ReadFileTool

    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    assert run(ReadFileTool(), {"path": "m.py"}, context).ok
    result = run(ApplyPatchTool(), {"path": "m.py", "patch": "@@ -30 +30 @@\n-    y = 2\n+    y = 5\n"}, context)
    assert result.ok and "Tolerant placement" in result.output and "Current m.py lines" in result.output
    path, before, after = result.edit_texts
    assert path == tmp_path / "m.py" and "y = 2" in before and "y = 5" in after


# --------------------------------------------------------------------------- #
# Edit format per model and per-model statistics
# --------------------------------------------------------------------------- #

def test_edit_format_by_size_and_measured_failures(tmp_path):
    from engine.agents.tool_choice.tool_selector import CODING_TOOLS
    from engine.coding.assist.edit_format import BLOCK, DIFF, EditStats, choose_format, coding_tools
    from engine.coding.assist.model_profile import profile_of

    small = profile_of(SimpleNamespace(name="qwen3:4b", parameter_size="4B"))
    big = profile_of(SimpleNamespace(name="llama3.3:70b", parameter_size="70B"))
    stats = EditStats(tmp_path / "edit_stats.json")
    assert choose_format(small, stats).name == BLOCK and choose_format(small, stats).note
    big_format = choose_format(big, stats)
    assert big_format.name == DIFF and "apply_patch" in big_format.tools and not big_format.note
    # Measured: the big model keeps failing search/replace -> block; it fails apply_patch -> dropped
    for _ in range(6):
        stats.record("llama3.3:70b", "edit_file", False)
    for _ in range(2):
        stats.record("llama3.3:70b", "edit_file", True)
    assert choose_format(big, stats).name == BLOCK
    # The small model's search/replace edits work well -> diff
    for _ in range(9):
        stats.record("qwen3:4b", "edit_file", True)
    stats.record("qwen3:4b", "multi_edit", False)
    assert choose_format(small, stats).name == DIFF
    for ok in (False,) * 6 + (True,) * 3:
        stats.record("qwen3:4b", "apply_patch", ok)
    assert "apply_patch" not in choose_format(small, stats).tools
    # Persisted, and forced by the setting
    reloaded = EditStats(tmp_path / "edit_stats.json")
    assert reloaded.counts("qwen3:4b", ("edit_file",)) == (9, 0)
    assert choose_format(small, reloaded, {"edit_format": "diff"}).name == DIFF
    # The coding tool list: edit tools replaced in place, the rest unchanged
    tools = coding_tools(CODING_TOOLS, choose_format(small, EditStats(None)))
    assert "multi_edit" not in tools and tools.index("replace_symbol") < tools.index("search_code")
    assert set(CODING_TOOLS) - {"multi_edit"} <= set(tools)


def test_selector_keeps_the_edit_format_of_the_chat(services):
    from engine.agents.tool_choice.tool_selector import ToolSelector
    from engine.coding.assist.edit_format import BLOCK_NOTE, EditFormat, FORMAT_TOOLS

    selector = ToolSelector(services.tools, services.ollama, "missing-model")
    calls = []

    def decide():
        calls.append(1)
        return EditFormat("block", FORMAT_TOOLS["block"], BLOCK_NOTE, "test")

    chosen = selector.edit_format_for("c1", decide)
    assert selector.edit_format_for("c1", decide) is chosen and len(calls) == 1       # decided once per chat
    assert selector.take_edit_note("c1").startswith("[Editing tip") and selector.take_edit_note("c1") == ""
    first = asyncio.run(selector.select("correggi il bug", True, conversation_id="c1", coding=True, edit_format=chosen))
    second = asyncio.run(selector.select("ora aggiungi un test", True, conversation_id="c1", coding=True,
                                         edit_format=chosen))
    names = [t.name for t in first]
    assert names == [t.name for t in second] and "replace_symbol" in names and "multi_edit" not in names


def test_multi_turn_chat_small_model_gets_the_edit_note_once_and_outcomes_are_recorded(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.coding.assist.edit_format import stats_for
    from engine.llm.catalogue.model_registry import ModelInfo
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain, offline_runner, write_call

    runner, fake = offline_runner(services)
    small = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192, parameter_size="4B")

    async def get_model(name):
        return small if name == MODEL else None
    services.models.get = get_model
    first = "Add a safe_div function to calc.py that returns None when the divisor is zero."
    second = "Now add a short docstring to safe_div in calc.py."

    async def scenario():
        fake.scripts = [write_call("calc.py", "def safe_div(a, b):\n    return None if b == 0 else a / b\n"),
                        {"message": {"content": "Done: safe_div added."}, "done": True}]
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message=first, model=MODEL,
                                                                 language="en", verification="off")))
        conversation_id = events1[0]["conversation"]["id"]
        calls_before = len(fake.calls)
        fake.scripts = [{"message": {"content": "Docstring added."}, "done": True}]
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=second,
                                                                 model=MODEL, language="en", verification="off")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return events1, events2, calls_before

    events1, events2, calls_before = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]

    def tips(messages):
        return [m for m in messages if str(m.get("content", "")).startswith("[Editing tip for this model]")]
    assert len(tips(fake.calls[0])) == 1                                     # first coding turn: the note
    assert len(tips(fake.calls[-1])) == 1                                    # kept in the history, never repeated
    assert stats_for(services).snapshot(MODEL).get("write_file") == [1, 0]


def test_agent_loop_records_edit_outcomes(services, tmp_path):
    from engine.coding.assist.edit_format import stats_for
    from engine.tools.framework.base import ToolResult

    class Loop:
        from engine.agents.loop.tools import ToolExecutionMixin
        _record_edit_outcome = ToolExecutionMixin._record_edit_outcome

    loop = Loop()
    loop._services = services
    loop._config = SimpleNamespace(model=SimpleNamespace(name="tiny:1b"), coding=True)
    loop._record_edit_outcome("edit_file", ToolResult.failure("text to replace not found"))
    loop._record_edit_outcome("apply_patch", ToolResult("ok"))
    loop._record_edit_outcome("read_file", ToolResult("ok"))
    assert stats_for(services).snapshot("tiny:1b") == {"edit_file": [0, 1], "apply_patch": [1, 0]}
    assert (services.settings.paths.data_dir / "edit_stats.json").is_file()
