"""
The protocol between CarlEgid and a hook command, compatible with Claude Code's hooks (engine/coding/workspace/
project_hooks.py runs them).

  stdin   a JSON object: session_id / conversation_id, cwd, hook_event_name in Claude Code's naming (PreToolUse,
          PostToolUse, UserPromptSubmit, Stop, SessionStart, SessionEnd, SubagentStop, PreCompact, Notification,
          and with agent.hook_extra_events PostCompact, SubagentStart; the CarlEgid-only events after_edit /
          before_finish / model_request keep their own name), carlegid_event, and what the event acts on (tool_name,
          tool_input, tool_response, prompt, message, file_path, trigger, reason, stop_hook_active, agent_type,
          model, step, message_count). The CARLEGID_* environment variables are still set.
  stdout  optionally ONE JSON object (the whole output, or its last line):
            {"decision": "block" | "approve", "reason": "..."}
            {"continue": false, "stopReason": "..."}
            {"hookSpecificOutput": {"hookEventName": "...", "permissionDecision": "allow" | "deny" | "ask",
                                    "permissionDecisionReason": "...", "additionalContext": "...",
                                    "updatedInput": {...}}}
          any other output is a report, as before.
  exit    0 = success (the JSON decides); 2 = BLOCK, the reason is stderr (else stdout); any other code: a hook of
          Claude Code's format (.claude/settings.json) reports a non-blocking error (logged, shown in the report),
          while a CarlEgid hook keeps its meaning (a failing before_tool / prompt_submit hook blocks).

What a decision may do is decided by the callers (hook_events.py, the agent loop): never more than the permission
system allows (an "allow" skips only a plain "ask" dialog, engine/security/permissions/permission_manager.py).
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# CarlEgid event -> Claude Code's hook_event_name (after_edit / before_finish have no Claude Code counterpart)
CLAUDE_EVENTS = {
    "before_tool": "PreToolUse", "after_tool": "PostToolUse", "prompt_submit": "UserPromptSubmit",
    "turn_stop": "Stop", "chat_start": "SessionStart", "session_end": "SessionEnd", "subagent_stop": "SubagentStop",
    "pre_compact": "PreCompact", "notification": "Notification",
    "post_compact": "PostCompact", "subagent_start": "SubagentStart",       # read only with agent.hook_extra_events
}
CARLEGID_EVENTS = {claude: carlegid for carlegid, claude in CLAUDE_EVENTS.items()}
BLOCK_EXIT_CODE = 2
STDIN_VALUE_LIMIT = 64000                 # characters of a tool input / output / prompt in the stdin JSON
OUTPUT_BYTES_LIMIT = 256 * 1024           # stdout and stderr kept per stream
REASON_LIMIT = 2000                       # characters of a reason / context taken from a hook's JSON
ALLOW, DENY, ASK = "allow", "deny", "ask"


# --------------------------------------------------------------------------- #
# The stdin payload
# --------------------------------------------------------------------------- #

def event_name(event: str) -> str:
    """Claude Code's name of a CarlEgid event (its own name when Claude Code has none)."""
    return CLAUDE_EVENTS.get(event, event)


def _clip(value: Any) -> Any:
    if isinstance(value, str) and len(value) > STDIN_VALUE_LIMIT:
        return value[:STDIN_VALUE_LIMIT] + "\n[...cut]"
    return value


def payload(event: str, conversation_id: str, cwd: Path | str, **fields: Any) -> dict[str, Any]:
    """The JSON object a hook reads on stdin (fields left None are omitted)."""
    data: dict[str, Any] = {"session_id": str(conversation_id or ""), "conversation_id": str(conversation_id or ""),
                            "cwd": str(cwd), "hook_event_name": event_name(event), "carlegid_event": event}
    for name, value in fields.items():
        if value is not None:
            data[name] = _clip(value)
    return data


def stdin_bytes(data: dict[str, Any]) -> bytes:
    return (json.dumps(data, ensure_ascii=False, default=str) + "\n").encode("utf-8")


# --------------------------------------------------------------------------- #
# Running the process (stdin given, stdout and stderr kept apart)
# --------------------------------------------------------------------------- #

async def _read(stream: asyncio.StreamReader | None, sink: bytearray) -> None:
    if stream is None:
        return
    while chunk := await stream.read(65536):
        room = OUTPUT_BYTES_LIMIT - len(sink)
        if room > 0:
            sink += chunk[:room]


async def _feed(stream: asyncio.StreamWriter | None, data: bytes) -> None:
    if stream is None:
        return
    try:
        stream.write(data)
        await stream.drain()
    except (BrokenPipeError, ConnectionResetError):  # the hook does not read its stdin: fine
        pass
    finally:
        try:
            stream.close()
        except (BrokenPipeError, ConnectionResetError, RuntimeError):
            pass


async def run_process(argv: list[str], cwd: Path, timeout_s: float, env: dict[str, str],
                      stdin: bytes) -> tuple[int, str, str]:
    """(exit code, stdout, stderr) of a hook process; -1 and a timeout message on stderr when it runs too long."""
    from engine.core.platform.processes import terminate_process_group

    from engine.core.platform import spawn

    process = await spawn.start(                        # off the loop (PERF1): around tool calls
        *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, start_new_session=True)
    out, err = bytearray(), bytearray()

    async def finish() -> None:
        await asyncio.gather(_feed(process.stdin, stdin), _read(process.stdout, out), _read(process.stderr, err))
        await process.wait()
    try:
        await asyncio.wait_for(finish(), timeout=timeout_s)
    except asyncio.TimeoutError:
        await terminate_process_group(process)
        message = f"Timed out after {timeout_s:.0f} seconds: process terminated."
        return -1, out.decode(errors="replace"), (message + "\n" + err.decode(errors="replace")).strip()
    except asyncio.CancelledError:
        await asyncio.shield(terminate_process_group(process))
        raise
    return int(process.returncode or 0), out.decode(errors="replace"), err.decode(errors="replace")


# --------------------------------------------------------------------------- #
# Decisions read from the exit code and the stdout JSON
# --------------------------------------------------------------------------- #

@dataclass
class HookDecision:
    block: str = ""                       # reason the action is blocked ("decision": "block", deny, exit code 2)
    permission: str = ""                  # allow | deny | ask ("" = the hook said nothing about the permission)
    stop: str = ""                        # "continue": false -> the turn ends, with this reason ("" = go on)
    context: list[str] = field(default_factory=list)   # additionalContext lines for the model
    updated_input: dict | None = None     # PreToolUse: the arguments the call should run with
    error: str = ""                       # a non-blocking error (shown in the report, never blocking)
    has_json: bool = False                # the hook printed a JSON decision


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())[:REASON_LIMIT] if not isinstance(value, (dict, list)) else ""


def json_output(stdout: str) -> dict | None:
    """The JSON object a hook printed: the whole stdout, else its last non-empty line; None when there is none."""
    text = (stdout or "").strip()
    if not text or "{" not in text:
        return None
    for candidate in (text, text.splitlines()[-1].strip()):
        if candidate.startswith("{") and candidate.endswith("}"):
            try:
                data = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                return data
    return None


def decision_of(code: int, stdout: str, stderr: str, claude_format: bool) -> HookDecision:
    """
    The decision of one hook run. claude_format: Claude Code's exit-code meaning (only 2 blocks, any other non-zero
    code is a non-blocking error); a CarlEgid hook keeps "not 0 = failed" (the caller decides what failing means).
    """
    if code == BLOCK_EXIT_CODE:
        return HookDecision(block=_text(stderr) or _text(stdout) or "blocked by a hook (exit code 2)")
    if code != 0:
        return HookDecision(error=_text(stderr) or _text(stdout) or f"exit code {code}") if claude_format else HookDecision()
    data = json_output(stdout)
    if data is None:
        return HookDecision()
    decision = HookDecision(has_json=True)
    specific = data.get("hookSpecificOutput") if isinstance(data.get("hookSpecificOutput"), dict) else {}
    verdict = str(data.get("decision") or "").strip().lower()
    reason = _text(data.get("reason"))
    permission = str(specific.get("permissionDecision") or "").strip().lower()
    if permission in (ALLOW, DENY, ASK):
        decision.permission = permission
        reason = _text(specific.get("permissionDecisionReason")) or reason
    elif verdict == "approve":
        decision.permission = ALLOW
    if verdict == "block" or decision.permission == DENY:
        decision.block = reason or "blocked by a hook"
        decision.permission = DENY
    if data.get("continue") is False:
        decision.stop = _text(data.get("stopReason")) or "stopped by a hook"
    for extra in (specific.get("additionalContext"), data.get("additionalContext")):
        if _text(extra):
            decision.context.append(_text(extra))
    if isinstance(specific.get("updatedInput"), dict):
        decision.updated_input = specific["updatedInput"]
    return decision


def merged(decisions: list[HookDecision]) -> HookDecision:
    """
    The decisions of the hooks of one event together: the first block and stop win, every context line is kept, an
    "ask" beats an "allow" (and "allow" stands only when no hook blocked), the first updatedInput is used.
    """
    result = HookDecision()
    for decision in decisions:
        result.block = result.block or decision.block
        result.stop = result.stop or decision.stop
        result.context += decision.context
        result.has_json = result.has_json or decision.has_json
        if result.updated_input is None and decision.updated_input is not None:
            result.updated_input = decision.updated_input
        if decision.permission == DENY or (decision.permission == ASK and result.permission != DENY):
            result.permission = decision.permission
        elif decision.permission == ALLOW and not result.permission:
            result.permission = ALLOW
        if decision.error:
            result.error = f"{result.error}; {decision.error}" if result.error else decision.error
    if result.block:
        result.permission = DENY
    return result
