"""The JuliaPkgTool tool."""

from __future__ import annotations

import re
from pathlib import Path

from engine.core.i18n import msg
from engine.domains.computing.julia import runtime, scripts
from engine.domains.computing.julia.project import compat_report
from engine.domains.computing.julia import tool_schemas as defs
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.computing.julia.tools.common import _no_julia, _tail, _unique, julia_project, missing_package
from engine.domains.computing.julia.tools import common as _common_module   # patched names: read at call time
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# julia_pkg
# --------------------------------------------------------------------------- #

def package_names(value) -> list[str]:
    """The packages argument: a list, or one string of names separated by spaces / commas ("DataFrames, CSV"); a
    list item may hold several names too (the argument check turns such a string into a one-item list)."""
    items = [value] if isinstance(value, str) else value if isinstance(value, (list, tuple)) else []
    return [name for item in items for name in re.split(r"[\s,]+", str(item)) if name]


class JuliaPkgTool(DomainTool):
    name = "julia_pkg"
    group = "code"
    keyword_only = True
    description = defs.PKG_DESCRIPTION
    input_schema = defs.PKG_SCHEMA
    operations, operation_key = defs.PKG_OPERATIONS, "action"
    annotations = defs.PKG_ANNOTATIONS
    path_scope = "shell"
    default_path = "."

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        """Downloads and environment changes: the user's explicit OK even when the tool is "auto"."""
        action = str(arguments.get("action") or "")
        return action in scripts.PKG_CHANGES or (arguments.get("environment") == "default"
                                                 and action not in ("status", "compat", "versions"))

    def permission_summary(self, arguments: dict) -> str:
        packages = ", ".join(package_names(arguments.get("packages"))) or "-"     # the names run() installs
        return msg("Julia Pkg {action} ({environment} environment): {packages}",
                   action=arguments.get("action", ""), environment=arguments.get("environment") or "project",
                   packages=packages)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "")
        packages = package_names(arguments.get("packages"))
        if action == "versions":
            return await self._versions(context)
        default_env = arguments.get("environment") == "default"
        project = None if default_env else julia_project(context, str(arguments.get("path") or ""))
        if action == "compat":
            if project is None:
                return ToolResult.failure("no Julia project (Project.toml) here")
            return ToolResult(compat_report(project))
        missing = _no_julia(context)
        if missing:
            return missing
        if project is None and not default_env:
            return ToolResult.failure("no Julia project (Project.toml) here: give its folder in path, or "
                                      "environment=default for the user's global environment")
        sysimage = ""
        services: SettingsView = context.services
        if action == "sysimage":
            if "PackageCompiler" not in runtime.available_packages(services.settings, project):
                return ToolResult.failure(missing_package("PackageCompiler", "builds sysimages that cut Julia's "
                                                                             "start-up latency"))
            suffix = {"windows": ".dll", "macos": ".dylib"}.get(runtime.current_os(), ".so")
            sysimage = str(_unique(context.workspace / "outputs" / f"sysimage_{'_'.join(packages)[:60]}{suffix}"))
        try:
            program = scripts.pkg_program(action, packages, sysimage)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        await context.status(msg("Julia Pkg: {action}", action=action))
        host = action in scripts.PKG_NETWORK or default_env and action in scripts.PKG_CHANGES
        cwd = project or context.workspace
        run, refusal = await _common_module._run_program(self, arguments, context, program, project=project, cwd=cwd, host=host,
                                          label=f"julia Pkg {action} {' '.join(packages)}".strip())
        if refusal:
            return refusal
        output = scripts.without_results(run.output)
        note = f"\n{run.note()}" if run.note() else ""
        text = f"Exit code: {run.code}\n{_tail(output, 80)}{note}"
        if sysimage and run.code == 0 and Path(sysimage).is_file():
            text += (f"\nSysimage: {sysimage} ({scripts.human_bytes(Path(sysimage).stat().st_size)}). The session "
                     "uses it when julia.sysimage points to it (Settings).")
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), ok=run.code == 0)

    async def _versions(self, context: ToolContext) -> ToolResult:
        from engine.core.platform.program_paths import which
        from engine.core.platform.probes import run_quick

        services: SettingsView = context.services
        executable = runtime.find_julia(services.settings)
        lines = [f"julia: {executable or 'not installed'}"
                 + (f" ({runtime.version_text(runtime.julia_version(executable))})" if executable else "")]
        juliaup = which("juliaup") or next((str(f / "juliaup") for f in runtime.juliaup_folders()
                                            if (f / "juliaup").is_file()), "")
        if juliaup:
            code, output = await run_quick([juliaup, "status"], timeout=20)
            lines.append(f"juliaup status:\n{output.strip()}" if code == 0 else f"juliaup status failed: {output[-500:]}")
        else:
            lines.append("juliaup is not installed (it manages Julia versions: " + runtime.install_hint() + ")")
        return ToolResult("\n".join(lines))
