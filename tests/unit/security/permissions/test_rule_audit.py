"""
S2: every automatic decision in the audit log with what made it (engine/agents/loop/rule_check.audit_label,
PermissionManager.request report["by"], audit_log.decided_by): a deny / allow / ask rule named with its source, an SDK
script's callback told apart from the user, the grants named; through the real ChatRunner the rows carry it.
"""

from __future__ import annotations

import pytest

from engine.agents.loop.rule_check import audit_label
from engine.security.permissions import rule_sources
from engine.security.permissions.permission_manager import ALLOW_ONCE, PermissionManager
from engine.security.permissions.permission_rules import ALLOW, ASK, DENY, Rule, RuleDecision


@pytest.fixture(autouse=True)
def _fresh_file_cache():
    rule_sources.reset_cache()
    yield
    rule_sources.reset_cache()


def _decision(effect: str, text: str = "Bash(npm test:*)", source: str = "this request") -> RuleDecision:
    return RuleDecision(effect, Rule(text, effect, "Bash", "npm test:*", source))


def test_the_label_names_the_rule_its_source_and_who_answered():
    assert audit_label(_decision(DENY, "Bash(rm:*)")) == "deny rule Bash(rm:*) (this request)"
    assert audit_label(_decision(ALLOW), "rule") == "allow rule Bash(npm test:*) (this request)"
    assert audit_label(_decision(ASK), "script") == "ask rule Bash(npm test:*) (this request) -> script callback"
    assert audit_label(_decision(ASK), "user") == "ask rule Bash(npm test:*) (this request) -> user"
    assert audit_label(None, "rule", path_action="allow") == "path rule"
    assert audit_label(None, "rule", edit_mode=True) == "accept_edits mode"
    assert audit_label(None, "chat_grant") == "chat grant" and audit_label(None, "script") == "script callback"
    assert audit_label(None, "") is None and audit_label(_decision(ALLOW), "user") == "user"   # the allow did not apply


@pytest.mark.asyncio
async def test_the_manager_reports_who_settled_the_request():
    manager = PermissionManager({"run_shell": "ask"})
    by_rule: dict = {}
    assert await manager.request("chat", "run_shell", {"command": "npm test"}, "", None, rule_action="allow",
                                 report=by_rule) is True
    assert by_rule["by"] == "rule"

    async def script_answers(event):
        if event.type == "permission_request":
            manager.resolve(event.data["request_id"], ALLOW_ONCE, by="script")

    async def user_answers(event):
        if event.type == "permission_request":
            manager.resolve(event.data["request_id"], ALLOW_ONCE)

    by_script: dict = {}
    assert await manager.request("chat", "run_shell", {"command": "ls"}, "ls", script_answers, report=by_script)
    assert by_script["by"] == "script" and by_script["answered"]
    by_user: dict = {}
    assert await manager.request("chat", "run_shell", {"command": "pwd"}, "pwd", user_answers, report=by_user)
    assert by_user["by"] == "user"


def test_the_audit_rows_of_a_turn_say_which_rule_decided(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call
    from tests.unit.security.permissions.test_permission_rules_turns import Chat

    services.settings.agent.permission_rules = {"deny": ["Bash(git push:*)"], "allow": ["Bash(npm test:*)"],
                                                "ask": ["Bash(ls:*)"]}
    services.permissions.set_policy("run_shell", "ask")
    chat = Chat(services, tmp_path, tools=("run_shell", "read_file"), decision="allow_once")
    chat.turn("work", [call("run_shell", command="git push origin main"), call("run_shell", command="npm test"),
                       call("run_shell", command="ls"), {"message": {"content": "Done."}, "done": True}])
    rows = {row["arguments"]: row for row in services.audit.list(None, tool="run_shell")}
    decided = {next(text for text in ("git push", "npm test", '"ls"') if text in arguments): row["decided_by"]
               for arguments, row in rows.items()}
    assert decided["git push"] == "deny rule Bash(git push:*) (settings)"
    assert decided["npm test"] == "allow rule Bash(npm test:*) (settings)"
    assert decided['"ls"'] == "ask rule Bash(ls:*) (settings) -> user"
    assert [r["tool"] for r in chat.requests] == ["run_shell"]          # only the ask rule showed a dialog
