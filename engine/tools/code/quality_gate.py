"""
Tools of the deterministic quality gate (engine/coding/verification/security_gate.py, mutation.py):

  mutation_test   mutants of the changed lines (of the turn, or of a file / line range) run against the related tests
                  in an isolated copy of the project: mutation score and the changes the tests do not catch.
                  The real project files are never modified.
  generate_sbom   CycloneDX 1.5 JSON SBOM of the project's declared / locked dependencies (licenses from the installed
                  metadata when available), written into the chat's working folder.
"""

from __future__ import annotations

import json
import re
import time

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

TOOL_MUTATION_BUDGET_S = 300.0
LINE_RANGE = re.compile(r"^\s*(\d+)\s*(?:-\s*(\d+))?\s*$")


def _line_set(text: str, last_line: int | None = None) -> set[int] | None:
    """Lines of "10-40,52"; a range is cut at last_line (the file's length: "1-999999999" must not fill the memory)."""
    lines: set[int] = set()
    for part in str(text or "").split(","):
        if not part.strip():
            continue
        match = LINE_RANGE.match(part)
        if not match:
            return None
        start = int(match.group(1))
        end = int(match.group(2) or start)
        lines.update(range(start, (end if last_line is None else min(end, last_line)) + 1))
    return lines


class MutationTestTool(Tool):
    name = "mutation_test"
    group = "code"
    path_scope = "shell"
    default_path = "."
    description = (
        "Mutation testing of this turn's changed code (Python, JS/TS): small bugs are injected into an isolated copy "
        "and the related tests run; reports the score and the mutants the tests do NOT catch."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File (omitted: this turn's changes)"},
            "lines": {"type": "string", "description": "Line ranges, e.g. \"10-40,52\""},
            "max_mutants": {"type": "integer", "default": 20, "description": "Mutants, clamped 1-60"},
        },
    }
    annotations = ToolAnnotations(destructive_hint=False)          # mutants live in an isolated copy

    def permission_summary(self, arguments: dict) -> str:
        return msg("Run the tests against small changes of {path} in an isolated copy", path=arguments.get("path") or ".")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if context.restricted or not context.computer_access:
            return ToolResult.failure("mutation_test is not available here: it runs the project's tests")
        from engine.coding.verification.loop_hooks import session_for

        session = session_for(context)
        if session is None:
            return ToolResult.failure("mutation_test needs an open project in a coding turn with verification on "
                                      "(Settings > Programming > verification)")
        files, only_lines = None, None
        raw = str(arguments.get("path") or "").strip()
        if raw:
            from engine.coding.workspace.paths import resolve_code_path

            relative = session.relative(resolve_code_path(raw, context))
            if relative is None or not (session.root / relative).is_file():
                return ToolResult.failure(f"not a file of the open project: {raw}")
            files = [relative]
            if arguments.get("lines"):
                total = (session.root / relative).read_bytes().count(b"\n") + 1
                lines = _line_set(str(arguments["lines"]), total)
                if lines is None:
                    return ToolResult.failure("lines must look like \"10-40,52\"")
                if not lines:                                    # "40-10", "0" or past the end of the file
                    return ToolResult.failure(f"no line of {relative} in {arguments['lines']} (the file has {total} "
                                              "lines; ranges go from the lower to the higher number)")
                only_lines = {relative: lines}
        try:
            maximum = max(1, min(60, int(arguments.get("max_mutants") or session.mutation_max_mutants)))
        except (TypeError, ValueError):
            maximum = session.mutation_max_mutants
        await context.status(msg("Verification: mutation testing of the changed lines"))
        report = await session.run_mutation(files, max_mutants=maximum, budget_s=TOOL_MUTATION_BUDGET_S,
                                            only_lines=only_lines, phase="tool")
        if not report.not_run:
            session.mutation_report = report                     # shown in the verification card of the turn
            session._mutation_generation = session.generation
            session._mutation_note_sent = True                   # the model already has the result
        from engine.coding.verification.check_status import FINDINGS, PASSED

        return ToolResult(report.text_for_model(), ok=report.status in (PASSED, FINDINGS))


class GenerateSbomTool(Tool):
    name = "generate_sbom"
    group = "code"
    path_scope = "file_read"
    default_path = "."
    description = (
        "Writes a CycloneDX 1.5 JSON SBOM of a project's dependencies (top-level manifests and lockfiles) as a new "
        "file in outputs/, offline."
    )
    input_schema = {"type": "object", "properties": {"path": {"type": "string", "default": ".",
                                                              "description": "Project folder"}}}
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Write the SBOM of the dependencies of {path}", path=arguments.get("path") or ".")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.workspace.paths import resolve_code_path
        from engine.coding.verification.security_gate import (
            SecurityGate,
            build_sbom,
            project_dependencies,
        )

        root = resolve_code_path(str(arguments.get("path") or "."), context)
        if not root.is_dir():
            return ToolResult.failure(f"folder not found: {root}")
        dependencies = project_dependencies(root)
        if not dependencies:
            return ToolResult.failure("no dependency manifest or lockfile found (requirements*.txt, pyproject.toml, "
                                      "package.json, Cargo.toml, go.mod, Gemfile, *.csproj...)")
        licenses: dict = {}
        if context.computer_access and not context.restricted:
            services: SettingsView = context.services
            gate = SecurityGate(root, python=str(services.settings.agent.python_executable))
            found = await gate.license_map(dependencies, lambda: 60.0, lambda seconds: None, versions=dependencies)
            licenses = {key: value[0] for key, value in found.items() if value[0]}
        sbom = build_sbom(root, dependencies, licenses)
        folder = context.workspace / "outputs"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"sbom-{re.sub(r'[^A-Za-z0-9_.-]+', '_', root.name)}-{time.strftime('%Y%m%d_%H%M%S')}.cdx.json"
        target.write_text(json.dumps(sbom, indent=2), encoding="utf-8")
        ecosystems = sorted({ecosystem for ecosystem, _ in dependencies})
        return ToolResult(f"SBOM written: {target.name} (CycloneDX 1.5, {len(sbom['components'])} components; "
                          f"ecosystems: {', '.join(ecosystems)}; licenses known for {len(licenses)}).", files=[target])


__all__ = ["GenerateSbomTool", "MutationTestTool"]
