"""
Finished runs kept on disk for delegate_task(continue=<run>) in later turns (T22,
engine/agents/delegation/run_records.py).
The multi-turn path (a background run continued two turns later, its request extending its last one byte for byte)
is in test_background_agents.py; here: the record, its bounds (age, count, size), the ids a new run never reuses, and
the clear error for an unknown or expired run that lists the resumable ones.
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

from engine.agents.delegation import run_records
from engine.agents.delegation.turn import DelegationTurn, KeptRun
from engine.agents.runs.transcripts import EphemeralTranscript

CHAT = "chat-records"


def services_at(tmp_path, **limits):
    agent = SimpleNamespace(delegation_resume_max_age_hours=limits.get("hours", 24),
                            delegation_resume_max_runs=limits.get("runs", 8),
                            delegation_resume_max_kb=limits.get("kb", 512))
    return SimpleNamespace(settings=SimpleNamespace(agent=agent, paths=SimpleNamespace(workspace_dir=tmp_path)))


def kept(run_id="researcher-1", agent="researcher", messages=None):
    transcript = EphemeralTranscript("Find the boiling point", 8192)
    transcript._messages = list(messages if messages is not None else
                                [{"role": "assistant", "content": "", "tool_calls": [
                                    {"function": {"name": "web_search", "arguments": {"query": "boiling point"}}}]},
                                 {"role": "tool", "content": "100 C", "tool_name": "web_search"},
                                 {"role": "assistant", "content": "100 degrees Celsius."}])
    config = SimpleNamespace(agent_label=agent, model=SimpleNamespace(name="small"), think=False, coding=False,
                             options={"temperature": 0.2}, max_steps=12)
    loop = SimpleNamespace(_transcript=transcript, _config=config, _stable_prompt="You are the researcher.",
                           _turn_note="note of the run", _tools={"web_search": object(), "fetch_webpage": object()})
    return KeptRun(run_id, agent, loop, max_steps=12)


def test_a_record_keeps_what_the_continuation_needs(tmp_path):
    services = services_at(tmp_path)
    path = run_records.save(services, CHAT, kept())
    assert path is not None and path.name == "researcher-1.json" and path.parent.name == "runs"
    record = run_records.load(services, CHAT, "researcher-1")
    assert record.agent == "researcher" and record.model == "small" and record.system == "You are the researcher."
    assert record.turn_note == "note of the run" and record.task == "Find the boiling point"
    assert record.tools == ["web_search", "fetch_webpage"] and record.options == {"temperature": 0.2}
    assert record.messages[-1] == {"role": "assistant", "content": "100 degrees Celsius."} and record.max_steps == 12
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == run_records.VERSION


def test_age_count_and_size_bound_the_records(tmp_path):
    services = services_at(tmp_path, runs=2, kb=1)
    for number in (1, 2, 3):
        run_records.save(services, CHAT, kept(f"researcher-{number}"))
        time.sleep(0.01)
    assert [record.run_id for record in run_records.resumable(services, CHAT)] == ["researcher-3", "researcher-2"]
    big = kept("coder-1", "coder", [{"role": "tool", "content": "x" * 4000, "tool_name": "read_file"}])
    assert run_records.save(services, CHAT, big) is None                    # over delegation_resume_max_kb
    old = run_records.load(services, CHAT, "researcher-3")
    path = run_records._path(services, CHAT, "researcher-3")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["saved"] = time.time() - 25 * 3600                                 # older than 24 hours
    path.write_text(json.dumps(data), encoding="utf-8")
    assert old is not None and run_records.load(services, CHAT, "researcher-3") is None and not path.exists()
    assert run_records.load(services, CHAT, "../escape") is None


def test_a_new_run_never_reuses_an_id_of_the_chat(tmp_path):
    services = services_at(tmp_path)
    run_records.save(services, CHAT, kept("researcher-1"))
    (run_records.runs_folder(services, CHAT) / "researcher-2.md").write_text("report", encoding="utf-8")
    turn = DelegationTurn(known_ids=run_records.run_ids(services, CHAT))
    assert turn.new_run_id("researcher") == "researcher-3"


def test_an_unknown_or_expired_run_is_a_clear_error_with_the_resumable_ones(tmp_path):
    from engine.tools.orchestration.delegation import resumable_run

    services = services_at(tmp_path)
    run_records.save(services, CHAT, kept("researcher-1"))
    context = SimpleNamespace(services=services, conversation_id=CHAT, delegation=DelegationTurn())
    unknown = asyncio.run(resumable_run("coder-7", "coder", context))
    assert unknown.startswith("run coder-7 cannot be continued (unknown or expired). Resumable runs of this chat: "
                              "researcher-1 (researcher, 1 min ago)")
    turn = DelegationTurn()
    turn.keep_run(kept("researcher-1"))                                     # live in this turn: another agent named
    context.delegation = turn
    other = asyncio.run(resumable_run("researcher-1", "coder", context))
    assert "it is a run of researcher, not coder" in other
    assert asyncio.run(resumable_run("researcher-1", "", context)).run_id == "researcher-1"
