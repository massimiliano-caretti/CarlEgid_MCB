"""
Destructive command guard.

Before run_shell, shell_session and run_python execute anything, the action is classified:
irreversible or wide-impact operations need an EXPLICIT per-action confirmation of the user,
with a preview of what would be lost. That confirmation is asked even with "Approve all",
"Always allow" or an allow path rule: only the dedicated "Yes, do it" of the dialog counts
(decision CONFIRM_DESTRUCTIVE, see permissions/permission_manager.py). Contexts with nobody to
confirm (automations, Telegram, the OpenAI/Anthropic-compatible API, a CLI without a terminal)
never send that decision, so there the action is refused with a clear message.

Classification is shell-aware, never a regex over the raw text:

  parse_shell()   a small bash lexer: quotes, escapes, comments, here-documents, operators
                  (&& || ; | & newlines), subshells ( ), groups { }, command substitutions
                  $(...) and `...` (also inside double quotes), process substitutions <(...),
                  redirections with file descriptors (2>&1, &>, >>)
  unwrap()        removes what only wraps the real command: VAR=x prefixes, sudo/doas, env,
                  nohup, nice, timeout, time, command, exec, stdbuf, ionice, busybox, xargs, watch,
                  flock, su/runuser -c, script -c, parallel, systemd-run, strace, taskset... ;
                  follows bash -c / sh -c / eval strings, python -c code, trap handlers, brace
                  expansion of the command word ({rm,-rf,x}) and the program a shell or python
                  reads on stdin (echo '...' | bash, bash <<EOF, bash <<< '...'); commands run
                  through ssh / chroot are always asked (their paths are not the local ones)
  python_*()      run_python: the AST of the script; subprocess/os.system calls are classified
                  like shell commands, shutil.rmtree / os.remove / Path.unlink like rm, SQL
                  strings passed to execute() like database statements

Detected operations (each is evaluated against the real files and repositories, with the paths
resolved from the folder the command runs in, `cd` included):

  recursive deletes outside the chat's working folder (rm -r, find -delete / -exec rm, shutil.rmtree),
  plain deletes outside the working folder, the open project and the temp folder,
  git reset --hard, git clean -f, git push --force (and +refspec, --delete, --mirror), git branch -D,
  git checkout/restore that discard uncommitted work, git stash drop/clear,
  DROP / TRUNCATE / DELETE without WHERE / ALTER ... DROP on databases,
  mkfs / wipefs / partitioning, dd onto devices or existing files, recursive chmod/chown outside the project,
  `> file` / tee / truncate on existing non-empty files that are not tracked-and-clean in git,
  package uninstalls, kill/pkill/killall of processes not started by CarlEgid, shutdown/reboot,
  rsync --delete into a non-empty folder (--remove-source-files like a delete), mv/cp onto existing files,
  sed -i / perl -pi without backup on files outside the project, tar --remove-files.

Variables: a target is expanded with the environment, the variables the tools add (CARLEGID_SCRATCH,
PWD = the command's folder) and the plain assignments earlier in the same line (`f=out.log; rm $f`); a name bound
by for/read/getopts or assigned twice stays unknown. A shell line whose rm / xargs rm / output redirection (> or >>)
target cannot be known asks the explicit confirmation; a resolved target is judged by its real path (a redirection
through a variable outside the working folder, the project and the temp folder is confirmed). An unresolved `cd $X`
keeps the previous folder (unchanged); run_python values keep the previous rules.

Low false positives: an operation that would lose nothing (rm of missing paths, git clean with nothing
to clean, reset/checkout with no uncommitted changes, branch -D of a merged branch, pkill matching only
CarlEgid's own processes) runs without the dialog; deleting ignored build output inside a project
(e.g. `rm -rf build/`) gets a lighter "will delete N files in build/" confirmation.

Deletion guard (safety.deletion_guard, on by default; security/user_files.py): CarlEgid never deletes, empties or
moves away a USER file or folder without the explicit confirmation. With it on, the "free" deletes above shrink to
CarlEgid's own paths (the chat's scratch / scripts / logs, the data folder's caches and logs, what CarlEgid created
in this turn): a plain delete in the project or in the chat's outputs asks too, so do rmdir, git rm, git worktree remove, emptying
redirections (`> f`, `: > f`, truncate, cp /dev/null), a move of the user's files into a temporary or CarlEgid folder,
os.rmdir / Path.rmdir / send2trash / shutil.move in Python. What a confirmation approves (approved_of) is handed to
the deletion snapshot (deletion_net.py, deletion_runtime.py), which puts back anything else a command deleted and
keeps the approved deletes in the trash. A user connected from the network is refused without a dialog.
One narrow exception (safety.reversible_project_deletes, reversible_deletes.py): a single file of the open project that
git tracks, with no uncommitted changes and held by the turn's git snapshot, is deleted or moved without the dialog,
approved for the snapshot and recorded in the turn's restore point (the undo card lists it). A refusal tells the model
why, and points to refactor(action='move') when the intent looks like a move.

Layout (this module is the public facade: everything below is re-exported, `from destructive_guard import X`
keeps working):

  shell_parse.py         the bash lexer (SimpleCommand, parse_shell)
  shell_unwrap.py        wrappers, nested shells, brace expansion, stdin programs (Invocation, split_command)
  destructive_rules.py   structural detection per command family and for Python code (Candidate,
                         shell_candidates, python_candidates)
  destructive_model.py   preview titles and limits, GuardEnv, Finding, Assessment, shared file-system/git helpers
  destructive_eval.py    evaluation against the real files and repositories (evaluate, assess_shell, assess_python)
  destructive_guard.py   integration with the tools and the permission manager (guard_tool_call, session_cwd,
                         is_candidate)
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING

from engine.core.i18n import mark, msg

# Re-exports: the public API and the helpers other modules and tests use through this facade
from engine.security.guards.destructive_eval import (  # noqa: F401
    _all_ignored, _display, _evaluate_chmod, _evaluate_dd, _evaluate_delete, _evaluate_find, _evaluate_git,
    _evaluate_inplace, _evaluate_kill, _evaluate_overwrite, _evaluate_push, _evaluate_rsync, _evaluate_sql,
    _evaluate_truncate, _expand_targets, _find_matches, _carlegid_pids, _measure, _process_name, _repo_for,
    _sqlite_counts, _status_lines, _tracked_clean, assess_candidates, assess_python, assess_shell, evaluate)
from engine.security.guards.destructive_model import (  # noqa: F401
    BUILD_DIR_NAMES, GIT_TIMEOUT_S, PREVIEW_PATHS, SEVERITY_FULL, SEVERITY_LIGHT, T_BRANCH, T_CHMOD, T_CLEAN,
    T_COMMITS_RESET, T_DELETE, T_DELETE_LIGHT, T_DELETE_UNKNOWN, T_DISK, T_GENERIC, T_KILL, T_POWER, T_PUSH,
    T_PUSH_UNKNOWN, T_SQL, T_STASH, T_TRUNCATE, T_UNCOMMITTED, T_UNINSTALL, WALK_LIMIT, WALK_SECONDS, WARNING_FULL,
    WARNING_LIGHT, Assessment, Finding, GuardEnv, _critical, _git, _inside, _is_build_output, git_toplevel,
    human_size)
from engine.security.guards.destructive_rules import (  # noqa: F401
    _RSYNC_VALUE, _TAR_VALUE_FLAGS, DISK_TOOLS, KILL_TOOLS, POWER_TOOLS, SHELL_STRING_FUNCTIONS, SQL_CLIENTS,
    SQL_DESTRUCTIVE, SQL_METHODS, SUBPROCESS_FUNCTIONS, Candidate, _dotted, _find_candidate, _git_candidates,
    _kill_candidate, _literal_text, _operands, _overwrite_candidate, _perl_inplace_files, _rsync_candidates,
    _sed_inplace_files, _short_flags, _sql_statements, _tar_members, _uninstall, detect, python_candidates,
    shell_candidates, shlex_split)
from engine.security.shell.shell_parse import (  # noqa: F401
    _OPERATORS, _REDIRECTS, _SEPARATORS, FUNCTION_HEADER, MAX_DEPTH, SimpleCommand, _backtick_end, _matching_paren,
    _skip_double_quoted, parse_shell)
from engine.security.shell.shell_unwrap import (  # noqa: F401
    _ENV_VALUE, _FLOCK_VALUE, _IONICE_VALUE, _NICE_VALUE, _PARALLEL_VALUE, _SSH_VALUE, _STDBUF_VALUE, _SUDO_VALUE,
    _TIMEOUT_VALUE, _XARGS_VALUE, ASSIGNMENT, KEYWORDS_NO_COMMAND, KEYWORDS_SKIPPED, MAX_BRACE_WORDS, PYTHONS, SHELLS,
    SIMPLE_WRAPPERS, Invocation, _only_redirects, _option_value, _python_c_argument, _reads_stdin, _reparse,
    _shell_c_argument, _skip_options, _unwrap_runner, brace_expand, split_command, stdin_text, unwrap)
from engine.core.service_views import PermissionsSandbox

if TYPE_CHECKING:
    from engine.tools.framework.base import Tool, ToolContext, ToolResult

logger = logging.getLogger(__name__)

# Tools guarded here (the permission manager defers their normal dialog to the guard when a candidate is found)
GUARDED_TOOLS = {"run_shell", "shell_session", "run_python", "python_session",
                 "git_bisect"}                    # its test command is a shell line run at every bisect step
# Windows without Git Bash: the command lines run in PowerShell, which the lexer above does not understand, or in
# WSL bash, whose paths are not this machine's. They are never run unchecked: every one asks the explicit
# confirmation (engine/core/os_support.shell_is_parsed).
T_UNPARSED_SHELL = mark("{shell} command (not analysed for destructive actions): {command}")


def _unparsed_shell(tool_name: str, arguments: dict) -> bool:
    """A shell command line that the guard cannot judge on this machine (PowerShell, WSL); False on Linux / macOS."""
    if tool_name not in ("run_shell", "shell_session", "git_bisect"):
        return False
    if tool_name == "shell_session" and arguments.get("action") not in ("run", "start"):
        return False
    from engine.core.platform.os_support import shell_is_parsed

    return not shell_is_parsed()


# ---------------------------------------------------------------------------
# Integration with the tools and the permission manager
# ---------------------------------------------------------------------------

def candidates_for_tool(tool_name: str, arguments: dict) -> list[Candidate]:
    """Structural check only (no file access): used by the permission manager to defer its dialog to the guard."""
    if _unparsed_shell(tool_name, arguments):
        return [Candidate("unknown", Invocation([]), data={"text": str(arguments.get("command") or "")})]
    try:
        if tool_name in ("run_shell", "git_bisect"):
            return shell_candidates(str(arguments.get("command") or ""))
        if tool_name == "shell_session" and arguments.get("action") in ("run", "start"):
            return shell_candidates(str(arguments.get("command") or ""))
        if tool_name in ("run_python", "python_session"):
            return python_candidates(str(arguments.get("code") or ""))
    except Exception as exc:                                    # fail closed: what cannot be analysed is asked
        logger.warning("Destructive guard: parse failed for %s, asking explicit confirmation: %s", tool_name, exc)
        text = str(arguments.get("code") or arguments.get("command") or "")
        return [Candidate("unknown", Invocation([]), data={"text": text})]
    return []


def is_candidate(tool_name: str, arguments: dict) -> bool:
    return tool_name in GUARDED_TOOLS and bool(candidates_for_tool(tool_name, arguments))


REFUSED_NOT_CONFIRMABLE = (
    "DESTRUCTIVE ACTION REFUSED: {what}. It runs only after the user explicitly confirms it in the CarlEgid window: it is "
    "never approved automatically, and it cannot be approved from automations, Telegram, the API or a CLI without a "
    "terminal. Do not retry it in another form: tell the user what you wanted to do and why, so they can do it themselves "
    "or confirm it from the interface.")
# A refusal whose hint names a form that works (reversible_deletes.py: refactor(action='move') for a move): the model
# is told why and pointed to it, never told that no other form exists
REFUSED_WITH_PERMITTED_FORM = (
    "DESTRUCTIVE ACTION REFUSED: {what}. It runs only after the user explicitly confirms it in the CarlEgid window: it is "
    "never approved automatically, and it cannot be approved from automations, Telegram, the API or a CLI without a "
    "terminal. {hint}")
REFUSED_DENIED = (
    "the user DENIED this destructive action ({what}). Do not retry it or work around it (no other command, script or "
    "tool that does the same): propose a safer alternative or ask the user.")


def session_cwd(context: "ToolContext") -> Path:
    """Current folder of the chat's persistent terminal (the project when it has not started yet)."""
    manager = getattr(context.services, "shells", None)
    session = getattr(manager, "_sessions", {}).get(context.conversation_id) if manager is not None else None
    process = getattr(session, "process", None)
    if process is not None and getattr(process, "returncode", 0) is None:
        tracked = getattr(session, "cwd", "")          # reported by the shell itself (a sandboxed shell's pid is bwrap's)
        if isinstance(tracked, str) and tracked and os.path.isdir(tracked):
            return Path(tracked)
        from engine.core.platform.os_support import process_cwd

        found = process_cwd(process.pid)                # /proc on Linux, psutil elsewhere when installed
        if found is not None:
            return found
    return context.code_root


def env_for(context: "ToolContext", cwd: Path) -> GuardEnv:
    workspace = None
    try:
        workspace = context.workspace.resolve()
    except Exception as exc:
        logger.debug("Workspace not resolved for the destructive guard: %s", exc)
    project = context.project_root.resolve() if context.project_root else None
    # The variables the tools add to the command's environment (run_shell / shell_session: CARLEGID_SCRATCH)
    from engine.coding.workspace.scratch import SCRATCH_FOLDER
    variables = {"CARLEGID_SCRATCH": str(workspace / SCRATCH_FOLDER)} if workspace is not None else {}
    from engine.security.guards.user_files import guard_enabled
    return GuardEnv(cwd=Path(cwd).resolve(), workspace=workspace, project_root=project,
                    conversation_id=context.conversation_id, services=context.services, variables=variables,
                    deletion_guard=guard_enabled(context.services))


async def guard_tool_call(tool: "Tool", arguments: dict, context: "ToolContext", *, command: str | None = None,
                          code: str | None = None, cwd: Path | None = None,
                          cells: list[str] | None = None) -> "ToolResult | None":
    """
    Hook called by the guarded tools right before they execute. None = go ahead; otherwise the refusal to return.
    `cells` are notebook code cells (IPython: shell lines and %%bash cells too, review 2026-10-29).
    """
    import asyncio

    from engine.tools.framework.base import ToolResult

    permissions = getattr(context.services, "permissions", None)
    deferred = bool(permissions and hasattr(permissions, "take_deferred")
                    and permissions.take_deferred(context.conversation_id, tool.name, arguments))
    env = env_for(context, cwd or context.code_root)
    try:
        if code is None and _unparsed_shell(tool.name, {"action": "run", **arguments}):
            text = command or ""
            from engine.core.platform.os_support import resolve_shell

            assessment = Assessment([Finding("unknown", text, msg(T_UNPARSED_SHELL, shell=resolve_shell().label,
                                                                    command=text[:120]))])
        elif cells is not None:
            from engine.security.guards.destructive_notebook import notebook_candidates

            assessment = await asyncio.to_thread(lambda: assess_candidates(notebook_candidates(cells), env))
        elif code is not None:
            assessment = await asyncio.to_thread(assess_python, code, env)
        else:
            assessment = await asyncio.to_thread(assess_shell, command or "", env)
    except Exception as exc:                                    # fail closed: an analysis error is not "nothing destructive"
        logger.warning("Destructive guard failed on %s, asking explicit confirmation: %s", tool.name, exc)
        text = code if code is not None else "\n".join(cells) if cells is not None else (command or "")
        assessment = Assessment([Finding("unknown", text, msg(T_GENERIC, command=text[:120]))])
    if not assessment.requires_confirmation:
        if deferred:
            # The normal dialog was skipped for the guard: nothing destructive after all, so ask it now
            services: PermissionsSandbox = context.services
            caution = services.guard.for_conversation(context.conversation_id).decision_for(tool.name, tool.group)
            settled: dict = {}
            allowed = await permissions.request(
                context.conversation_id, tool.name, arguments, tool.permission_summary(arguments), context.emit,
                force_ask=True, always_ask=caution.always_ask, warning=caution.warning, destructive_checked=True,
                report=settled)
            if not allowed:
                from engine.security.permissions.denial_memory import (DENIED_PERMISSION, UNANSWERED_PERMISSION,
                                                                       remember)
                expired = settled.get("by") == "expired"
                if settled.get("by") != "stopped":         # agent.denial_memory: not proposed again this turn
                    await remember(tool, arguments, context, expired=expired)
                return ToolResult.failure(UNANSWERED_PERMISSION if expired else DENIED_PERMISSION)
        if assessment.reversible:
            _approve_reversible(tool, arguments, context, assessment, env)
        return None
    return await confirm_assessment(tool, arguments, context, assessment)


def _approve_reversible(tool: "Tool", arguments: dict, context: "ToolContext", assessment: Assessment,
                        env: GuardEnv | None = None) -> None:
    """
    Reversible project deletes (reversible_deletes.py) run without a dialog: they are handed to the deletion
    snapshot as approved (it would put them back otherwise) and their originals go into the turn's restore point, so
    the undo card lists them.
    """
    from engine.security.guards import reversible_deletes
    from engine.security.permissions.permission_manager import PermissionManager

    key = PermissionManager._deferral_key(context.conversation_id, tool.name, arguments)
    approved = _confirmed.get(key) or approved_of(assessment)
    for path in assessment.reversible:
        if not approved.covers(Path(path)):
            approved.paths.append(Path(path))
    _confirmed[key] = approved
    while len(_confirmed) > 200:
        _confirmed.pop(next(iter(_confirmed)))
    reversible_deletes.record(env or env_for(context, context.code_root), [Path(p) for p in assessment.reversible])


def _refused(template: str, assessment: Assessment) -> str:
    """The refusal for the model: the reasons and the permitted form when one exists."""
    what = assessment.describe()
    hint, permitted = assessment.hint()
    if permitted:
        return REFUSED_WITH_PERMITTED_FORM.format(what=what, hint=hint)
    text = template.format(what=what)
    return f"{text} {hint}" if hint else text


REFUSED_NETWORK_USER = (
    "DESTRUCTIVE ACTION REFUSED: {what}. A user connected from the network cannot delete, empty or move away files: "
    "only the owner of this computer can confirm it, from the CarlEgid window of this computer.")
# (conversation, tool, arguments) -> what the user confirmed deleting (deletion_net.Approved), taken by the snapshot
_confirmed: dict[tuple[str, str, str], object] = {}


def approved_of(assessment: Assessment):
    """What a confirmed assessment approves deleting: the listed paths, or any delete when they cannot be listed."""
    from engine.security.guards.deletion_net import Approved

    approved = Approved()
    for finding in assessment.blocking:
        if finding.kind in ("sql", "kill", "power", "uninstall", "chmod", "unprotected"):
            continue                                           # no file disappears
        if finding.targets is None:
            approved.everything = True
        else:
            approved.paths.extend(Path(target) for target in finding.targets)
    approved.paths.extend(Path(path) for path in assessment.reversible if Path(path) not in approved.paths)
    return approved


def take_confirmed(context: "ToolContext", tool_name: str, arguments: dict):
    """What the user confirmed deleting for this call (once); None = nothing confirmed."""
    from engine.security.permissions.permission_manager import PermissionManager

    return _confirmed.pop(PermissionManager._deferral_key(context.conversation_id, tool_name, arguments), None)


async def confirm_assessment(tool: "Tool", arguments: dict, context: "ToolContext",
                             assessment: Assessment) -> "ToolResult | None":
    """
    The explicit destructive confirmation of an assessment (None = confirmed: go ahead; otherwise the refusal).
    Never approved by "Approve all", "Always allow", path rules, presets, toolboxes, custom agents, recipes or
    automations (permission_manager.confirm_destructive); refused without a dialog for a user connected from the
    network. The paths it approves are kept for the deletion snapshot (take_confirmed).
    """
    from engine.security.permissions.permission_manager import PermissionManager
    from engine.tools.framework.base import ToolResult

    what = assessment.describe()
    if getattr(context, "restricted", False):
        return ToolResult.failure(REFUSED_NETWORK_USER.format(what=what))
    permissions = getattr(context.services, "permissions", None)
    if permissions is None or not hasattr(permissions, "confirm_destructive"):
        return ToolResult.failure(_refused(REFUSED_NOT_CONFIRMABLE, assessment))
    outcome = await permissions.confirm_destructive(
        context.conversation_id, tool.name, arguments, tool.permission_summary(arguments), assessment.preview(),
        context.emit)
    if outcome == "confirmed":
        key = PermissionManager._deferral_key(context.conversation_id, tool.name, arguments)
        _confirmed[key] = approved_of(assessment)
        while len(_confirmed) > 200:
            _confirmed.pop(next(iter(_confirmed)))
        if assessment.reversible:
            _approve_reversible(tool, arguments, context, assessment)
        return None
    if outcome == "denied":                                    # agent.denial_memory: what it deletes, for the turn
        from engine.security.permissions.denial_memory import remember
        await remember(tool, arguments, context, deletes=approved_of(assessment).paths)
        # A denial is never answered with another form of the same action (no refactor pointer here)
        return ToolResult.failure(REFUSED_DENIED.format(what=what))
    return ToolResult.failure(_refused(REFUSED_NOT_CONFIRMABLE, assessment))


def preview_json(assessment: Assessment) -> str:
    """Compact text of a preview (CLI, logs)."""
    return json.dumps(assessment.preview(), ensure_ascii=False)
