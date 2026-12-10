"""
The command tools of a remote chat: run_shell, shell_session, run_tests and undo_changes on the remote folder.

  run_shell      one command line in a folder of the workspace (cwd relative to the root), over the chat's SSH
                 connection; the chat's permission rules decide like for a local command (remote_workspace.
                 command_approval "rules", owner 2026-12-10), or every one asks ("always": tools.py
                 always_confirm, no allow rule, "always allow" or full access skips it). A line that deletes or
                 overwrites files (the destructive guard's structural analysis,
                 engine/security/guards/destructive_guard.py candidates_for_tool) shows the explicit destructive
                 confirmation instead, refused where nobody can confirm it;
  shell_session  'run' keeps the remote terminal's folder between commands (variables do not persist); 'start',
                 'logs', 'stop' and 'list' drive the background processes of the chat on the remote host
                 (background.py: dev servers, watchers); 'watch' is not available remotely;
  run_tests      the test command picked from the files at the root (pytest, npm, go, cargo, make), run remotely;
  undo_changes   the remote restore points (snapshots.py): writing back a file and deleting one the chat created both
                 go through the explicit destructive confirmation.
Every command runs in the remote sandbox the host allows (policy.py, isolation.py: bubblewrap, firejail or a container
found there, else not isolated and said so), and its result carries the sandbox badge of the tool card.
Remote commands are not undoable: only the edits of the file tools are.
"""

from __future__ import annotations

import re
import shlex
from typing import Any

from engine.coding.remote import background, policy
from engine.coding.remote.snapshots import for_chat
from engine.coding.remote.transport import RemoteTransportError
from engine.coding.remote.workspace import RemoteWorkspace
from engine.tools.framework.base import ToolContext, ToolResult

DEFAULT_TIMEOUT_S = 120
SHOWN_LINES = 160
PYTEST_FILES = {"pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini", "conftest.py", "tests", "test", "setup.py"}
PYTEST_SUMMARY = re.compile(r"=+ (.*\b(passed|failed|error|errors|no tests ran)\b.*) =+\s*$", re.MULTILINE)


def destructive_lines(command: str) -> list[str]:
    """What a remote command line deletes or overwrites (the destructive guard's structural check); [] = nothing."""
    from engine.security.guards.destructive_guard import candidates_for_tool

    found = candidates_for_tool("run_shell", {"command": command})
    return [f"{candidate.kind}: {(candidate.text or command)[:200]}" for candidate in found]


def _timeout(workspace: RemoteWorkspace, value: Any, default: int = DEFAULT_TIMEOUT_S) -> float:
    ceiling = int(getattr(workspace.settings, "command_timeout_s", 600) or 600)
    try:
        wanted = int(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        wanted = default
    return float(min(max(wanted, 5), ceiling))


def _shown(text: str) -> str:
    lines = text.rstrip().splitlines()
    if len(lines) <= SHOWN_LINES:
        return "\n".join(lines)
    head, tail = lines[:40], lines[-(SHOWN_LINES - 40):]
    return "\n".join(head + [f"... {len(lines) - SHOWN_LINES} lines omitted ..."] + tail)


def command_result(workspace: RemoteWorkspace, result: Any, where: str,
                   plan: policy.RunPlan | None = None) -> ToolResult:
    out, err = result.stdout.decode("utf-8", errors="replace"), result.stderr.decode("utf-8", errors="replace")
    text = f"[remote {workspace.address.target}:{where}] Exit code: {result.exit_status}\n--- output ---\n" \
           + (_shown(out) or "(no output)") + (f"\n--- errors ---\n{_shown(err)}" if err.strip() else "") \
           + ("\n[output cut at remote_workspace.output_bytes]" if result.truncated else "") \
           + (f"\n{plan.note()}" if plan is not None and plan.note() else "")
    shown = ToolResult(text, ok=result.exit_status == 0)
    return policy.with_card(shown, plan) if plan is not None else shown


async def _sandboxed(workspace: RemoteWorkspace, context: ToolContext, tool: Any, arguments: dict, command: str,
                     cwd: str, timeout: float) -> tuple[Any, str, policy.RunPlan] | ToolResult:
    """Runs the command in the remote sandbox: (result, the folder it ended in, the plan), or the refusal."""
    plan = await policy.plan_for(workspace, context, tool.name, arguments)
    if plan.refusal:
        return policy.with_card(ToolResult.failure(plan.refusal), plan)
    try:
        result, landed = await workspace.run(command, cwd, timeout, plan.prefix())
    except RemoteTransportError as exc:
        if exc.kind == "timeout" and (container := plan.container()) is not None:
            try:                                  # the container outlives the ssh client stopped by the timeout
                await workspace.transport.run(f"{shlex.quote(container[0])} rm -f {shlex.quote(container[1])} "
                                              ">/dev/null 2>&1; exit 0", timeout=30)
            except RemoteTransportError:
                pass
        raise
    return result, landed, plan


async def _confirm_destructive(tool: Any, arguments: dict, context: ToolContext, command: str) -> ToolResult | None:
    from engine.security.guards.tool_deletes import confirm_tool_delete

    lines = destructive_lines(command)
    if not lines:
        return None
    return await confirm_tool_delete(tool, arguments, context, [f"{tool.workspace_url(context)}: {command[:120]}"],
                                     lines=lines)


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

async def run_shell(workspace: RemoteWorkspace, arguments: dict, context: ToolContext, tool: Any) -> ToolResult:
    command = str(arguments.get("command") or "").strip()
    if not command:
        return ToolResult.failure("empty command")
    cwd = workspace.path(arguments.get("cwd") or None)
    if (refusal := await _confirm_destructive(tool, arguments, context, command)) is not None:
        return refusal
    ran = await _sandboxed(workspace, context, tool, arguments, command, cwd,
                           _timeout(workspace, arguments.get("timeout_s")))
    if isinstance(ran, ToolResult):
        return ran
    result, _, plan = ran
    return command_result(workspace, result, workspace.shown(cwd), plan)


async def _background(workspace: RemoteWorkspace, action: str, arguments: dict) -> ToolResult:
    """list, logs and stop of the chat's remote background processes."""
    if action == "list":
        jobs = await background.listing(workspace)
        if not jobs:
            return ToolResult(f"No background processes on {workspace.address.target}.")
        return ToolResult(f"Background processes on {workspace.address.target}:\n" + "\n".join(
            f"- {job.name}: {job.state()}, for {job.seconds} s: {job.command}" for job in jobs))
    name = background.job_name(arguments.get("name"))
    if not name:
        return ToolResult.failure("give the name of the process (name)")
    try:
        if action == "stop":
            stopped = await background.stop(workspace, name)
            return ToolResult(f"Process {name} stopped." if stopped else f"No process named {name}.", ok=stopped)
        lines = arguments.get("lines")
        return ToolResult(await background.logs(workspace, name, int(lines) if str(lines or "").isdigit() else None))
    except background.JobError as exc:
        return ToolResult.failure(str(exc))


async def _start(workspace: RemoteWorkspace, arguments: dict, context: ToolContext, tool: Any,
                 command: str) -> ToolResult:
    name = background.job_name(arguments.get("name"))
    if not name:
        return ToolResult.failure("give the process a name (name), e.g. 'server'")
    plan = await policy.plan_for(workspace, context, tool.name, arguments)
    if plan.refusal:
        return policy.with_card(ToolResult.failure(plan.refusal), plan)
    cwd = workspace.cwd or workspace.root
    try:
        pid = await background.start(workspace, name, command, cwd, plan.prefix(), plan.container())
    except background.JobError as exc:
        return policy.with_card(ToolResult.failure(str(exc)), plan)
    text = (f"Started in the background on {workspace.address.target}: '{name}' (PID {pid}), in "
            f"{workspace.shown(cwd)}. Read its output with action='logs'; it stops with action='stop' or when the chat "
            "ends." + (f"\n{plan.note()}" if plan.note() else ""))
    return policy.with_card(ToolResult(text), plan)


async def shell_session(workspace: RemoteWorkspace, arguments: dict, context: ToolContext, tool: Any) -> ToolResult:
    action = str(arguments.get("action") or "")
    if action == "reset":
        workspace.cwd = ""
        return ToolResult(f"Remote terminal reset: the next command starts at {workspace.root}.")
    if action in ("list", "logs", "stop"):
        return await _background(workspace, action, arguments)
    if action not in ("run", "start"):
        return ToolResult.failure(f"shell_session '{action}' is not available in a remote workspace: use run, start, "
                                  "logs, stop or list (a watch: read the logs of the process)")
    command = str(arguments.get("command") or "").strip()
    if not command:
        return ToolResult.failure("empty command")
    if (refusal := await _confirm_destructive(tool, arguments, context, command)) is not None:
        return refusal
    if action == "start":
        return await _start(workspace, arguments, context, tool, command)
    cwd = workspace.cwd or workspace.root
    ran = await _sandboxed(workspace, context, tool, arguments, command, cwd,
                           _timeout(workspace, arguments.get("timeout")))
    if isinstance(ran, ToolResult):
        return ran
    result, workspace.cwd, plan = ran
    shown = command_result(workspace, result, workspace.shown(cwd), plan)
    shown.output += f"\n[remote terminal folder: {workspace.shown(workspace.cwd)} (kept; variables are not)]"
    return shown


def test_command(names: list[str], target: str) -> tuple[str, str] | None:
    """(framework, command line) of the tests of a folder with these top names; None = none recognised."""
    quoted = shlex.quote(target) if target else ""
    present = set(names)
    if present & PYTEST_FILES:
        return "pytest", f"python3 -m pytest -q -rf {quoted}".strip()
    if "package.json" in present:
        return "npm", "npm test --silent" + (f" -- {quoted}" if quoted else "")
    if "go.mod" in present:
        return "go", f"go test {quoted or './...'}"
    if "Cargo.toml" in present:
        return "cargo", f"cargo test {quoted}".strip()
    if "Makefile" in present:
        return "make", "make test"
    return None


async def run_tests(workspace: RemoteWorkspace, arguments: dict, context: ToolContext, tool: Any) -> ToolResult:
    root = workspace.path(arguments.get("path") or None)
    names = [entry.name for entry in await workspace.listing(root)]
    plan = test_command(names, str(arguments.get("target") or "").strip())
    if plan is None:
        return ToolResult.failure(f"no tests recognized in {workspace.address.target}:{root} (no pytest / npm / go / "
                                  "cargo / make test setup at its top): run the project's test command with run_shell")
    framework, command = plan
    timeout = _timeout(workspace, None, int(getattr(workspace.settings, "command_timeout_s", 600) or 600))
    ran = await _sandboxed(workspace, context, tool, arguments, command, root, timeout)
    if isinstance(ran, ToolResult):
        return ran
    result, _, plan = ran
    shown = command_result(workspace, result, workspace.shown(root), plan)
    summary = PYTEST_SUMMARY.findall(result.stdout.decode("utf-8", errors="replace")) if framework == "pytest" else []
    head = f"Remote tests ({framework}: {command}): " + (summary[-1][0] if summary else
                                                          "passed" if result.exit_status == 0 else "FAILED")
    shown.output = f"{head}\n{shown.output}"
    return shown


# --------------------------------------------------------------------------- #
# Undo of the remote edits
# --------------------------------------------------------------------------- #

async def undo_changes(workspace: RemoteWorkspace, arguments: dict, context: ToolContext, tool: Any) -> ToolResult:
    from engine.security.guards.tool_deletes import confirm_tool_delete

    snapshots = for_chat(context.services, context.conversation_id)
    points = snapshots.list()
    action = arguments.get("action") or "list"
    if action == "undo_commands":
        return ToolResult.failure("remote commands are not snapshotted: only the edits of the file tools can be undone")
    if action != "undo":
        if not points:
            return ToolResult("No remote file changes to undo in this chat.")
        return ToolResult("Remote restore points (most recent first):\n" + "\n".join(
            f"- {p['id']}: {p['created_at']} on {p['url']} -> {len(p['files'])} files" for p in points))
    if not points:
        return ToolResult.failure("no changes to undo")
    try:
        target = int(arguments.get("checkpoint_id") or points[0]["id"])
    except (TypeError, ValueError):
        return ToolResult.failure("checkpoint_id must be a number from action='list'")
    if target not in {p["id"] for p in points}:
        return ToolResult.failure(f"restore point {target} not found")
    plan, urls = snapshots.plan(target)
    if urls - {workspace.address.url}:
        return ToolResult.failure("those restore points were taken on another remote workspace (the chat moved since): "
                                  "they cannot be restored here")
    lines = [("deleted: " if data is None else "rewritten: ") + workspace.shown(path) for path, data in plan]
    refusal = await confirm_tool_delete(tool, arguments, context,
                                        [f"{workspace.address.target}:{path}" for path, _ in plan], lines=lines)
    if refusal is not None:
        return refusal
    for path, data in plan:
        if data is None:
            await workspace.remove(path)
        else:
            await workspace.write(path, data)
        workspace.seen.pop(path, None)                   # restored files must be read again before an edit
    snapshots.drop_from(target)
    return ToolResult("Remote changes undone. Files restored:\n" + "\n".join(f"- {line}" for line in lines))


HANDLERS: dict[str, Any] = {"run_shell": run_shell, "shell_session": shell_session, "run_tests": run_tests,
                            "undo_changes": undo_changes}
