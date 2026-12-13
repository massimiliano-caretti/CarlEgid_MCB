"""
Exact matching of edit_file / multi_edit (agent.edit_matching: exact, the default; engine/tools/files/edit_match.py):

  - an edit applies only where old_text occurs exactly and once (or replace_all); nothing is ever placed on a near
    match, an indentation-tolerant match or by the apply model;
  - a miss is an error the model can act on: the occurrences' lines, the closest region numbered with its first
    differing line, "only whitespace differs" when that is the case, the advice to copy or read again;
  - a file the chat has not read (nor written) cannot be edited, even with an exact unique old_text;
  - tolerant gives back the behaviour of before (its own tests run with it: test_near_match_edit.py and others).
"""

import asyncio

import pytest

from engine.tools.files import edit as edit_tools
from engine.tools.files import edit_match
from engine.tools.files.edit import EditError, EditFileTool, MultiEditTool, NotFoundError, Replacement, apply_replacement

SOURCE = ("import os\n\n\ndef load(path):\n    with open(path) as handle:\n        return handle.read()\n\n\n"
          "def size(path):\n    return os.path.getsize(path)\n\n\ndef total(paths):\n    return sum(size(p) for p in paths)\n")
TWICE = "def a():\n    count = 1\n    return count\n\n\ndef b():\n    count = 1\n    return count\n"


@pytest.fixture(autouse=True)
def clean_windows():
    edit_tools.forget_windows()
    yield
    edit_tools.forget_windows()


def run(coro):
    return asyncio.run(coro)


def make_context(services, project_root, matching=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    services.settings.agent.edit_near_match = "on"               # would place a near match in tolerant mode
    if matching is not None:
        services.settings.agent.edit_matching = matching
    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="main:32b", services=services, emit=emit,
                       project_root=project_root)


def read(context, name):
    from engine.tools.files.files import ReadFileTool
    assert run(ReadFileTool().run({"path": name}, context)).ok


# --------------------------------------------------------------------------- #
# apply_replacement: exact by default
# --------------------------------------------------------------------------- #

def test_exact_is_the_default_setting():
    from engine.core.settings.agent_coding import CodingReviewSettings

    assert CodingReviewSettings().edit_matching == "exact"
    assert edit_match.mode_of(None) == "exact" and edit_match.tolerant(object()) is False


def test_two_occurrences_list_both_lines_with_the_line_before():
    with pytest.raises(EditError) as error:
        apply_replacement(TWICE, Replacement("    count = 1", "    count = 2"))
    text = str(error.value)
    assert not isinstance(error.value, NotFoundError)
    assert "appears 2 times (at lines 2, 7)" in text and "replace_all=true" in text
    assert "    1  def a():\n    2      count = 1" in text and "    6  def b():\n    7      count = 1" in text
    assert apply_replacement(TWICE, Replacement("count = 1", "count = 2", replace_all=True)) == TWICE.replace("1", "2")


def test_a_uniform_indentation_shift_is_applied_with_new_text_shifted_alike():
    # live 2026-11-17 (a live chat): a method copied with the read_file padding, two spaces more on every line
    source = "class A:\n    def f(self):\n        x = 1\n\n        return x\n\nB = 1\n"
    more = Replacement("      def f(self):\n          x = 1\n\n          return x\n",
                       "      def f(self):\n          x = 2\n\n          return x + 1\n")
    assert apply_replacement(source, more) == source.replace("x = 1", "x = 2").replace("return x\n", "return x + 1\n")
    less = Replacement("def f(self):\n    x = 1", "def f(self):\n    x = 3")
    assert apply_replacement(source, less) == source.replace("x = 1", "x = 3")
    # new_text indented less than the shift to drop: not guessed
    with pytest.raises(NotFoundError):
        apply_replacement(source, Replacement("      def f(self):\n          x = 1", "def g():\n          x = 1"))
    # the same shifted block twice: ambiguous, not applied
    twice = "if a:\n    y = 1\nif b:\n    y = 1\n"
    with pytest.raises(NotFoundError):
        apply_replacement(twice, Replacement("      y = 1", "      y = 2"))


def test_a_whitespace_only_difference_is_named_and_not_applied():
    source = "class A:\n    def f(self):\n        return 1\n"
    with pytest.raises(NotFoundError) as error:              # a mixed shift: 4 spaces less, then 2 more
        apply_replacement(source, Replacement("def f(self):\n          return 1", "def f(self):\n          return 2"))
    text = str(error.value)
    assert "Only whitespace differs from lines 2-3, it is not applied." in text
    assert "line 2: only whitespace (indentation: the file has 4 spaces, old_text none)" in text
    assert "Closest lines 2-3 (current content, numbered; copy old_text exactly from here):\n" in text
    assert "    2      def f(self):\n    3          return 1" in text
    # trailing spaces and tabs are told apart (trailing spaces alone are applied on a unique block: blank drift)
    with pytest.raises(NotFoundError, match="trailing spaces"):
        apply_replacement("x = 1  \ny = 2\nx = 1  \ny = 2\n", Replacement("x = 1\ny = 2", "x = 0\ny = 2"))
    with pytest.raises(NotFoundError, match="the file has 1 tab, old_text 4 spaces"):
        apply_replacement("if x:\n\ta = 1\n\treturn 1\n", Replacement("if x:\n    a = 1\n    return 1", "if x:\n    return 2"))
    # one line of two off (the other exact): applied with the file's tab (reindented_replacement)
    assert apply_replacement("if x:\n\treturn 1\n", Replacement("if x:\n    return 1", "if x:\n    return 2")) == \
        "if x:\n\treturn 2\n"


BILLING = ('from __future__ import annotations\n\nfrom decimal import Decimal\n\nfrom crm.customer import Customer\n'
           '\n\nVIP_DISCOUNT = Decimal("0.10")\n\n\ndef discount(customer: Customer) -> Decimal:\n'
           '    return VIP_DISCOUNT if customer.vip else Decimal(0)\n')


def test_blank_line_count_and_trailing_spaces_drift_is_applied_on_a_unique_block():
    # live 2026-12-12 (task 07): one blank line less / more in old_text failed twice on crm/billing.py
    fewer = Replacement('from crm.customer import Customer\n\nVIP_DISCOUNT = Decimal("0.10")',
                        'from crm.client import Client\n\nVIP_DISCOUNT = Decimal("0.10")')
    notes: list[str] = []
    after = apply_replacement(BILLING, fewer, notes=notes)
    assert after == BILLING.replace('from crm.customer import Customer\n\n\nVIP',
                                    'from crm.client import Client\n\nVIP')
    assert len(notes) == 1 and "blank lines or trailing spaces" in notes[0] and "lines 5-8" in notes[0]
    more = Replacement('from decimal import Decimal\n\nfrom crm.customer import Customer\n\n\n\nVIP_DISCOUNT = '
                       'Decimal("0.10")   \n', 'from decimal import Decimal\n\nfrom crm.client import Client\n\n\n'
                       'VIP_DISCOUNT = Decimal("0.10")\n')
    assert apply_replacement(BILLING, more) == BILLING.replace("crm.customer import Customer", "crm.client import Client")
    # the blank lines old_text has at its start / end are not part of the block: the file's own spacing stays
    edged = Replacement("\n\ndef discount(customer: Customer) -> Decimal:\n\n", "\n\ndef discount(c) -> Decimal:\n\n")
    assert apply_replacement(BILLING, edged) == BILLING.replace("customer: Customer)", "c)")


def test_blank_drift_is_never_applied_when_ambiguous_or_when_text_or_indentation_differs():
    twice = "a = 1\n\nb = 2\n\n\na = 1\nb = 2\n"
    with pytest.raises(NotFoundError):                       # the drifted block occurs twice: not guessed
        apply_replacement(twice, Replacement("a = 1\n\n\nb = 2", "a = 3\nb = 2"))
    with pytest.raises(NotFoundError):                       # a character differs: still a miss
        apply_replacement(BILLING, Replacement('from crm.customer import Customer\nVIP_DISCOUNT = Decimal("0.1")', "x"))
    with pytest.raises(NotFoundError):                       # leading whitespace stays exact (with a blank drift too)
        apply_replacement(BILLING, Replacement("def discount(customer: Customer) -> Decimal:\n\n"
                                               "  return VIP_DISCOUNT if customer.vip else Decimal(0)", "x"))
    assert edit_match.blank_drift_replacement("x = 1\n", "y = 1", "y = 2") is None
    assert edit_match.blank_drift_replacement("x = 1\n", "\n\n", "") is None


def test_edit_file_reports_the_blank_drift_tolerance(services, tmp_path):
    (tmp_path / "billing.py").write_text(BILLING)
    context = make_context(services, tmp_path)
    read(context, "billing.py")
    result = run(EditFileTool().run({"path": "billing.py",
                                     "old_text": 'from crm.customer import Customer\nVIP_DISCOUNT = Decimal("0.10")',
                                     "new_text": 'from crm.client import Client\nVIP_DISCOUNT = Decimal("0.10")'},
                                    context))
    assert result.ok, result.output
    assert "matched with a tolerance" in result.output
    assert "from crm.client import Client\nVIP_DISCOUNT" in (tmp_path / "billing.py").read_text()
    multi = run(MultiEditTool().run({"path": "billing.py", "edits": [
        {"old_text": "from decimal import Decimal\nfrom crm.client import Client",
         "new_text": "from decimal import Decimal\n\nfrom crm.client import Client"}]}, context))
    assert multi.ok, multi.output
    assert "edit 1: (old_text matched with a tolerance" in multi.output


def test_no_match_shows_the_closest_region_and_its_first_difference():
    with pytest.raises(NotFoundError) as error:
        apply_replacement(SOURCE, Replacement("def size(path):\n    return os.path.getsize(path=path)", "x"))
    text = str(error.value)
    assert text.startswith("text to replace not found in the file: old_text must match it exactly")
    assert ("First difference at line 10: the file has 'return os.path.getsize(path)', old_text has "
            "'return os.path.getsize(path=path)'.") in text
    assert "Closest lines 9-10, the most similar region" in text
    assert "    9  def size(path):\n   10      return os.path.getsize(path)" in text
    assert "Nearest lines" not in text
    with pytest.raises(NotFoundError, match="Nothing similar is in the file"):
        apply_replacement(SOURCE, Replacement("zzzz qqqq", "x"))


def test_a_long_closest_region_keeps_its_start_and_end():
    lines = [f"    value_{n} = {n}" for n in range(1, 31)]
    content = "def f():\n" + "\n".join(lines) + "\n"
    old = "def f():\n" + "\n".join(lines).replace("value_15 = 15", "value_15 = 16")
    with pytest.raises(NotFoundError) as error:
        apply_replacement(content, Replacement(old, "def f():\n    pass"))
    text = str(error.value)
    assert "First difference at line 16" in text and "15 lines omitted" in text
    assert "    1  def f():" in text and "   31      value_30 = 30" in text


def test_tolerant_keeps_the_old_errors_and_placement():
    with pytest.raises(EditError, match=r"appears 2 times: add context lines"):
        apply_replacement(TWICE, Replacement("    count = 1", "x"), tolerant=True)
    with pytest.raises(NotFoundError, match="Nearest lines"):
        apply_replacement(SOURCE, Replacement("def size(path):\n    return os.path.getsize(path=path)", "x"), tolerant=True)
    source = "class A:\n    def f(self):\n        return 1\n"
    assert apply_replacement(source, Replacement("def f(self):\n    return 1", "def f(self):\n    return 2"),
                             tolerant=True) == "class A:\n    def f(self):\n        return 2\n"


# --------------------------------------------------------------------------- #
# The tools on real files
# --------------------------------------------------------------------------- #

def test_edit_file_never_places_a_near_match_and_leaves_the_file(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    result = run(EditFileTool().run({"path": "m.py", "old_text": "def size(path):\n    return os.path.getsize(path=path)",
                                     "new_text": "def size(path):\n    return os.stat(path).st_size"}, context))
    assert not result.ok and "Closest lines 9-10" in result.output
    assert not getattr(result, "near_matched", False) and not getattr(result, "fast_applied", None)
    assert (tmp_path / "m.py").read_text() == SOURCE
    # the same call in tolerant mode places it (the behaviour of before)
    context = make_context(services, tmp_path, "tolerant")
    read(context, "m.py")
    result = run(EditFileTool().run({"path": "m.py", "old_text": "def size(path):\n    return os.path.getsize(path=path)",
                                     "new_text": "def size(path):\n    return os.stat(path).st_size"}, context))
    assert result.ok and result.near_matched is True


def test_an_exact_edit_of_a_file_not_read_is_refused(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    wanted = {"path": "m.py", "old_text": "return os.path.getsize(path)", "new_text": "return 0"}
    refused = run(EditFileTool().run(wanted, context))
    assert not refused.ok and "read the file first with read_file (m.py)" in refused.output
    assert (tmp_path / "m.py").read_text() == SOURCE
    read(context, "m.py")
    assert run(EditFileTool().run(wanted, context)).ok
    # a file the agent wrote itself needs no read; one changed by someone else since is refused as before
    from engine.tools.files.files import WriteFileTool
    assert run(WriteFileTool().run({"path": "new.py", "content": "x = 1\n"}, context)).ok
    assert run(EditFileTool().run({"path": "new.py", "old_text": "x = 1", "new_text": "x = 2"}, context)).ok
    (tmp_path / "new.py").write_text("x = 3\n")
    stale = run(EditFileTool().run({"path": "new.py", "old_text": "x = 3", "new_text": "x = 4"}, context))
    assert not stale.ok and "changed since it was last read" in stale.output
    # exact: an old_text of 3+ lines found exactly once shows the current text (live 2026-11-17, a live chat)
    fresh = make_context(services, tmp_path)
    block = "def load(path):\n    with open(path) as handle:\n        return handle.read()\n"
    assert run(EditFileTool().run({"path": "m.py", "old_text": block, "new_text": block.replace("read()", "read(9)")},
                                  fresh)).ok
    assert "read(9)" in (tmp_path / "m.py").read_text()
    assert not run(EditFileTool().run({"path": "m.py", "old_text": "import os\n\n\ndef load(path):",
                                       "new_text": "import re"}, make_context(services, tmp_path))).ok   # 2 lines
    # tolerant: the exact unique old_text needs no read, as before
    other = make_context(services, tmp_path, "tolerant")
    assert run(EditFileTool().run({"path": "m.py", "old_text": "def total(paths):", "new_text": "def total(items):"},
                                  other)).ok


def test_multi_edit_names_the_edit_and_applies_nothing(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    result = run(MultiEditTool().run({"path": "m.py", "edits": [
        {"old_text": "import os", "new_text": "import os\nimport sys"},
        {"old_text": "  def size(path):\n  return os.path.getsize(path)", "new_text": "  def size(path):\n  return 0"},
    ]}, context))
    assert not result.ok and (tmp_path / "m.py").read_text() == SOURCE
    assert result.output.startswith("ERROR: edit 2 of 2 (no change applied, line numbers after the edits before it): "
                                    "text to replace not found")
    assert "Only whitespace differs from lines 10-11" in result.output
    unread = make_context(services, tmp_path)
    refused = run(MultiEditTool().run({"path": "m.py", "edits": [{"old_text": "import os", "new_text": "import re"}]},
                                      unread))
    assert not refused.ok and "read the file first" in refused.output


def test_the_line_range_window_replaces_the_region_when_on(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    tool = EditFileTool()
    tool.set_line_ranges(True)
    result = run(tool.run({"path": "m.py", "old_text": "def size(path):\n    return os.path.getsize(path=path)",
                           "new_text": "x"}, context))
    assert not result.ok and "First difference at line 10" in result.output
    assert "Closest region, lines" in result.output and "start_line and end_line" in result.output
    assert "Closest lines 9-10" not in result.output


def test_the_description_follows_the_setting(services):
    from engine.tools.files.edit_schemas import EDIT_FILE_DESCRIPTION, EDIT_FILE_TOLERANT_DESCRIPTION
    from engine.tools.framework.tool_variants import sync_tool_variants

    tool = services.tools.get("edit_file")
    sync_tool_variants(services)
    assert tool.description == EDIT_FILE_DESCRIPTION and "tolerated" not in tool.description
    services.settings.agent.edit_matching = "tolerant"
    sync_tool_variants(services)
    assert tool.description == EDIT_FILE_TOLERANT_DESCRIPTION
    services.settings.agent.edit_matching = "exact"
    sync_tool_variants(services)
    assert tool.description == EDIT_FILE_DESCRIPTION


# --------------------------------------------------------------------------- a few lines off (live 2026-11-17 evening)

LIVE_FILE = ("        faces.append(face_info)\n\n        return faces\n\n\nclass FaceDetector:\n    \"\"\"\n"
             "    Core engine.\n    \"\"\"\n\n    def __init__(self):\n        pass\n")


def test_a_block_with_only_its_first_line_mis_indented_is_applied_and_that_line_fixed():
    from engine.tools.files.edit import Replacement, apply_replacement

    old = "          return faces\n\n\nclass FaceDetector:\n    \"\"\"\n    Core engine.\n    \"\"\"\n"
    new = "          return faces\n\n    def extra(self):\n        return 1\n\n\nclass FaceDetector:\n    \"\"\"\n    Core engine.\n    \"\"\"\n"
    done = apply_replacement(LIVE_FILE, Replacement(old, new))
    assert "        return faces\n\n    def extra(self):" in done and "          return faces" not in done
    assert done.endswith("    def __init__(self):\n        pass\n")


def test_more_lines_off_than_exact_or_a_text_change_stay_refused():
    import pytest
    from engine.tools.files.edit import NotFoundError, Replacement, apply_replacement

    messy = "          return faces\n\n\n  class FaceDetector:\n      \"\"\"\n    Core engine.\n"
    with pytest.raises(NotFoundError):
        apply_replacement(LIVE_FILE, Replacement(messy, "x\n"))
    changed = "          return faces\n\n\nclass FaceDetector:\n    \"\"\"\n    Core ENGINE.\n"
    with pytest.raises(NotFoundError):
        apply_replacement(LIVE_FILE, Replacement(changed, "x\n"))
