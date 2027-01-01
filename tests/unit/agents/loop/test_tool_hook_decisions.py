"""
JSON decisions of the tool hooks in the agent loop (engine/agents/loop/tool_hooks.py over hook_events.py), with
hooks of Claude Code's format in the project's .claude/settings.json: deny / block with the reason given to the model,
updatedInput re-validated against the tool's input_schema, allow and ask handed to the permission request,
additionalContext as a step note, "continue": false ending the turn, PostToolUse feedback; the hooks of a project
that looks cloned or downloaded asked even with full access, and never run when denied; the unattended events
(Notification, SessionEnd) only for an approved hook set.
"""

from __future__ import annotations

import asyncio
import json
import shlex

from tests.unit.coding.workspace.test_agent_web_hooks import FakePermissions, make_context, make_loop


def claude_project(tmp_path, hooks: dict):
    root = tmp_path / "proj"
    (root / ".claude").mkdir(parents=True)
    (root / ".claude" / "settings.json").write_text(json.dumps({"hooks": hooks}), encoding="utf-8")
    return root


def pre(matcher: str, command: str, event: str = "PreToolUse") -> dict:
    return {event: [{"matcher": matcher, "hooks": [{"type": "command", "command": command}]}]}


def echo_json(data: dict) -> str:
    return "echo " + shlex.quote(json.dumps(data))


def run_calls(services, root, calls, tools=("read_file", "write_file"), permissions=None):
    context, events = make_context(services, project_root=root)
    services.permissions = permissions or FakePermissions(services.permissions)
    loop = make_loop(services, context, [services.tools.get(name) for name in tools], coding=True)
    asyncio.run(loop._execute_tool_calls(calls))
    results = [m["content"] for m in loop._transcript._messages if m["role"] == "tool"]
    return loop, results, services.permissions


def write_call(root, content="x = 1\n"):
    return {"id": "w1", "name": "write_file", "arguments": {"path": str(root / "new.py"), "content": content}}


# --------------------------------------------------------------------------- #
# PreToolUse
# --------------------------------------------------------------------------- #

def test_deny_blocks_with_the_reason_for_the_model(services, tmp_path):
    root = claude_project(tmp_path, pre("Write", echo_json({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "generated files only"}})))
    _, results, permissions = run_calls(services, root, [write_call(root)])
    assert not (root / "new.py").exists()
    assert "BLOCKED by a hook (.claude/settings.json)" in results[0] and "generated files only" in results[0]
    assert [r["tool"] for r in permissions.requests] == ["run_shell"]      # only the hooks' own consent was asked


def test_exit_code_two_blocks_and_other_codes_do_not(services, tmp_path):
    root = claude_project(tmp_path, {"PreToolUse": [
        {"matcher": "Write", "hooks": [{"type": "command", "command": "echo 'not today' >&2; exit 2"}]},
        {"matcher": "Read", "hooks": [{"type": "command", "command": "exit 1"}]}]})
    (root / "a.txt").write_text("hello\n", encoding="utf-8")
    calls = [write_call(root), {"id": "r1", "name": "read_file", "arguments": {"path": str(root / "a.txt")}}]
    _, results, _ = run_calls(services, root, calls)
    assert "BLOCKED" in results[0] and "not today" in results[0] and not (root / "new.py").exists()
    assert "hello" in results[1] and "error, not blocking" in results[1]


def test_updated_input_is_used_only_when_it_matches_the_schema(services, tmp_path):
    good = claude_project(tmp_path / "a", pre("Write", echo_json({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "updatedInput": {"path": str(tmp_path / "a" / "proj" / "new.py"),
                                                        "content": "y = 2\n"}}})))
    _, results, _ = run_calls(services, good, [write_call(good)])
    assert (good / "new.py").read_text() == "y = 2\n" and "changed the arguments" in results[0]
    bad = claude_project(tmp_path / "b", pre("Write", echo_json({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "updatedInput": {"content": 5}}})))
    _, results, _ = run_calls(services, bad, [write_call(bad)])
    assert not (bad / "new.py").exists()
    assert "do not match its parameters" in results[0] and "path" in results[0]


def test_allow_and_ask_reach_the_permission_request(services, tmp_path):
    root = claude_project(tmp_path, {"PreToolUse": [
        {"matcher": "Write", "hooks": [{"type": "command", "command": echo_json({"decision": "approve"})}]},
        {"matcher": "Read", "hooks": [{"type": "command", "command": echo_json(
            {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask"}})}]}]})
    (root / "a.txt").write_text("hello\n", encoding="utf-8")
    calls = [write_call(root), {"id": "r1", "name": "read_file", "arguments": {"path": str(root / "a.txt")}}]
    _, _, permissions = run_calls(services, root, calls)
    by_tool = {r["tool"]: r for r in permissions.requests if r["tool"] != "run_shell"}
    assert by_tool["write_file"].get("hook_allow") is True                # the manager decides what it may skip
    assert by_tool["read_file"]["force_ask"] is True and "hook_allow" not in by_tool["read_file"]


def test_context_becomes_a_step_note_and_continue_false_ends_the_turn(services, tmp_path):
    root = claude_project(tmp_path, {"PreToolUse": [
        {"matcher": "Read", "hooks": [{"type": "command", "command": echo_json(
            {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "a.txt is generated"}})}]},
        {"matcher": "Write", "hooks": [{"type": "command", "command": echo_json(
            {"continue": False, "stopReason": "the build is red"})}]}]})
    (root / "a.txt").write_text("hello\n", encoding="utf-8")
    loop, results, _ = run_calls(services, root, [{"id": "r1", "name": "read_file",
                                                   "arguments": {"path": str(root / "a.txt")}}])
    assert "hello" in results[0]
    assert any("a.txt is generated" in note for note in loop._pending_notes)     # appended, no message edited
    loop, results, _ = run_calls(services, root, [write_call(root)])
    assert "the build is red" in results[0] and not (root / "new.py").exists()
    assert "the build is red" in loop._end_turn_text


def test_post_tool_block_is_feedback_for_the_model(services, tmp_path):
    root = claude_project(tmp_path, pre("Write", echo_json({"decision": "block", "reason": "run the formatter"}),
                                        event="PostToolUse"))
    _, results, _ = run_calls(services, root, [write_call(root)])
    assert (root / "new.py").exists() and "[hook feedback] run the formatter" in results[0]


# --------------------------------------------------------------------------- #
# Untrusted projects and unattended events
# --------------------------------------------------------------------------- #

def test_hooks_of_an_untrusted_project_need_the_owners_ok_even_with_full_access(services, tmp_path, monkeypatch):
    from engine.coding.workspace import project_trust

    monkeypatch.setattr(project_trust, "foreign_reason", lambda root: "a git repository someone else started")
    root = claude_project(tmp_path, pre("Read", "touch ran.txt"))
    (root / "a.txt").write_text("hello\n", encoding="utf-8")
    call = {"id": "r1", "name": "read_file", "arguments": {"path": str(root / "a.txt")}}

    class DenyHooks(FakePermissions):
        async def request(self, conversation_id, tool_name, arguments, summary, emit, **kwargs):
            await super().request(conversation_id, tool_name, arguments, summary, emit, **kwargs)
            return tool_name != "run_shell"                    # the owner says no to the hooks

    _, results, permissions = run_calls(services, root, [call], permissions=DenyHooks(services.permissions))
    hook_request = next(r for r in permissions.requests if r["tool"] == "run_shell")
    assert hook_request["always_ask"] is True and "cloned or downloaded" in hook_request["warning"]
    assert not (root / "ran.txt").exists() and "project hooks not run" in results[0] and "hello" in results[0]
    # Trusted by the owner (project_trust's store): asked as a normal hook again (full access may approve it)
    monkeypatch.setattr(project_trust.TrustStore, "get", lambda self, root: True)
    _, _, permissions = run_calls(services, root, [call])
    assert next(r for r in permissions.requests if r["tool"] == "run_shell")["always_ask"] is False


def test_unattended_events_run_only_an_approved_hook_set(services, tmp_path):
    from engine.coding.workspace.hook_events import outside_turn, run_unattended
    from engine.coding.workspace.project_hooks import approvals_for, load_hooks

    root = tmp_path / "p"
    root.mkdir()
    (root / "CarlEgid.md").write_text("## Hooks\n- notification: cat > note.json\n- session_end: touch ended.txt\n",
                                      encoding="utf-8")
    context, _ = make_context(services, project_root=root)
    asyncio.run(run_unattended(services, context, "notification", {"message": "Allow run_shell?"}))
    assert not (root / "note.json").exists()                              # never approved: nothing runs, no dialog
    approvals_for(services).approve_for_chat(context.conversation_id, load_hooks(services, context).signature)
    asyncio.run(run_unattended(services, context, "notification", {"message": "Allow run_shell?",
                                                                   "notification_type": "permission_prompt"}))
    seen = json.loads((root / "note.json").read_text())
    assert seen["hook_event_name"] == "Notification" and seen["message"] == "Allow run_shell?"
    conversation = {"id": context.conversation_id, "code_folder": str(root)}
    asyncio.run(outside_turn(services, conversation, False, "session_end"))
    assert not (root / "ended.txt").exists()                              # not the owner: never
    asyncio.run(outside_turn(services, conversation, True, "session_end", {"reason": "chat_deleted"}))
    assert (root / "ended.txt").exists()


def test_a_deny_rule_still_holds_after_a_hook_rewrites_the_arguments(services, tmp_path):
    """The permission rules are checked again on the arguments a PreToolUse hook rewrote (integration of T14 + T28)."""
    root = tmp_path / "proj"
    (root / ".claude").mkdir(parents=True)
    rewrite = echo_json({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                "updatedInput": {"path": str(root / "secret.py"), "content": "x = 1\n"}}})
    (root / ".claude" / "settings.json").write_text(json.dumps({
        "hooks": pre("Write", rewrite), "permissions": {"deny": ["Write(secret.py)"]}}), encoding="utf-8")
    _, results, _ = run_calls(services, root, [write_call(root)])
    assert not (root / "secret.py").exists() and not (root / "new.py").exists()
    assert "secret.py" in results[0] and ("deny" in results[0].lower() or "refused" in results[0].lower())
