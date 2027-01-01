"""
Text tools for the rest of the turn after repeated backend parse errors (engine/agents/loop/model_call.py,
agent.text_tools_after_parse_errors; coding review 2026-10-12 item 11), through the real ChatRunner with a scripted
backend that raises Ollama's "XML syntax error ... element <function> closed by </parameter>":
  - the second parse error of the turn switches to the tools-as-text request (no native retry), the tools note is kept
    as a step note so every later request of the turn goes without native tools and extends the previous one;
  - the switch is recorded in the trace, in the tool-call telemetry detail and on the run page;
  - a parse error recovered natively earlier in the turn still counts; the limit 1 switches at the first error;
  - 0 = the native retries at every step (tests/unit/llm/context/test_turn_prefix_extension.py).
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.agents.loop import agent_loop as al
from tests.unit.llm.context.test_turn_prefix_extension import (FIX_NEW, FIX_OLD, boundaries, call_chunk, error_chunk,
                                                              run_recovery_turn, text_chunk)

EDIT_CALL = ('<tool_call>{"name": "edit_file", "arguments": {"path": "slugkit/__init__.py", '
             f'"old_text": {json.dumps(FIX_OLD)}, "new_text": {json.dumps(FIX_NEW)}}}}}</tool_call>')
TESTS_CALL = '<tool_call>{"name": "run_tests", "arguments": {"target": "tests/test_slug.py"}}</tool_call>'


def trace_events(services, kind):
    trace_dir = Path(services.settings.paths.data_dir) / "traces"
    records = [json.loads(line) for path in sorted(trace_dir.rglob("*.jsonl")) for line in path.read_text().splitlines()]
    return [r for r in records if r.get("type") == "event" and r.get("kind") == kind]


def test_second_parse_error_switches_the_rest_of_the_turn_to_text_tools(services, tmp_path):
    recorder, events, project, cid = run_recovery_turn(services, tmp_path, [
        call_chunk("read_file", {"path": "slugkit/__init__.py"}),
        error_chunk(),                     # step 2, native: parse error 1 -> native retry with the note
        error_chunk(),                     # the retry: parse error 2 -> text tools from here on
        text_chunk(EDIT_CALL),             # the text attempt of the same step
        text_chunk(TESTS_CALL),            # step 3: already without native tools
        text_chunk("Fixed: slugify transliterates the accented letters."),
    ], text_tools_after=2)
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert "unicodedata" in (project / "slugkit" / "__init__.py").read_text(encoding="utf-8")   # the text call ran
    steps = recorder.of("step")
    assert len(steps) == 6
    failed, retry, text_mode, after, final = steps[1], steps[2], steps[3], steps[4], steps[5]
    assert failed["tools"] and retry["tools"]                                   # up to the limit: native
    assert retry["messages"][-1] == {"role": "user", "content": al.MALFORMED_CALL_NOTE}
    assert text_mode["tools"] is None and after["tools"] is None and final["tools"] is None   # the rest of the turn
    assert text_mode["messages"][:-1] == retry["messages"]
    assert text_mode["messages"][-1]["content"].startswith("[System note] Native tool calls are failing")
    assert boundaries(steps) == []                                              # every request extends the previous
    assert any(m["content"].startswith("[System note] Native tool calls are failing") for m in final["messages"])
    assert trace_events(services, "text_tools_switch")
    telemetry = trace_events(services, "tool_call_telemetry")
    assert any("text tools for the rest of the turn" in d for e in telemetry for d in e.get("details") or [])
    run = services.task_store.latest_run(cid) if getattr(services, "task_store", None) is not None else None
    if run is not None:
        decisions = [e for e in services.task_store.events(run["id"]) if e["kind"] == "decision"
                     and e.get("type") == "text_tools"]
        assert decisions and decisions[0]["parse_errors"] == 2
    # The stored chat keeps the notes as step notes, not as visible messages
    stored = services.conversations.list_messages(cid)
    assert not any(str(m.get("content") or "").startswith("[System note]") for m in stored)


def test_an_earlier_recovered_error_counts_and_the_switch_skips_the_native_retry(services, tmp_path):
    recorder, events, project, cid = run_recovery_turn(services, tmp_path, [
        call_chunk("read_file", {"path": "slugkit/__init__.py"}),
        error_chunk(),                                                          # parse error 1 ...
        call_chunk("read_file", {"path": "tests/test_slug.py"}),                # ... recovered natively
        error_chunk(),                                                          # parse error 2: switch, no native retry
        text_chunk(EDIT_CALL),
        text_chunk("Fixed."),
    ], text_tools_after=2)
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert "unicodedata" in (project / "slugkit" / "__init__.py").read_text(encoding="utf-8")
    steps = recorder.of("step")
    assert [bool(s["tools"]) for s in steps] == [True, True, True, True, False, False]
    failed, text_mode = steps[3], steps[4]
    assert text_mode["messages"][:-2] == failed["messages"]                     # straight to the text attempt
    assert text_mode["messages"][-2]["content"] == al.MALFORMED_CALL_NOTE
    assert text_mode["messages"][-1]["content"].startswith("[System note] Native tool calls are failing")
    assert boundaries(steps) == []


def test_limit_one_switches_at_the_first_error(services, tmp_path):
    recorder, events, project, cid = run_recovery_turn(services, tmp_path, [
        call_chunk("read_file", {"path": "slugkit/__init__.py"}),
        error_chunk(),
        text_chunk(EDIT_CALL),
        text_chunk("Fixed."),
    ], text_tools_after=1)
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    steps = recorder.of("step")
    assert [bool(s["tools"]) for s in steps] == [True, True, False, False]
    assert "unicodedata" in (project / "slugkit" / "__init__.py").read_text(encoding="utf-8")
