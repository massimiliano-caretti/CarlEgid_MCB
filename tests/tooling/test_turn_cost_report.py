"""
The turn cost report (scripts/eval/turn_cost_report.py) on a tiny data folder: a run whose answer a check withdrew,
replayed from its events, a run with its own turn_cost record, a trace file, a talk log; the live files are copied
through a read-only connection and never changed. No engine, no model.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import sqlite3
from datetime import datetime, timezone

from engine.agents.runs.task_store.common import SCHEMA
from tests.support.script_folders import add_script_folders

add_script_folders("eval")
report = importlib.import_module("turn_cost_report")
sources = importlib.import_module("turn_cost_sources")

T0 = datetime(2026, 11, 21, 10, 0, tzinfo=timezone.utc).timestamp()


def iso(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds")


def chats(path):
    db = sqlite3.connect(path)
    for statement in SCHEMA:
        db.execute(statement)
    db.execute("CREATE TABLE messages (conversation_id TEXT, role TEXT, content TEXT, created_at TEXT, hidden INTEGER, "
               "feedback TEXT)")
    db.execute("INSERT INTO task_runs (id, conversation_id, request_message_id, status, started_at, updated_at, "
               "ended_at, coding) VALUES ('r1', 'c1', 'u1', 'finished', ?, ?, ?, 0)", (iso(T0), iso(T0), iso(T0 + 40)))
    events = [("model_call", T0 + 20, {"call_kind": "step", "duration_s": 20, "prompt_tokens": 1000, "eval_tokens": 50,
                                       "num_ctx": 32768, "tokens_per_s": 10.0, "first_token_s": 1.0, "model": "m"}),
              ("decision", T0 + 21, {"type": "final_rewrite", "text": "Final answer holds non-words"}),
              ("model_call", T0 + 35, {"call_kind": "step", "duration_s": 14, "prompt_tokens": 1100, "eval_tokens": 40,
                                       "num_ctx": 32768, "tokens_per_s": 10.0, "first_token_s": 1.0, "model": "m"}),
              ("stop", T0 + 40, {"status": "finished"})]
    for seq, (kind, at, data) in enumerate(events):
        db.execute("INSERT INTO task_events VALUES ('r1', ?, ?, ?, 0, ?)", (seq, kind, at, json.dumps(data)))
    db.execute("INSERT INTO task_runs (id, conversation_id, request_message_id, status, started_at, updated_at, "
               "ended_at, coding) VALUES ('r2', 'c1', 'u2', 'finished', ?, ?, ?, 0)",
               (iso(T0 + 100), iso(T0 + 100), iso(T0 + 130)))
    record = {"calls": 3, "checks": {"named": {"fired": 1, "calls": 2, "model_s": 9.0, "wall_s": 12.0, "tokens": 900,
                                               "fallback": 0, "same_as_draft": 0.4}},
              "extra_wall_s": 12.0, "num_ctx_max": 65536, "tokens_per_s": 4.0, "gpu_share": 0.06, "model": "m",
              "context_grown": 1, "outcome": {"status": "finished"}}
    db.execute("INSERT INTO task_state VALUES ('r2', 'turn_cost', ?, ?)", (json.dumps(record), iso(T0)))
    db.execute("INSERT INTO messages VALUES ('c1', 'assistant', 'ok', ?, 1, NULL)", (iso(T0 + 39),))   # regenerated
    db.commit()
    db.close()


def talks(path):
    db = sqlite3.connect(path)
    db.executescript("CREATE TABLE lines (talk_id TEXT, seq INTEGER, speaker TEXT, text TEXT, at REAL);"
                     "CREATE TABLE checks (talk_id TEXT, speaker TEXT, kind TEXT, at REAL);"
                     "CREATE TABLE costs (talk_id TEXT, speaker TEXT, at REAL, calls INTEGER, seconds REAL, "
                     "retry_calls INTEGER, retry_s REAL, left_after INTEGER, kinds TEXT, detail TEXT);")
    db.executemany("INSERT INTO lines VALUES ('t', ?, ?, 'x', ?)", [(1, "me", T0), (2, "friend", T0 + 5),
                                                                  (3, "me", T0 + 9)])
    db.execute("INSERT INTO checks VALUES ('t', 'me', 'echo', ?)", (T0 + 9,))
    db.execute("INSERT INTO costs VALUES ('t', 'me', ?, 2, 30.0, 1, 12.0, 0, '[\"echo\"]', '{}')", (T0 + 9,))
    db.commit()
    db.close()


def test_the_report_reads_copies_and_sums_the_checks(tmp_path):
    data = tmp_path / "data"
    (data / "space" / "conversations").mkdir(parents=True)
    live = data / "space" / "conversations" / "conversations.sqlite3"
    chats(live)
    (data / "person" / "relationships").mkdir(parents=True)
    talks(data / "person" / "relationships" / "talks_with_friend.sqlite3")
    (data / "traces" / "c2").mkdir(parents=True)
    trace = [{"type": "sample", "time": T0 + 500, "reason": "problem"},
             {"type": "call", "kind": "step", "time": T0 + 210, "wall_s": 10, "prompt_eval_count": 10, "eval_count": 5,
              "options": {"num_ctx": 32768}, "model": "m", "durations_ns": {"eval_duration": 1e9}},
             {"type": "event", "kind": "final_rewrite", "time": T0 + 211, "text": "Final answer in another language "
              "than the person's"},
             {"type": "call", "kind": "step", "time": T0 + 220, "wall_s": 8, "prompt_eval_count": 10, "eval_count": 5,
              "options": {"num_ctx": 32768}, "model": "m", "durations_ns": {"eval_duration": 1e9}}]
    (data / "traces" / "c2" / "20261121-100320_abcdef.jsonl").write_text("\n".join(json.dumps(r) for r in trace))
    before = hashlib.sha256(live.read_bytes()).hexdigest()
    result = report.report(data, tmp_path / "work", T0 - 1)
    assert hashlib.sha256(live.read_bytes()).hexdigest() == before          # the live file never written
    runs = {row["check"]: row for row in result["checks_runs"]}
    assert runs["non_words"]["fired"] == 1 and runs["non_words"]["extra_s_median"] == 19.0
    assert runs["non_words"]["correct"] == "0/1"                             # its answer was regenerated
    assert runs["named"]["same_as_draft"] == 0.4 and runs["named"]["calls_per_firing"] == 2.0
    assert [row["check"] for row in result["checks_traces"]] == ["language"]
    kinds = {row["kind"]: row for row in result["turns"]}
    assert kinds["chat"]["turns"] == 2 and kinds["trace"]["turns"] == 1
    context = {(row["model"], row["num_ctx"]): row for row in result["context"]}
    assert context[("m", 65536)]["gpu_share_median"] == 0.06 and context[("m", 65536)]["turns_grown_to_it"] == 1
    talk = result["talks"][0]
    assert talk["own_lines"] == 2 and talk["lines_with_hits"] == 1 and talk["retry_s_share"] == 0.4


def test_the_reason_map_names_every_withdrawing_check():
    names = sources.reason_map()
    assert names["Final answer holds non-words"] == "non_words"
    assert names["Final answer tells deeds in the world as hers"] == "own_deeds"
    assert names["Final answer presents a method no source holds, or a research answer unsearched"] == "named"
    assert names["Final answer's citations do not match its sources"] == "citations"
