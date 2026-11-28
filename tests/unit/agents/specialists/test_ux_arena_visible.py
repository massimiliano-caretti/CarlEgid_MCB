"""
I18: the Arena made visible — "Try N approaches" in the composer (engine/agents/specialists/arena_turn.py).

  - MULTI-TURN through the real ChatRunner: a message with arena_attempts=3 runs as an Arena (no model turn), the
    answer is the Arena card with a summary, nothing is written to the project; the next message is a normal turn;
  - the conditions: no code project / no computer access / a network user / a toolbox without the arena -> the
    normal turn, with the reason in a status line; arena_attempts 0 (the default) never starts an arena;
  - the route zeroes the option for network users;
  - interface: the composer control is one-shot, hidden for network users, and the card shows the total time.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tests.interface.test_review_interface import needs_node, run_node  # noqa: E402

from engine.agents.specialists import arena_turn  # noqa: E402
from tests.unit.agents.chat.test_workflow_examples import MODEL  # noqa: E402


def answer_text(text):
    return {"message": {"content": text}, "done": True}


def test_requested_attempts_are_clamped():
    from types import SimpleNamespace

    assert [arena_turn.requested_attempts(SimpleNamespace(arena_attempts=v)) for v in (0, 1, 2, 3, 9, "x", None)] == \
        [0, 0, 2, 3, 4, 0, 0]
    assert arena_turn.requested_attempts(SimpleNamespace()) == 0


@pytest.fixture()
def arena_setup(services, tmp_path, monkeypatch):
    from engine.agents.specialists import arena_runner
    from engine.coding.strategies.arena import STATUS_READY, AttemptResult, arena_store
    from tests.unit.agents.chat.test_workflow_examples import make_project, runner_with_small_model

    folder = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, folder, enabled=False)
    started: list[tuple[str, int, Path]] = []

    async def fake_run_arena(context, task, attempts=3, test_command="", test_target="", agent="coder"):
        started.append((task, attempts, context.project_root))
        record = arena_store(services).create(context.conversation_id, context.project_root, task)
        record.attempts = [AttemptResult(n, status="done", score=90.0 - n, tests_ran=True, tests_passed=3,
                                         diff_lines=4 + n, duration_s=12.0, diff="+x\n",
                                         files=[{"path": "calc.py", "status": "modified"}],
                                         changes=[{"path": "calc.py", "status": "modified", "before": "a", "after": "b"}])
                           for n in range(1, attempts + 1)]
        record.auto_pick = 1
        record.status = STATUS_READY
        arena_store(services).save(record)
        return record

    monkeypatch.setattr(arena_runner.running, "run_arena", fake_run_arena)
    return runner, fake, folder, started


def _play(services, runner, fake, conversation_id, turns, **options):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    async def scenario():
        results = []
        for message, attempts, scripts in turns:
            fake.scripts = list(scripts)
            results.append(await drain(runner.stream_turn(ChatTurnRequest(
                conversation_id=conversation_id, message=message, model=MODEL, language="en",
                arena_attempts=attempts, **options))))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return results

    return asyncio.run(scenario())


def test_multi_turn_try_three_approaches_then_a_normal_turn(services, arena_setup):
    runner, fake, folder, started = arena_setup
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(folder))
    original = (folder / "calc.py").read_text()
    calls_before = len(fake.calls)
    first, second = _play(services, runner, fake, conversation["id"], [
        ("Make average() handle an empty list", 3, []),
        ("Which attempt would you choose?", 0, [answer_text("Attempt 1: it has the best score.")]),
    ])
    assert started == [("Make average() handle an empty list", 3, folder)]
    messages = services.conversations.list_messages(conversation["id"])
    arena_answer = [m for m in messages if m["role"] == "assistant"][0]
    cards = [a for a in arena_answer.get("attachments") or [] if a.get("kind") == "arena"]
    assert len(cards) == 1 and "[Arena] 3 approaches" in arena_answer["content"] and "Best: attempt 1" in arena_answer["content"]
    assert any(e.get("type") == "attachment" for e in first) and any(e.get("type") == "done" for e in first)
    assert (folder / "calc.py").read_text() == original                     # nothing applied without approval
    assert len(fake.calls) > calls_before                                   # the second turn reached the model
    assert any("Attempt 1" in str(m.get("content")) for m in messages if m["role"] == "assistant")
    assert "arena_attempts" not in json.dumps(fake.calls)                   # nothing about it in what the model sees


def test_without_a_project_the_normal_turn_runs(services, arena_setup):
    runner, fake, _, started = arena_setup
    conversation = services.conversations.create_conversation(model=MODEL)
    events = _play(services, runner, fake, conversation["id"], [("Try it", 2, [answer_text("Done normally.")])])[0]
    assert started == []
    assert any("needs an open code project" in str(e.get("text")) for e in events if e.get("type") == "status")
    assert any("Done normally." in str(m.get("content")) for m in services.conversations.list_messages(conversation["id"]))


@pytest.mark.parametrize("options", [{"computer_access": False}, {"restricted": True}])
def test_without_computer_access_no_arena(services, arena_setup, options):
    runner, fake, folder, started = arena_setup
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(folder))
    _play(services, runner, fake, conversation["id"], [("Try it", 3, [answer_text("ok")])], **options)
    assert started == []


def test_toolbox_without_the_arena_no_arena(services, arena_setup):
    runner, fake, folder, started = arena_setup
    project = services.projects.create(None, "No code tools")
    services.projects.update(project["id"], toolbox=json.dumps({"deny": ["code"]}))
    conversation = services.conversations.create_conversation(model=MODEL, project_id=project["id"])
    services.conversations.update_conversation(conversation["id"], code_folder=str(folder))
    events = _play(services, runner, fake, conversation["id"], [("Try it", 3, [answer_text("ok")])])[0]
    assert started == []
    assert any("do not include the arena" in str(e.get("text")) for e in events if e.get("type") == "status")


def test_default_never_starts_an_arena(services, arena_setup):
    runner, fake, folder, started = arena_setup
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(folder))
    _play(services, runner, fake, conversation["id"], [("Try several approaches", 0, [answer_text("ok")])])
    assert started == []


def test_route_zeroes_the_option_for_network_users(services):
    from engine.api.routes.chat import chat as routes_chat
    from engine.security.auth.access_policy import Access

    seen = []

    class Runner:
        def validate(self, request):
            seen.append(request)

        async def stream_turn(self, request):
            yield "data: {}\n\n"

    body = routes_chat.ChatBody(message="x", arena_attempts=3)
    asyncio.run(routes_chat.chat(body, Access({"id": "u", "role": "user", "display_name": "U"}, local=False), Runner()))
    asyncio.run(routes_chat.chat(body, Access(None, local=True), Runner()))
    assert [r.arena_attempts for r in seen] == [0, 3]


# --------------------------------------------------------------------------- #
# Interface
# --------------------------------------------------------------------------- #

@needs_node
def test_composer_control_is_one_shot_and_owner_only():
    out = run_node("""
const { appState } = await import("__JS__/state/app_state.js");
const { ArenaControl } = await import("__JS__/components/arena_control.js");
appState.set({ config: { access: { owner: true } } });
const control = new ArenaControl();
const options = control.select.children.map((o) => o.value);
control.select.value = "3";
const first = control.take();
const second = control.take();
appState.set({ config: { access: { owner: false } } });
control.select.value = "4";
console.log(JSON.stringify({ options, first, second, hidden: control.select.hidden, network: control.value() }));
""")
    assert out == {"options": ["0", "2", "3", "4"], "first": 3, "second": 0, "hidden": True, "network": 0}


@needs_node
def test_arena_card_shows_the_total_time():
    out = run_node("""
const { ArenaCard } = await import("__JS__/components/arena_card.js");
const card = Object.create(ArenaCard.prototype);
Object.assign(card, { openDiffs: new Set(), busy: false, status: document.createElement("span"),
  body: document.createElement("div"), root: document.createElement("div") });
card.render({ kind: "arena", status: "ready", task: "t", best_attempt: 1, auto_pick: 1, attempts: [
  { number: 1, status: "done", score: 90, tests_ran: true, tests_passed: 3, tests_failed: 0, tests_errors: 0,
    lint_errors: 0, diff_lines: 5, duration_s: 12.4, diff: "+x", files: [] },
  { number: 2, status: "done", score: 80, tests_ran: true, tests_passed: 2, tests_failed: 1, tests_errors: 0,
    lint_errors: 0, diff_lines: 7, duration_s: 20.2, diff: "+y", files: [] }] });
console.log(JSON.stringify({ text: card.body.textContent }));
""")
    assert "2 attempts in 33 s" in out["text"] and "best" in out["text"] and "12 s" in out["text"]


@needs_node
def test_changed_javascript_syntax():
    import subprocess
    from tests.interface.test_review_interface import JS

    for name in ("components/arena_control.js", "components/composer.js", "components/arena_card.js", "chat_controller.js"):
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)
