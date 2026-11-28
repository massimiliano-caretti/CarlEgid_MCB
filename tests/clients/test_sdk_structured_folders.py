"""
carlegid_sdk's structured answers, folders, notebooks and run helpers against the in-memory engine transport:
  - ask_structured: the schema travels with the turn, the engine's conversion is validated again, ONE repair turn
    on failure, then StructuredOutputError (never a silently wrong object); pydantic models when installed;
  - for_each_file: one chat per file, resume from the state file (unchanged files skipped), failures reported;
  - repeatable() settings, compare() tables (text and HTML), the runs / checkpoints calls' paths.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from tests.support.in_memory_engine import InMemoryEngine

from carlegid_sdk import (CarlEgidOptions, StructuredOutputError, ask_structured, compare, for_each_file, repeatable)
from carlegid_sdk import runs as sdk_runs
from carlegid_sdk.messages import ResultMessage, Usage
from carlegid_sdk.structured import schema_errors

SCHEMA = {"type": "object", "properties": {"verdict": {"type": "string", "enum": ["ok", "bad"]},
                                           "score": {"type": "number"}}, "required": ["verdict", "score"]}


class StructuredEngine(InMemoryEngine):
    """Answers POST .../structured-output with the next of `conversions`."""

    def __init__(self, conversions: list[dict]):
        super().__init__()
        self.conversions = list(conversions)

    def request(self, method, path, body=None, timeout=None):
        if path.endswith("/structured-output"):
            self.requests.append((method, path, body))
            return self.conversions.pop(0)
        return super().request(method, path, body, timeout)


def run(coroutine):
    return asyncio.run(coroutine)


# --------------------------------------------------------------------------- #
# Structured answers
# --------------------------------------------------------------------------- #

def test_schema_errors_cover_the_common_keywords():
    assert schema_errors({"verdict": "ok", "score": 3}, SCHEMA) == []
    assert schema_errors({"verdict": "meh"}, SCHEMA) == ["$.score: missing", "$.verdict: not one of ['ok', 'bad']"]
    assert schema_errors({"verdict": "ok", "score": True}, SCHEMA) == ["$.score: expected number"]
    assert schema_errors([1, "x"], {"type": "array", "items": {"type": "integer"}}) == ["$[1]: expected integer"]


def test_the_schema_travels_with_the_turn_and_the_value_is_validated():
    engine = StructuredEngine([{"ok": True, "data": {"verdict": "ok", "score": 0.9}, "errors": []}])
    result = run(ask_structured("Classify this report", SCHEMA, transport=engine))
    assert result.value == {"verdict": "ok", "score": 0.9} and result.attempts == 1
    assert result.conversation_id == "c-auto" and result.raw == "The answer is 42."
    assert "JSON schema" in engine.chats[0]["message"] and '"verdict"' in engine.chats[0]["message"]
    assert ("POST", "/api/chat/c-auto/structured-output", {"output_schema": SCHEMA}) in engine.requests


def test_one_repair_turn_then_a_clear_error():
    repaired = StructuredEngine([{"ok": True, "data": {"verdict": "maybe", "score": 1}, "errors": []},
                                 {"ok": True, "data": {"verdict": "bad", "score": 0.1}, "errors": []}])
    result = run(ask_structured("Classify", SCHEMA, transport=repaired))
    assert result.value["verdict"] == "bad" and result.attempts == 2
    assert "did not follow the schema" in repaired.chats[1]["message"] and "verdict" in repaired.chats[1]["message"]
    failing = StructuredEngine([{"ok": False, "data": None, "errors": ["not JSON"]},
                                {"ok": False, "data": None, "errors": ["still not JSON"]}])
    with pytest.raises(StructuredOutputError) as caught:
        run(ask_structured("Classify", SCHEMA, transport=failing))
    assert caught.value.errors == ["still not JSON"] and len(failing.chats) == 2


def test_a_pydantic_model_is_built_when_pydantic_is_installed():
    pydantic = pytest.importorskip("pydantic")

    class Verdict(pydantic.BaseModel):
        verdict: str
        score: float

    engine = StructuredEngine([{"ok": True, "data": {"verdict": "ok", "score": "0.5"}, "errors": []}])
    result = run(ask_structured("Classify", Verdict, transport=engine))
    assert isinstance(result.value, Verdict) and result.value.score == 0.5


# --------------------------------------------------------------------------- #
# Folders
# --------------------------------------------------------------------------- #

def test_for_each_file_resumes_and_reports(tmp_path):
    folder = tmp_path / "notes"
    folder.mkdir()
    for name in ("a.md", "b.md", "c.txt"):
        (folder / name).write_text(name, encoding="utf-8")
    state = tmp_path / "state.json"
    engine = InMemoryEngine()
    report = run(for_each_file(folder, "*.md", "Summarise {name}", state_file=state, transport=engine))
    assert sorted(report.done) == ["a.md", "b.md"] and not report.skipped and not report.failed
    assert [body["message"] for body in engine.chats] == ["Summarise a.md", "Summarise b.md"]
    assert all(body["conversation_id"] is None for body in engine.chats)          # one new chat per file
    assert set(json.loads(state.read_text())) == {"a.md", "b.md"}
    (folder / "b.md").write_text("changed, longer", encoding="utf-8")
    again = run(for_each_file(folder, "*.md", "Summarise", state_file=state, transport=engine))
    assert again.skipped == ["a.md"] and list(again.done) == ["b.md"] and again.summary() == "1 done, 1 skipped, 0 failed"
    assert engine.chats[-1]["message"].endswith(f"File: {folder.resolve() / 'b.md'}")
    engine.script = [{"type": "error", "text": "Model not available"}]
    (folder / "a.md").write_text("changed again", encoding="utf-8")
    failed = run(for_each_file(folder, "a.md", "Summarise", state_file=state, transport=engine))
    assert failed.failed == {"a.md": "Model not available"}
    with pytest.raises(ValueError):
        run(for_each_file(tmp_path / "missing", "*", "x", transport=engine))


# --------------------------------------------------------------------------- #
# Notebooks and runs
# --------------------------------------------------------------------------- #

def test_repeatable_settings_and_comparison_tables():
    options = repeatable(CarlEgidOptions(effort="auto", extra={"arena_attempts": 2}))
    assert options.effort == "normal"
    assert options.extra == {"arena_attempts": 2, "freeze_memory": True, "autonomous": True, "self_note": False}
    fast = ResultMessage(result="a", duration_s=2.0, usage=Usage(output_tokens=10, steps=1))
    slow = ResultMessage(result="b", duration_s=9.5, is_error=True, usage=Usage(output_tokens=99, steps=4))
    table = compare({("qwen3", "plain"): fast, ("qwen3", "tree_search"): slow})
    assert table.rows[1] == {"model": "qwen3", "strategy": "tree_search", "ok": False, "seconds": 9.5, "tokens": 99,
                             "steps": 4}
    assert str(table).splitlines()[1] == "qwen3\tplain\tTrue\t2.0\t10\t1"
    assert table._repr_html_().count("<tr>") == 3


def test_runs_and_checkpoints_use_the_typed_routes():
    engine = InMemoryEngine()

    async def calls():
        await sdk_runs.runs(engine, "c 1")
        await sdk_runs.run(engine, "c 1", "r1")
        await sdk_runs.checkpoints(engine, "c 1")
        await sdk_runs.restore_checkpoint(engine, "c 1", "k1")
        await sdk_runs.worktree(engine, "c 1")
    run(calls())
    assert [(method, path) for method, path, _ in engine.requests] == [
        ("GET", "/api/runs/c%201"), ("GET", "/api/runs/c%201/run/r1"), ("GET", "/api/conversations/c%201/checkpoints"),
        ("POST", "/api/conversations/c%201/checkpoints/k1/restore"), ("GET", "/api/conversations/c%201/worktree")]
