"""
I33 remote models per role (agent.expert_roles, extends engine/agents/strategy/expert_call.py; OFF by default):

  - the role mapping: planner (architect), reviewer (final_reviewer), escalation (hard_bug, default expert_model);
    unknown roles ignored; the roles alone make the expert calls usable (with the endpoint);
  - THROUGH THE CHATRUNNER, two coding turns: the planner gets the request + the file list (secrets masked, home -> ~)
    and its plan is a step note of the first request; the reviewer gets the diff of the turn; problems -> one fix
    round with the review note; a clean review -> no extra round; every call on a card (with its role) and logged;
    the escalation is not mapped (no expert_model) so the failure / stuck triggers never call;
  - agent.expert_calls_approval ask (default): a denied plan sends nothing and adds no note;
  - a network user's turn (restricted) never calls out;
  - off (default, even with roles written) and on with roles {}: the requests are byte-identical to a plain turn;
  - the attempt selection uses the reviewer model when mapped.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

from engine.agents.strategy import expert_call as ec
from engine.security.permissions.permission_manager import DENY

SECRET = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"
KEY = "expert-key-0123456789abcdef"
PLAN_REPLY = "Plan: change average() in calc.py to return 0.0 for an empty list; run tests/test_calc.py."


def configure(services, monkeypatch, roles=None, approval="auto", expert_model=""):
    agent = services.settings.agent
    agent.expert_calls = "on"
    agent.expert_endpoint = "https://expert.example/v1"
    agent.expert_model = expert_model
    agent.expert_calls_approval = approval
    agent.expert_roles = {"architect": "big-planner", "final_reviewer": "big-reviewer"} if roles is None else roles
    monkeypatch.setenv(agent.expert_api_key_env_var, KEY)


def fake_transport(monkeypatch, reviews):
    """Planner -> PLAN_REPLY; reviewer -> the next entry of `reviews` (a verdict dict)."""
    sent: list[dict] = []

    async def transport(endpoint, model, key, messages, timeout_s):
        sent.append({"endpoint": endpoint, "model": model, "key": key, "messages": messages})
        if model == "big-planner":
            return PLAN_REPLY
        return json.dumps(reviews.pop(0) if reviews else {"ok": True, "problems": []})

    monkeypatch.setattr(ec, "post_chat", transport)
    return sent


def test_role_mapping_aliases_and_configuration(services, monkeypatch):
    settings = services.settings
    assert settings.agent.expert_roles == {} and ec.role_models(settings) == {}
    assert ec.configuration(settings) == (False, "off")                    # default: off
    settings.agent.expert_roles = {"Architect": "p", "final-reviewer": "r", "hard_bug": "e", "editor": "x", "x": ""}
    assert ec.role_models(settings) == {ec.PLANNER: "p", ec.REVIEWER: "r", ec.ESCALATION: "e"}
    settings.agent.expert_roles = {"planner": "p"}
    settings.agent.expert_model = "fallback"
    assert ec.role_model(settings, ec.ESCALATION) == "fallback" and ec.role_model(settings, ec.REVIEWER) == ""
    settings.agent.expert_model = ""
    settings.agent.expert_calls, settings.agent.expert_endpoint = "on", "https://expert.example/v1"
    assert ec.configuration(settings) == (True, "")                        # the roles alone are enough
    settings.agent.expert_roles = "not a mapping"
    assert ec.role_models(settings) == {} and ec.configuration(settings)[0] is False


def test_from_settings_file():
    from engine.core.settings import _build_settings

    agent = _build_settings({"agent": {"expert_roles": {"planner": "big"}}}).agent
    assert agent.expert_roles == {"planner": "big"} and _build_settings({}).agent.expert_roles == {}


def test_project_outline_skips_hidden_and_build_folders(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("x")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "a.js").write_text("x")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("x")
    (tmp_path / ".env").write_text("SECRET=1")
    (tmp_path / "README.md").write_text("x")
    assert ec.project_outline(tmp_path) == ["README.md", "src/main.py"]
    assert len(ec.project_outline(tmp_path, limit=1)) == 1 and ec.project_outline(None) == []


# --------------------------------------------------------------------------- #
# Through the ChatRunner
# --------------------------------------------------------------------------- #

def play(services, tmp_path, messages, restricted=False, decision=None, scripts=None):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import MODEL, fix_script, make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        turns = []
        for number, text in enumerate(messages):
            fake.scripts = scripts[number] if scripts else fix_script()
            events = []
            async for sse in runner.stream_turn(ChatTurnRequest(
                    conversation_id=conversation["id"], message=text, model=MODEL, language="en",
                    verification="off", restricted=restricted)):
                event = json.loads(sse[6:])
                events.append(event)
                if event["type"] == "permission_request" and event["tool"] == ec.PERMISSION_TOOL and decision:
                    services.permissions.resolve(event["request_id"], decision)
            turns.append(events)
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, turns

    conversation, turns = asyncio.run(asyncio.wait_for(scenario(), 120))
    return runner, fake, conversation, turns


def cards(turn):
    return [e["file"] for e in turn if e["type"] == "attachment" and e["file"].get("kind") == "expert_call"]


def test_planner_and_reviewer_over_two_turns(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_workflow_examples import FIRST

    configure(services, monkeypatch)
    reviews = [{"ok": False, "problems": ["calc.py: the empty-list case is not covered by a test"]},
               {"ok": True, "problems": []},
               {"ok": True, "problems": []}]
    sent = fake_transport(monkeypatch, reviews)
    message = f"{FIRST}. My token is {SECRET}; notes in {Path.home()}/notes.txt"
    from tests.unit.agents.chat.test_workflow_examples import FIXED, call, fix_script

    second_script = [call("read_file", path="calc.py"),
                     call("write_file", path="calc.py", content=FIXED + "\n\ndef total(values):\n    return sum(values)\n"),
                     call("run_tests"),
                     {"message": {"content": "Added total() to calc.py; the tests pass."}, "done": True}]
    runner, fake, conversation, turns = play(services, tmp_path, [message, "Add total() to calc.py"],
                                             scripts=[fix_script(), second_script])

    # only the mapped roles were called: no escalation model, so no failure / stuck call
    assert {s["model"] for s in sent} == {"big-planner", "big-reviewer"}
    assert all(s["endpoint"] == "https://expert.example/v1" and s["key"] == KEY for s in sent)
    plan = sent[0]
    assert plan["model"] == "big-planner" and plan["messages"][0]["content"] == ec.PLANNER_SYSTEM
    payload = json.dumps(plan["messages"])
    assert SECRET not in payload and KEY not in payload and str(Path.home()) not in payload
    assert "calc.py" in payload and "tests/test_calc.py" in payload and "~/notes.txt" in payload

    first_cards = cards(turns[0])
    assert [c["trigger"] for c in first_cards] == [ec.PLAN, ec.REVIEW]            # ONE review, ONE fix round
    assert first_cards[0]["role"] == ec.PLANNER and first_cards[1]["role"] == ec.REVIEWER
    review = next(s for s in sent if s["model"] == "big-reviewer")
    assert "CHANGES (diff):" in review["messages"][1]["content"] and "calc.py" in review["messages"][1]["content"]

    # the plan is a step note of the first turn's requests; the review problems started one fix round
    notes = [str(m.get("content")) for c in fake.calls for m in c]
    assert any(n.startswith("[Plan from the remote planner model big-planner") for n in notes)
    assert any(n.startswith("[Final review by the remote reviewer model big-reviewer") and
               "not covered by a test" in n for n in notes)
    # second turn: plan + a clean review, no fix round (a fresh budget)
    second = cards(turns[1])
    assert [c["trigger"] for c in second] == [ec.PLAN, ec.REVIEW] and second[0]["calls_used"] == 1
    assert "def total" in second[1]["messages"][1]["content"] and reviews == [{"ok": True, "problems": []}]
    second_turn_requests = fake.calls[-3:]
    assert not any("[Final review by the remote reviewer" in str(m.get("content"))
                   for m in second_turn_requests[-1][-2:])
    assert all(any(e["type"] == "done" for e in t) for t in turns)
    assert not [e for t in turns for e in t if e["type"] == "error"]

    log = Path(services.settings.paths.data_dir) / ec.LOG_FILE
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(rows) == len(sent) and {r.get("role") for r in rows} == {ec.PLANNER, ec.REVIEWER}
    assert SECRET not in log.read_text()
    run = runner.task_store.runs(conversation["id"])[-1]
    assert [e for e in runner.task_store.events(run["id"]) if e.get("type") == "expert_call"]


def test_ask_by_default_denied_plan_sends_nothing(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_workflow_examples import FIRST

    configure(services, monkeypatch, roles={"planner": "big-planner"}, approval="ask")
    sent = fake_transport(monkeypatch, [])
    _, fake, _, turns = play(services, tmp_path, [FIRST], decision=DENY)
    asked = [e for e in turns[0] if e["type"] == "permission_request" and e["tool"] == ec.PERMISSION_TOOL]
    assert asked and asked[0]["arguments"]["role"] == ec.PLANNER and "big-planner" in asked[0]["summary"]
    assert sent == [] and not cards(turns[0])
    assert not any("[Plan from the remote planner" in str(m.get("content")) for c in fake.calls for m in c)
    assert any(e["type"] == "done" for e in turns[0])


def test_network_user_never_calls_out(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_workflow_examples import FIRST

    configure(services, monkeypatch)
    sent = fake_transport(monkeypatch, [{"ok": False, "problems": ["x"]}])
    _, fake, _, turns = play(services, tmp_path, [FIRST], restricted=True)
    assert sent == [] and not cards(turns[0])


def stable(text):
    return re.sub(r"[0-9a-f]{32}", "<id>", re.sub(r"\d{1,2}:\d{2}(:\d{2})?", "<time>", text))


def requests_of(fake, root):
    text = ["\n".join(str(m.get("content")) for m in c) for c in fake.calls]
    return [stable(t.replace(str(root), "<root>")) for t in text]


def test_off_and_no_roles_are_byte_identical(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_workflow_examples import FIRST

    sent = fake_transport(monkeypatch, [{"ok": False, "problems": ["x"]}])
    _, plain, _, _ = play(services, tmp_path / "a", [FIRST])                 # defaults: off, no roles
    configure(services, monkeypatch)
    services.settings.agent.expert_calls = "off"                             # roles written, but off
    _, off, _, _ = play(services, tmp_path / "b", [FIRST])
    configure(services, monkeypatch, roles={}, expert_model="big-expert")    # on, escalation only, no failure
    _, no_roles, _, _ = play(services, tmp_path / "c", [FIRST])
    assert sent == []
    assert requests_of(plain, tmp_path / "a") == requests_of(off, tmp_path / "b") == \
        requests_of(no_roles, tmp_path / "c")


def test_selection_uses_the_reviewer_model(services, monkeypatch):
    from engine.agents.specialists.arena_runner import verify_and_pick
    from engine.coding.strategies.arena import ArenaRecord, AttemptResult

    configure(services, monkeypatch, roles={"reviewer": "big-reviewer"})
    sent = []

    async def transport(endpoint, model, key, messages, timeout_s):
        sent.append(model)
        return "WINNER: A\nREASON: complete"

    monkeypatch.setattr(ec, "post_chat", transport)

    async def emit(event):
        pass

    async def status(text):
        pass

    async def undecided(model, messages, **kwargs):
        return {"content": "I cannot tell."}

    services.ollama.chat = undecided
    ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="i33s"), "task", emit)
    change = [{"path": "a.py", "before": "x", "after": "y", "status": "modified"}]
    record = ArenaRecord(id="r", conversation_id="i33s", project_root="/tmp", task="Fix a.py",
                         attempts=[AttemptResult(1, diff="-x\n+y", changes=change, diff_lines=2),
                                   AttemptResult(2, diff="-x\n+z", changes=change, diff_lines=2)])
    context = SimpleNamespace(services=services, model_name="m-small", conversation_id="i33s", status=status)
    asyncio.run(verify_and_pick(context, record, cross_tests=False))
    assert sent == ["big-reviewer"] and record.pairwise["expert"] == "big-reviewer"
