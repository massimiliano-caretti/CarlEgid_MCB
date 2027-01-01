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
    if not RECORD:                    # off, the module is never imported: an import would fail the turn here
        import engine.assistant.artifacts as package

        assert services.settings.interface.artifact_answer_first is False
        monkeypatch.delattr(package, "answer_first", raising=False)
        monkeypatch.setitem(sys.modules, "engine.assistant.artifacts.answer_first", None)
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


# --------------------------------------------------------------------------- #
# On: the short answer first, then the same build
# --------------------------------------------------------------------------- #

GUIDE = REQUESTS[0][0]                       # a document that names an AppliCE
NEWS = next(message for message, _, news in REQUESTS if news)


def run_on(services, message: str, kind: str, reply: str | None = None, during=None):
    """A turn with the switch on: (model, events, the gist calls); `reply` is the gist the model writes,
    `during(runner)` runs inside the build's first model request."""
    from engine.agents.chat.runner import ChatRunner

    services.settings.interface.artifact_proactive = True
    services.settings.interface.artifact_answer_first = True
    held: dict = {}

    async def inside():
        if during is not None:
            during(held["runner"])

    first, last = build_script(kind)
    model = offline(services, [[inside, *first], last], tools=("read_file", "web_search"))
    asked: list = []

    async def gist_call(name, messages, tools=None, think=None, options=None, **kwargs):
        asked.append(messages)
        return {"content": reply or ""}

    services.ollama.chat = gist_call
    runner = held["runner"] = ChatRunner(services)
    events = asyncio.run(drain(runner.stream_turn(request(message=message))))
    return model, events, asked


def short_answers(events: list[dict]) -> list[dict]:
    return [event["message"] for event in events if event["type"] == "message_end"
            and (event.get("message") or {}).get("answer_first")]


def test_on_the_short_answer_comes_first_then_the_applice_is_built(services, tmp_path, monkeypatch):
    from engine.assistant.artifacts.answer_first import BUILD_NOTE

    monkeypatch.chdir(tmp_path)
    reply = "La guida avrà una parte sulla teoria e una sui quiz d'esame."
    model, events, asked = run_on(services, GUIDE, "document", reply)
    order = [event["type"] for event in events]
    short = short_answers(events)
    assert len(short) == 1 and len(asked) == 1
    assert short[0]["content"].startswith("I am writing the document now") and short[0]["content"].endswith(reply)
    end_of_short = order.index("message_end")
    assert end_of_short < order.index("tool_call") < order.index("attachment")     # the card comes with the build
    assert order[-1] == "done"
    first_build = model.requests[0]["messages"]
    assert any(m["role"] == "assistant" and m.get("content") == short[0]["content"] for m in first_build)
    assert any(BUILD_NOTE in str(m.get("content")) for m in first_build)
    assert len(model.requests) == 2                                   # the build itself is the turn as before


def test_on_a_news_request_gets_the_template_alone_and_no_model_call(services, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _, events, asked = run_on(services, NEWS, "document", "Today the markets fell by 3%.")
    short = short_answers(events)
    assert asked == [] and len(short) == 1 and "\n\n" not in short[0]["content"]


@pytest.mark.parametrize("reply", ["La guida ha 40 domande del 2025.", "La guida segue il manuale di Tizio Caio.",
                                   "Ecco le domande:\n- segnali\n- precedenze", "Vuoi anche i quiz?"])
def test_on_a_gist_that_says_more_than_the_request_is_not_shown(reply, services, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _, events, asked = run_on(services, GUIDE, "document", reply)
    assert len(asked) == 1 and "\n\n" not in short_answers(events)[0]["content"]


def test_on_a_message_written_meanwhile_reaches_the_build_with_its_note(services, tmp_path, monkeypatch):
    from engine.assistant.artifacts.answer_first import CHANGE_NOTE

    monkeypatch.chdir(tmp_path)

    def interject(runner):
        chat = next(iter(runner._active))
        assert runner.interject(chat, "Make the title shorter")

    model, events, _ = run_on(services, GUIDE, "document", "", during=interject)
    later = json.dumps(model.requests[1]["messages"], ensure_ascii=False)
    assert "Make the title shorter" in later and CHANGE_NOTE in later
    assert any(event["type"] == "user_interjection" for event in events)


def test_on_stop_while_the_gist_is_written_keeps_the_short_answer(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatRunner

    monkeypatch.chdir(tmp_path)
    services.settings.interface.artifact_proactive = True
    services.settings.interface.artifact_answer_first = True
    model = offline(services, build_script("document"), tools=("read_file",))

    async def never(*args, **kwargs):
        await asyncio.Event().wait()

    services.ollama.chat = never
    runner = ChatRunner(services)

    async def scenario():
        events = []
        async for sse in runner.stream_turn(request(message=GUIDE)):
            events.append(json.loads(sse[6:]))
            if events[-1]["type"] == "token":
                runner.stop(events[0]["conversation"]["id"])
        return events[0]["conversation"]["id"]

    chat = asyncio.run(scenario())
    saved = [m for m in services.conversations.list_messages(chat) if m["role"] == "assistant"]
    assert saved and saved[0]["content"].startswith("I am writing the document now")
    assert model.requests == []                                        # the build never started
