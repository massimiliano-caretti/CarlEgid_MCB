"""The JuliaCheckTool tool."""

from __future__ import annotations

import hashlib
import os
import shutil
import time
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.domains.computing.julia import runtime, scripts, testing
from engine.domains.computing.julia.project import project_facts
from engine.domains.computing.julia import tool_schemas as defs
from engine.domains.computing.julia.tool_schemas import CHECK_ACTIONS
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.computing.julia.tools.common import _no_julia, _tail, _unique, julia_project, missing_package
from engine.domains.computing.julia.tools import common as _common_module   # patched names: read at call time
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# julia_check
# --------------------------------------------------------------------------- #

class JuliaCheckTool(DomainTool):
    name = "julia_check"
    group = "code"
    keyword_only = True
    description = defs.CHECK_DESCRIPTION
    input_schema = defs.CHECK_SCHEMA
    operations, operation_key = defs.CHECK_OPERATIONS, "action"
    path_scope = "shell"
    default_path = "."

    def permission_summary(self, arguments: dict) -> str:
        return msg("Julia check: {action} {path}", action=arguments.get("action", ""), path=arguments.get("path") or "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.workspace.paths import resolve_code_path

        action = str(arguments.get("action") or "")
        if action not in CHECK_ACTIONS:
            return ToolResult.failure(f"unknown action {action!r}: one of {', '.join(CHECK_ACTIONS)}")
        missing = _no_julia(context)
        if missing:
            return missing
        raw = str(arguments.get("path") or "")
        project = julia_project(context, raw)
        target = resolve_code_path(raw, context) if raw else (project or context.code_root)
        if project is None and action in ("coverage", "aqua", "docs"):
            return ToolResult.failure("no Julia project (Project.toml) here")
        root = project or (target if target.is_dir() else target.parent)
        facts = project_facts(root) if project is not None else None
        services: SettingsView = context.services
        available = runtime.available_packages(services.settings, project)
        handler = getattr(self, f"_{action}")
        return await handler(arguments, context, root, project, target, facts, available)

    async def _program(self, arguments, context, program, project, cwd, label) -> tuple[Any, ToolResult | None]:
        return await _common_module._run_program(self, arguments, context, program, project=project, cwd=cwd, label=label)

    async def _test(self, arguments, context, root, project, target, facts, available, coverage=False):
        file = str(target) if target.is_file() else ""
        name_filter = str(arguments.get("filter") or "").strip()
        if name_filter and "TestItemRunner" not in available:
            return ToolResult.failure(missing_package("TestItemRunner", "runs the @testitem blocks selectively"))
        if not file and not name_filter and facts is not None and not facts.is_package and not facts.tests:
            return ToolResult.failure("no tests found: test/runtests.jl is missing (create it with `using Test` and "
                                      "@testset blocks)")
        if not file and not name_filter and project is None and not (root / "test" / "runtests.jl").is_file():
            return ToolResult.failure("no Julia tests found here (test/runtests.jl, or give a test file in path)")
        program = scripts.test_program(package=bool(facts and facts.is_package) and not file, coverage=coverage,
                                       file=file, testitem_filter=name_filter, root=str(root))
        await context.status(msg("Running the Julia tests"))
        started = time.time()
        run, refusal = await self._program(arguments, context, program, project, root, "julia tests")
        if refusal:
            return refusal
        result = testing.parse_test_output(run.output)
        command = "Pkg.test()" if "Pkg.test" in program else ("include(" + (file or "test/runtests.jl") + ")")
        text = testing.format_report(result, command, run.code)
        if not result.found:
            text += "\n" + _tail(run.output, 40)
        if coverage:
            text += "\n\n" + self._coverage_text(root, started, context)
        note = run.note()
        services: SettingsView = context.services
        return ToolResult(truncate(text + (f"\n{note}" if note else ""),
                                   services.settings.agent.max_tool_output_chars),
                          ok=run.code == 0 and (result.ok or not result.found))

    async def _coverage(self, arguments, context, root, project, target, facts, available):
        if not (facts and facts.is_package):
            return ToolResult.failure("coverage needs a Julia package (Project.toml with name and uuid) with tests")
        return await self._test(arguments, context, root, project, root, facts, available, coverage=True)

    @staticmethod
    def _coverage_text(root: Path, started: float, context: ToolContext) -> str:
        """Line coverage from the .cov files this run wrote; they are then moved out of the project into the chat's
        scratch folder (they were created by this run: the user's files are never touched)."""
        from engine.coding.workspace.scratch import scratch_dir

        written = [p for p in (root / "src").rglob("*.cov") if p.stat().st_mtime >= started - 1] \
            if (root / "src").is_dir() else []
        report = testing.coverage_report(testing.coverage_from_cov(written, root))
        if written:
            keep = scratch_dir(context) / "julia_coverage" / time.strftime("%Y%m%d-%H%M%S")
            keep.mkdir(parents=True, exist_ok=True)
            for path in written:
                try:
                    shutil.move(str(path), str(_unique(keep / path.relative_to(root).as_posix().replace("/", "__"))))
                except OSError:
                    continue
            report += f"\n(.cov files moved out of the project to {keep})"
        return report

    async def _format_check(self, arguments, context, root, project, target, facts, available, write=False):
        if "JuliaFormatter" not in available:
            return ToolResult.failure(missing_package("JuliaFormatter", "formats Julia code (style: the project's "
                                                                        ".JuliaFormatter.toml)"))
        files = [target] if target.is_file() else [p for p in target.rglob("*.jl")
                                                   if not any(part.startswith(".") for part in p.parts)][:2000]
        before = {str(p): _digest(p) for p in files}
        run, refusal = await self._program(arguments, context, scripts.format_program(str(target), write), project,
                                           root, "JuliaFormatter")
        if refusal:
            return refusal
        found = scripts.results(run.output)
        if run.code != 0:
            return ToolResult.failure(f"JuliaFormatter failed (exit {run.code}):\n{_tail(run.output, 30)}")
        if write:
            changed = [p for p in before if _digest(Path(p)) != before[p]]
            listed = "\n".join(f"- {os.path.relpath(p, root)}" for p in changed[:60])
            return ToolResult(f"Formatted: {len(changed)} of {len(files)} files changed" + (f"\n{listed}" if listed
                                                                                               else ""))
        unformatted = found.get("unformatted", [])
        checked = found.get("checked", ["?"])[0]
        if not unformatted:
            return ToolResult(f"Format check: all {checked} files are formatted.")
        listed = "\n".join(f"- {os.path.relpath(p, root)}" for p in unformatted[:60])
        return ToolResult(f"Format check: {len(unformatted)} of {checked} files are not formatted:\n{listed}",
                          ok=False)

    async def _format(self, arguments, context, root, project, target, facts, available):
        return await self._format_check(arguments, context, root, project, target, facts, available, write=True)

    async def _jet(self, arguments, context, root, project, target, facts, available):
        if "JET" not in available:
            return ToolResult.failure(missing_package("JET", "static analysis: type errors and optimisation reports"))
        if target.is_file():
            program = scripts.jet_program(file=str(target))
        elif facts is not None and facts.is_package:
            program = scripts.jet_program(package_name=facts.name)
        else:
            return ToolResult.failure("jet needs a Julia package project or a .jl file in path")
        await context.status(msg("JET static analysis"))
        run, refusal = await self._program(arguments, context, program, project, root, "JET")
        if refusal:
            return refusal
        reports = scripts.first_number(scripts.results(run.output), "jet_reports")
        head = (f"JET: {int(reports)} possible problem(s) found" if reports is not None
                else f"JET did not finish (exit {run.code})")
        services: SettingsView = context.services
        return ToolResult(truncate(head + "\n" + _tail(scripts.without_results(run.output), 80),
                                   services.settings.agent.max_tool_output_chars),
                          ok=reports == 0)

    async def _aqua(self, arguments, context, root, project, target, facts, available):
        if "Aqua" not in available:
            return ToolResult.failure(missing_package("Aqua", "package quality checks (ambiguities, unbound type "
                                                              "parameters, stale deps, compat bounds, piracy)"))
        if not (facts and facts.is_package):
            return ToolResult.failure("aqua needs a Julia package (Project.toml with name and uuid)")
        run, refusal = await self._program(arguments, context, scripts.aqua_program(facts.name), project, root, "Aqua")
        if refusal:
            return refusal
        result = testing.parse_test_output(run.output)
        text = testing.format_report(result, f"Aqua.test_all({facts.name})", run.code)
        if not result.found:
            text += "\n" + _tail(run.output, 40)
        services: SettingsView = context.services
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars),
                          ok=run.code == 0 and result.ok)

    async def _docs(self, arguments, context, root, project, target, facts, available):
        make = root / "docs" / "make.jl"
        if not make.is_file():
            return ToolResult.failure("no docs/make.jl (Documenter) in the project")
        docs_env = root / "docs"
        services: SettingsView = context.services
        if "Documenter" not in runtime.available_packages(services.settings, docs_env):
            return ToolResult.failure(missing_package("Documenter", "builds the package documentation"))
        program = f"include({scripts.julia_string(str(make))})\n"
        run, refusal = await self._program(arguments, context, program,
                                           docs_env if runtime.project_file(docs_env) else project, root, "Documenter")
        if refusal:
            return refusal
        built = root / "docs" / "build" / "index.html"
        text = f"Documenter exit code {run.code}" + (f"; built: {built}" if built.is_file() else "")
        return ToolResult(text + "\n" + _tail(run.output, 40), ok=run.code == 0)


def _digest(path: Path) -> str:
    try:
        return hashlib.sha1(path.read_bytes()).hexdigest()
    except OSError:
        return ""
