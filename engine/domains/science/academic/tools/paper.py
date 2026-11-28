"""The AcademicPaperTool tool."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from engine.domains.science.academic import figures, venues
from engine.domains.framework import dependencies
from engine.coding.workspace.paths import is_freely_writable, resolve_code_path
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, path_list
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.files.files import is_sensitive_path
from engine.tools.media.subtitles import unique_output

from engine.domains.science.academic.tools.common import (_agent, _file, _finish, _output, academic_settings,
                                                          action_specs)
from engine.domains.science.academic.tools import common as _common_module   # patched names: read at call time
from engine.core.service_views import SettingsView


class AcademicPaperTool(DomainTool):
    name = "academic_paper"
    group = "documents"
    path_scope = PATH_SCOPE_READ
    path_arguments = ("data", "folder")    # folder: where the files are copied (the path rules see it too)
    write_path_arguments = ("folder",)     # ...and judge it as a write: a file_write rule catches it
    reads_external_files = True
    description = (
        "Writes parts of a paper as NEW files (never replacing one) in the outputs folder, and on request copies them "
        "into a folder of the open project under free names. action 'template': a venue skeleton (main.tex + an empty "
        "refs.bib; says when the venue's class is not installed in TeX). 'table': a booktabs LaTeX table from a "
        "data file, values rounded by CarlEgid's code, the best value of a column in bold. 'figure': a matplotlib "
        "script that plots columns of a data file, run sandboxed and offline; the PDF (vector), the 300 dpi PNG and "
        "the script are kept together so the figure can be rebuilt (needs matplotlib in the agent's Python). Data "
        "files: CSV, TSV, JSON lines. Use academic_build to compile the paper and academic_latex_check to check it."
    )
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["template", "table", "figure"], "description": "What to write"},
        "venue": {"type": "string", "enum": list(venues.VENUES), "default": "arxiv",
                  "description": "template: the venue's skeleton"},
        "title": {"type": "string", "default": "Title of the paper", "description": "template: the paper's title"},
        "anonymous": {"type": "boolean", "default": False,
                      "description": "template: an anonymous (double-blind) skeleton"},
        "data": {"type": "string", "description": "table / figure: the data file (.csv, .tsv, .jsonl)"},
        "columns": {"type": "array", "items": {"type": "string"},
                    "description": "table: the columns, in order (every column of the file when absent)"},
        "decimals": {"type": "integer", "minimum": 0, "default": 2, "description": "table: decimals of the numbers"},
        "bold": {"type": "object", "additionalProperties": {"type": "string"},
                 "description": "table: {column: 'max' | 'min'}, the best value of that column in bold (other "
                                "values and columns not in the table are ignored)"},
        "caption": {"type": "string", "description": "table: caption"},
        "label": {"type": "string", "description": "table: \\label key (e.g. tab:results)"},
        "x": {"type": "string", "description": "figure: the x column"},
        "ys": {"type": "array", "items": {"type": "string"}, "description": "figure: the y column(s)"},
        "kind": {"type": "string", "enum": list(figures.KINDS), "default": "line", "description": "figure: plot kind"},
        "group": {"type": "string", "description": "figure: a column whose values split the data into series"},
        "errors": {"type": "object", "additionalProperties": {"type": "string"},
                   "description": "figure, kind errorbar: {y column: column of its error bars}"},
        "labels": {"type": "object", "additionalProperties": {"type": "string"},
                   "description": "figure: {column: label shown on the axis / legend}"},
        "ylabel": {"type": "string", "description": "figure: y axis label (the y column when there is one)"},
        "logy": {"type": "boolean", "default": False, "description": "figure: logarithmic y axis"},
        "name": {"type": "string", "description": "table / figure: file stem (table_<data file name> / "
                                                  "fig_<data file name> when absent)"},
        "folder": {"type": "string", "description": "A folder of the open project (or of this chat) to copy the "
                                                    "files into; only the outputs folder when absent"}},
        "required": ["action"]}
    operation_key = "action"
    operations = action_specs(input_schema, {
        "template": ("A venue skeleton: main.tex + empty refs.bib", ("venue", "title", "anonymous"), ()),
        "table": ("A booktabs table from a data file", ("data", "columns", "decimals", "bold", "caption", "label",
                                                         "name", "folder"), ("data",)),
        "figure": ("A figure (PDF + PNG) with the Python script that makes it",
                   ("data", "x", "ys", "kind", "group", "errors", "labels", "ylabel", "logy", "name", "folder"),
                   ("data", "x", "ys"))})
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "")
        try:
            if action == "template":
                return self._template(arguments, context)
            if action == "table":
                return self._table(arguments, context)
            if action == "figure":
                return await self._figure(arguments, context)
        except (OSError, PermissionError, figures.FigureError, ValueError) as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.failure("action: template, table or figure")

    def _template(self, arguments: dict, context: ToolContext) -> ToolResult:
        rules = venues.venue(str(arguments.get("venue") or "arxiv"))
        text = venues.template(rules.key, str(arguments.get("title") or "Title of the paper"),
                               bool(arguments.get("anonymous")))
        folder = unique_output(context.workspace / "outputs", f"paper_{rules.key}", "")
        folder.mkdir(parents=True)
        main = folder / "main.tex"
        main.write_text(text, encoding="utf-8")
        refs = folder / "refs.bib"
        refs.write_text("% References: add only verified entries (academic_search / academic_references verify)\n",
                        encoding="utf-8")
        lines = [f"{rules.label} skeleton: {main} (+ {refs.name}, empty: no reference is invented)"]
        installed = _common_module._class_installed(rules.document_class)
        if installed is False:
            os_name = dependencies.current_os()
            hint = rules.install.get(os_name, "")
            lines.append(f"The class {rules.document_class}.cls is NOT installed in this TeX: ask the user to install "
                         f"it (do not install it yourself): {hint}")
        lines += [f"Note: {note}" for note in rules.notes]
        return _finish(context, "\n".join(lines), [main, refs])

    def _copy_into(self, files: list[Path], arguments: dict, context: ToolContext) -> list[str]:
        raw = str(arguments.get("folder") or "").strip()
        if not raw:
            return []
        folder = resolve_code_path(raw, context)
        if not folder.is_dir() or not is_freely_writable(folder, context) or is_sensitive_path(folder):
            return [f"not copied to {folder}: only a folder of the open project (or of this chat) is written by this "
                    "tool; copy them yourself"]
        copied = []
        for source in files:
            target = unique_output(folder, source.stem, source.suffix)
            with source.open("rb") as reader, target.open("xb") as writer:
                shutil.copyfileobj(reader, writer)
            copied.append(str(target))
        return ["copied (new files, nothing replaced): " + ", ".join(copied)]

    def _table(self, arguments: dict, context: ToolContext) -> ToolResult:
        data = _file(arguments.get("data"), context, "data file")
        text = figures.latex_table(data, path_list(arguments.get("columns")) or None,
                                   int(arguments.get("decimals") if arguments.get("decimals") is not None else 2),
                                   arguments.get("bold") if isinstance(arguments.get("bold"), dict) else None,
                                   str(arguments.get("caption") or ""), str(arguments.get("label") or ""))
        out = _output(context, f"table_{arguments.get('name') or data.stem}", ".tex", text)
        notes = self._copy_into([out], arguments, context)
        return _finish(context, "\n".join([f"Table from {data.name} (values of the file, rounded by CarlEgid): {out}",
                                           *notes, text]), [out])

    async def _figure(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science.runner import run_program

        data = _file(arguments.get("data"), context, "data file")
        services: SettingsView = context.services
        problem = dependencies.require(_agent(), ["matplotlib"], services.settings)
        if problem:
            return ToolResult.failure(problem)
        stem = re.sub(r"[^\w-]+", "_", str(arguments.get("name") or f"fig_{data.stem}")).strip("_")[:50] or "figure"
        ys = path_list(arguments.get("ys"))
        if not arguments.get("x") or not ys:
            return ToolResult.failure("give x and ys (column names of the data file)")
        script = figures.figure_script(stem, data, str(arguments["x"]), ys, str(arguments.get("kind") or "line"),
                                       str(arguments.get("group") or ""),
                                       arguments.get("errors") if isinstance(arguments.get("errors"), dict) else None,
                                       arguments.get("labels") if isinstance(arguments.get("labels"), dict) else None,
                                       str(arguments.get("ylabel") or ""), bool(arguments.get("logy")))
        folder = unique_output(context.workspace / "outputs" / "figures", stem, "")
        folder.mkdir(parents=True)
        script_path = folder / f"make_{stem}.py"
        script_path.write_text(script, encoding="utf-8")
        python = str(services.settings.agent.python_executable)
        run = await run_program(context, [python, script_path.name], readable=[data.parent, folder],
                                label=f"figure {stem}", cwd=folder,
                                timeout_s=float(academic_settings(services.settings).figure_timeout_s))
        made = [folder / f"{stem}.pdf", folder / f"{stem}.png"]
        if run.code != 0 or not all(p.is_file() for p in made):
            return ToolResult.failure(f"the figure script failed (kept at {script_path}):\n{run.output[-1500:]}"
                                      + (f"\n{run.note}" if run.note else ""))
        notes = self._copy_into([*made, script_path], arguments, context)
        return _finish(context, "\n".join([f"Figure {stem} from {data.name}: {made[0]} (vector, for the paper), "
                                           f"{made[1]} (300 dpi preview); script kept: {script_path}", *notes,
                                           f"\\includegraphics[width=\\linewidth]{{{stem}.pdf}}"]),
                       [*made, script_path])
