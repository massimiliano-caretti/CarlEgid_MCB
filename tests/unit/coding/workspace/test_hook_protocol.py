"""
The hook protocol shared with Claude Code (engine/coding/workspace/hook_protocol.py, claude_hooks.py): the JSON a hook
reads on stdin, every kind of JSON decision it may print, the exit codes (2 blocks; other codes block a CarlEgid hook
but are a non-blocking error of a Claude Code hook), several hooks merged, and the .claude/settings.json "hooks"
block with its matchers mapped to CarlEgid's tool names.
"""

from __future__ import annotations

import asyncio
import json

from engine.coding.workspace.hook_protocol import decision_of, event_name, json_output, merged, payload
from tests.unit.coding.workspace.test_agent_web_hooks import make_context


# --------------------------------------------------------------------------- #
# Decisions
# --------------------------------------------------------------------------- #

def test_every_kind_of_json_decision_is_read():
    block = decision_of(0, json.dumps({"decision": "block", "reason": "no writes on Friday"}), "", True)
    assert block.block == "no writes on Friday" and block.permission == "deny" and block.has_json
    approve = decision_of(0, json.dumps({"decision": "approve", "reason": "fine"}), "", True)
    assert approve.permission == "allow" and not approve.block
    stop = decision_of(0, json.dumps({"continue": False, "stopReason": "build is red"}), "", True)
    assert stop.stop == "build is red" and not stop.block
    specific = decision_of(0, "some log line\n" + json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "secrets folder",
        "additionalContext": "the folder holds keys", "updatedInput": {"path": "x"}}}), "", True)
    assert specific.block == "secrets folder" and specific.permission == "deny"          # the last line is the JSON
    assert specific.context == ["the folder holds keys"] and specific.updated_input == {"path": "x"}
    ask = decision_of(0, json.dumps({"hookSpecificOutput": {"permissionDecision": "ask"}}), "", False)
    assert ask.permission == "ask" and not ask.block
    allow = decision_of(0, json.dumps({"hookSpecificOutput": {"permissionDecision": "allow",
                                                              "additionalContext": "approved by policy"}}), "", False)
    assert allow.permission == "allow" and allow.context == ["approved by policy"]
    plain = decision_of(0, "formatted 3 files\n", "", True)
    assert not plain.has_json and not plain.block and plain.permission == ""
    assert json_output("{not json") is None and json_output("") is None


def test_exit_codes_follow_claude_code_and_keep_carlegid_hooks_as_before():
    two = decision_of(2, "", "rm is not allowed here\n", True)
    assert two.block == "rm is not allowed here"
    assert decision_of(2, "", "", False).block                   # exit code 2 blocks a CarlEgid hook too
    error = decision_of(1, "", "linter crashed", True)
    assert error.error == "linter crashed" and not error.block   # Claude Code: a non-blocking error
    legacy = decision_of(1, "", "linter crashed", False)
    assert not legacy.error and not legacy.block                 # CarlEgid: "failed", the caller decides (outcome.ok)
    assert decision_of(1, json.dumps({"decision": "approve"}), "", True).permission == ""   # JSON only with exit 0


def test_merged_decisions_block_first_and_ask_beats_allow():
    from engine.coding.workspace.hook_protocol import HookDecision

    both = merged([HookDecision(permission="allow", context=["a"]), HookDecision(permission="ask", context=["b"])])
    assert both.permission == "ask" and both.context == ["a", "b"]
    blocked = merged([HookDecision(permission="allow"), HookDecision(block="no", updated_input={"x": 1})])
    assert blocked.block == "no" and blocked.permission == "deny"
    first = merged([HookDecision(updated_input={"a": 1}), HookDecision(updated_input={"a": 2})])
    assert first.updated_input == {"a": 1} and first.permission == ""


def test_stdin_payload_names_the_event_as_claude_code():
    data = payload("before_tool", "c1", "/p", tool_name="run_shell", tool_input={"command": "ls"}, prompt=None)
    assert data["hook_event_name"] == "PreToolUse" and data["carlegid_event"] == "before_tool"
    assert data["session_id"] == "c1" and data["cwd"] == "/p" and "prompt" not in data
    assert [event_name(e) for e in ("after_tool", "prompt_submit", "turn_stop", "chat_start", "session_end",
                                    "subagent_stop", "pre_compact", "notification", "after_edit")] == [
        "PostToolUse", "UserPromptSubmit", "Stop", "SessionStart", "SessionEnd", "SubagentStop", "PreCompact",
        "Notification", "after_edit"]


def test_a_hook_reads_the_json_on_stdin_and_keeps_the_env(services, tmp_path):
    from engine.coding.workspace.project_hooks import Hook, run_hook

    context, _ = make_context(services, project_root=tmp_path)
    services.settings.agent.sandbox = "off"
    hook = Hook("before_tool", "cat > seen.json; echo \"$CARLEGID_TOOL_NAME\"", 10)
    outcome = asyncio.run(run_hook(services, context, hook, tmp_path, env={"CARLEGID_TOOL_NAME": "read_file"},
                                   data={"tool_name": "read_file", "tool_input": {"path": "a.txt"}}))
    seen = json.loads((tmp_path / "seen.json").read_text())
    assert seen["hook_event_name"] == "PreToolUse" and seen["tool_input"] == {"path": "a.txt"}
    assert seen["conversation_id"] == context.conversation_id and outcome.output.strip() == "read_file"
    denied = asyncio.run(run_hook(services, context, Hook("before_tool", "echo nope >&2; exit 2", 10,
                                                          claude_format=True), tmp_path))
    assert not denied.ok and denied.reason == "nope"
    erred = asyncio.run(run_hook(services, context, Hook("before_tool", "exit 7", 10, claude_format=True), tmp_path))
    assert erred.ok and erred.decision.error == "exit code 7"    # a Claude Code hook's error never blocks


# --------------------------------------------------------------------------- #
# .claude/settings.json
# --------------------------------------------------------------------------- #

def test_claude_settings_hooks_map_events_and_matchers(tmp_path):
    from engine.coding.workspace.claude_hooks import hooks_from_claude, read_settings_hooks, tool_patterns

    assert tool_patterns("Bash|Edit") == ["run_shell", "shell_session", "edit_file", "multi_edit", "replace_symbol",
                                          "apply_patch", "edit_notebook"]
    assert tool_patterns("Read") == ["read_file"] and tool_patterns("Grep|Glob") == ["search_code", "find_files"]
    assert tool_patterns("WebFetch|WebSearch") == ["fetch_webpage", "web_search"]
    assert tool_patterns("mcp__github__.*") == ["mcp__github__*"] and tool_patterns("*") == [] and tool_patterns("") == []
    assert tool_patterns("Bash(git status:*)") == ["run_shell", "shell_session"]
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps({"permissions": {}, "hooks": {
        "PreToolUse": [{"matcher": "Write", "hooks": [{"type": "command", "command": "./guard.sh", "timeout": 5},
                                                      {"type": "prompt", "prompt": "ignored"}]}],
        "Stop": [{"hooks": [{"type": "command", "command": "./check.sh"}]}],
        "UnknownEvent": [{"hooks": [{"type": "command", "command": "x"}]}]}}), encoding="utf-8")
    hooks = hooks_from_claude(read_settings_hooks(tmp_path))
    assert [(h.event, h.command, h.pattern, h.timeout_s, h.claude_format) for h in hooks] == [
        ("before_tool", "./guard.sh", "write_file", 5, True), ("turn_stop", "./check.sh", "", 120, True)]
    (tmp_path / ".claude" / "settings.json").write_text("{broken", encoding="utf-8")
    assert read_settings_hooks(tmp_path) == {}


def test_claude_hooks_join_the_project_hooks_and_can_be_switched_off(services, tmp_path):
    from engine.coding.workspace.project_hooks import load_hooks

    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"PostToolUse": [
        {"matcher": "Edit", "hooks": [{"type": "command", "command": "ruff format ."}]}]}}), encoding="utf-8")
    context, _ = make_context(services, project_root=tmp_path)
    hook_set = load_hooks(services, context)
    assert [(h.event, h.source) for h in hook_set.hooks] == [("after_tool", ".claude/settings.json")]
    assert hook_set.hooks[0].matches("edit_file") and not hook_set.hooks[0].matches("read_file")
    services.settings.agent.claude_hooks = False
    assert load_hooks(services, context) is None
