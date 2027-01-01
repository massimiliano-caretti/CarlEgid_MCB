"""
run_helper: helper tools the agent writes for itself within a coding task (agent.helper_tools, OFF by default).
[Live-SWE-agent: 62 -> 76 on 50 tasks at negligible cost by letting the agent build its own small tools.]

The model defines a small Python script once (a log parser, a targeted runner, a checker of a data file) and calls it
by name with arguments for the rest of the turn, instead of rewriting the same run_python script at every step.

Prompt-cache contract: ONE generic tool whose name, description and parameters never change. It is added at the first
request of a coding turn (engine/agents/loop/turn_tools.py) and the helpers themselves are listed in the tool's
RESULTS (create / list / errors), never in the schemas: defining a helper mid-turn leaves the stable prefix
byte-identical. With the setting off nothing is offered and the prompts are unchanged.

Safety (the Darwin Gödel Machine faked its test logs: helpers must never be a way to do that)
  - every run is sandboxed with the project and the chat's working folder READ-ONLY, no network, no GPU: the only
    writable folder is the helper's own output folder (<working folder>/helpers/out). A helper therefore cannot write
    or alter tests, test logs, verification results, the run logs or CarlEgid's verification pipeline. Without real
    isolation (bubblewrap or a container) a helper is refused instead of run with fewer guarantees;
  - running a helper follows the policy of running code (run_helper: ask, like run_python), shows the helper's code
    in the dialog and goes through the destructive guard first;
  - its output is labelled "not verification evidence" and is never recorded as a test / build / lint run: the
    verification evidence comes only from CarlEgid's own runs (run_tests records, shell commands it parses).

Lifetime: helpers belong to the turn. The next coding turn of the chat starts with an empty helper folder; a helper
that ran successfully is proposed as a skill at the end of the turn like a successful run_python script
(engine/agents/chat/post_turn.py, the user confirms the card).
"""

from __future__ import annotations

import ast
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_SHELL, PermissionPlan, Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec
from engine.core.service_views import SettingsView

HELPERS_FOLDER = "helpers"
NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
MAX_CODE_CHARS = 20_000
MAX_ARGS = 20
MAX_ARG_CHARS = 500
EVIDENCE_NOTE = "(helper output: not verification evidence; run_tests / run_shell runs are)"


@dataclass
class Helper:
    name: str
    purpose: str
    code: str
    path: Path
    runs: int = 0


def helpers_dir(context: ToolContext) -> Path:
    return context.workspace / HELPERS_FOLDER


def reset_helpers(context: ToolContext) -> None:
    """A new turn starts without the previous turn's helpers (and their outputs)."""
    folder = helpers_dir(context)
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)


def helper_plan(context: ToolContext, out_dir: Path, readable: list[Path], cwd: Path, timeout_s: float):
    """
    The sandbox of a helper run: the configured profile, network and GPU off, writable ONLY out_dir (no project, no
    working folder, no scratch). None when the code could not run isolated (profile off, no bubblewrap / container).
    """
    from engine.sandbox import core as sb

    services: SettingsView = context.services
    agent = services.settings.agent
    profile = sb.normalize_profile(getattr(agent, "sandbox", sb.PROFILE_TASK))
    if profile == sb.PROFILE_OFF:
        return None
    limits = sb.ResourceLimits.from_settings(agent, timeout_s)
    prefix = sb.sandbox_prefix(profile, out_dir, extra_writable=[], cwd=cwd, network=False, readable=readable,
                               gpu=False, agent=agent, scratch=None, limits=limits)
    if not prefix:
        return None
    unit = sb.new_unit_name()
    wrapper, mechanisms = sb.limits_prefix(limits, unit)
    return sb.SandboxPlan(profile, sb.PURPOSE_SCRIPT, False, False, True, limits,
                          mechanisms + [sb._backend_name(prefix)], wrapper + prefix,
                          unit if "systemd-scope" in mechanisms else None,
                          [str(out_dir)], [str(path) for path in readable], "")


def _spec(schema: dict, summary: str, keys: tuple[str, ...], required: tuple[str, ...]) -> OperationSpec:
    """One action of run_helper: the properties it reads and the ones it needs."""
    return OperationSpec(summary, {"type": "object", "properties": {key: schema["properties"][key] for key in keys},
                                   "required": list(required)})


class RunHelperTool(Tool):
    name = "run_helper"
    group = "code"
    # Path permission rules like run_python: a "shell" rule on the open project (deny / ask) applies to helpers too
    path_scope = PATH_SCOPE_SHELL
    path_arguments = ()
    default_path = "."
    description = (
        "Your own helper scripts for this task (a log parser, a targeted runner...): action=create (name, Python code, "
        "purpose), run (name, args), list, remove. A helper runs sandboxed with the project read-only and no network; it "
        "writes only its own output folder ($CARLEGID_HELPER_OUT). Helpers never change tests or logs and their output "
        "is never test evidence: use run_tests for that."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["create", "run", "list", "remove"], "description": "What to do"},
            "name": {"type": "string", "description": "Helper name: lowercase letters, digits, '_' (e.g. "
                                                      "'parse_failures')"},
            "code": {"type": "string", "maxLength": MAX_CODE_CHARS,
                     "description": "create: complete Python script (arguments in sys.argv[1:])"},
            "purpose": {"type": "string", "description": "create: one line, what it does"},
            "args": {"type": "array", "items": {"type": "string", "maxLength": MAX_ARG_CHARS}, "maxItems": MAX_ARGS,
                     "description": "run: command-line arguments"},
        },
        "required": ["action"],
    }
    operation_key = "action"
    # Flat catalogue: `args` is the helper's command line, not the nested arguments object of operations.py, so the
    # catalogue names a property this tool does not have
    operation_args = "operation_arguments"
    operations = {
        "create": _spec(input_schema, "Store (or replace) a helper script", ("name", "code", "purpose"),
                        ("name", "code")),
        "run": _spec(input_schema, "Run a helper with arguments", ("name", "args"), ("name",)),
        "list": _spec(input_schema, "The helpers of this turn", (), ()),
        "remove": _spec(input_schema, "Delete a helper", ("name",), ("name",)),
    }
    annotations = ToolAnnotations(open_world_hint=False)           # helpers run with the network off

    def __init__(self, on_success: Callable[[dict], None] | None = None, max_helpers: int = 8):
        self._helpers: dict[str, Helper] = {}
        self._on_success = on_success           # a helper that worked becomes a skill candidate (post_turn.py)
        self._proposed: set[str] = set()
        self._max = max(1, int(max_helpers or 8))

    @property
    def helpers(self) -> dict[str, Helper]:
        return self._helpers

    # ------------------------------------------------------------------ permission
    def permission_plan(self, arguments: dict, context: ToolContext) -> PermissionPlan | None:
        if str(arguments.get("action") or "") != "run":
            return PermissionPlan(skip=True)    # create / list / remove: nothing runs, nothing outside its folder
        return None                             # run: the policy of running code (run_helper: ask)

    def permission_summary(self, arguments: dict) -> str:
        name = str(arguments.get("name") or "")
        helper = self._helpers.get(name)
        args = " ".join(str(a) for a in (arguments.get("args") or []) if isinstance(a, (str, int, float)))
        return msg("Run the helper '{name}' {args} (sandbox: project read-only, no network):\n\n{code}",
                   name=name, args=args[:300], code=helper.code if helper else "")

    # ------------------------------------------------------------------ actions
    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "").strip()
        if action == "list":
            return ToolResult(self._listing())
        name = str(arguments.get("name") or "").strip()
        if not NAME_PATTERN.match(name):
            return ToolResult.failure("name: lowercase letters, digits and '_' (e.g. 'parse_failures'). " + self._listing())
        if action == "create":
            return self._create(name, arguments, context)
        if action == "remove":
            helper = self._helpers.pop(name, None)
            if helper is None:
                return ToolResult.failure(f"no helper named {name!r}. " + self._listing())
            helper.path.unlink(missing_ok=True)
            return ToolResult(f"Helper {name!r} removed. " + self._listing())
        if action == "run":
            return await self._run(name, arguments, context)
        return ToolResult.failure("action must be create, run, list or remove")

    def _listing(self) -> str:
        if not self._helpers:
            return "No helpers defined in this turn (action=create)."
        rows = [f"- {h.name}: {h.purpose or '(no purpose given)'} (runs: {h.runs})" for h in self._helpers.values()]
        return "Helpers of this turn (action=run, name=..., args=[...]):\n" + "\n".join(rows)

    def _create(self, name: str, arguments: dict, context: ToolContext) -> ToolResult:
        code = str(arguments.get("code") or "")
        if not code.strip():
            return ToolResult.failure("create needs the Python code of the helper")
        if len(code) > MAX_CODE_CHARS:
            return ToolResult.failure(f"helper too long ({len(code)} characters, max {MAX_CODE_CHARS}): keep it small")
        if name not in self._helpers and len(self._helpers) >= self._max:
            return ToolResult.failure(f"at most {self._max} helpers per turn: remove one first. " + self._listing())
        try:
            ast.parse(code)
        except SyntaxError as exc:
            return ToolResult.failure(f"syntax error in the helper, line {exc.lineno}: {exc.msg}")
        folder = helpers_dir(context) / "code"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.py"
        path.write_text(code, encoding="utf-8")
        replaced = name in self._helpers
        self._helpers[name] = Helper(name, str(arguments.get("purpose") or "").strip()[:200], code, path)
        return ToolResult(f"Helper {name!r} {'updated' if replaced else 'created'}. " + self._listing())

    async def _run(self, name: str, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.security.guards.destructive_guard import guard_tool_call
        from engine.tools.code.execution import format_process_result, output_log_path
        from engine.sandbox.core import run_sandboxed

        helper = self._helpers.get(name)
        if helper is None:
            return ToolResult.failure(f"no helper named {name!r}. " + self._listing())
        raw_args = arguments.get("args") or []
        if not isinstance(raw_args, list) or len(raw_args) > MAX_ARGS:
            return ToolResult.failure(f"args must be a list of at most {MAX_ARGS} strings")
        args = [str(item) for item in raw_args if isinstance(item, (str, int, float))]
        if any(len(item) > MAX_ARG_CHARS for item in args):
            return ToolResult.failure(f"each argument at most {MAX_ARG_CHARS} characters")
        refusal = await guard_tool_call(self, arguments, context, code=helper.code)   # destructive actions: confirmation
        if refusal:
            return refusal
        services: SettingsView = context.services
        settings = services.settings.agent
        out_dir = helpers_dir(context) / "out" / name
        out_dir.mkdir(parents=True, exist_ok=True)
        cwd = context.code_root
        readable = [cwd, helper.path.parent]
        plan = helper_plan(context, out_dir, readable, cwd, float(settings.command_timeout_s or 600))
        if plan is None:
            return ToolResult.failure("helpers run only in an isolated sandbox (bubblewrap or a container), which is not "
                                      "available here: use run_python instead")
        # The file runs exactly the code the dialog showed and the destructive guard checked: the working folder is
        # freely writable, so a write_file into helpers/code since the creation must not change what runs
        helper.path.parent.mkdir(parents=True, exist_ok=True)
        helper.path.write_text(helper.code, encoding="utf-8")
        await context.status(msg("Running helper {name}", name=name))
        run = await run_sandboxed(plan, [str(settings.python_executable), str(helper.path), *args], cwd,
                                  settings.command_timeout_s, workspace=context.workspace, label=f"helper {name}",
                                  extra_env={"PYTHONPATH": str(cwd), "PYTHONDONTWRITEBYTECODE": "1",
                                             "CARLEGID_HELPER_OUT": str(out_dir)})
        helper.runs += 1
        produced = sorted(p for p in out_dir.rglob("*") if p.is_file())[:20]
        result = format_process_result(run.code, run.output, settings.max_tool_output_chars, produced,
                                       output_log_path(context, f"helper_{name}"))
        result.files = []                       # listed in the output, not attached to the chat at every run
        result.output = truncate(f"Helper {name} {EVIDENCE_NOTE}\n{result.output}"
                                 + (f"\n{run.note()}" if run.note() else ""), settings.max_tool_output_chars + 400)
        if result.ok and self._on_success is not None and name not in self._proposed:
            self._proposed.add(name)
            self._on_success({"code": helper.code, "filename": f"{name}.py"})
        return result
