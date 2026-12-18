"""
Project hooks: commands the project wants run at fixed moments of a coding turn.

  after_edit     after every successful edit_file / multi_edit / write_file of a file of the project,
                 with {file} replaced by the (quoted) path, e.g. "ruff format {file}", "prettier -w {file}"
  before_finish  before the agent gives its final answer, when it changed files in the turn
                 (e.g. the tests); a failure is given back to the model, which keeps working
  before_tool    before a tool call runs (after its permission), with a glob on the tool name as pattern
                 ("run_shell", "edit_*"); a failing hook (exit code not 0, or a timeout) BLOCKS the call and its
                 output is the reason the model reads
  after_tool     after a tool call (same pattern); the report is appended to the result the model reads
  prompt_submit  when the user's message arrives, before the model sees it; a failing hook stops the turn with
                 its output as the reason shown to the user
  turn_stop      when the agent is about to give its final answer (its report is shown; a JSON "block" makes the
                 turn go on with the reason, at most agent.stop_hook_continuations times per turn)
  chat_start     before the first answer of a chat (informational, like turn_stop)
  subagent_stop  when a delegated agent is about to finish (as turn_stop, for its run)
  pre_compact    before a compaction of the conversation (/compact, or the trim in the middle of a turn)
  session_end    when the chat is deleted (only hooks already approved run: nobody is there to ask)
  notification   when a permission dialog or an ask_user question waits for the user (approved hooks only)
  post_compact   after a compaction (/compact, or the trim in the middle of a turn): informational
  subagent_start when a delegated agent starts its run: context lines become its step notes, a block ends it
  model_request  before each model request of a turn: it observes (model, step, message count, never the prompt
                 text) and may block, which ends the turn with the reason; it never changes the request
                 The last three are read and run only with agent.hook_extra_events on (off by default: with it off
                 such entries are ignored as before and nothing more is loaded or run).

An MCP handler (engine/coding/workspace/hook_mcp.py, agent.hook_mcp_handler, off by default) is a hook whose action
calls a tool of a connected MCP server instead of a shell command ({mcp_tool: mcp__server__tool, arguments: {...}}):
it is authorized with the rest of the set (the dialog shows the tool and its arguments) and then runs through the
normal permission path of a tool call; its JSON decision is read like a command's, except "allow" (a handler only
narrows what may run).

The hooks of the tool and message events get what they act on in environment variables: CARLEGID_HOOK_EVENT,
CARLEGID_TOOL_NAME, CARLEGID_TOOL_INPUT (JSON arguments), CARLEGID_TOOL_OK / CARLEGID_TOOL_OUTPUT (after_tool),
CARLEGID_PROMPT (prompt_submit, chat_start), CARLEGID_CONVERSATION_ID. Every hook also reads a JSON object on stdin
and may answer with a JSON decision on stdout, as Claude Code's hooks (engine/coding/workspace/hook_protocol.py);
the events are run by engine/coding/workspace/hook_events.py.

Where they are defined (both sources are merged):
  1. CarlEgid.md at the root of the open code folder, as YAML front matter

         ---
         hooks:
           after_edit:
             - command: ruff format {file}
               pattern: "*.py"
               timeout: 60
           before_finish:
             - pytest -q
         ---

     or as a "## Hooks" section, one hook per line:

         ## Hooks
         - after_edit (*.py, timeout 60): ruff format {file}
         - before_finish: pytest -q

  2. the settings of the CarlEgid project whose code folder is the open one (project dialog).
  3. global hooks: agent.hooks in the settings (same mapping as the front matter), for every chat of the owner;
     without an open code folder they run in the working folder of the chat.
  4. the project's .claude/settings.json "hooks" block, Claude Code's format (engine/coding/workspace/claude_hooks.py).
  5. the hooks of the enabled plugins whose hooks the owner approved for their exact files (claude_hooks.plugin_hooks,
     engine/storage/plugins/), for every chat of the owner like the global ones; they read their folder in
     CLAUDE_PLUGIN_ROOT and the sandbox lets them read it.
  6. the user's learned rules installed as "run" hooks (engine/memory/rule_hooks: a command the user typed or
     confirmed verbatim, after_edit or before_finish), for every chat of that user like the global ones.

Security: a hook is a shell command, so it goes through the same permission system as run_shell
(the first use asks, showing the exact commands; "always" can be granted for the project and is
remembered for that exact set of commands: an edited CarlEgid.md asks again; in a project that looks cloned or
downloaded, project_trust.py, the hooks of its files are asked even with "approve everything" until the owner trusts
the project). Hooks run in the same
sandbox as the tests (they write only in the project and in the working folder of the chat), never for
users connected from the network or without computer access, and never in plan mode.
"""

from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import json
import logging
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from engine.coding.workspace import hook_protocol
from engine.coding.workspace.hook_approvals import CHAT_DECISION_DAYS, HookApprovals, approvals_for  # noqa: F401
from engine.coding.workspace.hook_mcp import mcp_hook, run_mcp_hook, switched_on
from engine.coding.workspace.hook_protocol import HookDecision
from engine.core.i18n import msg
from engine.core.platform.os_support import sandboxed_shell_argv
from engine.core.service_views import ConversationStorage, SettingsView, ToolTurn

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

AFTER_EDIT, BEFORE_FINISH = "after_edit", "before_finish"
BEFORE_TOOL, AFTER_TOOL = "before_tool", "after_tool"
PROMPT_SUBMIT, TURN_STOP, CHAT_START = "prompt_submit", "turn_stop", "chat_start"
SUBAGENT_STOP, PRE_COMPACT, SESSION_END, NOTIFICATION = "subagent_stop", "pre_compact", "session_end", "notification"
POST_COMPACT, SUBAGENT_START, MODEL_REQUEST = "post_compact", "subagent_start", "model_request"
EXTRA_EVENTS = (POST_COMPACT, SUBAGENT_START, MODEL_REQUEST)     # agent.hook_extra_events (off: ignored as before)
EVENTS = (AFTER_EDIT, BEFORE_FINISH, BEFORE_TOOL, AFTER_TOOL, PROMPT_SUBMIT, TURN_STOP, CHAT_START, SUBAGENT_STOP,
          PRE_COMPACT, SESSION_END, NOTIFICATION, *EXTRA_EVENTS)
DEFAULT_TIMEOUT_S = {AFTER_EDIT: 60, BEFORE_FINISH: 600, BEFORE_TOOL: 30, AFTER_TOOL: 60, PROMPT_SUBMIT: 30,
                     TURN_STOP: 120, CHAT_START: 60, SUBAGENT_STOP: 120, PRE_COMPACT: 60, SESSION_END: 60,
                     NOTIFICATION: 30, POST_COMPACT: 60, SUBAGENT_START: 30, MODEL_REQUEST: 10}
GLOBAL_SOURCE = "global settings"
MAX_TIMEOUT_S = 1800
MAX_HOOKS_PER_EVENT = 5
HOOKS_FILE = "CarlEgid.md"
OUTPUT_LIMIT = 1500                       # characters of output given to the model for a failed hook
# Permission requests go through the run_shell policy and grants: same rules as any shell command
PERMISSION_TOOL = "run_shell"

SECTION_LINE = re.compile(
    r"^\s*[-*]?\s*(" + "|".join(EVENTS) + r")\s*(?:\(([^)]*)\))?\s*:\s*(.+?)\s*$", re.IGNORECASE)
TIMEOUT_OPTION = re.compile(r"timeout\s*[=:]?\s*(\d+)\s*s?", re.IGNORECASE)


@dataclass(frozen=True)
class Hook:
    event: str
    command: str
    timeout_s: int
    pattern: str = ""                     # glob on the file name / relative path (after_edit) or on the tool name
    source: str = ""                      # CarlEgid.md | project settings | global settings | .claude/settings.json
    claude_format: bool = False           # Claude Code's exit codes (only 2 blocks; hook_protocol.py)
    plugin_root: str = ""                 # a plugin's hook: its folder (CLAUDE_PLUGIN_ROOT, readable in the sandbox)
    mcp_tool: str = ""                    # an MCP handler: the tool it calls (hook_mcp.py; "" = a shell command)
    mcp_arguments: str = ""               # its arguments (JSON text)
    rule_id: str = ""                     # a learned rule's hook (engine/memory/rule_hooks): its id, to record it ran

    def matches(self, relative_path: str) -> bool:
        if not self.pattern:
            return True
        patterns = [p.strip() for p in self.pattern.split(",") if p.strip()]
        name = Path(relative_path).name
        return any(fnmatch.fnmatch(name, p) or fnmatch.fnmatch(relative_path, p) for p in patterns)


@dataclass
class HookSet:
    root: Path
    hooks: list[Hook] = field(default_factory=list)
    project: bool = True                  # False: global hooks of a chat with no open code folder (root = working folder)

    def for_event(self, event: str) -> list[Hook]:
        return [hook for hook in self.hooks if hook.event == event]

    @property
    def signature(self) -> str:
        """Identity of the exact set of commands (a changed command needs a new approval)."""
        payload = json.dumps([str(self.root)] + [[h.event, h.command, h.timeout_s, h.pattern]
                                                 + ([h.mcp_tool, h.mcp_arguments] if h.mcp_tool else []) for h in self.hooks])
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def describe(self) -> str:
        return "\n".join(f"[{h.event}{' ' + h.pattern if h.pattern else ''}] $ {h.command}  (timeout {h.timeout_s} s)"
                         for h in self.hooks)


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def _timeout(value: Any, event: str) -> int:
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_S[event]
    return max(1, min(seconds, MAX_TIMEOUT_S))


def hooks_from_mapping(raw: Any, source: str) -> list[Hook]:
    """Hooks from {after_edit: [command | {command, timeout, pattern}], before_finish: [...]} (YAML or JSON)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            return []
    if not isinstance(raw, dict):
        return []
    hooks: list[Hook] = []
    for event in EVENTS:
        entries = raw.get(event) or []
        if isinstance(entries, (str, dict)):
            entries = [entries]
        for entry in list(entries)[:MAX_HOOKS_PER_EVENT]:
            if isinstance(entry, str):
                entry = {"command": entry}
            if not isinstance(entry, dict):
                continue
            if entry.get("mcp_tool") and not entry.get("command"):       # an MCP handler (hook_mcp.py)
                handler = mcp_hook(entry, event, _timeout(entry.get("timeout"), event), source)
                hooks += [handler] if handler else []
                continue
            command = " ".join(str(entry.get("command") or "").split("\n")).strip()
            if command:
                pattern = entry.get("pattern") or entry.get("tool") or ""
                if isinstance(pattern, (list, tuple)):
                    pattern = ", ".join(str(p) for p in pattern)
                hooks.append(Hook(event, command, _timeout(entry.get("timeout"), event), str(pattern).strip(), source))
    return hooks


def _front_matter(text: str) -> dict:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    try:
        data = yaml.safe_load(text[3:end])
    except yaml.YAMLError as exc:
        logger.info("Front matter of %s not valid: %s", HOOKS_FILE, exc)
        return {}
    return data if isinstance(data, dict) else {}


def _hooks_section(text: str) -> list[Hook]:
    """Lines '- event (options): command' of the '## Hooks' section."""
    in_section = False
    lines = []
    for line in text.splitlines():
        heading = re.match(r"^\s*(#{1,6})\s+(.*)$", line)
        if heading:
            in_section = heading.group(2).strip().lower() == "hooks"
            continue
        if in_section and re.match(r"^\s*[-*]", line):
            lines.append(line)
    return hooks_from_lines(lines, HOOKS_FILE)


def hooks_from_lines(lines: list[str], source: str) -> list[Hook]:
    """Hooks from lines '- event (pattern, timeout N): command' (the "## Hooks" section, the project dialog)."""
    hooks: list[Hook] = []
    for line in lines:
        match = SECTION_LINE.match(line)
        if not match:
            continue
        event, options, command = match.group(1).lower(), match.group(2) or "", match.group(3).strip().strip("`").strip()
        timeout = TIMEOUT_OPTION.search(options)
        patterns = [part.strip() for part in options.split(",") if part.strip() and not TIMEOUT_OPTION.fullmatch(part.strip())]
        if command and len([h for h in hooks if h.event == event]) < MAX_HOOKS_PER_EVENT:
            hooks.append(Hook(event, command, _timeout(timeout.group(1) if timeout else None, event),
                              ", ".join(patterns), source))
    return hooks


def parse_hooks_file(text: str) -> list[Hook]:
    """Hooks of CarlEgid.md: front matter "hooks:" first, otherwise the "## Hooks" section."""
    front = _front_matter(text)
    if front.get("hooks"):
        return hooks_from_mapping(front["hooks"], HOOKS_FILE)
    return _hooks_section(text)


def settings_hooks_json(after_edit: list[str], before_finish: list[str], after_timeout: int | None = None,
                        finish_timeout: int | None = None, more: list[str] | None = None) -> str:
    """
    JSON stored in projects.hooks from the lines of the project dialog; `more` = lines of the other events in the
    "## Hooks" format ("before_tool (run_shell, timeout 30): ./check.sh").
    """
    data: dict[str, list] = {
        AFTER_EDIT: [{"command": c.strip(), "timeout": _timeout(after_timeout, AFTER_EDIT)} for c in after_edit if c.strip()],
        BEFORE_FINISH: [{"command": c.strip(), "timeout": _timeout(finish_timeout, BEFORE_FINISH)}
                        for c in before_finish if c.strip()],
    }
    for hook in hooks_from_lines(list(more or []), "project settings"):
        if hook.event in (AFTER_EDIT, BEFORE_FINISH):
            continue                                  # those two have their own fields
        entry = {"command": hook.command, "timeout": hook.timeout_s}
        if hook.pattern:
            entry["pattern"] = hook.pattern
        data.setdefault(hook.event, []).append(entry)
    return json.dumps(data, ensure_ascii=False)


# --------------------------------------------------------------------------- #
# Loading for a turn
# --------------------------------------------------------------------------- #

def hooks_allowed(context: "ToolContext") -> bool:
    """Never for network users, without computer access, in plan mode or without an open code folder."""
    return bool(context.project_root and global_hooks_allowed(context))


def global_hooks_allowed(context: "ToolContext") -> bool:
    """Global hooks: never for network users, without computer access or in plan mode (an open folder is not needed)."""
    return bool(context.computer_access and not context.restricted and not context.plan_mode)


def global_hooks(services: SettingsView) -> list[Hook]:
    """agent.hooks of the settings ({} = none)."""
    raw = getattr(getattr(getattr(services, "settings", None), "agent", None), "hooks", None)
    return hooks_from_mapping(raw, GLOBAL_SOURCE) if raw else []


def _project_settings_hooks(services: ConversationStorage, context: "ToolContext") -> list[Hook]:
    conversations, projects = getattr(services, "conversations", None), getattr(services, "projects", None)
    if conversations is None or projects is None:
        return []
    conversation = conversations.get_conversation(context.conversation_id)
    project = projects.get(conversation.get("project_id")) if conversation and conversation.get("project_id") else None
    if not project or not project.get("hooks") or not project.get("folder"):
        return []
    try:
        if Path(project["folder"]).resolve() != Path(context.project_root).resolve():
            return []                                 # the chat opened another folder: the project hooks do not apply
    except OSError:
        return []
    return hooks_from_mapping(project["hooks"], "project settings")


def load_hooks(services: ConversationStorage, context: "ToolContext") -> HookSet | None:
    """
    Hooks of the open code folder (CarlEgid.md + project settings) and the global ones; None when there are none or
    they are not allowed. Without an open code folder only the global hooks apply, in the working folder of the chat.
    """
    if not global_hooks_allowed(context):
        return None
    try:
        common = global_hooks(services)
    except Exception as exc:                          # the hooks are a help: never break the turn
        logger.warning("Global hooks not read from the settings: %s", exc)
        common = []
    try:
        from engine.coding.workspace.claude_hooks import plugin_hooks
        common += plugin_hooks(services)
    except Exception as exc:                          # the hooks are a help: never break the turn
        logger.warning("Plugin hooks not read: %s", exc)
    try:
        from engine.memory.rule_hooks.enforce import shell_hooks
        common += shell_hooks(services, context)
    except Exception as exc:                          # the hooks are a help: never break the turn
        logger.warning("Learned rule hooks not read: %s", exc)
    if not hooks_allowed(context):
        common = switched_on(services, common)
        return HookSet(Path(context.workspace), common, project=False) if common else None
    root = Path(context.project_root)
    hooks: list[Hook] = []
    notes = root / HOOKS_FILE
    if notes.is_file():
        try:
            hooks += parse_hooks_file(notes.read_text(encoding="utf-8", errors="replace")[:20000])
        except OSError:
            pass
    try:
        hooks += _project_settings_hooks(services, context)
    except Exception as exc:                          # the hooks are a help: never break the turn
        logger.warning("Project hooks not read from the settings: %s", exc)
    try:
        from engine.coding.workspace.claude_hooks import claude_hooks
        hooks += claude_hooks(services, root)
    except Exception as exc:                          # the hooks are a help: never break the turn
        logger.warning("Claude Code hooks not read: %s", exc)
    hooks = switched_on(services, hooks + common)
    return HookSet(root, hooks) if hooks else None


# --------------------------------------------------------------------------- #
# Approvals
# --------------------------------------------------------------------------- #

async def authorize(services: ToolTurn, context: "ToolContext", hook_set: HookSet,
                    summary: str | None = None) -> str | None:
    """
    Permission for the hooks, as for run_shell: None = allowed, otherwise the reason of the refusal.
    The dialog shows every command; "Always allow in this folder" remembers this exact set for the project.
    summary: the dialog text when the commands are not hooks (the setup of the isolated copies, copy_setup.py).
    """
    if not (hooks_allowed(context) if hook_set.project else global_hooks_allowed(context)):
        return "project hooks are not available here (no computer access)"
    approvals = approvals_for(services)
    guard = services.guard.for_conversation(context.conversation_id)
    caution = guard.decision_for(PERMISSION_TOOL, "code")
    shell_tool = services.tools.get(PERMISSION_TOOL) if getattr(services, "tools", None) else None
    arguments = {"command": "; ".join(h.command for h in hook_set.hooks), "cwd": str(hook_set.root)}
    path_rules = getattr(services, "path_rules", None)
    paths = (await path_rules.check_async(shell_tool, arguments, context, offer_folder=False)
             if path_rules and shell_tool else None)
    if paths and paths.refusal:
        return paths.refusal
    signature = hook_set.signature
    if approvals.is_denied(context.conversation_id, signature):
        return "the user DENIED the project hooks in this chat"
    if not caution.always_ask and approvals.is_approved(hook_set.root, signature, context.conversation_id):
        return None
    summary = summary or msg("Run the hooks of the project {root}:\n\n{commands}", root=hook_set.root,
                             commands=hook_set.describe())
    foreign = await _foreign_project(services, hook_set)
    warning = caution.warning
    if foreign:                                       # someone else's hooks: asked even with "approve everything"
        notice = msg("This project looks cloned or downloaded ({reason}): its hooks are someone else's commands.",
                     reason=foreign)
        warning = f"{notice}\n\n{warning}" if warning else notice
    allowed = await services.permissions.request(
        context.conversation_id, PERMISSION_TOOL, arguments, summary, context.emit,
        force_ask=caution.force_ask or bool(foreign), always_ask=caution.always_ask or bool(foreign), warning=warning,
        rule_action=paths.rule_action if paths else None, folder=str(hook_set.root),
        on_folder_grant=lambda: approvals.approve_for_project(hook_set.root, signature, context.user_id),
    )
    if not allowed:
        approvals.deny_for_chat(context.conversation_id, signature)
        return "the user DENIED the project hooks"
    approvals.approve_for_chat(context.conversation_id, signature)
    return None


async def _foreign_project(services: SettingsView, hook_set: HookSet) -> str:
    """
    Why the hooks of this set need the owner's explicit OK although full access is on: the set holds hooks of the
    project's own files (CarlEgid.md, .claude/settings.json) and the project looks cloned or downloaded and is not
    trusted (project_trust.py, the trust of the project-local programs). "" = nothing more to ask.
    """
    from engine.coding.workspace.claude_hooks import CLAUDE_SOURCE
    from engine.coding.workspace import project_trust

    if not hook_set.project or not any(h.source in (HOOKS_FILE, CLAUDE_SOURCE) for h in hook_set.hooks):
        return ""
    settings = getattr(services, "settings", None)
    if project_trust.mode_of(settings) == project_trust.MODE_TRUST:
        return ""
    reason = await asyncio.to_thread(project_trust.foreign_reason, hook_set.root)
    if not reason or project_trust.store_for(settings).get(hook_set.root) is True:
        return ""
    return reason


# --------------------------------------------------------------------------- #
# Running
# --------------------------------------------------------------------------- #

@dataclass
class HookOutcome:
    hook: Hook
    command: str
    code: int
    output: str                           # stdout, then stderr (the report)
    decision: HookDecision = field(default_factory=HookDecision)

    @property
    def ok(self) -> bool:
        """Passed: a CarlEgid hook exited with 0; a Claude Code hook did not block (other codes are errors only); an
        MCP handler's call succeeded and did not block."""
        if getattr(self.hook, "mcp_tool", ""):
            return self.code == 0 and not self.decision.block
        return not self.decision.block if self.hook.claude_format else self.code == 0

    @property
    def reason(self) -> str:
        """Why it blocked or failed, as the model reads it."""
        return self.decision.block or self.output.strip() or "(no output)"


def substitute_file(command: str, file: Path) -> str:
    """
    The hook command with {file} replaced by the shell-quoted path. A placeholder the author already quoted
    ('{file}' or "{file}") loses its quotes first: the quoted path inside other quotes would be unquoted again.
    """
    quoted = shlex.quote(str(file))
    for wrapped in ("'{file}'", '"{file}"'):
        command = command.replace(wrapped, quoted)
    return command.replace("{file}", quoted)


async def run_hook(services: SettingsView, context: "ToolContext", hook: Hook, root: Path,
                   file: Path | None = None, env: dict[str, str] | None = None,
                   data: dict[str, Any] | None = None) -> HookOutcome:
    """
    One hook in the sandbox of the tests (writes only in the project and in the working folder). data: what the
    event acts on, for the JSON the hook reads on stdin (tool_name, tool_input, prompt...).
    """
    from engine.sandbox.core import PURPOSE_HOOK, plan_for

    if getattr(hook, "mcp_tool", ""):                  # an MCP handler: a tool call, not a process
        code, report, decision = await run_mcp_hook(services, context, hook)
        return HookOutcome(hook, hook.command, code, report, decision)
    if getattr(hook, "rule_id", ""):                   # a learned rule's command: it fired
        from engine.memory.rule_hooks.enforce import run_fired
        run_fired(services, hook.rule_id)
    command = substitute_file(hook.command, file) if file is not None else hook.command
    plugin_root = getattr(hook, "plugin_root", "")
    plugin = {"CLAUDE_PLUGIN_ROOT": plugin_root} if plugin_root else {}
    plan = plan_for(context, purpose=PURPOSE_HOOK, writable=[root], cwd=root, include_project=False,
                    readable=[Path(plugin_root)] if plugin_root else None)
    # The events added later get what they act on in CARLEGID_* variables (after_edit / before_finish: as before)
    extra = None if hook.event in (AFTER_EDIT, BEFORE_FINISH) else {
        "CARLEGID_HOOK_EVENT": hook.event, "CARLEGID_CONVERSATION_ID": str(context.conversation_id or ""), **(env or {})}
    environment = {**plan.environment(), "PYTHONUNBUFFERED": "1", **(extra or {}), **plugin}   # no secrets
    fields = {"file_path": str(file) if file is not None else None, **(data or {})}
    stdin = hook_protocol.stdin_bytes(hook_protocol.payload(hook.event, context.conversation_id, root, **fields))
    code, stdout, stderr = await hook_protocol.run_process(sandboxed_shell_argv(plan.prefix, command), root,
                                                           hook.timeout_s, environment, stdin)
    decision = hook_protocol.decision_of(code, stdout, stderr, hook.claude_format)
    if decision.error:
        logger.info("Hook %s (%s) error, not blocking: %s", hook.command[:120], hook.event, decision.error)
    output = "\n".join(part for part in (stdout.strip(), stderr.strip()) if part)
    return HookOutcome(hook, command, code, output, decision)


def summarize(outcomes: list[HookOutcome], reformatted: bool = False) -> str:
    """Short report for the model: one line per success, the output of the failures."""
    from engine.coding.analysis.output_digest import smart_truncate

    lines = []
    for outcome in outcomes:
        if outcome.ok and outcome.decision.error:
            lines.append(f"[project hook {outcome.hook.event}] $ {outcome.command} -> error, not blocking (exit code "
                         f"{outcome.code}): {smart_truncate(outcome.decision.error, OUTPUT_LIMIT)}")
        elif outcome.ok:
            lines.append(f"[project hook {outcome.hook.event}] $ {outcome.command} -> OK")
        else:
            lines.append(f"[project hook {outcome.hook.event}] $ {outcome.command} -> FAILED (exit code {outcome.code})\n"
                         f"{smart_truncate(outcome.reason, OUTPUT_LIMIT)}")
    if reformatted:
        lines.append("[The hook changed the file: read it again with read_file before editing it further.]")
    return "\n".join(lines)


async def run_after_edit(services: ToolTurn, context: "ToolContext", hook_set: HookSet, path: Path) -> str:
    """after_edit hooks for one edited file of the project; returns the report ("" = nothing to say)."""
    try:
        relative = Path(path).resolve().relative_to(hook_set.root.resolve()).as_posix()
    except (ValueError, OSError):
        return ""                                         # only files inside the project
    hooks = [hook for hook in hook_set.for_event(AFTER_EDIT) if hook.matches(relative)]
    if not hooks:
        return ""
    refusal = await authorize(services, context, hook_set)
    if refusal:
        return f"[project hooks not run: {refusal}]"
    before = _mtime(path)
    outcomes = [await run_hook(services, context, hook, hook_set.root, path) for hook in hooks]
    return summarize(outcomes, reformatted=_mtime(path) != before)


async def run_before_finish(services: ToolTurn, context: "ToolContext", hook_set: HookSet) -> tuple[bool, str]:
    """before_finish hooks; returns (all passed, report). No hooks = (True, "")."""
    hooks = hook_set.for_event(BEFORE_FINISH)
    if not hooks:
        return True, ""
    refusal = await authorize(services, context, hook_set)
    if refusal:
        return True, f"[project hooks not run: {refusal}]"
    outcomes = []
    for hook in hooks:
        await context.status(msg("Project hook: {command}", command=hook.command[:120]))
        outcomes.append(await run_hook(services, context, hook, hook_set.root))
    return all(o.ok for o in outcomes), summarize(outcomes)


def _mtime(path: Path) -> float | None:
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return None
