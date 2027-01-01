"""
Near-match apply of edit_file / multi_edit (engine/tools/files/near_match.py, agent.edit_near_match), a part of
agent.edit_matching tolerant (the exact default never places a near match: test_exact_edit.py):

  - an old_text remembered slightly wrong is applied to the ONE block it almost matches (every line >= 0.6 similar,
    average >= 0.88, ahead of the runner-up by 0.04, as many lines as old_text), through the normal write path;
  - the result says which lines were matched approximately and how many characters differed, and shows the replaced
    original lines above the diff; the agent loop records the distinct outcome edit_file_near;
  - two plausible blocks, a block too different, an anchored or replace_all edit, a result the syntax guard refuses:
    nothing is applied and the window offer / the normal error stay exactly as they were;
  - off | auto (size class small / medium of the turn's model) | on.
"""

import asyncio
from types import SimpleNamespace

import pytest

from engine.tools.files import edit as edit_tools
from engine.tools.files import near_match
from engine.tools.files.edit import EditFileTool, MultiEditTool

SOURCE = ("import os\n\n\ndef load(path):\n    with open(path) as handle:\n        return handle.read()\n\n\n"
          "def size(path):\n    return os.path.getsize(path)\n\n\ndef total(paths):\n    return sum(size(p) for p in paths)\n")
AMBIGUOUS = "def a():\n    count = 1\n    return count\n\n\ndef b():\n    count = 1\n    return count\n"
OLD = "def size(path):\n    return os.path.getsize(path=path)"          # the model misremembered the call
NEW = "def size(path):\n    return os.stat(path).st_size"
TOO_DIFFERENT = "def size(path):\n    return os.path.getsize(path)  # size in bytes on the disk"
EDITED = SOURCE.replace("return os.path.getsize(path)", "return os.stat(path).st_size")


@pytest.fixture(autouse=True)
def clean_windows():
    edit_tools.forget_windows()
    yield
    edit_tools.forget_windows()


def run(coro):
    return asyncio.run(coro)


def make_context(services, project_root, mode="on"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    services.settings.agent.apply_model = "off"                  # no apply model: the error comes back as it is
    services.settings.agent.edit_near_match = mode
    services.settings.agent.edit_matching = "tolerant"
    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="main:32b", services=services, emit=emit,
                       project_root=project_root)


def read(context, name):
    from engine.tools.files.files import ReadFileTool
    assert run(ReadFileTool().run({"path": name}, context)).ok


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

def test_find_applies_the_unique_near_match_and_counts_the_differences():
    match = near_match.find(SOURCE, OLD, NEW)
    assert (match.first, match.last, match.differed, match.edit) == (9, 10, 5, 0)
    assert match.original == "def size(path):\n    return os.path.getsize(path)\n" and match.after == EDITED
    # The new text takes the real indentation of the block (as the indentation-tolerant exact match does)
    nested = "class Store:\n    def size(self):\n        return self.n\n"
    match = near_match.find(nested, "def size(self):\n    return self.count", "def size(self):\n    return len(self.items)")
    assert match is not None and match.after == "class Store:\n    def size(self):\n        return len(self.items)\n"
    # The note names the lines and shows them numbered
    text = near_match.note([near_match.find(SOURCE, OLD, NEW)])
    assert text == ("Note: old_text did not match exactly; matched approximately lines 9-10 (5 characters differed). "
                    "Replaced original lines:\n    9  def size(path):\n   10      return os.path.getsize(path)\n")


def test_find_refuses_what_it_cannot_place():
    assert near_match.find(AMBIGUOUS, "    count = 0\n    return count", "    return 1") is None   # two plausible blocks
    assert near_match.find(SOURCE, TOO_DIFFERENT, NEW) is None                                    # average below 0.88
    assert near_match.find(SOURCE, OLD, NEW, replace_all=True) is None
    assert near_match.find(SOURCE, "def size(path):\n[upto]\n    return os.path.getsize(path=path)", NEW) is None
    assert near_match.find("x = 1\n", "x = 2\ny = 3\nz = 4", "x") is None                          # longer than the file
    assert near_match.find(SOURCE, "   \n", NEW) is None and near_match.find("", OLD, NEW) is None
    assert near_match.find(SOURCE, "def size(path):\n    return os.path.getsize(path)", "def size(path):\n    return os.path.getsize(path)") is None
    # A block where one line is far from its line of old_text, whatever the average
    assert near_match.find(SOURCE, "def size(path):\n    raise NotImplementedError", NEW) is None


def test_long_blocks_are_shown_head_and_tail():
    lines = [f"    line_{n} = {n}" for n in range(1, 41)]
    content = "def f():\n" + "\n".join(lines) + "\n"
    old = "def f():\n" + "\n".join(lines).replace("line_20 = 20", "line_20 = 21")
    match = near_match.find(content, old, "def f():\n    pass")
    assert match is not None and (match.first, match.last) == (1, 41)
    shown = near_match.note([match])
    assert "    1  def f():" in shown and "   41      line_40 = 40" in shown and "... 11 lines omitted ..." in shown
    assert "line_20" not in shown


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #

def test_edit_file_applies_the_near_match_and_shows_the_replaced_lines(services, tmp_path):
    services.settings.agent.coding_compact_results = False
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    result = run(EditFileTool().run({"path": "m.py", "old_text": OLD, "new_text": NEW}, context))
    assert result.ok, result.output
    assert result.output.startswith("Note: old_text did not match exactly; matched approximately lines 9-10 (5 characters "
                                    "differed). Replaced original lines:\n    9  def size(path):\n   10      return os.path.getsize(path)\n")
    assert "File edited: m.py" in result.output and "-    return os.path.getsize(path)" in result.display_output
    assert "+    return os.stat(path).st_size" in result.display_output and "Current m.py lines" in result.output
    assert result.near_matched is True and not getattr(result, "fast_applied", None)
    assert (tmp_path / "m.py").read_text() == EDITED
    assert any(p.name == "m.py" for p, _ in services.checkpoints.turn_changes(context.conversation_id))   # restore point


def test_what_the_margin_refuses_keeps_the_window_offer_and_the_error(services, tmp_path):
    (tmp_path / "m.py").write_text(AMBIGUOUS)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    arguments = {"path": "m.py", "old_text": "    count = 0\n    return count", "new_text": "    return 1"}
    windowed = EditFileTool()
    windowed.set_line_ranges(True)
    result = run(windowed.run(arguments, context))
    assert not result.ok and "text to replace not found" in result.output and "Closest region, lines" in result.output
    assert (tmp_path / "m.py").read_text() == AMBIGUOUS and not hasattr(result, "near_matched")
    result = run(EditFileTool().run(arguments, context))
    assert not result.ok and "Nearest lines" in result.output and (tmp_path / "m.py").read_text() == AMBIGUOUS


def test_a_near_match_the_syntax_guard_refuses_falls_back_to_the_normal_error(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    result = run(EditFileTool().run({"path": "m.py", "old_text": OLD, "new_text": "def size(path):\n    return os.stat(path).st_size +"},
                                    context))
    assert not result.ok and "text to replace not found" in result.output and "Note:" not in result.output
    assert (tmp_path / "m.py").read_text() == SOURCE


def test_a_multi_edit_near_match_the_syntax_guard_refuses_names_the_edit_and_writes_nothing(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    edits = [{"old_text": "import os", "new_text": "import os\nimport sys"},
             {"old_text": OLD, "new_text": "def size(path):\n    return os.stat(path).st_size +"}]
    result = run(MultiEditTool().run({"path": "m.py", "edits": edits}, context))
    assert not result.ok and result.output.startswith("ERROR: edit 2 of 2: text to replace not found")
    assert "lines 10-11" in result.output and (tmp_path / "m.py").read_text() == SOURCE


def test_off_keeps_the_old_behaviour(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path, mode="off")
    read(context, "m.py")
    result = run(EditFileTool().run({"path": "m.py", "old_text": OLD, "new_text": NEW}, context))
    assert not result.ok and "text to replace not found" in result.output and (tmp_path / "m.py").read_text() == SOURCE


def test_multi_edit_near_matches_one_edit_and_applies_the_rest_exactly(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    edits = [{"old_text": "import os", "new_text": "import os\nimport sys"},    # exact; one line more below it
             {"old_text": OLD, "new_text": NEW}]                                # near
    result = run(MultiEditTool().run({"path": "m.py", "edits": edits}, context))
    assert result.ok, result.output
    assert result.output.startswith("Note: edit 2 of 2: old_text did not match exactly; matched approximately lines 10-11 "
                                    "(line numbers at the time of this edit) (5 characters differed). Replaced original "
                                    "lines:\n   10  def size(path):\n   11      return os.path.getsize(path)\n")
    assert result.near_matched is True
    assert (tmp_path / "m.py").read_text() == EDITED.replace("import os\n", "import os\nimport sys\n", 1)
    # All or nothing: a second edit the margin refuses leaves the file untouched, with the usual error
    read(context, "m.py")
    edits = [{"old_text": "import sys", "new_text": "import sys, re"}, {"old_text": TOO_DIFFERENT, "new_text": NEW}]
    result = run(MultiEditTool().run({"path": "m.py", "edits": edits}, context))
    assert not result.ok and "edit 2 of 2" in result.output and "not found" in result.output
    assert (tmp_path / "m.py").read_text() == EDITED.replace("import os\n", "import os\nimport sys\n", 1)


def test_the_setting_decides_per_model(services, tmp_path, monkeypatch):
    from engine.llm.catalogue.model_registry import ModelInfo

    installed = {"small:4b": ModelInfo("small:4b", parameter_size="4B"), "mid:30b": ModelInfo("mid:30b", parameter_size="30B"),
                 "big:70b": ModelInfo("big:70b", parameter_size="70B")}

    async def get(name):
        return installed.get(name)

    monkeypatch.setattr(services.models, "get", get)

    def context(model, mode):
        made = make_context(services, tmp_path, mode)
        made.model_name = model
        return made

    assert run(near_match.wanted(context("small:4b", "auto"))) is True
    assert run(near_match.wanted(context("mid:30b", "auto"))) is True
    assert run(near_match.wanted(context("big:70b", "auto"))) is False
    assert run(near_match.wanted(context("mystery", "auto"))) is False          # nothing known about its size
    assert run(near_match.wanted(context("unlisted:7b", "auto"))) is True       # the size tag of the name
    assert run(near_match.wanted(context("", "auto"))) is False
    assert run(near_match.wanted(context("small:4b", "off"))) is False and run(near_match.wanted(context("big:70b", "on"))) is True
    # YAML reads a bare on / off as a boolean
    assert run(near_match.wanted(context("big:70b", True))) is True and run(near_match.wanted(context("small:4b", False))) is False


def test_a_near_matched_edit_is_recorded_as_its_own_outcome(services):
    from engine.coding.assist.edit_format import NEAR_MATCH_OUTCOME, stats_for
    from engine.tools.framework.base import ToolResult
    import engine.agents.loop.tools as loop_tools

    recorded = SimpleNamespace(_services=services, _config=SimpleNamespace(coding=True, model=SimpleNamespace(name="m1")))
    near = ToolResult("ok")
    near.near_matched = True
    loop_tools.ToolExecutionMixin._record_edit_outcome(recorded, "edit_file", near)
    loop_tools.ToolExecutionMixin._record_edit_outcome(recorded, "multi_edit", near)
    loop_tools.ToolExecutionMixin._record_edit_outcome(recorded, "edit_file", ToolResult("ok"))
    loop_tools.ToolExecutionMixin._record_edit_outcome(recorded, "edit_file", ToolResult.failure("no"))
    stats = stats_for(services)
    assert stats.counts("m1", (NEAR_MATCH_OUTCOME,)) == (2, 0) and stats.counts("m1", ("edit_file",)) == (1, 1)
    assert stats.counts("m1", ("multi_edit",)) == (0, 0) and NEAR_MATCH_OUTCOME in stats.snapshot("m1")
    assert stats.failure_rate("m1", ("edit_file", "multi_edit"), 2) == 0.5      # the exact edits still measure the model


def test_compact_result_has_the_excerpt_without_the_diff(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    result = run(EditFileTool().run({"path": "m.py", "old_text": OLD, "new_text": NEW}, context))
    assert result.ok and "Current m.py lines" in result.output and "+    return os.stat" not in result.output
