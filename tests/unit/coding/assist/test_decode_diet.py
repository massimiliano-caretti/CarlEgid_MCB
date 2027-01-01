"""
agent.decode_diet (engine/coding/assist/decode_diet.py, CODE-SPEED; docs/research/2026-12-22-decode-diet.md):

  - edit_cost: the changed lines plus one anchor line on each side are needed, the rest of old_text / new_text is
    re-sent context; an anchored HEAD[upto]TAIL edit and an edit with no change are never counted
  - call_cost sums a multi_edit's items; other tools cost nothing
  - the editing tip gets the sentence only with the setting on for the model (auto = size class small), off by default
  - the note after an edit: only with the setting on, on a coding turn, for an edit that re-sent at least 8 unchanged
    lines and 150 tokens, at most twice a turn; the edit's result and the tool flow are untouched
  - the night trial's v2/06 edit shape (a 198-line file re-sent to change one line) gets the note
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.coding.assist import decode_diet as D
from engine.coding.assist.edit_format import (BLOCK_NOTE, EDIT_BLOCK_NOTE, NOTE_PREFIX, SMALL_FILE_LINES, EditStats,
                                              choose_format)
from engine.coding.assist.model_profile import profile_of
from engine.llm.catalogue.model_registry import ModelInfo

FILE = "".join(f"line_{n} = {n}\n" for n in range(40))


def _changed(text: str, line: int, new: str) -> str:
    lines = text.splitlines(True)
    lines[line] = new
    return "".join(lines)


def test_edit_cost_counts_the_unchanged_context_beyond_one_anchor_line():
    cost = D.edit_cost(FILE, _changed(FILE, 20, "line_20 = 'twenty'\n"))
    assert cost.unchanged_lines == 37                     # 40 lines, 1 changed, 1 anchor on each side
    needed = len("line_20 = 20\n") + len("line_20 = 'twenty'\n") + 2 * (len("line_19 = 19\n") + len("line_21 = 21\n"))
    assert cost.needed_chars == needed and cost.sent_chars == 2 * len(FILE) + 6
    assert cost.excess_tokens == round((cost.sent_chars - needed) * D.CODE_TOKENS_PER_CHAR)
    lean = "line_19 = 19\nline_20 = 20\nline_21 = 21\n"
    assert D.edit_cost(lean, lean.replace("= 20", "= 'twenty'")).unchanged_lines == 0
    assert D.edit_cost(FILE, _changed(FILE, 20, "x\n"), anchors=2).unchanged_lines == 35


def test_edit_cost_ignores_anchored_and_empty_changes():
    assert D.edit_cost("def f():\n[upto]\n    return 1", "def f():\n    return 2").unchanged_lines == 0
    assert D.edit_cost(FILE, FILE).excess_chars == 0
    head = D.edit_cost(FILE, "new first line\n" + FILE)  # an insertion at the start: no anchor before it
    assert head.unchanged_lines == 39


def test_call_cost_sums_a_multi_edit_and_skips_other_tools():
    one = D.call_cost("edit_file", {"path": "a.py", "old_text": FILE, "new_text": _changed(FILE, 5, "x\n")})
    many = D.call_cost("multi_edit", {"path": "a.py", "edits": [
        {"old_text": FILE, "new_text": _changed(FILE, 5, "x\n")}, "not an edit",
        {"old_text": FILE, "new_text": _changed(FILE, 5, "x\n")}]})
    assert many.unchanged_lines == 2 * one.unchanged_lines and many.sent_chars == 2 * one.sent_chars
    assert D.call_cost("write_file", {"path": "a.py", "content": FILE}) == D.EditCost()
    assert D.edits_of("edit_file", "not a dict") == []


def test_the_editing_tip_gets_the_sentence_only_when_the_setting_is_on(tmp_path):
    small = profile_of(ModelInfo("small:9b", parameter_size="9B"))
    big = profile_of(ModelInfo("big:70b", parameter_size="70B"))
    stats = EditStats(tmp_path / "edit_stats.json")
    before = BLOCK_NOTE.format(lines=SMALL_FILE_LINES) + " " + EDIT_BLOCK_NOTE
    assert choose_format(small, stats).note == before                                    # default: off
    assert choose_format(small, stats, {"decode_diet": "off"}).note == before
    assert choose_format(small, stats, {"decode_diet": "auto"}).note == before + " " + D.PROMPT_NOTE
    assert choose_format(big, stats, {"decode_diet": "auto"}).note == ""                 # auto: small models only
    assert choose_format(big, stats, {"decode_diet": "on"}).note == NOTE_PREFIX + D.PROMPT_NOTE
    assert choose_format(small, stats, {"decode_diet": True}).note.endswith(D.PROMPT_NOTE)   # YAML bare on
    assert "old_text" in D.PROMPT_NOTE and "new_text = those same lines" in D.PROMPT_NOTE
    assert "[upto]" not in D.PROMPT_NOTE + D.EDIT_NOTE    # an anchored span with a short new_text would delete code


class _Trace:
    def __init__(self):
        self.events = []

    def event(self, kind, text, problem=False, **_):
        self.events.append((kind, text))


class _Loop:
    def __init__(self, mode: str, coding: bool = True):
        agent = SimpleNamespace(decode_diet=mode)
        self._services = SimpleNamespace(settings=SimpleNamespace(agent=agent))
        self._config = SimpleNamespace(coding=coding, model=ModelInfo("qwen3.5:9b", parameter_size="9.7B"))
        self._trace = _Trace()
        self.notes = []

    def add_note(self, text):
        self.notes.append(text)


def _bloated() -> dict:
    """The night trial's v2/06 CALL 3 shape: a whole file re-sent to change one line."""
    big = "".join(f"    assert shape_{n}.area() == pytest.approx({n}.0)\n" for n in range(198))
    return {"name": "edit_file", "arguments": {"path": "tests/test_refactor.py", "old_text": big,
                                               "new_text": _changed(big, 100, "    assert True\n")}}


def test_the_note_follows_a_bloated_edit_twice_a_turn_at_most():
    loop = _Loop("auto")                                  # auto: qwen3.5:9b is a small model
    result = SimpleNamespace(ok=True, output="Edited.")
    note = D.after_call(loop, _bloated(), result, denied=False)
    assert note.startswith("[Edit size] Your last edit re-sent 195 unchanged lines") and loop.notes == [note]
    assert loop._trace.events[0][0] == "decode_diet" and result.output == "Edited."
    D.after_call(loop, _bloated(), result, denied=False)
    D.after_call(loop, _bloated(), result, denied=False)
    assert len(loop.notes) == D.NOTES_PER_TURN


def test_no_note_when_off_denied_lean_or_not_coding():
    result = SimpleNamespace(ok=True, output="")
    for loop, denied in ((_Loop("off"), False), (_Loop("on", coding=False), False), (_Loop("on"), True)):
        assert D.after_call(loop, _bloated(), result, denied=denied) == "" and loop.notes == []
    loop = _Loop("on")
    lean = {"name": "edit_file", "arguments": {"path": "a.py", "old_text": "a\nb\nc\n", "new_text": "a\nB\nc\n"}}
    assert D.after_call(loop, lean, result, denied=False) == ""
    assert D.after_call(loop, {"name": "read_file", "arguments": {"path": "a.py"}}, result, denied=False) == ""
    few_long = {"name": "edit_file", "arguments": {"path": "a.py", "old_text": "x" * 4000 + "\nold\n",
                                                   "new_text": "x" * 4000 + "\nnew\n"}}
    assert D.call_cost("edit_file", few_long["arguments"]).unchanged_lines == 0          # one long anchor line: lean
    assert D.after_call(loop, few_long, result, denied=False) == "" and loop.notes == []


def test_a_large_model_is_untouched_in_auto():
    loop = _Loop("auto")
    loop._config.model = ModelInfo("big:70b", parameter_size="70B")
    assert D.after_call(loop, _bloated(), SimpleNamespace(ok=True), denied=False) == "" and loop.notes == []
