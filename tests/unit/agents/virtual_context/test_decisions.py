"""
The decisions of a coding session kept by rules when its older part is folded (engine/agents/virtual_context/decisions.py,
agent.compaction_decisions) and their optional Why list (decisions_why.py, agent.compaction_structured
"deterministic+model"). No model in the extractor:

  - each kind: the user's messages (verbatim when short), root cause / hypothesis lines, "Not done" lines (inline and as
    bullets), ask_user with its answer, abandoned approaches (undo_changes, a reverted edit, a repeated failure, "same
    approach failed"), approved plans; engine notes and step notes are not the user's words;
  - caps: per kind, the token budget, long messages cut; deduplicated; in the conversation's order;
  - secrets redacted; fixed per cut; the mid-turn task state carries the lines; off = nothing;
  - the model part: runs only through the residency policy's run_aux, its answer checked, used only at the next cut.
"""

from __future__ import annotations

import asyncio
import json
import types

from engine.agents.loop.task_state_compactor import compaction_mode, fallback_summary, MODE_DETERMINISTIC
from engine.agents.modes.plan_mode import approved_plan_message
from engine.agents.virtual_context import decisions, decisions_why
from engine.llm.context.context_builder import TURN_NOTE_LABEL, estimate_text_tokens

CONSTRAINT = "Do not touch the public API of parser.py, and keep Python 3.9 compatibility."
CAUSE = "Root cause: parser.py:41 splits on ',' before stripping the quotes."
GH_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"


def _user(text, **extra):
    return {"role": "user", "content": text, **extra}


def _assistant(text="", calls=()):
    return {"role": "assistant", "content": text,
            "tool_calls": [{"function": {"name": name, "arguments": arguments}} for name, arguments in calls]}


def _tool(name, content):
    return {"role": "tool", "tool_name": name, "content": content}


def _kinds(messages):
    return [(item.kind, item.text) for item in decisions.select(decisions.extract(messages), decisions.PIN_TOKENS)]


# --------------------------------------------------------------------------- #
# Each kind
# --------------------------------------------------------------------------- #

def test_user_messages_are_kept_word_for_word_and_notes_are_not():
    found = _kinds([_user("Fix the CSV parser: test_quotes fails."),
                    _user(CONSTRAINT + "\n\n" + TURN_NOTE_LABEL + "\nToday is Monday"),
                    _user("[Reflect before retrying: run_tests failed 2 times in a row.]"),
                    _user("a step note", step_note=True)])
    assert found == [("user", "Fix the CSV parser: test_quotes fails."), ("rule", CONSTRAINT)]


def test_root_cause_and_hypothesis_lines_of_the_assistant():
    found = _kinds([_assistant("I read the code.\n" + CAUSE + "\n**Hypothesis:** the quoting regex is greedy.\n"
                               "The cause of this is unclear")])
    assert found == [("cause", CAUSE), ("cause", "Hypothesis: the quoting regex is greedy.")]


def test_not_done_lines_inline_and_as_bullets():
    report = ("Changed: parser.py\nVerified: run_tests 12 passed\nNot done: the Windows line endings.\n\n"
              "Some text\nNot done:\n- the docs\n- a test for empty files\nThanks")
    assert [text for kind, text in _kinds([_assistant(report)]) if kind == "not done"] == [
        "the Windows line endings.", "the docs", "a test for empty files"]


def test_ask_user_question_with_its_answer_once():
    found = _kinds([_assistant(calls=[("ask_user", {"question": "Keep the old CLI flag --sep?"})]),
                    _tool("ask_user", "Keep the old CLI flag --sep?"),
                    _user("Yes, keep it for one more release."),
                    _user("Now run the tests.")])
    assert found == [("asked", "Keep the old CLI flag --sep? -> the answer: Yes, keep it for one more release."),
                     ("user", "Now run the tests.")]


def test_abandoned_approaches():
    edit = {"path": "parser.py", "old_text": "a = 1", "new_text": "a = 2"}
    revert = {"path": "parser.py", "old_text": "a = 2", "new_text": "a = 1"}
    found = _kinds([
        _assistant(calls=[("edit_file", json.dumps(edit))]),           # arguments as JSON text too
        _assistant(calls=[("edit_file", revert)]),
        _assistant(calls=[("undo_changes", {"action": "undo", "checkpoint_id": 3})]),
        _assistant(calls=[("undo_changes", {"action": "list"})]),     # only listing: nothing given up
        _tool("run_python", "Error: boom\n\n[WARNING: this tool failed 3 times in a row. Do NOT repeat the same "
                            "approach: read the error again]"),
        _assistant("The same approach failed twice: switching to the csv module."),
    ])
    assert [kind for kind, _ in found] == ["abandoned"] * 4
    texts = [text for _, text in found]
    assert texts[0] == "an edit of parser.py was reverted"
    assert "undo_changes" in texts[1] and "checkpoint_id=3" in texts[1]
    assert texts[2] == "run_python failed 3 times in a row with the same approach"
    assert "csv module" in texts[3]


def test_an_approved_plan():
    plan = approved_plan_message("## Goal: quote-aware splitting in parser.py\n1. Read\n2. Edit\n3. Test")
    assert _kinds([_user(plan)]) == [("plan", "## Goal: quote-aware splitting in parser.py")]


# --------------------------------------------------------------------------- #
# Caps, order, duplicates, secrets
# --------------------------------------------------------------------------- #

def test_caps_per_kind_budget_and_long_messages():
    many = [_user(f"constraint number {index}: write the module {index}") for index in range(20)]
    kept = [text for kind, text in _kinds(many) if kind == "user"]
    assert len(kept) == decisions.MAX_PER_KIND["user"] and kept[-1].startswith("constraint number 19")   # the newest
    long = _user("x " * 1000)
    (kind, text), = _kinds([long])
    assert len(text) <= decisions.USER_CHARS + 6 and text.endswith("[...]")
    text = decisions.record([_user(f"rule {i} " + "word " * 40) for i in range(30)]
                            + [_assistant(f"Root cause: file{i}.py:{i} " + "why " * 40) for i in range(30)])
    assert estimate_text_tokens(text) <= decisions.PIN_TOKENS + 8
    assert decisions.record([_user("tiny")], max_tokens=10) == ""        # nothing fits: nothing


def test_ordered_and_deduplicated():
    found = _kinds([_user(CONSTRAINT), _assistant(CAUSE), _user("  " + CONSTRAINT.upper() + " "), _user("add a log")])
    assert [kind for kind, _ in found] == ["cause", "rule", "user"]      # the newest copy, in the chat's order
    assert found[-1] == ("user", "add a log")


def test_secrets_are_redacted():
    text = decisions.record([_user(f"Use the token {GH_TOKEN} for the API, never commit it.")])
    assert GH_TOKEN not in text and "[REDACTED" in text and "never commit it" in text
    assert all(GH_TOKEN not in line for line in decisions.lines([_user(f"token {GH_TOKEN}")]))


def test_the_text_is_fixed_per_cut():
    decisions.forget()
    dropped = [{**_user(CONSTRAINT), "seq": 1, "id": "a"}, {**_assistant(CAUSE), "seq": 2, "id": "b"}]
    first = decisions.for_summary("chat", dropped)
    assert decisions.RECORD_TITLE in first and CONSTRAINT in first and CAUSE in first
    decisions_why.remember("chat", first, decisions_why.WHY_TITLE + "\n- kept the API (user)")
    assert decisions.for_summary("chat", dropped) == first               # a refinement waits for the next cut
    moved = dropped + [{**_user("Also add a test."), "seq": 3, "id": "c"}]
    assert "Also add a test." in decisions.for_summary("chat", moved)
    decisions.forget()
    decisions_why.forget()


def test_mid_turn_task_state_carries_the_lines_and_not_the_request_twice():
    messages = [_user("Fix the CSV parser."), _assistant(CAUSE, [("read_file", {"path": "parser.py"})]),
                _tool("read_file", "def split(): ..."), _user(CONSTRAINT)]
    kept = decisions.lines(messages, exclude=("Fix the CSV parser.",))
    state = fallback_summary("Fix the CSV parser.", messages, decisions=kept)
    section = state.split("4. Decisions taken, rejected approaches, known bugs:", 1)[1].split("\n5. ", 1)[0]
    assert CAUSE in section and CONSTRAINT in section and "Fix the CSV parser." not in section
    assert "not recorded" in fallback_summary("Fix it.", messages)       # without lines: as before


def test_off_and_on_which_turns():
    on = types.SimpleNamespace(agent=types.SimpleNamespace(compaction_decisions=True))
    off = types.SimpleNamespace(agent=types.SimpleNamespace(compaction_decisions=False))
    assert decisions.applies(on, coding=True, plan=False) and decisions.applies(on, coding=False, plan=True)
    assert not decisions.applies(on, coding=False, plan=False) and not decisions.applies(off, coding=True, plan=False)


# --------------------------------------------------------------------------- #
# The model part (deterministic+model): through the residency policy only
# --------------------------------------------------------------------------- #

def test_deterministic_plus_model_is_deterministic_inside_the_turn():
    assert compaction_mode("deterministic+model") == MODE_DETERMINISTIC
    assert decisions_why.wanted(types.SimpleNamespace(agent=types.SimpleNamespace(compaction_structured="deterministic+model")))
    assert not decisions_why.wanted(types.SimpleNamespace(agent=types.SimpleNamespace(compaction_structured="deterministic")))


class _Residency:
    def __init__(self):
        self.calls = []

    async def run_aux(self, aux, job, **kwargs):
        self.calls.append((aux, kwargs))
        return await job(types.SimpleNamespace(model="aux-model", options={"num_ctx": 4096}))


def _services(answer, mode="deterministic+model", residency=True):
    sent = []

    async def chat(model, messages, **kwargs):
        sent.append((model, messages, kwargs))
        return {"content": answer}

    settings = types.SimpleNamespace(agent=types.SimpleNamespace(compaction_structured=mode, compaction_decisions=True),
                                     memory=types.SimpleNamespace(summary_model="aux-model"))
    return types.SimpleNamespace(settings=settings, ollama=types.SimpleNamespace(chat=chat),
                                 residency=_Residency() if residency else None), sent


def test_refinement_runs_as_a_side_call_and_is_used_at_the_next_cut():
    decisions.forget()
    decisions_why.forget()
    dropped = [{**_user(CONSTRAINT), "seq": 1, "id": "a"}, {**_assistant(CAUSE), "seq": 2, "id": "b"},
               {**_user("Then add a regression test for quoted commas."), "seq": 3, "id": "c"}]
    services, sent = _services("<think>hm</think>- Keep the public API of parser.py (the user's constraint)\n"
                               "- Fix parser.py:41: it splits before stripping the quotes (root cause)")
    assert asyncio.run(decisions_why.refine(services, "chat", dropped, "coder")) is True
    (aux, kwargs), = services.residency.calls
    assert aux == "aux-model" and kwargs == {"main_model": "coder", "yields": True}   # the D86 path, may yield
    assert sent[0][2]["think"] is False and sent[0][2]["options"]["num_predict"] == decisions_why.REPLY_TOKENS
    text = decisions.for_summary("chat", dropped)
    assert text.startswith(decisions_why.WHY_TITLE) and "parser.py:41" in text and "<think>" not in text
    decisions.forget()
    decisions_why.forget()


def test_refinement_never_runs_without_the_policy_or_the_mode_and_bad_answers_are_dropped():
    dropped = [{**_user(CONSTRAINT), "seq": 1, "id": "a"}, {**_assistant(CAUSE), "seq": 2, "id": "b"}]
    for services, sent in (_services("- x", mode="deterministic"), _services("- x", residency=False)):
        assert asyncio.run(decisions_why.refine(services, "chat", dropped, "coder")) is False and not sent
    record = decisions.record(dropped)
    assert decisions_why.checked_why("no list here", record) == ""
    assert decisions_why.checked_why("- " + "very long " * 400, record) == ""         # not shorter: the record stays
    assert "missing.py" not in decisions_why.checked_why("- keep the API of parser.py\n- edit missing.py", record)


# --------------------------------------------------------------------------- #
# The request and the rules of a long session
# --------------------------------------------------------------------------- #

OPENING = ("Build a booking application with an API and a page. It has venues, local opening hours and cancellations. "
           "The page works on a phone, its texts are in Italian and its dates are day/month/year, as in the paper form "
           "that the venues fill in today and that they will go on using for some months. "
           "Use SQLite and no external dependency. Never change the public signature of export().")


def test_the_opening_request_and_its_rules_outlive_many_short_messages():
    chat = [_user(OPENING)]
    for text in ["ok", "continue", "now add the filter by venue", "good", "go ahead", "sì", "perfetto, continua",
                 "write the venues page", "ok continua", "grazie, vai avanti"] + [f"add report {n}" for n in range(10)]:
        chat += [_user(text), _assistant("Done.")]
    text = decisions.record(chat)
    assert "Build a booking application" in text
    assert "[the user's rule] Use SQLite and no external dependency." in text       # past the cut of the long message
    assert "[the user's rule] Never change the public signature of export()." in text
    assert "add report 9" in text and "continua" not in text and "go ahead" not in text
    assert estimate_text_tokens(text) <= decisions.PIN_TOKENS + 8


def test_a_go_ahead_with_something_in_it_is_kept():
    assert _kinds([_user("ok, but sort them by date")]) == [("user", "ok, but sort them by date")]
    assert _kinds([_user("sì, senza nuove dipendenze")]) == [("rule", "sì, senza nuove dipendenze")]
    assert _kinds([_user("okra recipes"), _user("OK!"), _user("Grazie mille.")]) == [("user", "okra recipes")]


def test_the_opening_request_is_not_repeated_when_it_is_shown_elsewhere():
    assert decisions.lines([_user(OPENING), _user("add a report")], exclude=(OPENING,)) == ["- [the user said] add a report"]


def test_a_long_run_of_go_aheads_costs_no_time():
    import time

    started = time.perf_counter()
    decisions.extract([_user("ok " * 5000 + "x"), _user("va bene " * 3000 + "!x")])
    assert time.perf_counter() - started < 1.0
