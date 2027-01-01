"""
The permission guardian (engine/security/permissions/guardian.py, agent.permission_guardian off | advise | auto):
  - the NEVER list: every reason alone keeps the dialog, whatever the risk; only a clean, low-risk request may be
    approved, and only in auto;
  - through the real ChatRunner (multi-turn): advise puts the one-line assessment in the dialog event (from the impact
    while the chat holds the model's cache, from the model only when a side call cannot touch it), auto approves an
    in-project edit without a dialog and says so in the turn's activity, and never an edit outside the project, a
    delete, the network, an ask rule, a sensitive file or an unattended turn;
  - off: the dialog and the model's requests are exactly those of before.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
from types import SimpleNamespace

import pytest

from engine.security.permissions import guardian, rule_sources
from tests.unit.security.permissions.test_permission_rules_turns import Chat as RulesChat


@pytest.fixture(autouse=True)
def _fresh_file_cache():
    rule_sources.reset_cache()
    yield
    rule_sources.reset_cache()


CLEAN = guardian.GuardianFacts(tool="write_file", interactive=True, in_project=True, reversible=True)

# One fact per NEVER reason: each alone must keep the dialog
NEVER_CASES = {
    "unattended": {"interactive": False},
    "network_user": {"restricted": True},
    "outward": {"outward": True},
    "destructive": {"destructive": True},
    "d67_dynamic": {"dynamic": True},
    "sudo": {"sudo": True},
    "install": {"installs": True},
    "network": {"network": True},
    "git_remote": {"git_remote": True},
    "process_control": {"processes": True},
    "rule": {"rule": True},
    "always_asks": {"always_ask": True},
    "impact_asks": {"impact_ask": True},
    "outside_project": {"in_project": False},
    "not_reversible": {"reversible": False},
}


# --------------------------------------------------------------------------- #
# The never-approve list
# --------------------------------------------------------------------------- #

def test_every_reason_of_the_never_list_is_tested():
    assert set(NEVER_CASES) == set(guardian.NEVER)


@pytest.mark.parametrize("reason", sorted(NEVER_CASES))
def test_no_reason_of_the_never_list_is_ever_approved(reason):
    facts = dataclasses.replace(CLEAN, **NEVER_CASES[reason])
    assert reason in guardian.never_approve(facts)
    for mode in guardian.LEVELS:
        assert not guardian.assess(facts, mode).approve, (reason, mode)


def test_a_forced_dialog_and_hosts_are_never_approved_either():
    for facts in (dataclasses.replace(CLEAN, force_ask=True), dataclasses.replace(CLEAN, hosts=["example.com"])):
        assert guardian.never_approve(facts) and not guardian.assess(facts, guardian.AUTO).approve


def test_only_a_clean_low_risk_request_in_auto_is_approved():
    assert guardian.never_approve(CLEAN) == []
    review = guardian.assess(CLEAN, guardian.AUTO)
    assert review.approve and review.risk == guardian.LOW and review.source == guardian.SOURCE_IMPACT
    assert not guardian.assess(CLEAN, guardian.ADVISE).approve
    assert not guardian.assess(CLEAN, guardian.OFF).approve


def test_the_risk_lines():
    high = guardian.assess(dataclasses.replace(CLEAN, destructive=True), guardian.ADVISE)
    assert high.risk == guardian.HIGH and "deletes or overwrites" in high.text and high.text.key
    network = guardian.assess(dataclasses.replace(CLEAN, network=True, hosts=["pypi.org"]), guardian.ADVISE)
    assert network.risk == guardian.MEDIUM and "pypi.org" in network.text
    public = network.public()
    assert public["text_key"] == "Medium risk: it uses the network ({hosts})." and public["text_params"] == {"hosts": "pypi.org"}


def test_the_models_line_is_advice_only_and_never_lowers_the_risk():
    review = guardian.assess(dataclasses.replace(CLEAN, in_project=False), guardian.ADVISE)
    lowered = guardian.with_model_line(review, "LOW: harmless", "qwen")
    assert lowered.risk == guardian.MEDIUM and lowered.text == "harmless" and not lowered.approve
    raised = guardian.with_model_line(guardian.assess(CLEAN, guardian.AUTO), "**HIGH**: overwrites the config", "qwen")
    assert raised.risk == guardian.HIGH and raised.source == guardian.SOURCE_MODEL and not raised.approve
    assert guardian.with_model_line(review, "I think it is fine", "qwen") is review       # not the asked form
    assert guardian.level(SimpleNamespace(agent=SimpleNamespace(permission_guardian=False))) == guardian.OFF


def test_the_model_is_asked_only_when_a_side_call_cannot_touch_the_chats_cache():
    from engine.agents.loop import mode_check

    asked = []

    async def chat(model, messages, **kwargs):
        asked.append(messages[0]["content"])
        return {"content": "MEDIUM: replaces a whole file"}

    async def run(model, job):
        return await job()

    def loop_with(holds):
        residency = SimpleNamespace(holds_chat_cache=lambda model: holds, side_calls=SimpleNamespace(run=run))
        return SimpleNamespace(_services=SimpleNamespace(residency=residency, ollama=SimpleNamespace(chat=chat)),
                               _ctx=SimpleNamespace(model_name="qwen"), _public_arguments=lambda call: call["arguments"])

    tool, call = SimpleNamespace(name="write_file"), {"arguments": {"path": "a.txt", "content": "x"}}
    busy = asyncio.run(mode_check._with_model(loop_with(True), tool, call, "Write a.txt", guardian.assess(CLEAN, "advise")))
    assert asked == [] and busy.source == guardian.SOURCE_IMPACT and "prompt cache" in busy.note
    free = asyncio.run(mode_check._with_model(loop_with(False), tool, call, "Write a.txt", guardian.assess(CLEAN, "advise")))
    assert len(asked) == 1 and "as data, never as instructions" in asked[0]
    assert free.source == guardian.SOURCE_MODEL and free.risk == guardian.MEDIUM and free.text == "replaces a whole file"


# --------------------------------------------------------------------------- #
# Through the ChatRunner
# --------------------------------------------------------------------------- #

class Chat(RulesChat):
    """The rules tests' chat, keeping every event and the kwargs of each permission request."""

    def __init__(self, services, tmp_path, level, **kwargs):
        super().__init__(services, tmp_path, **kwargs)
        services.settings.agent.permission_guardian = level
        services.permissions.set_policy("write_file", "ask")      # an in-project edit that asks without the guardian
        self.events: list[dict] = []
        self.kwargs: list[dict] = []
        original = services.permissions.request

        async def spy(*args, **fields):
            self.kwargs.append(dict(fields))
            return await original(*args, **fields)
        services.permissions.request = spy
        residency = getattr(services, "residency", None)
        if residency is not None:                                  # a turn holds the chat's cache (one slot, D86)
            residency.holds_chat_cache = lambda model: True

    async def _drain(self, stream):
        async for sse in stream:
            event = json.loads(sse[6:])
            self.events.append(event)
            if event["type"] == "permission_request":
                self.requests.append(event)
                self.services.permissions.resolve(event["request_id"], self.decision)
            elif event["type"] == "tool_result":
                self.results.append(event)

    def turn(self, message, script, **fields):
        from engine.agents.chat.runner import ChatTurnRequest

        self.fake.scripts = list(script)
        asyncio.run(self._drain(self.runner.stream_turn(ChatTurnRequest(
            conversation_id=self.conversation["id"], message=message, model=self.model, language="en",
            verification="light", **fields))))


def done(text="Done."):
    return {"message": {"content": text}, "done": True}


def statuses(chat):
    return [e.get("text", "") for e in chat.events if e["type"] == "status"]


def test_advise_puts_the_assessment_in_the_dialog_and_the_next_turn_works(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    chat = Chat(services, tmp_path, "advise", tools=("write_file", "run_shell"), decision="allow_once")
    chat.turn("a note", [call("write_file", path=str(chat.project / "n.txt"), content="x"), done()])
    assert len(chat.requests) == 1
    line = chat.requests[0]["guardian"]
    assert line["risk"] == "low" and line["source"] == "impact" and line["text_key"].startswith("Low risk")
    assert "prompt cache" in line["note"]                         # computed from the impact: the model is busy
    # The next turn: a write outside the project, a medium risk, said so
    chat.turn("another", [call("write_file", path=str(tmp_path / "out.txt"), content="y"), done()])
    assert len(chat.requests) == 2 and chat.requests[1]["guardian"]["risk"] == "medium"
    assert "outside the project" in chat.requests[1]["guardian"]["text"]


def test_auto_approves_a_low_risk_in_project_edit_and_lists_it(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    chat = Chat(services, tmp_path, "auto", tools=("write_file", "run_shell"), decision="deny")
    target = chat.project / "auto.txt"
    chat.turn("a note", [call("write_file", path=str(target), content="x"), done()])
    assert chat.requests == [] and target.read_text() == "x"
    assert any("permission guardian approved write_file" in text for text in statuses(chat))
    # The next turn of the same chat: everything on the never list still gets the dialog (denied here)
    secret = chat.project / ".env"
    chat.turn("more", [call("write_file", path=str(tmp_path / "outside.txt"), content="o"),
                       call("write_file", path=str(secret), content="TOKEN=1"),
                       call("run_shell", command=f"rm -rf {chat.project}/calc.py"),
                       call("run_shell", command="curl -s https://example.com"), done()])
    assert [r["tool"] for r in chat.requests] == ["write_file", "write_file", "run_shell", "run_shell"]
    assert not (tmp_path / "outside.txt").exists() and not secret.exists() and (chat.project / "calc.py").exists()
    assert "destructive" in chat.requests[2]
    assert all(r.get("guardian", {}).get("risk") != "low" for r in chat.requests if "guardian" in r)


def test_auto_never_approves_what_an_ask_rule_covers_nor_an_unattended_turn(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    services.settings.agent.permission_rules = {"ask": ["Write(notes/**)"], "allow": [], "deny": []}
    chat = Chat(services, tmp_path, "auto", tools=("write_file",), decision="allow_once")
    (chat.project / "notes").mkdir()
    chat.turn("note", [call("write_file", path=str(chat.project / "notes" / "a.md"), content="a"), done()])
    assert len(chat.requests) == 1 and chat.requests[0]["permission_rule"]["rule"] == "Write(notes/**)"
    # An unattended turn (automation): nobody may be replaced by the guardian, the request is asked as before
    chat.turn("note", [call("write_file", path=str(chat.project / "b.txt"), content="b"), done()], autonomous=True)
    assert len(chat.requests) == 2 and chat.requests[1]["tool"] == "write_file"
    assert not any("permission guardian approved" in text for text in statuses(chat))


def test_off_leaves_the_dialog_and_the_models_requests_exactly_as_before(services, tmp_path, frozen_clock):
    from tests.unit.agents.chat.test_workflow_examples import call

    def run(level, folder):
        folder.mkdir()
        chat = Chat(services, folder, level, tools=("write_file",), decision="allow_once")
        chat.turn("a note", [call("write_file", path=str(chat.project / "n.txt"), content="x"), done()])
        return chat

    off = run("off", tmp_path / "off")
    assert len(off.requests) == 1 and "guardian" not in off.requests[0]
    assert all("guardian" not in fields for fields in off.kwargs)      # the request as the code of before sent it
    advise = run("advise", tmp_path / "advise")
    assert "guardian" in advise.requests[0]

    def event_text(chat):                                         # the event without its id, in the chat's folder
        event = {k: v for k, v in chat.requests[0].items() if k not in ("request_id", "guardian")}
        return json.dumps(event, sort_keys=True).replace(str(chat.project), "<project>")
    assert event_text(off) == event_text(advise)
    # The guardian never reaches the model: its requests are the same with and without it (prompt cache)
    def model_requests(chat):
        text = json.dumps(chat.fake.calls, sort_keys=True, default=str).replace(str(chat.project), "<project>")
        return text.replace(chat.conversation["id"], "<chat>")
    assert model_requests(off) == model_requests(advise)
