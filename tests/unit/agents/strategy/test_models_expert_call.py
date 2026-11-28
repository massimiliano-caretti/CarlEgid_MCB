"""
I8 external expert calls (engine/agents/strategy/expert_call.py; decision D3 pending, agent.expert_calls OFF):

  - configuration: off by default; on needs endpoint + model; plain http only to this computer / a private address;
    the key from the environment variable (wins) or the local settings;
  - nothing for a network user's turn (request.restricted); the budget per turn; the triggers (repeated failure,
    stuck, selection) and agent.expert_triggers;
  - scrubbing BEFORE sending: secrets masked (also the key itself), home folder -> "~";
  - THROUGH THE CHATRUNNER, two turns: a tool failing three times in a row triggers ONE call; the status line, the
    card (exact messages sent + reply), the "expert_call" event of the run and the owner-only log file; the advice is
    a step note of the next request; the next turn starts with a fresh budget. Off (default) with an endpoint
    configured: never called;
  - the selection: arena's verify_and_pick asks the expert only when the local pairwise judge cannot decide.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.strategy import expert_call as ec

SECRET = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"
KEY = "expert-key-0123456789abcdef"


def configure(services, monkeypatch, **extra):
    agent = services.settings.agent
    agent.expert_calls = "on"
    agent.expert_endpoint = "https://expert.example/v1"
    agent.expert_model = "big-expert"
    agent.expert_calls_approval = "auto"            # today's behaviour; "ask" (the default) is tested in test_misc_d16_*
    monkeypatch.setenv(agent.expert_api_key_env_var, KEY)
    for key, value in extra.items():
        setattr(agent, key, value)


def fake_transport(monkeypatch, reply="Root cause: the file does not exist. Read calc.py instead."):
    sent: list[dict] = []

    async def transport(endpoint, model, key, messages, timeout_s):
        sent.append({"endpoint": endpoint, "model": model, "key": key, "messages": messages})
        return reply

    monkeypatch.setattr(ec, "post_chat", transport)
    return sent


@pytest.mark.parametrize("endpoint, problem", [
    ("https://api.example.com/v1", False), ("http://127.0.0.1:8000/v1", False), ("http://localhost:1234/v1", False),
    ("http://192.168.1.20:8000/v1", False), ("http://api.example.com/v1", True), ("http://8.8.8.8/v1", True),
    ("ftp://example.com", True), ("", True),
])
def test_endpoint_rules(endpoint, problem):
    assert (ec.endpoint_problem(endpoint) is not None) is problem


def test_configuration_and_key(services, monkeypatch):
    assert ec.configuration(services.settings) == (False, "off")              # default
    services.settings.agent.expert_calls = "on"
    assert ec.configuration(services.settings)[0] is False                    # nothing configured
    configure(services, monkeypatch)
    assert ec.configuration(services.settings) == (True, "")
    assert ec.api_key(services.settings) == KEY
    monkeypatch.delenv(services.settings.agent.expert_api_key_env_var)
    services.settings.agent.expert_api_key = "local-key-123456"
    assert ec.api_key(services.settings) == "local-key-123456"
    services.settings.agent.expert_endpoint = "http://api.example.com/v1"
    assert ec.configuration(services.settings)[0] is False


def test_sessions_only_for_the_owner_and_never_when_off(services, monkeypatch):
    async def emit(event):
        pass

    owner = SimpleNamespace(restricted=False, conversation_id="c1")
    assert ec.session_for(services, owner, "task", emit) is None             # off
    configure(services, monkeypatch)
    assert ec.session_for(services, SimpleNamespace(restricted=True, conversation_id="c2"), "task", emit) is None
    session = ec.session_for(services, owner, "task", emit)
    assert session is not None and ec.current("c1") is session
    services.settings.agent.expert_calls = "off"
    assert ec.session_for(services, owner, "task", emit) is None and ec.current("c1") is None   # stale one dropped


def test_scrubber_masks_secrets_key_and_home():
    home = str(Path.home())
    scrubber = ec.Scrubber(extra_secrets=(KEY,), home=home)
    text = scrubber.text(f"token {SECRET} key {KEY} file {home}/project/a.py")
    assert SECRET not in text and KEY not in text and home not in text and "~/project/a.py" in text
    assert scrubber.hits == 2


def test_triggers_budget_and_trigger_filter(services, monkeypatch):
    configure(services, monkeypatch, expert_max_calls=2)
    sent = fake_transport(monkeypatch)
    emitted = []

    async def emit(event):
        emitted.append(event)

    session = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="c3"), "Fix it", emit)
    notes = []
    loop = SimpleNamespace(verification=SimpleNamespace(fix_rounds=0), _consecutive_failures={},
                           attempts=SimpleNamespace(resets=0, attempts_text=lambda: "- tried X"),
                           _steps_without_progress=0, requirements=None, recent_errors=["boom"], tool_outputs=["out"],
                           modified_files=[], task_recorder=None, _trace=None, add_note=notes.append)

    asyncio.run(session.after_step(loop))
    assert sent == []                                                            # nothing happened yet
    loop.verification.fix_rounds = 2
    asyncio.run(session.after_step(loop))
    asyncio.run(session.after_step(loop))                                        # same round: once
    assert len(sent) == 1 and "verification failed 2 times" in sent[0]["messages"][1]["content"]
    loop.attempts.resets = 1
    asyncio.run(session.after_step(loop))
    assert len(sent) == 2 and session.remaining == 0
    loop._steps_without_progress = 9
    asyncio.run(session.after_step(loop))
    assert len(sent) == 2                                                        # budget used up
    assert len(notes) == 2 and notes[0].startswith("[Advice from the external expert model big-expert")

    services.settings.agent.expert_triggers = ["stuck"]
    session = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="c3"), "Fix it", emit)
    loop.verification.fix_rounds, loop.attempts.resets, loop._steps_without_progress = 3, 0, 0
    asyncio.run(session.after_step(loop))
    assert len(sent) == 2                                                        # failure trigger not enabled
    loop._steps_without_progress = 4
    asyncio.run(session.after_step(loop))
    assert len(sent) == 3 and "steps without progress" in sent[2]["messages"][1]["content"]


def test_failed_call_is_shown_and_logged_without_advice(services, monkeypatch):
    configure(services, monkeypatch)

    async def broken(*args):
        raise ConnectionError("unreachable")

    monkeypatch.setattr(ec, "post_chat", broken)
    emitted = []

    async def emit(event):
        emitted.append(event)

    session = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="c4"), "task", emit)
    assert asyncio.run(session.ask(ec.STUCK, "", "payload")) == ""
    cards = [e.data["file"] for e in emitted if e.type == "attachment"]
    assert cards and "ConnectionError" in cards[0]["error"]
    log = Path(services.settings.paths.data_dir) / ec.LOG_FILE
    assert json.loads(log.read_text().splitlines()[-1])["error"].startswith("ConnectionError")


# --------------------------------------------------------------------------- #
# Through the ChatRunner
# --------------------------------------------------------------------------- #

def failing_then_fix():
    from tests.unit.agents.chat.test_workflow_examples import call, fix_script

    return [call("read_file", path="missing.py")] * 3 + fix_script()


def play(services, tmp_path, monkeypatch, message):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        turns = []
        for text in (message, "Now fix the same bug again in calc.py if anything is left"):
            fake.scripts = failing_then_fix()
            turns.append(await drain(runner.stream_turn(ChatTurnRequest(
                conversation_id=conversation["id"], message=text, model=MODEL, language="en", verification="off"))))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, turns

    conversation, turns = asyncio.run(scenario())
    return runner, fake, conversation, turns


def test_expert_called_once_per_failure_streak_shown_logged_and_noted(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_workflow_examples import FIRST

    configure(services, monkeypatch)
    sent = fake_transport(monkeypatch)
    message = f"{FIRST}. My token is {SECRET}; notes in {Path.home()}/notes.txt"
    runner, fake, conversation, turns = play(services, tmp_path, monkeypatch, message)

    why = [s["messages"][1]["content"].split("Why you are asked: ")[1].split("\n")[0] for s in sent]
    # each turn: the failure streak, then the strategy reset it caused (stuck); a fresh budget every turn
    assert [next(k for k, v in ec.TRIGGER_TEXT.items() if w.startswith(v)) for w in why] == [ec.FAILURE, ec.STUCK] * 2, why
    first = sent[0]
    assert first["endpoint"] == "https://expert.example/v1" and first["model"] == "big-expert" and first["key"] == KEY
    payload = json.dumps(first["messages"])
    assert SECRET not in payload and KEY not in payload and str(Path.home()) not in payload
    assert "secret masked" in payload and "~/notes.txt" in payload and "read_file failed 3 times" in payload

    cards = [e["file"] for e in turns[0] if e["type"] == "attachment" and e["file"].get("kind") == "expert_call"]
    assert len(cards) == 2 and cards[0]["messages"] == first["messages"] and cards[0]["reply"].startswith("Root cause")
    assert cards[0]["calls_used"] == 1 and cards[0]["budget"] == 3 and cards[0]["secrets_masked"] >= 1
    second_turn = [e["file"] for e in turns[1] if e["type"] == "attachment" and e["file"].get("kind") == "expert_call"]
    assert [card["calls_used"] for card in second_turn] == [1, 2]            # a fresh budget in the next turn
    statuses = [str(e.get("text")) for e in turns[0] if e["type"] == "status"]
    assert any("Asking the external expert big-expert" in text for text in statuses)

    advised = [c for c in fake.calls if any(str(m.get("content")).startswith("[Advice from the external expert")
                                           for m in c)]
    assert advised, "the advice never reached the model"
    run = runner.task_store.runs(conversation["id"])[0]
    decisions = [e for e in runner.task_store.events(run["id"]) if e.get("type") == "expert_call" and "trigger" in e]
    assert decisions and decisions[0]["trigger"] == ec.FAILURE and decisions[0]["ok"] is True

    log = Path(services.settings.paths.data_dir) / ec.LOG_FILE
    assert stat.S_IMODE(os.stat(log).st_mode) == 0o600
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(rows) == 4 and rows[0]["conversation_id"] == conversation["id"] and SECRET not in log.read_text()


def test_off_by_default_never_calls_even_when_configured(services, tmp_path, monkeypatch):
    configure(services, monkeypatch)
    services.settings.agent.expert_calls = "off"
    sent = fake_transport(monkeypatch)
    from tests.unit.agents.chat.test_workflow_examples import FIRST

    _, fake, _, turns = play(services, tmp_path, monkeypatch, FIRST)
    assert sent == []
    assert not any(e["type"] == "attachment" and e["file"].get("kind") == "expert_call" for t in turns for e in t)
    assert not any("[Advice from the external expert" in str(m.get("content")) for c in fake.calls for m in c)
    assert not (Path(services.settings.paths.data_dir) / ec.LOG_FILE).exists()


def test_selection_only_when_the_local_judge_cannot_decide(services, monkeypatch):
    from engine.agents.specialists.arena_runner import verify_and_pick
    from engine.coding.strategies.arena import ArenaRecord, AttemptResult

    configure(services, monkeypatch)
    sent = fake_transport(monkeypatch, reply="WINNER: B\nREASON: smaller and complete")

    async def emit(event):
        pass

    async def status(text):
        pass

    async def undecided(model, messages, **kwargs):
        return {"content": "I cannot tell."}

    services.ollama.chat = undecided
    ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="c5"), "task", emit)
    change = [{"path": "a.py", "before": "x", "after": "y", "status": "modified"}]
    record = ArenaRecord(id="r", conversation_id="c5", project_root="/tmp", task="Fix a.py",
                         attempts=[AttemptResult(1, diff="-x\n+y", changes=change, diff_lines=2),
                                   AttemptResult(2, diff="-x\n+z", changes=change, diff_lines=2)])
    context = SimpleNamespace(services=services, model_name="m-small", conversation_id="c5", status=status)
    pick = asyncio.run(verify_and_pick(context, record, cross_tests=False))
    assert len(sent) == 1 and "CHANGE A" in sent[0]["messages"][1]["content"]
    assert record.pairwise["expert"] == "big-expert" and pick == record.pairwise["winner"]

    services.settings.agent.expert_triggers = ["failure"]                  # selection not enabled: local result only
    ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="c5"), "task", emit)
    record.pairwise = None
    asyncio.run(verify_and_pick(context, record, cross_tests=False))
    assert len(sent) == 1
