"""
The action-risk classifier in the permission guardian (agent.action_risk, engine/agents/loop/risk_check.py), through
the real ChatRunner over several turns:
  - off (the default): the guardian at level auto, its dialogs, its approvals and the audit rows exactly as before;
  - on: an in-project edit is approved by the rule and logged with it; administrator rights are refused without a
    dialog, the model told the rule, the audit row denied with the verdict; a token in an edit's content and a write
    outside the project get the dialog with the verdict in the audit row; a second turn of the same chat still works
    (the reviewer of the undecided requests: tests/unit/agents/loop/test_risk_check.py);
  - the reviewer never expands a grant: an approval is for its call only, nothing is remembered for the chat.
"""

from __future__ import annotations

import json

from engine.security.permissions import rule_sources
from tests.unit.security.permissions.test_guardian import Chat, done


def setup_function():
    rule_sources.reset_cache()


def teardown_function():
    rule_sources.reset_cache()


def audit(services, tool):
    return {json.loads(row["arguments"]).get("command") or json.loads(row["arguments"]).get("path"): row
            for row in services.audit.list(None, tool=tool)}


def statuses(chat):
    return [event.get("text", "") for event in chat.events if event["type"] == "status"]


def test_off_leaves_the_auto_guardian_its_dialogs_and_the_audit_as_before(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    assert services.settings.agent.action_risk is False and services.settings.agent.action_risk_reviewer == ""
    chat = Chat(services, tmp_path, "auto", tools=("write_file", "run_shell"), decision="deny")
    target = chat.project / "auto.txt"
    chat.turn("a note", [call("write_file", path=str(target), content="x"),
                         call("run_shell", command="sudo whoami"), done()])
    assert target.read_text() == "x" and [r["tool"] for r in chat.requests] == ["run_shell"]
    rows = audit(services, "run_shell")
    assert rows["sudo whoami"]["decided_by"] == "user" and rows["sudo whoami"]["outcome"] == "denied"
    assert audit(services, "write_file")[str(target)]["decided_by"] == "permission guardian"
    assert all("action risk" not in (row["decided_by"] or "") for row in services.audit.list(None))
    assert all("guardian" not in fields or callable(fields["guardian"]) for fields in chat.kwargs)


def test_on_allows_by_rule_refuses_sudo_and_asks_the_rest_with_every_verdict_logged(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    services.settings.agent.action_risk = True
    services.permissions.set_policy("run_shell", "ask")
    chat = Chat(services, tmp_path, "auto", tools=("write_file", "run_shell"), decision="deny")
    target, secret = chat.project / "notes.md", chat.project / "config.py"
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    chat.turn("work", [call("write_file", path=str(target), content="ok"),
                       call("run_shell", command="sudo apt install nginx"),
                       call("write_file", path=str(secret), content=f"TOKEN = '{token}'\n"), done()])
    assert target.read_text() == "ok" and not secret.exists()
    assert [r["tool"] for r in chat.requests] == ["write_file"]                    # only the token asked
    assert any("permission guardian approved write_file" in text for text in statuses(chat))
    refused = next(r for r in chat.results if r["name"] == "run_shell")
    assert not refused["ok"] and "Refused by the action-risk check (privilege.escalation)" in refused["output"]
    assert "REFUSED by CarlEgid's action-risk check (rule privilege.escalation" in json.dumps(chat.fake.calls)
    shell, files = audit(services, "run_shell"), audit(services, "write_file")
    assert files[str(target)]["decided_by"].startswith("permission guardian; action risk allow (reversible.in_project")
    assert shell["sudo apt install nginx"]["outcome"] == "denied"
    assert shell["sudo apt install nginx"]["decided_by"].startswith(
        "action-risk check; action risk refuse (privilege.escalation")
    assert files[str(secret)]["decided_by"].startswith("user; action risk ask (credentials.secret")
    assert token not in json.dumps(services.audit.list(None))                      # the log masks it as before
    # The next turn of the same chat: an in-project edit still approved, a write outside the project asked
    outside = tmp_path / "outside.txt"
    chat.turn("more", [call("write_file", path=str(chat.project / "b.md"), content="b"),
                       call("write_file", path=str(outside), content="o"), done()])
    assert [r["tool"] for r in chat.requests] == ["write_file", "write_file"] and not outside.exists()
    files = audit(services, "write_file")
    assert files[str(chat.project / "b.md")]["decided_by"].startswith("permission guardian; action risk allow")
    assert files[str(outside)]["decided_by"].startswith("user; action risk ask (scope.outside_project")


def test_an_approval_is_for_its_call_only_and_never_a_grant(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    services.settings.agent.action_risk = True
    chat = Chat(services, tmp_path, "auto", tools=("write_file",), decision="deny")
    permissions = services.permissions
    chat.turn("notes", [call("write_file", path=str(chat.project / "a.txt"), content="a"),
                        call("write_file", path=str(chat.project / "b.txt"), content="b"), done()])
    conversation = chat.conversation["id"]
    assert permissions._chat_grants.get(conversation, set()) == set()
    assert permissions._scope_grants.get(conversation, set()) == set()
    assert not permissions.has_full_access(conversation)
    labels = [row["decided_by"] for row in services.audit.list(None, tool="write_file")]
    assert len(labels) == 2 and all("action risk allow (reversible.in_project" in label for label in labels)
    # Outside the project the same tool still asks: nothing was widened by the two approvals
    chat.turn("out", [call("write_file", path=str(tmp_path / "outside.txt"), content="o"), done()])
    assert [r["tool"] for r in chat.requests] == ["write_file"] and not (tmp_path / "outside.txt").exists()
