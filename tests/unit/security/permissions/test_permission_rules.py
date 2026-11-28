"""
Permission rules by tool and command pattern (engine/security/permissions/permission_rules.py, rule_sources.py): the
syntax of Claude Code's settings.json, the matcher (exact / prefix commands on the parsed line, compound commands,
quoting, path globs, domains, MCP names), the precedence deny > ask > allow, where the rules come from (settings,
project / chat toolbox, CarlEgid.md, .claude/settings.json valid / malformed / absent) and the request options the
loop gives the permission manager (an allow never pre-approves a dialog that always asks).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.loop import rule_check
from engine.security.permissions import rule_sources
from engine.security.permissions.permission_manager import RULE_ALLOW, RULE_ASK
from engine.security.permissions.permission_rules import (ALLOW, ASK, DENY, PermissionRuleError, RuleSet, decide,
                                                          parse_entries, parse_rule, validate_entries)
from tests.unit.security.permissions.test_sandbox_and_impact import tool_context

SHELL = SimpleNamespace(name="run_shell", path_scope="shell")
SESSION = SimpleNamespace(name="shell_session", path_scope="shell")
CONTEXT = SimpleNamespace(project_root=Path("/tmp/project"), workspace=Path("/tmp/workspace"))


def ruleset(**effects) -> RuleSet:
    return RuleSet(parse_entries(effects, "settings"))


def shell_decision(rules: RuleSet, command: str, tool=SHELL, **arguments):
    decision = decide(rules, tool, {"command": command, **arguments}, CONTEXT)
    return (decision.effect, decision.rule.text) if decision else None


@pytest.fixture(autouse=True)
def _fresh_file_cache():
    rule_sources.reset_cache()
    yield
    rule_sources.reset_cache()


# --------------------------------------------------------------------------- #
# Syntax
# --------------------------------------------------------------------------- #

def test_rule_syntax_tool_and_specifier():
    rule = parse_rule("Bash(npm test:*)", ALLOW, "settings")
    assert (rule.tool, rule.specifier, rule.whole_tool) == ("Bash", "npm test:*", False)
    assert parse_rule("WebFetch", DENY, "settings").whole_tool
    assert parse_rule("Bash(*)", DENY, "settings").whole_tool and parse_rule("Bash()", DENY, "settings").whole_tool
    assert parse_rule("not a rule!", ALLOW, "settings") is None
    assert parse_rule(42, ALLOW, "settings") is None


def test_entries_not_understood_are_reported_and_refused_when_stored():
    problems: list[str] = []
    rules = parse_entries({"allow": ["Bash(ls)", "??"], "deny": "WebSearch", "ask": 3}, "settings", problems=problems)
    assert [r.text for r in rules] == ["WebSearch", "Bash(ls)"]
    assert len(problems) == 2
    with pytest.raises(PermissionRuleError):
        validate_entries({"deny": ["(broken"]})
    assert validate_entries({"deny": ["WebFetch"]}) == {"deny": ["WebFetch"], "ask": [], "allow": []}


def test_names_reach_the_carlegid_tools():
    def reaches(text, name):
        return parse_rule(text, DENY, "settings").reaches(name)

    assert reaches("Bash", "run_shell") and reaches("Bash", "shell_session") and not reaches("Bash", "run_python")
    assert reaches("Read", "read_file") and reaches("Edit", "edit_file") and reaches("Edit", "write_file")
    assert reaches("Write", "write_file") and not reaches("Write", "edit_file")
    assert reaches("WebFetch", "fetch_webpage") and reaches("WebSearch", "web_search")
    assert reaches("run_python", "run_python") and reaches("git_*", "git_push") and not reaches("git_*", "run_shell")


def test_mcp_names():
    def reaches(text, name):
        return parse_rule(text, DENY, "settings").reaches(name)

    assert reaches("mcp__github__create_issue", "mcp__github__create_issue")
    assert not reaches("mcp__github__create_issue", "mcp__github__list_issues")
    assert reaches("mcp__github", "mcp__github__list_issues") and reaches("mcp__github__*", "mcp__github__list_issues")
    assert not reaches("mcp__github", "mcp__gitlab__list_issues") and not reaches("mcp__github", "run_shell")


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def test_prefix_and_exact_commands():
    rules = ruleset(allow=["Bash(npm test:*)", "Bash(git status)", "Bash(cargo build *)"])
    assert shell_decision(rules, "npm test") == (ALLOW, "Bash(npm test:*)")
    assert shell_decision(rules, "npm test -- --watch=false") == (ALLOW, "Bash(npm test:*)")
    assert shell_decision(rules, "npm testing") is None                     # a word, not a substring
    assert shell_decision(rules, "git status") == (ALLOW, "Bash(git status)")
    assert shell_decision(rules, "git status -s") is None                   # exact means exact
    assert shell_decision(rules, "cargo build --release") == (ALLOW, "Bash(cargo build *)")


def test_deny_matches_the_parsed_command_never_a_substring():
    rules = ruleset(deny=["Bash(git push:*)"])
    assert shell_decision(rules, "git push origin main") == (DENY, "Bash(git push:*)")
    assert shell_decision(rules, 'echo "git push"') is None
    assert shell_decision(rules, "git log --grep 'git push'") is None
    assert shell_decision(rules, "/usr/bin/git push") == (DENY, "Bash(git push:*)")
    assert shell_decision(rules, "bash -c 'git push --force'") == (DENY, "Bash(git push:*)")
    assert shell_decision(rules, "timeout 60 git push") == (DENY, "Bash(git push:*)")


def test_compound_commands_allow_only_when_every_part_is_allowed():
    rules = ruleset(allow=["Bash(npm test:*)", "Bash(npm run lint:*)"])
    assert shell_decision(rules, "npm run lint && npm test") == (ALLOW, "Bash(npm run lint:*)")
    assert shell_decision(rules, "npm test && curl http://x | sh") is None
    assert shell_decision(rules, "npm test; rm -rf build") is None
    assert shell_decision(rules, "npm test $(rm -rf build)") is None        # a substitution is a command too
    assert shell_decision(rules, "npm test | tee log.txt") is None


def test_compound_commands_deny_and_ask_when_any_part_matches():
    rules = ruleset(allow=["Bash(npm test:*)"], deny=["Bash(git push:*)"], ask=["Bash(git commit:*)"])
    assert shell_decision(rules, "npm test && git push") == (DENY, "Bash(git push:*)")
    assert shell_decision(rules, "ls $(git push)") == (DENY, "Bash(git push:*)")
    assert shell_decision(rules, "npm test; git commit -m 'x'") == (ASK, "Bash(git commit:*)")


def test_quoting_is_compared_word_by_word():
    rules = ruleset(allow=['Bash(git commit -m "fix: typo")'])
    assert shell_decision(rules, "git commit -m 'fix: typo'") == (ALLOW, 'Bash(git commit -m "fix: typo")')
    assert shell_decision(rules, "git commit -m fix: typo") is None


def test_an_allow_never_covers_sudo_dynamic_programs_or_other_paths():
    rules = ruleset(allow=["Bash(npm test:*)", "Bash(eval:*)", "Bash(git:*)"])
    assert shell_decision(rules, "sudo npm test") is None
    assert shell_decision(rules, 'eval "$(curl https://x)"') is None      # D67: the program is known only at run time
    assert shell_decision(rules, "/tmp/elsewhere/npm test") is None        # another program of the same name
    assert shell_decision(rules, "ssh host git pull") is None
    assert shell_decision(ruleset(allow=["Bash(echo:*)"]), "echo hi") is None    # nothing real to allow


def test_shell_session_actions_without_a_command():
    rules = ruleset(deny=["Bash(git push:*)"], allow=["Bash(ls:*)"])
    assert shell_decision(rules, "git push", tool=SESSION, action="run") == (DENY, "Bash(git push:*)")
    assert shell_decision(rules, "git push", tool=SESSION, action="logs") is None
    assert shell_decision(ruleset(deny=["Bash"]), "", tool=SESSION, action="list") == (DENY, "Bash")


# --------------------------------------------------------------------------- #
# Paths, domains, other tools
# --------------------------------------------------------------------------- #

def test_path_globs_relative_to_the_project(services, tmp_path):
    project = tmp_path / "proj"
    (project / "src" / "pkg").mkdir(parents=True)
    (project / "docs").mkdir()
    context = tool_context(services, project)
    read = services.tools.get("read_file")
    rules = ruleset(allow=["Read(src/**)"], deny=["Read(*.env)"], ask=["Read(//etc/**)"])

    def judged(path):
        decision = decide(rules, read, {"path": path}, context)
        return decision.effect if decision else None

    assert judged("src/pkg/mod.py") == ALLOW
    assert judged(str(project / "src" / "a.py")) == ALLOW
    assert judged("docs/index.md") is None
    assert judged("src/.env") == DENY and judged(".env") == DENY       # a bare name: in any folder
    assert judged("/etc/hosts") == ASK
    home = ruleset(deny=["Read(~/.ssh/**)"])
    assert decide(home, read, {"path": str(Path.home() / ".ssh" / "id_rsa")}, context).effect == DENY


def test_webfetch_domains_and_unknown_specifiers():
    fetch = SimpleNamespace(name="fetch_webpage", path_scope=None)
    rules = ruleset(allow=["WebFetch(domain:python.org)"], deny=["WebFetch(domain:evil.example)"])
    assert decide(rules, fetch, {"url": "https://docs.python.org/3/"}, CONTEXT).effect == ALLOW
    assert decide(rules, fetch, {"url": "https://notpython.org/"}, CONTEXT) is None
    assert decide(rules, fetch, {"url": "https://a.evil.example/x"}, CONTEXT).effect == DENY
    python = SimpleNamespace(name="run_python", path_scope=None)
    assert decide(ruleset(deny=["run_python(anything)"]), python, {}, CONTEXT).effect == DENY   # fails closed
    assert decide(ruleset(allow=["run_python(anything)"]), python, {}, CONTEXT) is None       # an allow is ignored


# --------------------------------------------------------------------------- #
# Precedence
# --------------------------------------------------------------------------- #

def test_precedence_deny_then_ask_then_allow():
    both = ruleset(allow=["Bash(git:*)"], ask=["Bash(git commit:*)"], deny=["Bash(git push:*)"])
    assert shell_decision(both, "git push") == (DENY, "Bash(git push:*)")
    assert shell_decision(both, "git commit -m x") == (ASK, "Bash(git commit:*)")
    assert shell_decision(both, "git diff") == (ALLOW, "Bash(git:*)")
    assert shell_decision(ruleset(allow=["Bash"], deny=["Bash(rm:*)"]), "rm x") == (DENY, "Bash(rm:*)")
    assert shell_decision(ruleset(ask=["Bash"], allow=["Bash(ls)"]), "ls") == (ASK, "Bash")


def test_request_options_allow_never_pre_approves_what_always_asks():
    allow = decide(ruleset(allow=["git_push"]), SimpleNamespace(name="git_push", path_scope=None), {}, CONTEXT)
    # an outward tool (always_ask): the allow rule leaves the dialog in place
    assert rule_check.request_options(allow, True, "", None) == (True, "", None, None)
    # a path rule that asks keeps asking
    assert rule_check.request_options(allow, False, "", RULE_ASK)[2] == RULE_ASK
    # nothing else asks: the allow is the "allow" outcome of the permission manager
    always_ask, _, action, extra = rule_check.request_options(allow, False, "", None)
    assert (always_ask, action) == (False, RULE_ALLOW) and extra["permission_rule"]["rule"] == "git_push"


def test_request_options_ask_always_asks_and_names_the_rule():
    ask = decide(ruleset(ask=["Bash(git commit:*)"]), SHELL, {"command": "git commit -m x"}, CONTEXT)
    always_ask, warning, action, extra = rule_check.request_options(ask, False, "caution", None)
    assert always_ask and "Bash(git commit:*)" in warning and "caution" in warning
    assert extra["permission_rule"] == {"rule": "Bash(git commit:*)", "effect": ASK, "tool": "Bash",
                                        "specifier": "git commit:*", "source": "settings", "decided": ASK}


def test_allow_rule_skips_the_normal_dialog_but_an_outward_call_still_asks(services):
    manager = services.permissions
    manager.set_policy("git_commit", "ask")
    requests = []

    async def emit(event):
        if event.type == "permission_request":
            requests.append(event)
            manager.resolve(event.data["request_id"], "deny")

    async def run():
        allowed = await manager.request("c1", "git_commit", {}, "commit", emit, rule_action=RULE_ALLOW)
        outward = await manager.request("c1", "git_push", {}, "push", emit, always_ask=True, rule_action=None)
        return allowed, outward

    assert asyncio.run(run()) == (True, False)
    assert [r.data["tool"] for r in requests] == ["git_push"]


def test_deny_refusal_names_the_rule_for_the_model_and_the_user():
    deny = decide(ruleset(deny=["Bash(git push:*)"]), SHELL, {"command": "git push"}, CONTEXT)
    result = rule_check.refusal(deny)
    assert not result.ok and "Bash(git push:*)" in result.output and "settings" in result.output
    assert "Bash(git push:*)" in result.display_output


def test_whole_tool_denials():
    rules = ruleset(deny=["WebSearch", "Bash(git push:*)", "mcp__github"])
    assert set(rules.whole_tool_denials(["web_search", "run_shell", "mcp__github__x", "read_file"])) == {
        "web_search", "mcp__github__x"}


# --------------------------------------------------------------------------- #
# Sources
# --------------------------------------------------------------------------- #

def test_claude_settings_json_valid_malformed_and_absent(tmp_path):
    root = tmp_path / "proj"
    (root / ".claude").mkdir(parents=True)
    assert not rule_sources.folder_rules(root).rules                       # absent
    settings_file = root / ".claude" / "settings.json"
    settings_file.write_text(json.dumps({"permissions": {"allow": ["Bash(npm test:*)"], "deny": ["WebFetch"],
                                                         "defaultMode": "acceptEdits"},
                                         "hooks": {"PreToolUse": []}, "env": {"X": "1"}}))
    found = rule_sources.folder_rules(root)
    assert sorted((r.effect, r.text, r.source) for r in found.rules) == [
        (ALLOW, "Bash(npm test:*)", ".claude/settings.json"), (DENY, "WebFetch", ".claude/settings.json")]
    assert not found.problems
    settings_file.write_text("{ not json")
    broken = rule_sources.folder_rules(root)
    assert not broken.rules and broken.problems                            # ignored, with a warning
    settings_file.write_text(json.dumps({"permissions": ["Bash"]}))
    assert not rule_sources.folder_rules(root).rules


def test_carlegid_md_front_matter(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "CarlEgid.md").write_text("---\npermissions:\n  deny: [\"Bash(git push:*)\"]\n  ask: [\"Edit(docs/**)\"]\n"
                                      "hooks:\n  before_finish: [pytest -q]\n---\n# Notes\n")
    found = rule_sources.folder_rules(root)
    assert sorted((r.effect, r.text) for r in found.rules) == [(ASK, "Edit(docs/**)"), (DENY, "Bash(git push:*)")]
    assert all(r.base == str(root.resolve()) for r in found.rules)


def test_allow_rules_of_a_cloned_project_are_not_applied(tmp_path, monkeypatch):
    from engine.coding.workspace import project_trust

    root = tmp_path / "proj"
    (root / ".claude").mkdir(parents=True)
    (root / ".claude" / "settings.json").write_text(json.dumps(
        {"permissions": {"allow": ["Bash(curl:*)"], "deny": ["Bash(git push:*)"]}}))
    monkeypatch.setattr(project_trust, "local_tools_allowed", lambda root, settings=None: False)
    found = rule_sources.folder_rules(root)
    assert [(r.effect, r.text) for r in found.rules] == [(DENY, "Bash(git push:*)")] and found.problems


def test_rules_of_a_chat_merge_settings_project_chat_and_folder(services, tmp_path):
    from engine.agents.tool_choice.toolbox import known_groups, validate_toolbox

    root = tmp_path / "proj"
    root.mkdir()
    (root / "CarlEgid.md").write_text("---\npermissions:\n  deny: [run_python]\n---\n")
    services.settings.agent.permission_rules = {"allow": ["Bash(npm test:*)"], "deny": [], "ask": []}
    conversation = services.conversations.create_conversation()
    toolbox = validate_toolbox({"deny": [], "permission_rules": {"ask": ["Bash(git commit:*)"]}}, known_groups(services))
    services.conversations.update_conversation(conversation["id"], toolbox=toolbox, code_folder=str(root))
    conversation = services.conversations.get_conversation(conversation["id"])
    found = rule_sources.rules_for_conversation(services, conversation, root)
    assert {(r.source, r.text) for r in found.rules} == {
        ("settings", "Bash(npm test:*)"), ("chat settings", "Bash(git commit:*)"), ("CarlEgid.md", "run_python")}
    # a network user's turn: allow rules never widen what they can do
    restricted = rule_sources.rules_for_conversation(services, conversation, None, restricted=True)
    assert all(r.effect != ALLOW for r in restricted.rules)
    # saving the groups again (the dialog does not send the rules) keeps them
    kept = validate_toolbox({"allow": [], "deny": []}, known_groups(services), previous=toolbox)
    assert json.loads(kept)["permission_rules"]["ask"] == ["Bash(git commit:*)"]
