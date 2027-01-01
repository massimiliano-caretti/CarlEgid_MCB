"""Helpers shared by the tools."""

from __future__ import annotations

import csv
import re
from pathlib import Path

from engine.domains.framework import dependencies
from engine.domains.science.biology import BiologyError, run_helper
from engine.domains.science.biology.numeric import Report
from engine.storage.output_names import clean_stem, free_file
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target, truncate
from engine.domains.framework.domain_tool import DomainTool
from engine.core.service_views import SettingsView



def _agent():
    from engine.domains.science.biology.agent import AGENT
    return AGENT


def _stem(text: str, default: str) -> str:
    return clean_stem(text or "", default, limit=60, dots=False)


def _free(folder: Path, stem: str, suffix: str) -> Path:
    """A new file name in the outputs folder (never an existing one)."""
    return free_file(folder, stem, suffix)


def _limit(context: ToolContext) -> int:
    services: SettingsView = context.services
    return services.settings.agent.max_tool_output_chars


def _numbers(value) -> list:
    """A list from a JSON array or a text of numbers ("1, 2; 3")."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [part for part in re.split(r"[,;\s\[\]]+", str(value).strip()) if part]


def deliver(report: Report, context: ToolContext, stem: str, method: str) -> ToolResult:
    """The report's text + its chart (SVG) and table (CSV) in the outputs folder when it has a curve."""
    from engine.domains.science.biology.charts import svg_chart

    files: list[Path] = []
    lines = list(report.lines)
    if report.series:
        outputs = context.workspace / "outputs"
        chart = svg_chart(report)
        if chart:
            target = _free(outputs, _stem(stem, "biology"), ".svg")
            target.write_text(chart, encoding="utf-8")
            files.append(target)
        if report.rows:
            target = _free(outputs, _stem(stem, "biology"), ".csv")
            columns = list(dict.fromkeys(key for row in report.rows for key in row))
            with target.open("x", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=columns)
                writer.writeheader()
                writer.writerows(report.rows)
            files.append(target)
        lines += [f"Saved: {path}" for path in files]
    lines.append(f"Computed by {method}.")
    return ToolResult(truncate("\n".join(lines), _limit(context)), files=files)


class _BioTool(DomainTool):
    group = "science"
    read_only = True                       # computes; only NEW result files in the chat's outputs folder

    def failure(self, exc: Exception) -> ToolResult:
        return ToolResult.failure(str(exc))


class _PathTool(_BioTool):
    """Reads a user file named in `path` (permission rules as inspect_file)."""
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path",)
    paths_from_process_cwd = True

    def _path(self, arguments: dict, context: ToolContext, key: str = "path") -> Path | None:
        raw = str(arguments.get(key) or "").strip()
        return resolve_target(raw, self.path_base(context)) if raw else None

    def _existing(self, arguments: dict, context: ToolContext, key: str = "path") -> Path:
        path = self._path(arguments, context, key)
        if path is None:
            raise BiologyError(f"give the file in `{key}`")
        if not path.is_file():
            raise BiologyError(f"file not found: {path}")
        return path


async def _helper_result(tool: _PathTool, context: ToolContext, operation: str, path: Path, args: dict,
                         label: str) -> ToolResult:
    try:
        answer = await run_helper(context, operation, path, args)
    except BiologyError as exc:
        return ToolResult.failure(str(exc))
    if not answer.get("ok"):
        text = str(answer.get("error") or "the analysis failed")
        missing = str(answer.get("missing") or "")
        keys = {dep.key for dep in _agent().dependencies}
        if missing in keys:
            services: SettingsView = context.services
            text += "\n" + (dependencies.require(_agent(), [missing], services.settings) or
                            dependencies.missing_message(next(d for d in _agent().dependencies if d.key == missing)))
        return ToolResult.failure(text)
    files = [Path(f) for f in answer.get("files") or []]
    lines = [f"{label} of {path.name} ({answer.get('method')}):"]
    lines += [f"- {key}: {value}" for key, value in (answer.get("result") or {}).items()]
    lines += [f"Note: {note}" for note in answer.get("notes") or []]
    lines += [f"Saved: {f}" for f in files]
    lines.append(f"Computed by {answer.get('method')} in the agent's Python (sandboxed, offline).")
    return ToolResult(truncate("\n".join(lines), _limit(context)), files=files)
