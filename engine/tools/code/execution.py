"""
Execution tools: Python scripts, shell commands, library installation.

The agent works in the working folder of the chat (data/workspace/<chat>/):
    scripts/    the scripts it writes (kept: they can be read again and reused)
    outputs/    where it must save the results (PDFs, slides, images, ...)
    downloads/  files downloaded from the Internet

The scripts run in the Python environment dedicated to the agent (separate from
the engine's one, so the libraries it installs cannot break it). Every new or
modified file in the working folder is shown in the chat.
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import time
from datetime import datetime
from pathlib import Path

from engine.coding.analysis.output_digest import command_observation
from engine.coding.workspace.scratch import scratch_dir
from engine.core.i18n import msg
from engine.storage.output_names import free_file
from engine.core.platform.processes import terminate_process_group  # noqa: F401  (re-exported: the old import path)
from engine.security.guards.deletion_runtime import net_guard, open_net, settle_into
from engine.security.guards.destructive_guard import guard_tool_call
from engine.tools.code import shell_outcome, shell_receipts
from engine.tools.framework.path_repair import repair_chat_ids_in_text
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.base import ERROR_EXECUTION, PROJECT_FILES, Tool, ToolContext, ToolResult, changed_files, snapshot_files, space_path_hint
from engine.sandbox.core.process import (OUTPUT_HEAD_BYTES, OUTPUT_TAIL_BYTES, READ_CHUNK, CappedOutput,  # noqa: F401
                                         read_capped, run_process)
from engine.sandbox.core import (PURPOSE_INSTALL, PURPOSE_SCRIPT, PURPOSE_SHELL, call_sandbox, complete_home_deletes, gpu_wanted,
                                  plan_for, run_sandboxed)
from engine.core.service_views import SettingsView


# ---------------------------------------------------------------------------
# Running processes
# ---------------------------------------------------------------------------

def escaped_lines(code: str) -> str | None:
    """
    A script written on ONE line with its line breaks as the two characters backslash + n (lfm2.5:8b: "import os\\npath
    = ...\\nif os.path.exists(path):" -> SyntaxError at line 1): the script with real line breaks, only when it has
    none, does not compile as written and compiles that way; None otherwise.
    """
    if "\n" in code.strip() or "\\n" not in code:
        return None
    try:
        compile(code, "<script>", "exec")
        return None
    except SyntaxError:
        pass
    fixed = code.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "\t")
    try:
        compile(fixed, "<script>", "exec")
    except SyntaxError:
        return None
    return fixed


def output_log_path(context: ToolContext, stem: str) -> Path:
    """Where the full output of a long command is saved (working folder of the chat, logs/)."""
    return context.workspace / "logs" / f"{datetime.now():%Y%m%d_%H%M%S_%f}_{stem}.log"


def format_process_result(code: int, output: str, limit: int, produced: list[Path], log_path: Path | None = None) -> ToolResult:
    # Terminal escapes removed; smart reduction: tracebacks without the library frames, error lines kept and,
    # when the output is longer than the limit, head/tail view with the full log saved in log_path
    text = f"Exit code: {code}\n--- output ---\n{command_observation(output.strip() or '(no output)', limit, log_path)}"
    if produced:
        text += "\n--- produced files ---\n" + "\n".join(str(p) for p in produced)
    return ToolResult(text, ok=(code == 0), files=produced)


CHAT_OWN_FOLDERS = ("outputs", "downloads", "scripts", "scratch", "logs")


def misplaced_project_files(produced: list[Path], workspace: Path, context: ToolContext) -> str:
    """
    A coding chat (a project open) whose shell command created files in CarlEgid's own folder of the chat outside its
    outputs/downloads/scripts/scratch/logs: project code written there never reaches the folder open in the editor
    (write_file refuses such paths, a shell redirection did not). "" otherwise.
    """
    project = getattr(context, "project_root", None)
    if not project or Path(project).resolve() == workspace.resolve():
        return ""
    stray = []
    for path in produced:
        try:
            relative = path.resolve().relative_to(workspace.resolve())
        except ValueError:
            continue
        if relative.parts and relative.parts[0] not in CHAT_OWN_FOLDERS:
            stray.append(path)
    if not stray:
        return ""
    return (f"WARNING: these files are in CarlEgid's own folder of this chat, not in the open project {project}: "
            + ", ".join(str(p) for p in stray[:5])
            + f". Write the project's files under {project} (move these there).")


# The stamps of earlier saves at the start of a name: a fix of "20260101_101010_..._drawing.py" passed back as
# its filename kept every stamp and grew one more each round (measured: five stamps); a script keeps ONE
EARLIER_STAMPS = re.compile(r"^(?:\d{8}_\d{6}_)+")


def new_script_path(folder: Path, stem: str) -> Path:
    """A new script file in `folder` named by time and stem: two scripts of the same second never overwrite each other;
    the stamps of earlier saves at the start of `stem` are dropped (one stamp, the new one)."""
    base = f"{datetime.now():%Y%m%d_%H%M%S}_{EARLIER_STAMPS.sub('', stem) or 'script'}"
    return free_file(folder, base, ".py", mkdir=False)


def shell_cwd(raw: str, context: ToolContext) -> Path:
    """
    Folder of a run_shell call: "cwd" with "~" expanded, a relative one from the open project (or the working
    folder), like every other path of the tools; no "cwd" = the open project (or the working folder).
    """
    text = os.path.expanduser(raw.strip())
    if not text:
        return context.code_root
    return Path(text) if os.path.isabs(text) else context.code_root / text


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

# The helper modules the agent's scripts can import (carlegid_data.load for SPSS/Stata/SAS/MATLAB/R files): after
# the project on PYTHONPATH, so a module of the project with the same name always wins
DATA_PYLIB = Path(__file__).resolve().parents[2] / "sandbox" / "helpers" / "pylib"


class RunPythonTool(Tool):
    name = "run_python"
    visual_output = "any"                     # looked at before it is told (loop/visual_check.py)
    visual_repair = True
    path_scope = "shell"
    path_arguments = ()
    default_path = "."
    group = "code"
    description = (
        "Saves a Python script in scripts/ and runs it in the agent's Python environment: data analysis, charts, "
        "images, PDF / Office files, any task code can solve. Shell: run_shell; kept state: python_session; missing "
        "library: install_package. Sandboxed, in the open project (or working folder): results in outputs/, probes in "
        "$CARLEGID_SCRATCH; network only with network=true (asks). Returns exit code, output and files."
    )
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True)
    input_schema = {
        "type": "object",
        "properties": {
            "code": {"type": "string", "description": "Complete Python code to run"},
            "filename": {"type": "string", "default": "script.py", "description": "e.g. 'remove_background.py'"},
            "network": {"type": "boolean", "description": "Needs the Internet (asks)"},
            "network_reason": {"type": "string", "description": "Why"},
            "gpu": {"type": "boolean", "description": "Needs the GPU (auto for GPU imports)"},
        },
        "required": ["code"],
    }
    # Failed scripts repaired with edits (engine/tools/code/script_repair.py, agent.script_repair_by_edit): off = as before
    repair_edits = False

    def set_repair_edits(self, on: bool) -> None:
        """Turns the `edits` argument and the repair hint on or off (the schema follows: off = the original one)."""
        from engine.tools.code import script_repair

        self.repair_edits = bool(on)
        self.input_schema = script_repair.with_edits(type(self).input_schema) if on else type(self).input_schema

    def expand_arguments(self, arguments: dict, context: ToolContext) -> dict:
        """A call with edits or a path instead of code, with the full code, before the permission checks read it."""
        if not self.repair_edits:
            return arguments
        from engine.tools.code import script_repair
        return script_repair.expand_call(arguments, context)

    async def prepare(self, arguments: dict, context: ToolContext) -> str:
        """Before the dialog: a script that runs a server is not run here (server_launch.py: shell_session start)."""
        from engine.tools.code import server_launch
        return server_launch.python_refusal(arguments)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Run the Python script '{filename}':\n\n{code}",
                   filename=arguments.get("filename", "script.py"), code=arguments.get("code", ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        repaired_from = previous = None
        from engine.tools.code import missing_imports, script_repair
        if self.repair_edits:
            arguments = script_repair.expand_call(arguments, context)          # not expanded yet (direct call)
            if arguments.get(script_repair.ERROR_KEY):
                return ToolResult.failure(str(arguments[script_repair.ERROR_KEY]))
            repaired_from = arguments.get(script_repair.SOURCE_KEY)
            previous = None if repaired_from else script_repair.last_script(context.workspace)
        code = str(arguments.get("code", ""))
        if not code.strip():
            return ToolResult.failure("empty code")
        code, repaired = repair_chat_ids_in_text(code, context)      # a mistyped id of this chat's folder
        lines = escaped_lines(code)
        if lines is not None:
            code = lines                                          # never "True" printed as a note
        if not arguments.get(script_repair.PATH_KEY):             # a file runs as it is
            code, imported = missing_imports.add(code)            # before the guard: it reads what will run
            repaired = "\n".join(note for note in (repaired, imported) if note)
        # `arguments` stay the ones the permission step saw: its deferral, approval and grants are keyed by them (review
        # 2026-10-29: rewritten ones missed the key, the dialog was skipped and the approved access dropped)
        refusal = await guard_tool_call(self, arguments, context, code=code)     # destructive actions: explicit confirmation
        if refusal:
            return refusal
        workspace = context.workspace
        stem = re.sub(r"[^\w\-]+", "_", Path(arguments.get("filename") or "script").stem) or "script"
        script = new_script_path(workspace / "scripts", stem)
        script.write_text(code, encoding="utf-8")

        services: SettingsView = context.services
        settings = services.settings.agent
        limit = turn_limit(context, settings.command_timeout_s)
        if limit.too_short:
            return not_started("The script was", context)
        await context.status(msg("Running {name}", name=script.name))
        before = snapshot_files(workspace)
        # Sandbox (tools/sandbox.py): writes only in the working folder, the scratch folder and the open project,
        # plus exactly the outside paths / network the user approved for this call (permissions/impact.py)
        opened = call_sandbox(context, self.name, arguments)
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, writable=opened.writable, readable=[*opened.readable, script.parent],
                        cwd=context.code_root, network=opened.network, network_reason=opened.network_reason,
                        gpu=gpu_wanted(settings, arguments.get("gpu"), code), isolate=opened.isolate,
                        host_reasons=opened.host_reasons)
        # Deletion snapshot of the user's trees (security/deletion_runtime.py): what the script deletes without the
        # user's explicit confirmation (getattr / exec / base64 included) is put back after it
        net, refusal = await open_net(self, arguments, context, plan)
        if refusal:
            return refusal
        from engine.tools.code.python_shims import interpreter   # the project's venv, as run_tests (one Python)
        async with net_guard(net):                      # settled also when the run fails or is stopped
            run = await run_sandboxed(plan, [interpreter(context) or str(settings.python_executable), str(script)],
                                      context.code_root,
                                      limit.seconds, workspace=workspace,
                                      dependency_root=context.project_root,
                                      extra_env={"PYTHONPATH": _python_path(context.code_root, arguments),
                                                 "CARLEGID_SCRATCH": str(scratch_dir(context))},
                                      label=script.name)
        after = snapshot_files(workspace)
        produced = changed_files(before, after, root=workspace)
        result = format_process_result(run.code, run.output, settings.max_tool_output_chars, produced,
                                       output_log_path(context, script.stem))
        compact = run.code == 0 and getattr(settings, "coding_compact_results", False)   # the path matters on a failure
        saved = "" if compact else f"Script saved in: scripts/{script.name}\n"
        result.output = f"{saved}{result.output}" + (f"\n{run.note()}" if run.note() else "")
        result.output += cut_note(limit, context, run.code, run.output)
        from engine.tools.code.server_launch import stopped_note
        if stopped := stopped_note(run.output):          # a server stopped at the time limit: not running
            result.output += f"\n{stopped}"
        if repaired:
            result.output = f"{repaired}\n{result.output}"
        completed = complete_home_deletes(opened, run.output, plan)        # approved deletes of HOME entries
        if completed:
            result.output += f"\n{completed}"
        if self.repair_edits:
            result.output = _repair_notes(result, script, code, repaired_from, previous, arguments)
        result = await settle_into(net, result)
        if result.ok:                                   # the files it deleted stay deleted (SG-2)
            result.receipts = shell_receipts.deleted(before, after, workspace)
        return result


def _python_path(code_root: Path, arguments: dict) -> str:
    """PYTHONPATH of a script: a file run by path keeps its neighbours importable, as if it ran where it lies."""
    from engine.tools.code.script_repair import PATH_KEY

    folders = [str(code_root), str(DATA_PYLIB)]
    if arguments.get(PATH_KEY):
        folders.insert(0, str(Path(str(arguments[PATH_KEY])).parent))
    return os.pathsep.join(folders)


def _repair_notes(result: ToolResult, script: Path, code: str, repaired_from: str | None, previous: Path | None,
                  arguments: dict) -> str:
    """The output of a run with script repair on: what was fixed, the edits hint on failure, the repeat hint."""
    from engine.tools.code import script_repair

    output = result.output
    if repaired_from:
        output = f"Script fixed with {len(arguments.get('edits') or [])} edit(s) of {repaired_from}\n{output}"
    repeated = False
    if previous is not None and previous != script and not arguments.get(script_repair.PATH_KEY):
        try:
            repeated = script_repair.near_copy(previous.read_text(encoding="utf-8", errors="replace"), code)
        except OSError:
            repeated = False
    if not result.ok:
        return output + script_repair.failure_hint(script, repeated)
    return output + script_repair.REPEAT_HINT if repeated else output


# pip into the user's site from the sandbox: ~/.local is read-only there ("OSError:
# [Errno 30] Read-only file system: '/home/<user>/.local/lib/python3.13/site-packages/soupsieve'")
READ_ONLY_SITE = re.compile(r"(?:Read-only file system|File system in sola lettura|Errno 30)[^\n]*site-packages")
READ_ONLY_SITE_NOTE = ("Next step: the user's site-packages (~/.local) is read-only in the sandbox: install with "
                       "install_package (it installs into the environment run_python and the project use), or make a "
                       "virtual environment in the project once and use it: python -m venv \"{root}/.venv\" && "
                       "\"{root}/.venv/bin/pip\" install <packages> (then run the code with \"{root}/.venv/bin/python\").")
def _space_folders(context: ToolContext) -> list[Path | None]:
    """The folders whose paths a shell line may name unquoted (the data folder last)."""
    services: SettingsView = context.services
    return [context.workspace, context.project_root, services.settings.paths.data_dir]


MIN_CALL_TIMEOUT_S, MAX_CALL_TIMEOUT_S = 5.0, 3600.0


def turn_limit(context: ToolContext, seconds: float, asked: bool = False):
    """The call's time under the caller's time budget of the turn (turn_deadline.Limit; the same seconds without one):
    a share of the time left, or all of it but the closing step when the call asked for its own time."""
    from engine.agents.strategy import turn_deadline
    return turn_deadline.limit(context, seconds, share=1.0 if asked else turn_deadline.SCRIPT_SHARE)


def not_started(what: str, context: ToolContext) -> ToolResult:
    """Too little of the turn is left for this run ("Exit code: -1": a test command counts as not run, not as failed)."""
    from engine.agents.strategy import turn_deadline
    return ToolResult.failure(f"{turn_deadline.not_started(what, context)}\nExit code: -1")


def cut_note(limit, context: ToolContext, code: int | None, output: str) -> str:
    """The lines of a run the turn's time stopped ("" for any other end)."""
    from engine.agents.strategy import turn_deadline
    return f"\n{turn_deadline.stopped_text(limit, context)}" if limit.cut(code, output) else ""


def call_timeout(arguments: dict, default: float) -> float:
    """run_shell's timeout_s (5-3600 s; a long build or test run asks for more, a quick probe for less) or the setting."""
    try:
        asked = float(arguments.get("timeout_s"))
    except (TypeError, ValueError):
        return default
    return min(max(asked, MIN_CALL_TIMEOUT_S), MAX_CALL_TIMEOUT_S)


class RunShellTool(Tool):
    name = "run_shell"
    group = "code"
    description = (
        "Runs one shell command line (bash; Windows: Git Bash / WSL, else PowerShell), sandboxed, in the open "
        "project unless cwd; returns exit code and output. Python: run_python; shell: shell_session; tests: "
        "run_tests; packages: install_package, not pip. Network only with network=true (asks). Probes in "
        "$CARLEGID_SCRATCH. Quote paths with spaces."
    )
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True)
    input_schema = {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "Command line"},
            "cwd": {"type": "string", "description": "Folder"},
            "network": {"type": "boolean", "description": "Needs the Internet (asks)"},
            "network_reason": {"type": "string", "description": "Why"},
            "gpu": {"type": "boolean", "description": "Needs the GPU"},
            "timeout_s": {"type": "integer", "description": "Seconds before it is stopped (5-3600)"},
        },
        "required": ["command"],
    }
    path_scope = "shell"
    QUOTED_KEY = "_quoted_path"          # a path expand_arguments quoted: run() tells the model

    def expand_arguments(self, arguments: dict, context: ToolContext) -> dict:
        """
        Known paths with spaces quoted before the permission checks read the line (else an unquoted "/home/x/
        SOME PROJECTS/..." is refused as a write to "/home/x/SOME" before run() can quote it).
        """
        from engine.tools.framework.shell_quoting import quote_known_paths

        command, quoted = quote_known_paths(str(arguments.get("command", "")), _space_folders(context))
        return {**arguments, "command": command, self.QUOTED_KEY: quoted[0]} if quoted else arguments

    async def prepare(self, arguments: dict, context: ToolContext) -> str:
        """Before the dialog: a line that only pip-installs names is answered, never run (install_check.shell_preflight)."""
        from engine.tools.code import install_check, server_launch
        command = str(arguments.get("command", ""))
        try:
            cwd = shell_cwd(str(arguments.get("cwd") or ""), context)
        except Exception:                                # a help: the dialog and the run decide as before
            cwd = None
        if server_launch.shell_server(command) or server_launch.shell_script_server(command, cwd):
            from engine.tools.code import background_commands      # agent.background_commands: run in the background
            if not background_commands.room(context):
                return server_launch.refusal("this command", command)    # a foreground server: shell_session start
        from engine.tools.code import godot_launch
        return godot_launch.refusal(command, cwd) or await install_check.shell_preflight(command, context)

    def idempotency_arguments(self, arguments: dict, context: ToolContext) -> dict:
        """
        The same command whatever the spelling (task_store action_key): its line, network and GPU; the folder is the
        resolved one (target_paths) and the time limit changes nothing it does.
        """
        return {"command": str(arguments.get("command", "")).strip(), "network": bool(arguments.get("network")),
                "gpu": bool(arguments.get("gpu"))}

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        """The folder the command runs in: the same one run() uses (shell_cwd), symbolic links resolved."""
        return [Path(os.path.realpath(shell_cwd(str(arguments.get("cwd") or ""), context)))]

    def permission_summary(self, arguments: dict) -> str:
        command = arguments.get("command", "")
        if arguments.get("cwd"):
            return msg("Run the command:\n\n$ {command}\n\n(folder: {folder})", command=command, folder=arguments["cwd"])
        return msg("Run the command:\n\n$ {command}\n\n(folder: working folder of the chat)", command=command)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        command = str(arguments.get("command", "")).strip()
        if not command:
            return ToolResult.failure("empty command")
        command, repaired = repair_chat_ids_in_text(command, context)    # a mistyped id of this chat's folder
        from engine.tools.framework.shell_quoting import quote_known_paths
        folders = _space_folders(context)
        data_dir = folders[-1]
        command, quoted = quote_known_paths(command, folders)   # "MY CODE"
        if self.QUOTED_KEY in arguments:                # quoted before the permission checks (expand_arguments)
            quoted = [str(arguments[self.QUOTED_KEY])]
        # `arguments` stay the ones the permission step saw (its keys); the rewritten command runs and is guarded
        workspace = context.workspace
        cwd = shell_cwd(str(arguments.get("cwd") or ""), context)
        if not cwd.is_dir():
            return ToolResult.failure(f"folder does not exist: {cwd}")
        refusal = await guard_tool_call(self, arguments, context, command=command, cwd=cwd)
        if refusal:
            return refusal
        services: SettingsView = context.services
        settings = services.settings.agent
        limit = turn_limit(context, call_timeout(arguments, settings.command_timeout_s), bool(arguments.get("timeout_s")))
        if limit.too_short:
            return not_started("The command was", context)
        await context.status(f"$ {command[:120]}")
        before = snapshot_files(workspace)
        # Sandbox with exactly the approved impact (outside paths, network); approved git remotes, system packages and
        # process control run on the host with the resource limits only (they need credentials or host processes)
        opened = call_sandbox(context, self.name, arguments)
        from engine.tools.code import background_commands
        launch = background_commands.launch(context, command, cwd)     # None = off: refused / stopped as before
        plan = plan_for(context, purpose=PURPOSE_SHELL, writable=opened.writable, readable=opened.readable, cwd=cwd,
                        network=opened.network, network_reason=opened.network_reason,
                        gpu=gpu_wanted(settings, arguments.get("gpu")), isolate=opened.isolate,
                        host_reasons=opened.host_reasons,
                        timeout_s=launch.plan_timeout_s() if launch else None)
        net, refusal = await open_net(self, arguments, context, plan)      # deletion snapshot of the user's trees
        if refusal:
            return refusal
        line = shell_outcome.guarded(command)           # a failure inside a pipeline is a failure
        # `python` / `pip` of the line run the chat's one interpreter (python_shims.py: the tests' one, not the PATH's)
        from engine.tools.code.python_shims import shell_env
        shims = shell_env(context, plan) if getattr(settings, "one_python", True) else {}
        started = time.monotonic()                      # a service restarted by the line: after this (receipts)
        asked = limit.seconds
        if launch:
            launch.plan = plan
        from engine.sandbox.core.idle import may_judge
        judged = may_judge(command, plan, bool(arguments.get("gpu")), bool(arguments.get("timeout_s")))
        idle_s = float(getattr(settings, "idle_command_s", 0) or 0) if judged else 0.0     # a window nobody can see
        async with net_guard(net):                      # settled also when the run fails or is stopped
            run = await run_sandboxed(plan, line, cwd, launch.timeout_s(asked) if launch else asked, idle_s=idle_s,
                                      workspace=workspace, dependency_root=context.project_root, label=command,
                                      extra_env={"CARLEGID_SCRATCH": str(scratch_dir(context)), **shims}, adopt=launch)
        if launch and launch.adopted:                   # still running, in the background now
            moved = launch.result(run.output, settings.max_tool_output_chars, asked)
            return await settle_into(net, moved)
        code = shell_outcome.settled(line, run.code)
        if code != run.code:
            run.code, run.exit_reason = code, ""        # SIGPIPE of a producer told to stop: not a kill
        after = snapshot_files(workspace)
        produced = changed_files(before, after, root=workspace)
        result = format_process_result(run.code, run.output, settings.max_tool_output_chars, produced,
                                       output_log_path(context, "shell"))
        misplaced = misplaced_project_files(produced, workspace, context)
        if misplaced:
            result.output += f"\n{misplaced}"
        if run.code == 0 and context.project_root is not None:
            from engine.coding.workspace import folder_layout     # mcp/ and src/mcp/: one place per module
            if folder_layout.creates_folders(command):
                duplicate = folder_layout.duplicate_note(Path(context.project_root))
                if duplicate:
                    result.output += f"\n{duplicate}"
        route = shell_outcome.install_route(command, run.output)
        if route:
            result.output += f"\n{route}"
        reported = shell_outcome.reported(command, run.output) if run.code == 0 else ""
        if reported:                                    # "Could not install packages" with exit 0
            result.ok, result.error_kind = False, ERROR_EXECUTION
            result.output += f"\n{reported}"
        if run.note():
            result.output += f"\n{run.note()}"
        result.output += cut_note(limit, context, run.code, run.output)
        if launch and launch.refusal_note():            # the per-user cap: stopped at its limit as before
            result.output += f"\n{launch.refusal_note()}"
        from engine.tools.code.server_launch import stopped_note
        if stopped := stopped_note(run.output):
            result.output += f"\n{stopped}"
        if READ_ONLY_SITE.search(run.output or ""):
            result.output += "\n" + READ_ONLY_SITE_NOTE.format(root=context.code_root)
        if repaired:
            result.output = f"{repaired}\n{result.output}"
        if quoted:
            result.output = f"(CarlEgid quoted the path with spaces: \"{quoted[0]}\")\n{result.output}"
        completed = complete_home_deletes(opened, run.output, plan)        # approved deletes of HOME entries
        if completed:
            result.output += f"\n{completed}"
        if run.code != 0:
            # The usual cause on computers with spaces in a folder name: an unquoted path split in two
            result.output += space_path_hint(command, run.output, [workspace, context.project_root, cwd, data_dir])
        result = await settle_into(net, result)
        if result.ok:                                   # what the run recorded, checked by the loop (SG-2)
            result.receipts = [*shell_receipts.deleted(before, after, workspace), *shell_receipts.services(command, started)]
        return result


class InstallPackageTool(Tool):
    name = "install_package"
    project_writes = PROJECT_FILES        # installs into the project's environment (delegation/writers.py)
    group = "code"
    description = (
        "Installs Python libraries with pip into run_python's environment, e.g. after a ModuleNotFoundError. "
        "Requirement names only: no options, paths or URLs."
    )
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=True)
    input_schema = {
        "type": "object",
        "properties": {
            "packages": {"type": "array", "items": {"type": "string"},
                         "description": "e.g. ['python-pptx', 'numpy>=2']"},
        },
        "required": ["packages"],
    }

    def permission_summary(self, arguments: dict) -> str:
        return msg("Install with pip: {packages}", packages=", ".join(arguments.get("packages") or []))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        packages = arguments.get("packages") or []
        if isinstance(packages, str):
            packages = shlex.split(packages)
        # Requirement names only: a leading "-" would be a pip option (-e., --target=..., --index-url...)
        # and it must start with a letter or digit: "." or ".[extra]" would install the working folder itself
        packages = [p for p in packages if isinstance(p, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.\-\[\],<>=!~]*", p)]
        # never a local archive: pip would install "x.whl" / "pkg-1.0.tar.gz" from the working folder (downloads/
        # included) and run its setup.py on the host (review 2026-10-29)
        packages = [p for p in packages if not re.search(r"\.(?:whl|zip|tar|tgz|tar\.gz|tar\.bz2|tar\.xz|egg)$", p, re.I)]
        if not packages:
            return ToolResult.failure("no valid package name")
        services: SettingsView = context.services
        settings = services.settings.agent
        from engine.tools.code import install_check
        from engine.tools.code.python_shims import interpreter
        one_python = getattr(settings, "one_python", True)
        python = interpreter(context) if one_python else ""      # where run_tests and run_python import from
        # Already there: nothing to download (torch asked again was 1 GB more)
        present = await asyncio.to_thread(install_check.installed, python, packages) if python else {}
        wanted = [p for p in packages if install_check.name_of(p) not in present]
        if present and not wanted:
            return ToolResult(install_check.already_text(python, present))
        limit = turn_limit(context, max(float(settings.command_timeout_s),
                                        float(getattr(settings, "install_timeout_s", 0) or 0)), asked=True)
        if limit.too_short:
            return not_started("The installation was", context)
        await context.status(msg("Installing: {packages}", packages=", ".join(wanted)))
        # The agent's environment lives outside every sandbox profile: the install runs on the host (it was approved),
        # with the resource limits and the run log of the sandbox
        plan = plan_for(context, purpose=PURPOSE_INSTALL, network=True, isolate=False, network_reason="package install")
        pip = [python, "-m", "pip"] if python else [str(settings.pip_executable)]
        run = await run_sandboxed(plan, [*pip, "install", "--disable-pip-version-check", *wanted],
                                  context.workspace, limit.seconds, workspace=context.workspace,
                                  label="pip install " + " ".join(wanted))
        tail = "\n".join(run.output.strip().splitlines()[-15:])
        note = f"\n{run.note()}" if run.note() else ""
        text = f"Exit code: {run.code}\n{tail}{note}"
        if present:
            text = install_check.already_text(python, present) + "\n" + text
        if python:
            text += "\n" + install_check.after_text(run.code, run.output, python, wanted, limit.seconds)
        return ToolResult(text.rstrip(), ok=(run.code == 0))
