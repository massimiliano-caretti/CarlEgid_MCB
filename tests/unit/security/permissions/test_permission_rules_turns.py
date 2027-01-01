"""
Permission rules by tool and command through the real ChatRunner (multi-turn, scripted model): a deny rule refuses
without a dialog and names itself to the model and the user, a whole-tool deny takes the tool out of the turn, the
next turn of the chat still works; an allow rule never skips the destructive confirmation; an ask rule asks even
with full access and the dialog names it.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.security.permissions import rule_sources


@pytest.fixture(autouse=True)
def _fresh_file_cache():
    rule_sources.reset_cache()
    yield
    rule_sources.reset_cache()


class Chat:
    """A chat with its scripted model; the dialogs are answered `decision` and recorded."""

    def __init__(self, services, tmp_path, tools=("run_shell", "read_file"), decision="deny"):
        from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

        self.services, self.model, self.decision = services, MODEL, decision
        self.project = make_project(tmp_path)
        self.runner, self.fake, _ = runner_with_small_model(services, self.project)
        self.offered: list[list[str]] = []
        stream = self.fake.chat_stream

        def recording(model, messages, tools=None, **kwargs):
            self.offered.append([(t.get("function") or t).get("name", "") for t in (tools or [])])
            return stream(model, messages, tools=tools, **kwargs)
        self.fake.chat_stream = services.ollama.chat_stream = recording

        async def select(*args, **kwargs):
            return [services.tools.get(name) for name in tools if services.tools.get(name) is not None]
        services.tool_selector.select = select
        self.conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(self.conversation["id"], code_folder=str(self.project))
        self.requests: list[dict] = []
        self.results: list[dict] = []

    async def _drain(self, stream):
        async for sse in stream:
            event = json.loads(sse[6:])
            if event["type"] == "permission_request":
                self.requests.append(event)
                self.services.permissions.resolve(event["request_id"], self.decision)
            elif event["type"] == "tool_result":
                self.results.append(event)

    def turn(self, message, script, full_access=False):
        from engine.agents.chat.runner import ChatTurnRequest

        self.fake.scripts = list(script)
        asyncio.run(self._drain(self.runner.stream_turn(ChatTurnRequest(
            conversation_id=self.conversation["id"], message=message, model=self.model, language="en",
            verification="light", full_access=full_access))))

    def tool_messages(self):
        return [m for m in self.fake.calls[-1] if m.get("role") == "tool"]


def test_deny_rule_refuses_names_the_rule_and_the_next_turn_works(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    services.settings.agent.permission_rules = {"deny": ["Bash(git push:*)", "WebSearch"], "allow": [], "ask": []}
    services.permissions.set_policy("run_shell", "auto")
    chat = Chat(services, tmp_path, tools=("run_shell", "read_file", "web_search"))
    chat.turn("push my work", [call("run_shell", command="git push origin main"),
                               {"message": {"content": "The push is not allowed here."}, "done": True}],
              full_access=True)
    assert chat.requests == []                                         # refused without asking
    refused = str(chat.tool_messages()[-1]["content"])
    assert "REFUSED by the user's permission rule Bash(git push:*)" in refused and "settings" in refused
    assert "Bash(git push:*)" in chat.results[-1]["output"] and not chat.results[-1]["ok"]
    assert chat.offered and all("web_search" not in names and "run_shell" in names for names in chat.offered)
    # The next turn of the same chat: an ordinary command runs as before, the denied tool is still out
    chat.turn("now say ok", [call("run_shell", command="echo ok"),
                             {"message": {"content": "Done."}, "done": True}])
    assert chat.requests == [] and chat.results[-1]["ok"] and "ok" in chat.results[-1]["output"]
    assert all("web_search" not in names for names in chat.offered)


def test_allow_rule_never_skips_the_destructive_confirmation(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "thesis.tex").write_text("years of work")
    services.settings.agent.permission_rules = {"allow": ["Bash(rm:*)"], "deny": [], "ask": []}
    chat = Chat(services, tmp_path)
    chat.turn("clean up", [call("run_shell", command=f"rm -rf {precious}"),
                           {"message": {"content": "Not deleted."}, "done": True}], full_access=True)
    assert any("destructive" in request for request in chat.requests)
    assert (precious / "thesis.tex").exists()


def test_ask_rule_asks_even_with_full_access_and_names_the_rule(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    services.settings.agent.permission_rules = {"ask": ["Bash(ls:*)"], "allow": [], "deny": []}
    services.permissions.set_policy("run_shell", "auto")
    chat = Chat(services, tmp_path, decision="allow_always")
    chat.turn("list the files", [call("run_shell", command="ls -la"),
                                 {"message": {"content": "Listed."}, "done": True}], full_access=True)
    assert len(chat.requests) == 1
    request = chat.requests[0]
    assert request["permission_rule"]["rule"] == "Bash(ls:*)" and request["permission_rule"]["decided"] == "ask"
    assert "Bash(ls:*)" in request["warning"]
    # "always allow" is not remembered for an ask rule: the next turn asks again
    chat.turn("again", [call("run_shell", command="ls"), {"message": {"content": "Listed."}, "done": True}],
              full_access=True)
    assert len(chat.requests) == 2


def test_effective_rules_route(isolated_settings, tmp_path):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    root = tmp_path / "proj"
    (root / ".claude").mkdir(parents=True)
    (root / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"deny": ["Bash(git push:*)"]}}))
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:     # the owner, from this computer
        services = client.app.state.services
        services.settings.agent.permission_rules = {"allow": ["Read(src/**)"], "deny": [], "ask": []}
        conversation = services.conversations.create_conversation()
        services.conversations.update_conversation(conversation["id"], code_folder=str(root))
        answer = client.get("/api/permission-rules/effective", params={"conversation_id": conversation["id"]})
        assert answer.status_code == 200, answer.text
        data = answer.json()
        assert data["precedence"] == ["deny", "ask", "allow"] and data["problems"] == []
        rules = {(r["rule"], r["source"]) for r in data["rules"]}
        assert rules == {("Read(src/**)", "settings"), ("Bash(git push:*)", ".claude/settings.json")}
        bash = next(r for r in data["rules"] if r["tool"] == "Bash")
        assert set(bash["tools"]) == {"run_shell", "shell_session"}
        missing = client.get("/api/permission-rules/effective", params={"conversation_id": "0" * 32})
        assert missing.status_code == 404
