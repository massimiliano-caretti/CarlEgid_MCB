"""
The decisions of a folded coding session through the real ChatRunner (engine/agents/virtual_context/decisions.py,
transcripts.prepare_summary, turn_phases/context.py; agent.compaction_decisions, on by default), with a fake model and a
FAKE SUMMARISER THAT LOSES the reasons (it keeps only what was done, as the tool-log style summaries do):

  - a long coding chat over a small num_ctx folds its start (the user's constraint given mid-session, the root cause the
    assistant found, the question asked and its answer): the next turn's stable prompt has them after the summary, and the
    folded messages themselves are not in the window;
  - the next turn with the same cut keeps a byte-identical system prompt (the record is fixed per cut), and every step of
    a turn is still a prefix-extension of the previous one;
  - off (agent.compaction_decisions false): the record is never built, the prompt carries only the lossy summary.
  - the record never changes the tool list: recall_context's offer is decided on the budget without the summary.
"""

from __future__ import annotations

import asyncio

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.virtual_context import decisions
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.llm.context.test_turn_prefix_extension import MODEL, RecordingModel, drain, extends, offline

REQUEST = "The CSV export in exporter/csv_writer.py drops quoted commas; please fix it."
CAUSE = "Root cause: exporter/csv_writer.py:41 splits each row on ',' before the quotes are parsed."
QUESTION = "Should I keep the old --sep flag of the command line?"
ANSWER = "Yes, keep --sep working until the 3.0 release."
CONSTRAINT = "Important: do not add any third-party dependency, the export must stay on the standard csv module."
LOSSY_SUMMARY = "- Edited exporter/csv_writer.py and ran the tests several times."
FILLER_USER = ("Now look at the column order of the export in exporter/csv_writer.py: the header and the rows must use "
               "the same order of the fields, and the dates must be written as ISO strings with the time zone.")
FILLER_ANSWER = ("I checked the writer: the header comes from the field list and every row uses the same list, so the "
                 "order already matches; the dates go through isoformat() with the time zone kept, as requested. "
                 "Nothing else to change in this part; the tests of the writer pass after the change.")


def _chat(services, monkeypatch, on: bool = True, turns: int = 40):
    services.settings.agent.compaction_decisions = on
    decisions.forget()
    recorder = RecordingModel([])
    offline(services, ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536), recorder, num_ctx=8192)

    async def lossy_summary(conversation_id, dropped, *args, **kwargs):      # keeps what was done, loses the why
        return LOSSY_SUMMARY if dropped else ""

    async def no_summary(*args, **kwargs):
        return False

    monkeypatch.setattr(services.short_term_memory, "summary_for", lossy_summary)
    monkeypatch.setattr(services.short_term_memory, "prepare_next", no_summary)
    cid = services.conversations.create_conversation()["id"]
    conversations = services.conversations
    conversations.add_message(cid, "user", REQUEST)
    conversations.add_message(cid, "assistant", f"I read the writer.\n{CAUSE}\nI will parse the quotes first.")
    conversations.add_message(cid, "assistant", "", tool_calls=[{"id": "call-1", "name": "ask_user",   # stored shape
                                                                 "arguments": {"question": QUESTION}}])
    conversations.add_message(cid, "tool", QUESTION, tool_name="ask_user")
    conversations.add_message(cid, "user", ANSWER)
    conversations.add_message(cid, "user", CONSTRAINT)
    conversations.add_message(cid, "assistant", "Understood: only the standard csv module.")
    for _ in range(turns):
        conversations.add_message(cid, "user", FILLER_USER)
        conversations.add_message(cid, "assistant", FILLER_ANSWER)
    return recorder, cid, ChatRunner(services)


def _turn(runner, cid, text):
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message=text, model=MODEL,
                                                                  language="en", verification="off"))))
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    return events


def test_the_next_turn_keeps_the_constraint_and_the_root_cause_of_the_folded_part(services, monkeypatch):
    recorder, cid, runner = _chat(services, monkeypatch)
    _turn(runner, cid, "Run the tests of exporter/csv_writer.py again and fix what still fails.")
    steps = recorder.of("step")
    messages = steps[-1]["messages"]
    system = messages[0]["content"]
    kept = "\n".join(str(m.get("content") or "") for m in messages[1:])
    assert CONSTRAINT not in kept and CAUSE not in kept                 # the start of the chat left the window...
    assert LOSSY_SUMMARY in system and decisions.RECORD_TITLE in system  # ...and its reasons are after the summary
    assert system.index(decisions.RECORD_TITLE) > system.index(LOSSY_SUMMARY)
    assert CONSTRAINT in system and CAUSE in system                      # word for word
    assert f"{QUESTION} -> the answer: {ANSWER}" in system and REQUEST in system
    assert all(extends(before["messages"], after["messages"]) for before, after in zip(steps, steps[1:]))

    # a second turn: works, and with the same cut the stable prompt is byte-identical
    before = len(recorder.of("step"))
    _turn(runner, cid, "Thanks. Now check exporter/csv_writer.py for the Windows line endings too.")
    second = recorder.of("step")[before:]
    assert second and CONSTRAINT in second[-1]["messages"][0]["content"]
    assert CAUSE in second[0]["messages"][0]["content"]


def test_same_cut_same_system_prompt(services, monkeypatch):
    recorder, cid, runner = _chat(services, monkeypatch)
    systems = []
    for text in ("Run the tests of exporter/csv_writer.py.", "Fix exporter/csv_writer.py line 41.",
                 "Show me exporter/csv_writer.py again."):
        _turn(runner, cid, text)
        systems.append(recorder.of("step")[-1]["messages"][0]["content"])
    assert all(CONSTRAINT in system for system in systems)
    assert len(set(systems)) < len(systems)                              # at least two turns share the cut and the bytes


def test_off_the_record_is_never_built(services, monkeypatch):
    calls: list[int] = []
    original = decisions.extract
    monkeypatch.setattr(decisions, "extract", lambda messages, *a, **k: calls.append(1) or original(messages, *a, **k))
    recorder, cid, runner = _chat(services, monkeypatch, on=False)
    _turn(runner, cid, "Run the tests of exporter/csv_writer.py again and fix what still fails.")
    system = recorder.of("step")[-1]["messages"][0]["content"]
    assert calls == [] and LOSSY_SUMMARY in system
    assert decisions.RECORD_TITLE not in system and CONSTRAINT not in system



def test_the_record_never_changes_the_recall_tool_decision(services, monkeypatch):
    """
    recall_context is offered when its definition is cheap against the window's history budget: that budget leaves out
    the summary of the folded part, so the record after it (the long chat, where there is the most to recall) never
    hides the tool a chat without the record has (the domain-agent tests on 8k: 144 tokens of definition against 5% of
    2884 without the record, of 2714 with it: hidden).
    """
    from engine.agents.loop.recall import RecallMixin
    from engine.agents.prompts.prompts import SUMMARY_HEADING, without_summary

    budgets: list[int] = []
    offer = RecallMixin._offer_recall_tool

    def spied(loop, parts):                                    # the budgets the decision computes
        builder = loop._services.context_builder
        original = builder.history_budget
        builder.history_budget = lambda *a, **k: budgets.append(original(*a, **k)) or budgets[-1]
        try:
            offer(loop, parts)
        finally:
            builder.history_budget = original

    monkeypatch.setattr(RecallMixin, "_offer_recall_tool", spied)
    tools, decided = {}, {}
    for on in (False, True):
        budgets.clear()
        recorder, cid, runner = _chat(services, monkeypatch, on=on)
        _turn(runner, cid, "Run the tests of exporter/csv_writer.py again and fix what still fails.")
        step = recorder.of("step")[0]
        tools[on], decided[on] = [tool["function"]["name"] for tool in step["tools"] or []], list(budgets)
    system = step["messages"][0]["content"]
    assert SUMMARY_HEADING in system and decisions.RECORD_TITLE in system
    assert decided[True] and decided[True] == decided[False]
    assert tools[True] == tools[False] and "recall_context" in tools[True]
    fixed = without_summary(system)
    assert SUMMARY_HEADING not in fixed and decisions.RECORD_TITLE not in fixed and fixed == system[:len(fixed)]
    assert without_summary("## A\nx") == "## A\nx"
    assert without_summary(f"## A\nx\n\n{SUMMARY_HEADING}\ns\n\n## B\ny") == "## A\nx\n\n## B\ny"
