"""An edit that only observes the code is not announced as the fix (engine/agents/modes/debug_mode/same_behaviour.py)."""

import pytest

from engine.agents.modes.debug_mode.detection import FIX, HYPOTHESIZE, INSTRUMENT, VERIFY, edit_added_lines
from engine.agents.modes.debug_mode.protocol import DebugProtocol
from engine.agents.modes.debug_mode.same_behaviour import edit_observes_only, observes_only

OLD = '''def net(item):
    """Net amount."""
    return Decimal(str(round(float(item.price) * item.quantity, 2)))
'''
OBSERVED = '''import sys
def net(item):
    """Net amount."""
    # look at the raw value
    raw = float(item.price) * item.quantity
    kind = type(raw)
    print(f"DEBUG raw={raw} {kind}", file=sys.stderr)
    return Decimal(str(round(raw, 2)))
'''


@pytest.mark.parametrize("before, after, same", [
    (OLD, OBSERVED, True),
    (OBSERVED, OLD, True),                                                     # its removal
    (OLD, OLD.replace("return", "# why\n    return"), True),                   # a comment
    (OLD, OBSERVED.replace("round(raw, 2)", "round(raw, 3)"), False),          # a print and a change
    (OLD, OLD.replace("float(item.price)", "item.price"), False),              # a fix
    ("a = f(x)\nb = 0\nreturn a", "old = a\nb = 0\nreturn old", False),        # another order: not told apart, so a fix
    ("print(total)", "print(total * 2)", False),                               # the program's own output
    ("else:\n    x = 1", "else:\n    print('DEBUG')\n    x = 1", False),       # not parsable alone: as before
    ("import utils", "from textkit import chunked", False),                    # a re-export, or a piece of the file
    ("", "x = 1", False),
])
def test_only_what_the_code_computes_counts(before, after, same):
    assert observes_only(before, after) is same


def _reproduced() -> DebugProtocol:
    protocol = DebugProtocol(active=True)
    protocol.stage, protocol.failure = HYPOTHESIZE, "AssertionError"
    return protocol


def _edit(protocol, old, new):
    arguments = {"path": "a.py", "old_text": old, "new_text": new}
    return protocol.observe_edit("a.py", edit_added_lines("edit_file", arguments), scratch=False,
                                 observes=edit_observes_only("edit_file", arguments, None))


def test_a_debug_print_with_a_helper_name_is_the_instrument_stage_and_the_fix_is_still_the_fix():
    protocol = _reproduced()
    assert _edit(protocol, OLD, OBSERVED) == []
    assert protocol.stage == INSTRUMENT and not protocol.fixed_files and protocol.instrumentation
    notes = _edit(protocol, OBSERVED, OLD.replace("float(item.price)", "item.price"))
    assert protocol.fixed_files == {"a.py"} and protocol.stage in (FIX, VERIFY) and any("VERIFY" in n for n in notes)


def test_removing_the_prints_does_not_undo_a_verification():
    protocol = _reproduced()
    protocol.stage, protocol.verified = VERIFY, True
    protocol.fixed_files.add("a.py")
    assert _edit(protocol, OBSERVED, OLD) == [] and protocol.verified


def test_the_note_on_external_calls_leaves_the_test_runner_alone(tmp_path):
    from engine.coding.knowledge.cutoff import cutoff_note

    code = "import pytest\nimport shinylib\n\ndef test_a():\n    with pytest.raises(ValueError):\n        shinylib.go()\n"
    note = cutoff_note(tmp_path, "tests/test_a.py", code, code)
    assert "shinylib" in note and "- pytest" not in note
    assert "- pytest" in cutoff_note(tmp_path, "tool.py", code, code)
