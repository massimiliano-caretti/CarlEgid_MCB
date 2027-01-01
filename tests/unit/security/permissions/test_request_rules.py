"""
Request-level fields of POST /api/chat for headless clients (`carlegid --allowed-tools / --disallowed-tools /
--permission-mode / --system-prompt / --max-turns`), through the real ChatRunner (multi-turn, scripted model):
  - permission_rules: one more rule layer ("this request", engine/security/permissions/request_rules.py) that can
    only restrict or allow within the existing policy: a deny refuses (a whole-tool deny takes the tool out), an
    allow skips a plain dialog only, never a deny of another source, never the destructive confirmation, never an
    outward action's dialog; a network user's allow rules are dropped; the chat's next turn without rules is back
    to normal; rules that are not rules are refused with 400 before the turn;
  - system_prompt_append: a section of the stable system prompt, byte-identical on every turn that carries the same
    text (prompt cache), absent without it;
  - max_steps: lowers the turn's step limit only.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from engine.security.permissions import request_rules, rule_sources
from tests.unit.security.permissions.test_permission_rules_turns import Chat


@pytest.fixture(autouse=True)
def _fresh_rules():
    rule_sources.reset_cache()
    request_rules.reset()
    yield
    rule_sources.reset_cache()
    request_rules.reset()


class RequestChat(Chat):
    """The chat of the rule tests, whose turns carry request fields."""

    def turn(self, message, script, full_access=False, **fields):
        import asyncio

        from engine.agents.chat.runner import ChatTurnRequest

        self.fake.scripts = list(script)
        asyncio.run(self._drain(self.runner.stream_turn(ChatTurnRequest(
            conversation_id=self.conversation["id"], message=message, model=self.model, language="en",
            verification="light", full_access=full_access, **fields))))

    def system_prompts(self) -> list[str]:
        return [messages[0]["content"] for messages in self.fake.calls if messages and messages[0]["role"] == "system"]


def call(name, **arguments):
    from tests.unit.agents.chat.test_workflow_examples import call as model_call
    return model_call(name, **arguments)


def done(text="Done."):
    return {"message": {"content": text}, "done": True}


# --------------------------------------------------------------------------- #
# Rules of the request
# --------------------------------------------------------------------------- #

def test_request_deny_refuses_and_the_next_turn_without_rules_is_normal(services, tmp_path):
    services.permissions.set_policy("run_shell", "auto")
    chat = RequestChat(services, tmp_path, tools=("run_shell", "read_file", "web_search"))
    chat.turn("push it", [call("run_shell", command="git push origin main"), done("Not allowed.")],
              permission_rules={"deny": ["Bash(git push:*)", "WebSearch"]})
    assert chat.requests == []                                                     # refused, nothing asked
    assert "REFUSED by the user's permission rule Bash(git push:*) (from this request)" in str(
        chat.tool_messages()[-1]["content"])
    assert chat.offered and all("web_search" not in names for names in chat.offered)   # whole-tool deny: out
    chat.offered.clear()
    chat.turn("say ok", [call("run_shell", command="echo ok"), done()])             # no rules this time
    assert chat.results[-1]["ok"] and any("web_search" in names for names in chat.offered)


def test_request_allow_skips_a_plain_dialog_only(services, tmp_path):
    chat = RequestChat(services, tmp_path, tools=("write_file", "read_file"))
    services.permissions.set_policy("write_file", "ask")
    edits = ["Edit(./**)", "Write(./**)", "NotebookEdit(./**)"]               # carlegid --permission-mode accept_edits
    chat.turn("write a note", [call("write_file", path="note.txt", content="one\n"), done()],
              permission_rules={"allow": edits})
    assert chat.requests == [] and chat.results[-1]["ok"]
    chat.turn("write another", [call("write_file", path="other.txt", content="two\n"), done()])
    assert len(chat.requests) == 1                                              # next turn: asks as before
    chat.turn("write outside", [call("write_file", path=str(tmp_path / "outside.txt"), content="x\n"), done()],
              permission_rules={"allow": edits})
    assert len(chat.requests) == 2                                              # outside the project: still asks


def test_request_allow_never_beats_a_deny_of_another_source(services, tmp_path):
    services.settings.agent.permission_rules = {"deny": ["Bash(git push:*)"], "allow": [], "ask": []}
    services.permissions.set_policy("run_shell", "auto")
    chat = RequestChat(services, tmp_path)
    chat.turn("push", [call("run_shell", command="git push origin main"), done()],
              permission_rules={"allow": ["Bash", "Bash(git push:*)"]})
    assert not chat.results[-1]["ok"] and "from settings" in str(chat.tool_messages()[-1]["content"])


def test_request_allow_never_skips_the_destructive_confirmation(services, tmp_path):
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "thesis.tex").write_text("years of work")
    chat = RequestChat(services, tmp_path)
    chat.turn("clean up", [call("run_shell", command=f"rm -rf {precious}"), done("Not deleted.")],
              full_access=True, permission_rules={"allow": ["Bash", "Bash(rm:*)"]})
    assert any("destructive" in request for request in chat.requests)
    assert (precious / "thesis.tex").exists()


def test_request_ask_asks_even_with_full_access(services, tmp_path):
    services.permissions.set_policy("run_shell", "auto")
    chat = RequestChat(services, tmp_path, decision="allow_once")
    chat.turn("list", [call("run_shell", command="ls"), done()], full_access=True,
              permission_rules={"ask": ["Bash(ls:*)"]})
    assert len(chat.requests) == 1 and chat.requests[0]["permission_rule"]["source"] == "this request"


def test_a_network_users_request_allow_rules_are_dropped(services):
    conversation = services.conversations.create_conversation()
    request_rules.begin(conversation["id"], {"allow": ["Bash"], "deny": ["WebFetch"]})
    owner = rule_sources.rules_for_conversation(services, conversation, None)
    network = rule_sources.rules_for_conversation(services, conversation, None, restricted=True)
    assert {(r.effect, r.text, r.source) for r in owner.rules} == {("allow", "Bash", "this request"),
                                                                    ("deny", "WebFetch", "this request")}
    assert [(r.effect, r.text) for r in network.rules] == [("deny", "WebFetch")]
    request_rules.begin(conversation["id"], None)                     # the next turn without rules
    assert not rule_sources.rules_for_conversation(services, conversation, None).rules


def test_rules_that_are_not_rules_are_refused_before_the_turn(isolated_settings):
    from engine.main import create_app
    from engine.security.permissions.permission_rules import PermissionRuleError

    assert request_rules.validated({"allow": ["Bash(git status:*)"]}) == {
        "deny": [], "ask": [], "allow": ["Bash(git status:*)"]}
    assert request_rules.validated({}) is None
    for bad in ({"allow": ["Bash("]}, {"bypass": ["Bash"]}, ["Bash"]):
        with pytest.raises(PermissionRuleError):
            request_rules.validated(bad)
    application = create_app()
    with TestClient(application, client=("127.0.0.1", 50000)) as client:
        answer = client.post("/api/chat", json={"message": "hi", "permission_rules": {"allow": ["Bash("]}})
        assert answer.status_code == 400 and "not understood" in answer.json()["detail"]
        assert client.post("/api/chat", json={"message": "hi", "max_steps": 0}).status_code == 422


# --------------------------------------------------------------------------- #
# Instructions of the request and the step limit
# --------------------------------------------------------------------------- #

def test_system_prompt_append_is_a_stable_section_kept_byte_identical(services, tmp_path):
    from engine.agents.prompts.caller_instructions import TITLE

    chat = RequestChat(services, tmp_path)
    chat.turn("hello", [done("Hi.")], system_prompt_append="Answer in one line.")
    chat.turn("again", [done("Hi again.")], system_prompt_append="Answer in one line.")
    first, second = chat.system_prompts()[0], chat.system_prompts()[-1]
    assert TITLE in first and "Answer in one line." in first
    assert first == second                                                  # the prompt cache is kept
    chat.turn("plain", [done("Plain.")])
    assert TITLE not in chat.system_prompts()[-1]


def test_max_steps_only_lowers_the_limit(services, tmp_path, monkeypatch):
    from engine.agents.chat.turn_phases import loop_run

    limits = []
    real = loop_run.AgentConfig

    def config(*args, **kwargs):
        limits.append(kwargs.get("max_steps"))
        return real(*args, **kwargs)

    monkeypatch.setattr(loop_run, "AgentConfig", config)
    chat = RequestChat(services, tmp_path)
    chat.turn("hello", [done("Hi.")], max_steps=3)
    chat.turn("hello", [done("Hi.")], max_steps=100_000)
    chat.turn("hello", [done("Hi.")])
    assert limits[0] == 3 and limits[1] == limits[2] and limits[2] > 3
