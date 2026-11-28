"""
Permission modes through the real ChatRunner (multi-turn, scripted model): a turn in "ask" shows the dialog for an
edit, the chat switched to accept_edits edits inside the project without a dialog in the next turn (and stays so in
the turn after, the mode remembered with the chat), while an edit outside the project, a delete and an ask rule still
ask; plan is the plan switch; a profile's rules and starting mode reach a new chat of its project.
"""

from __future__ import annotations

import pytest

from engine.security.permissions import rule_sources
from tests.unit.security.permissions.test_permission_rules_turns import Chat as RulesChat


@pytest.fixture(autouse=True)
def _fresh_file_cache():
    rule_sources.reset_cache()
    yield
    rule_sources.reset_cache()


class Chat(RulesChat):
    """The rules tests' chat, with the turn's permission mode."""

    def turn(self, message, script, permission_mode=None, **fields):
        import asyncio

        from engine.agents.chat.runner import ChatTurnRequest

        self.fake.scripts = list(script)
        asyncio.run(self._drain(self.runner.stream_turn(ChatTurnRequest(
            conversation_id=self.conversation["id"], message=message, model=self.model, language="en",
            verification="light", permission_mode=permission_mode, **fields))))

    def stored(self):
        return self.services.conversations.get_conversation(self.conversation["id"])


def done(text="Done."):
    return {"message": {"content": text}, "done": True}


def test_ask_then_accept_edits_edits_without_a_dialog_and_deletes_still_confirm(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    chat = Chat(services, tmp_path, tools=("write_file", "run_shell", "read_file"), decision="allow_once")
    services.permissions.set_policy("write_file", "ask")          # so that "ask" shows the dialog for an edit
    first = chat.project / "first.txt"
    chat.turn("write a note", [call("write_file", path=str(first), content="one"), done()], permission_mode="ask")
    assert [r["tool"] for r in chat.requests] == ["write_file"] and first.read_text() == "one"
    assert chat.stored()["permission_mode"] == "ask"

    # Switched to accept_edits: the edit inside the project runs without a dialog
    second = chat.project / "second.txt"
    chat.turn("another note", [call("write_file", path=str(second), content="two"), done()],
              permission_mode="accept_edits")
    assert len(chat.requests) == 1 and second.read_text() == "two"
    assert chat.stored()["permission_mode"] == "accept_edits" and services.permissions.accepts_edits(chat.conversation["id"])

    # The next turn of an older client (no permission_mode): the chat's mode holds; outside the project it asks
    outside = tmp_path / "outside.txt"
    third = chat.project / "third.txt"
    chat.decision = "deny"
    chat.turn("two more", [call("write_file", path=str(third), content="three"),
                           call("write_file", path=str(outside), content="nope"), done()])
    assert third.read_text() == "three" and not outside.exists()
    assert [r["tool"] for r in chat.requests] == ["write_file", "write_file"]

    # A delete in accept_edits: the destructive confirmation, as always (denied: nothing deleted)
    chat.turn("remove the notes", [call("run_shell", command=f"rm -rf {chat.project}/first.txt {chat.project}/second.txt"),
                                   done("Not deleted.")], permission_mode="accept_edits")
    assert "destructive" in chat.requests[-1]
    assert first.exists() and second.exists()


def test_accept_edits_creates_folders_and_copies_without_a_dialog_and_an_ask_rule_still_asks(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    services.settings.agent.permission_rules = {"ask": ["Bash(cp:*)"], "allow": [], "deny": []}
    chat = Chat(services, tmp_path, tools=("run_shell", "read_file"), decision="allow_once")
    chat.turn("make the folders", [call("run_shell", command="mkdir -p build/out && touch build/out/keep"), done()],
              permission_mode="accept_edits")
    assert chat.requests == [] and (chat.project / "build" / "out" / "keep").exists()
    chat.turn("copy it", [call("run_shell", command="cp calc.py build/calc.py"), done()], permission_mode="accept_edits")
    assert len(chat.requests) == 1 and chat.requests[0]["permission_rule"]["rule"] == "Bash(cp:*)"
    # Anything that is not a file creation (here the network) keeps the normal policy: the dialog
    chat.decision = "deny"
    chat.turn("fetch it", [call("run_shell", command="curl -s https://example.com -o build/page.html"), done()],
              permission_mode="accept_edits")
    assert len(chat.requests) == 2 and chat.requests[-1]["tool"] == "run_shell"
    assert not (chat.project / "build" / "page.html").exists()


def test_plan_is_the_plan_switch_and_full_is_never_remembered(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    chat = Chat(services, tmp_path, tools=("write_file", "read_file"))
    target = chat.project / "plan.txt"
    chat.turn("plan it", [call("write_file", path=str(target), content="x"), done("1. write plan.txt")],
              permission_mode="plan")
    assert not target.exists() and chat.stored()["plan_mode"]
    tool_results = [m for m in chat.fake.calls[-1] if m.get("role") == "tool"]
    assert tool_results and "plan" in str(tool_results[-1]["content"]).lower()
    chat.turn("go", [done()], permission_mode="full")
    stored = chat.stored()
    assert not stored["plan_mode"] and stored["permission_mode"] == "ask"
    assert services.permissions.has_full_access(chat.conversation["id"])
    chat.turn("again", [done()], permission_mode="ask")
    assert not services.permissions.has_full_access(chat.conversation["id"])


def test_a_network_users_turn_is_never_in_accept_edits(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    chat = Chat(services, tmp_path, tools=("write_file",), decision="deny")
    services.permissions.set_policy("write_file", "ask")
    chat.turn("a note", [call("write_file", path=str(chat.project / "n.txt"), content="x"), done()],
              permission_mode="accept_edits", restricted=True)
    assert not services.permissions.accepts_edits(chat.conversation["id"])
    assert chat.stored()["permission_mode"] == "ask"


def test_a_profile_layers_its_rules_and_starts_the_new_chats_of_its_project(services, tmp_path):
    from engine.security.permissions.permission_modes import with_profile
    from tests.unit.agents.chat.test_workflow_examples import call

    services.settings.agent.permission_profiles = {"tidy": {"mode": "accept_edits", "deny": ["Bash(git push:*)"]}}
    chat = Chat(services, tmp_path, tools=("write_file", "run_shell"), decision="allow_once")
    services.permissions.set_policy("write_file", "ask")
    services.permissions.set_policy("run_shell", "auto")
    project = services.projects.create(None, "Tidy")
    services.projects.update(project["id"], toolbox=with_profile(None, "tidy"), folder=str(chat.project))
    services.conversations.delete_conversation(chat.conversation["id"])
    from engine.agents.chat.runner import ChatTurnRequest
    import asyncio

    chat.fake.scripts = [call("write_file", path=str(chat.project / "p.txt"), content="p"),
                         call("run_shell", command="git push origin main"), done()]
    asyncio.run(chat._drain(chat.runner.stream_turn(ChatTurnRequest(
        conversation_id=None, project_id=project["id"], message="tidy up", model=chat.model, language="en",
        verification="light", permission_mode="ask"))))
    created = services.conversations.list_conversations(project_id=project["id"])[0]
    assert created["project_id"] == project["id"] and created["permission_mode"] == "accept_edits"
    assert chat.requests == [] and (chat.project / "p.txt").exists()          # the profile's accept_edits
    refused = chat.results[-1]
    assert not refused["ok"] and "Bash(git push:*)" in refused["output"] and "profile tidy" in refused["output"]
