"""
"Answer now, AppliCE later" through the real ChatRunner (engine/assistant/artifacts/answer_first.py), with a scripted
model (no Ollama, no network).

Off (interface.artifact_answer_first, the default): every request of the trial gpu-artifact-answer-first
(scripts/trials/trial_artifact_answer_first.py REQUESTS) gives exactly the events and the model requests recorded
BEFORE the switch existed (tests/fixtures/chat/answer_first_off_golden.json, recorded on main = 31080b4e7): the turn
path is byte-for-byte the one before. After a deliberate change of the artifact turns:
    CARLEGID_RECORD_ANSWER_FIRST_GOLDEN=1 python -m pytest tests/unit/agents/chat/test_answer_first_turns.py -k off

On: the short answer is a message of its own before the build, the build is the same loop (its card at the end), a
message written meanwhile reaches the build with the note that applies it to the AppliCE, a news request gets the
template alone, and a gist that says more than the request is not shown.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import sys
from pathlib import Path

import pytest

from tests.unit.agents.chat.test_turn_characterisation import drain, offline, reduce, request, sent, text, tool_call

ROOT = Path(__file__).resolve().parents[4]
GOLDEN = ROOT / "tests" / "fixtures" / "chat" / "answer_first_off_golden.json"
RECORD = os.environ.get("CARLEGID_RECORD_ANSWER_FIRST_GOLDEN") == "1"
CONTENT = {
    "document": "# Guide\n\n## Part one\n\nA short text.",
    "spreadsheet": "Category,Amount\nFood,0\nRent,0",
    "slides": "# First\n- a point\n\n---\n\n# Second\n- another point",
    "dashboard": "chart: bar x=Month y=Sales\nMonth,Sales\nJan,0\nFeb,0",
    "mermaid": "flowchart LR\n  A[Start] --> B[End]",
    "page": "<!doctype html><html><body><h1>Hello</h1></body></html>",
}


def trial_requests() -> tuple:
    folder = str(ROOT / "scripts" / "trials")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    return importlib.import_module("trial_artifact_answer_first").REQUESTS


REQUESTS = trial_requests()


def build_script(kind: str) -> list:
    return [[tool_call("artifact_publish", {"kind": kind, "title": "Test", "content": CONTENT[kind]})],
            [text("I made it.")]]


def run_turn(services, message: str, kind: str):
    from engine.agents.chat.runner import ChatRunner

    services.settings.interface.artifact_proactive = True
    model = offline(services, build_script(kind), tools=("read_file", "web_search"))
    runner = ChatRunner(services)
    events = asyncio.run(drain(runner.stream_turn(request(message=message))))
    return model, events


# --------------------------------------------------------------------------- #
# Off: byte-for-byte the turn before the switch existed
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("index", range(len(REQUESTS)))
def test_off_the_trial_requests_match_the_turn_before_the_switch(index, services, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    message, kind, _ = REQUESTS[index]
    model, events = run_turn(services, message, kind)
    result = json.loads(json.dumps({"events": reduce(events), "sent": sent(model),
                                    "tools": [r["tools"] for r in model.requests]}))
    golden = json.loads(GOLDEN.read_text(encoding="utf-8")) if GOLDEN.exists() else {}
    if RECORD:
        golden[message] = result
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(golden, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        return
    assert result == golden[message]
