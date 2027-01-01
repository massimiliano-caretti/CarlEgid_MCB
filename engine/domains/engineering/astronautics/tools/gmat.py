"""The SpaceGmatTool tool."""

from __future__ import annotations

from pathlib import Path


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.storage import output_names
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.astronautics.tools import common as _common_module   # patched names: read at call time
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# space_online
# --------------------------------------------------------------------------- #

def _agent():
    from engine.domains.framework import registry

    return registry.get("astronautics")


# --------------------------------------------------------------------------- #
# space_gmat
# --------------------------------------------------------------------------- #

class SpaceGmatTool(DomainTool):
    name = "space_gmat"
    group = "science"
    read_only = False                   # runs a program (sandboxed, network off) that writes report files
    path_scope = "file_read"
    description = ("Runs a copy of a NASA GMAT mission script (e.g. from space_write gmat) with GmatConsole, no "
                   "window, sandboxed, network off; its report / ephemeris files go to the chat's outputs folder "
                   "under the names the script gives. Needs GMAT (availability: doctor / capability discovery).")
    input_schema = {"type": "object", "properties": {"path": {"type": "string", "description": "The .script file"}},
                    "required": ["path"]}
    annotations = ToolAnnotations(idempotent_hint=False, open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        from engine.security.guards.embedded_code import must_ask
        return must_ask(context)

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        # no sandbox can isolate GMAT on this computer: every run asks (engine/security/guards/embedded_code.py)
        from engine.security.guards.embedded_code import must_ask
        return must_ask(context)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Run the GMAT mission script {path} (no window, network off)", path=str(arguments.get("path") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        import re

        from engine.domains.framework import dependencies
        from engine.coding.workspace.paths import resolve_code_path
        from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

        agent = _agent()
        services: SettingsView = context.services
        problem = dependencies.require(agent, ["gmat"], services.settings)
        if problem:
            return ToolResult.failure(problem)
        script = resolve_code_path(str(arguments.get("path") or ""), context)
        if not script.is_file():
            return ToolResult.failure(f"{script} is not a file")
        statuses = dependencies.check([d for d in agent.dependencies if d.key == "gmat"], services.settings)
        program = Path(statuses[0].found)
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        # report / ephemeris files written next to the copy of the script, in the outputs folder
        text = script.read_text(encoding="utf-8", errors="replace")
        from engine.security.guards.embedded_code import refusal_reason

        refusal = refusal_reason("gmat", context, text=text)     # Python / MATLAB calls without isolation: refused
        if refusal:
            return ToolResult.failure(refusal)
        text = re.sub(r"(\.Filename\s*=\s*')([^'/\\]+)'", lambda m: f"{m.group(1)}{outputs / m.group(2)}'", text)
        copy = output_names.unique_output(outputs, script.stem + "_run", ".script", fallback="preview", limit=80)
        copy.write_text(text, encoding="utf-8")
        before = {p.name for p in outputs.iterdir()}
        root = program.resolve().parent.parent              # GMAT's bin/ and data/ folders
        limit = float(_common_module._settings(context.services).gmat_timeout_s)
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[root, script.parent], cwd=program.resolve().parent,
                        network=False, include_project=False, timeout_s=limit)
        await context.status(msg("Astronautics: running GMAT"))
        run = await run_sandboxed(plan, [str(program), "--run", str(copy)], program.resolve().parent, limit,
                                  workspace=context.workspace, label="astronautics gmat")
        created = sorted(p for p in outputs.iterdir() if p.name not in before and p != copy)
        if run.exit_reason == EXIT_TIMEOUT:
            return ToolResult.failure(f"GMAT did not finish in {limit:g} s (astronautics.gmat_timeout_s)")
        tail = run.output.strip()[-3000:]
        if run.code != 0:
            return ToolResult.failure(f"GMAT failed (exit {run.code}):\n{tail}")
        return ToolResult(f"GMAT ran {copy.name} (program: {program}).\nOutput (end):\n{tail}" +
                          ("\nCreated:\n" + "\n".join(f"- {p}" for p in created) if created else ""),
                          files=created)
