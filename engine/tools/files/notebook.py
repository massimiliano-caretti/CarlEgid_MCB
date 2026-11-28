"""
edit_notebook: cell-level editing of an EXISTING Jupyter notebook (.ipynb), optionally running the cells.

  read     the cells, numbered from 1 (type, id, source, a summary of the outputs); it counts as reading the file,
           so the edits below are allowed afterwards (as read_file before edit_file)
  edit     replaces the source of one cell (optionally its type); a changed code cell loses its stale outputs
  insert   a new cell before / after a cell, or at the end
  delete   removes one or more cells
  run      runs code cells in a FRESH kernel of the agent's Python environment (nbclient): every cell from the first
           one up to the last requested cell runs, in order, so the requested cells see the state they expect; the
           outputs of the requested cells are stored in the notebook. edit / insert accept run=true.

Every change goes through the SAME path as edit_file (engine/tools/files/edit.py write_and_report): the notebook
must have been read in this chat and be unchanged since (file_versions), CarlEgid's own folders are refused, the
permission is free in the working folder and the open project and asked elsewhere, the restore point keeps the
original bytes (undo_changes puts the notebook back: deleting a cell is an edit of the user's file, so it is always
undoable), the write is atomic. Deleting EVERY cell is refused (it would empty the user's notebook): only the user
can decide that. A Python code cell with a syntax error is refused before writing (IPython magics and shell escapes
are allowed), as edit_file refuses one in a .py file.

Running a cell is running code: it asks like run_python (the permission dialog shows the code), goes through the
destructive-action guard and the deletion snapshot, and runs in the task sandbox (network off unless approved),
with the notebook's folder as the current folder. It needs nbclient + ipykernel in the agent environment; when they
are missing the edit is kept and the run is reported as not possible.

The JSON keeps the notebook's own layout (indent, key order, final newline) so the diff of the file stays small.
The tool is offered only by keyword (engine/agents/tool_choice/tool_selector/: .ipynb, Jupyter, notebook cells), so the prompt
of unrelated turns stays byte-identical.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import difflib
import json
import re
import uuid
from datetime import datetime
from pathlib import Path

from engine.coding.workspace.paths import display_path, is_freely_writable
from engine.core.i18n import msg
from engine.storage.output_names import free_file
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec
from engine.tools.files.edit import EditError, _EditToolBase, write_and_report
from engine.tools.files.files import is_sensitive_path
from engine.core.service_views import PermissionsSandbox, SettingsView

HELPER = Path(__file__).resolve().parents[2] / "sandbox" / "helpers" / "notebook_runner.py"
ACTIONS = ("read", "edit", "insert", "delete", "run")
CELL_TYPES = ("code", "markdown", "raw")
READ_SOURCE_CHARS = 1500                   # source shown per cell by "read"
OUTPUT_TEXT_CHARS = 1200                   # text output shown per executed cell
MAGIC_LINE = re.compile(r"^\s*([%!?]|.*\?\s*$)")


class NotebookError(EditError):
    """The notebook cannot be read or the requested change makes no sense."""


# --------------------------------------------------------------------------- #
# Notebook JSON
# --------------------------------------------------------------------------- #

def parse_notebook(text: str) -> dict:
    try:
        notebook = json.loads(text)
    except ValueError as exc:
        raise NotebookError(f"not a valid notebook (JSON error: {exc})") from exc
    if not isinstance(notebook, dict) or not isinstance(notebook.get("cells"), list):
        raise NotebookError("not a Jupyter notebook: no 'cells' list (only nbformat 4 notebooks are edited)")
    if int(notebook.get("nbformat") or 4) < 4:
        raise NotebookError("nbformat 3 notebook: open and save it once in Jupyter to convert it to version 4")
    return notebook


def dump_notebook(notebook: dict, original: str) -> str:
    """Serialises with the original layout: indent (Jupyter writes 1), sorted keys when they were, final newline."""
    match = re.match(r"\{\r?\n( +|\t)\"", original)
    indent = (match.group(1) if match.group(1) == "\t" else len(match.group(1))) if match else None
    sort_keys = list(notebook.keys()) == sorted(notebook.keys())
    text = json.dumps(notebook, indent=indent, ensure_ascii=False, sort_keys=sort_keys)
    return text + ("\n" if original.endswith("\n") else "")


def source_text(cell: dict) -> str:
    source = cell.get("source", "")
    return "".join(source) if isinstance(source, list) else str(source or "")


def source_lines(text: str) -> list[str]:
    """The nbformat list form: lines keeping their newline, the last one without."""
    return text.splitlines(keepends=True)


def kernel_language(notebook: dict) -> str:
    metadata = notebook.get("metadata") or {}
    language = (metadata.get("kernelspec") or {}).get("language") or (metadata.get("language_info") or {}).get("name")
    return str(language or "python").lower()


def kernel_name(notebook: dict) -> str:
    name = str(((notebook.get("metadata") or {}).get("kernelspec") or {}).get("name") or "")
    # A Python notebook runs on the agent environment's own kernel, whatever the name it was saved with
    return "python3" if kernel_language(notebook) == "python" else name


def syntax_problem(source: str) -> str | None:
    """A Python syntax error of a code cell (magics and shell escapes blanked first), or None."""
    if source.lstrip().startswith("%%"):
        return None                                    # cell magic: another language inside
    lines = ["" if MAGIC_LINE.match(line) else line for line in source.splitlines()]
    try:
        ast.parse("\n".join(lines))
    except SyntaxError as exc:
        return f"line {exc.lineno}: {exc.msg}"
    return None


def needs_ids(notebook: dict) -> bool:
    return (int(notebook.get("nbformat") or 4), int(notebook.get("nbformat_minor") or 0)) >= (4, 5) or \
        any("id" in cell for cell in notebook["cells"])


def new_cell(cell_type: str, source: str, notebook: dict) -> dict:
    cell: dict = {"cell_type": cell_type, "metadata": {}, "source": source_lines(source)}
    if cell_type == "code":
        cell.update({"execution_count": None, "outputs": []})
    if needs_ids(notebook):
        used = {cell.get("id") for cell in notebook["cells"]}
        cell_id = uuid.uuid4().hex[:8]
        while cell_id in used:
            cell_id = uuid.uuid4().hex[:8]
        cell["id"] = cell_id
    return cell


def output_summary(cell: dict) -> str:
    outputs = cell.get("outputs") or []
    if not outputs:
        return ""
    kinds = []
    for output in outputs:
        kind = output.get("output_type", "?")
        if kind == "error":
            kind = f"error {output.get('ename', '')}"
        elif kind in ("display_data", "execute_result"):
            kind = "/".join(sorted(k.split("/")[-1] for k in (output.get("data") or {}))) or kind
        kinds.append(kind)
    return f"[outputs: {', '.join(kinds)}]"


def output_text(output: dict) -> str:
    kind = output.get("output_type")
    if kind == "stream":
        text = output.get("text", "")
    elif kind == "error":
        return f"{output.get('ename', '')}: {output.get('evalue', '')}"
    else:
        text = (output.get("data") or {}).get("text/plain", "")
    return "".join(text) if isinstance(text, list) else str(text or "")


# --------------------------------------------------------------------------- #
# The tool
# --------------------------------------------------------------------------- #

def _args(schema: dict, names: tuple[str, ...], required: tuple[str, ...] = ()) -> dict:
    """One action's catalogue entry: those properties of the tool's schema, the ones it requires."""
    return {"type": "object", "properties": {name: schema["properties"][name] for name in names},
            "required": list(required)}


class EditNotebookTool(_EditToolBase):
    name = "edit_notebook"
    description = (
        "Edits an EXISTING Jupyter notebook (.ipynb) cell by cell: 'read' lists the cells (from 1, with id, source, "
        "outputs; first), 'edit' replaces a cell's source, 'insert' adds one, 'delete' removes cells, 'run' runs code "
        "cells in a fresh kernel (the ones above first) and stores the outputs; edit / insert accept run=true. "
        "Undoable (undo_changes). New notebook: write_file."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": ".ipynb file"},
            "action": {"type": "string", "enum": list(ACTIONS), "description": "Action"},
            "cell": {"type": "integer", "description": "Cell number (insert: anchor)"},
            "cells": {"type": "array", "items": {"type": "integer"}, "description": "delete/run: cells"},
            "cell_id": {"type": "string", "description": "Cell id instead"},
            "source": {"type": "string", "description": "Whole new source"},
            "cell_type": {"type": "string", "enum": list(CELL_TYPES), "description": "Type (insert: code)"},
            "position": {"type": "string", "default": "after", "description": "before, after, end; others: after"},
            "run": {"type": "boolean", "description": "Run it after"},
        },
        "required": ["path", "action"],
    }
    operation_key = "action"
    operations = {
        "read": OperationSpec("List the cells with their sources and outputs", _args(input_schema, ())),
        "edit": OperationSpec("Replace the source of one cell (cell or cell_id)", _args(
            input_schema, ("cell", "cell_id", "source", "cell_type", "run"), ("source",))),
        "insert": OperationSpec("Add a cell before / after a cell, or at the end", _args(
            input_schema, ("cell", "cell_id", "position", "source", "cell_type", "run"), ("source",))),
        "delete": OperationSpec("Remove one cell (cell / cell_id) or several (cells)",
                                _args(input_schema, ("cell", "cell_id", "cells"))),
        "run": OperationSpec("Run code cells (cell / cell_id / cells) in a fresh kernel and store their outputs",
                             _args(input_schema, ("cell", "cell_id", "cells"))),
    }
    # Edits and deletions are undoable (restore point); running cells executes the notebook's code (any effect)
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False)

    # -- permission ------------------------------------------------------ #
    def _runs(self, arguments: dict) -> bool:
        action = str(arguments.get("action") or "")
        return action == "run" or (action in ("edit", "insert") and bool(arguments.get("run")))

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        """Reading asks only for sensitive paths; editing as edit_file; running code always asks (like run_python)."""
        if str(arguments.get("action") or "") == "read":
            return is_sensitive_path(str(arguments.get("path", "")), context) or \
                is_sensitive_path(str(self._target(arguments, context)))
        return self._runs(arguments) or super().requires_confirmation(arguments, context)

    def permission_summary(self, arguments: dict) -> str:
        action, path = str(arguments.get("action") or ""), arguments.get("path")
        where = arguments.get("cells") or arguments.get("cell") or arguments.get("cell_id") or ""
        text = msg("Notebook {path}: {action} cell {cell}", path=path, action=action, cell=where)
        if arguments.get("source") is not None:
            text += "\n\n" + str(arguments.get("source"))[:1500]
        if self._runs(arguments):
            text += "\n\n" + msg("The cells up to this one run as Python code in the sandbox.")
        return text

    def call_impact(self, arguments: dict, context: ToolContext):
        """What running the cells touches (as run_python's code): None when nothing runs."""
        if not self._runs(arguments):
            return None
        from engine.security.guards.destructive_notebook import notebook_parts
        from engine.security.permissions.impact import python_impact, shell_impact

        path = self._target(arguments, context)
        try:
            notebook = parse_notebook(path.read_text(encoding="utf-8"))
            cells = [source_text(c) for c in notebook["cells"] if c.get("cell_type") == "code"]
        except (OSError, EditError):
            cells = []
        # Each cell on its own: a %%bash cell or a syntax error no longer hides the others, shell lines are read as
        # shell (review 2026-10-29)
        python, shells, opaque = notebook_parts([*cells, str(arguments.get("source") or "")])
        impact = python_impact("\n".join(python), path.parent)
        for text in shells:
            impact.merge(shell_impact(text, path.parent))
        if opaque and "python" not in impact.opaque:
            impact.opaque.append("python")
        return impact

    # -- run --------------------------------------------------------------- #
    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = self._target(arguments, context)
        action = str(arguments.get("action") or "").strip().lower()
        if action not in ACTIONS:
            return ToolResult.failure(f"unknown action '{action}': one of {', '.join(ACTIONS)}")
        if path.suffix.lower() != ".ipynb":
            return ToolResult.failure(f"{path.name} is not a Jupyter notebook (.ipynb): use edit_file")
        if self._runs(arguments) and not context.computer_access:
            return ToolResult.failure("running cells needs computer access (it runs code): edit without run=true")
        try:
            if action == "read":
                return self._read(path, context)
            before = self._load(path, context)
            notebook = parse_notebook(before)
            if action == "run":
                targets = self._targets(notebook, arguments, several=True)
                return await self._run_cells(path, before, notebook, targets, context, arguments, prefix="")
            notebook, summary, targets, cell_diff = self._change(notebook, action, arguments)
        except EditError as exc:
            return ToolResult.failure(str(exc))
        after = dump_notebook(notebook, before)
        result = await write_and_report(path, before, after, context, "Notebook edited")
        if not result.ok:
            return result
        name = display_path(path, context)
        result.output = (f"Notebook edited: {name}: {summary} (now {len(notebook['cells'])} cells). "
                         f"undo_changes restores the previous notebook.\n{cell_diff}").rstrip()
        if self._runs(arguments) and targets:
            ran = await self._run_cells(path, after, notebook, targets, context, arguments,
                                        prefix=result.output + "\n\n")
            # One change for the after-edit hooks: from the notebook before the edit to the one with the outputs
            ran.edit_texts = (path, before, ran.edit_texts[2]) if getattr(ran, "edit_texts", None) else \
                result.edit_texts
            return ran
        return result

    def _read(self, path: Path, context: ToolContext) -> ToolResult:
        if not path.is_file():
            return ToolResult.failure(f"file does not exist: {path} (to create a notebook use write_file)")
        data = path.read_bytes()
        notebook = parse_notebook(data.decode("utf-8", errors="replace"))
        services: PermissionsSandbox = context.services
        services.file_reads.record(context.conversation_id, path, data)    # edits allowed from now on
        language = kernel_language(notebook)
        lines = [f"Notebook {display_path(path, context)}: {len(notebook['cells'])} cells, kernel language {language}"]
        for number, cell in enumerate(notebook["cells"], 1):
            source = source_text(cell)
            shown = source if len(source) <= READ_SOURCE_CHARS else \
                source[:READ_SOURCE_CHARS] + f"\n... ({len(source) - READ_SOURCE_CHARS} more characters)"
            head = f"--- cell {number} [{cell.get('cell_type', '?')}]"
            if cell.get("id"):
                head += f" id={cell['id']}"
            if cell.get("cell_type") == "code" and cell.get("execution_count") is not None:
                head += f" In[{cell['execution_count']}]"
            summary = output_summary(cell)
            lines.append(f"{head} {summary}".rstrip() + f"\n{shown}")
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars))

    def _index(self, notebook: dict, cell, cell_id: str = "") -> int:
        cells = notebook["cells"]
        if cell_id:
            for index, item in enumerate(cells):
                if item.get("id") == cell_id:
                    return index
            raise NotebookError(f"no cell with id '{cell_id}' (read the notebook to see the ids)")
        try:
            number = int(cell)
        except (TypeError, ValueError):
            raise NotebookError("say which cell: `cell` (number from 1) or `cell_id`") from None
        if not 1 <= number <= len(cells):
            raise NotebookError(f"cell {number} does not exist: the notebook has {len(cells)} cells")
        return number - 1

    def _targets(self, notebook: dict, arguments: dict, several: bool) -> list[int]:
        given = arguments.get("cells")
        if several and isinstance(given, list) and given:
            return sorted({self._index(notebook, number) for number in given})
        return [self._index(notebook, arguments.get("cell"), str(arguments.get("cell_id") or ""))]

    def _check_source(self, notebook: dict, cell_type: str, source: str) -> None:
        if cell_type == "code" and kernel_language(notebook) == "python":
            problem = syntax_problem(source)
            if problem:
                raise NotebookError(f"the new code cell has a Python syntax error ({problem}): the notebook was not "
                                    "changed")

    def _change(self, notebook: dict, action: str, arguments: dict) -> tuple[dict, str, list[int], str]:
        """Applies edit / insert / delete: (notebook, summary, cells to run, a diff of the cell sources)."""
        cells = notebook["cells"]
        if action == "delete":
            targets = self._targets(notebook, arguments, several=True)
            if len(targets) >= len(cells):
                raise NotebookError("deleting every cell would empty the user's notebook: not done. Ask the user; "
                                    "delete fewer cells")
            removed = [cells[index] for index in targets]
            notebook["cells"] = [cell for index, cell in enumerate(cells) if index not in targets]
            diff = "\n".join(f"Deleted cell {index + 1} [{cell.get('cell_type')}]:\n{source_text(cell)[:600]}"
                             for index, cell in zip(targets, removed))
            numbers = ", ".join(str(index + 1) for index in targets)
            return notebook, f"deleted cell(s) {numbers}", [], diff
        source = arguments.get("source")
        if source is None:
            raise NotebookError(f"{action} needs `source` (the whole text of the cell)")
        source = str(source)
        if action == "edit":
            index = self._targets(notebook, arguments, several=False)[0]
            cell = cells[index]
            cell_type = str(arguments.get("cell_type") or cell.get("cell_type") or "code")
            if cell_type not in CELL_TYPES:
                raise NotebookError(f"cell_type must be one of {', '.join(CELL_TYPES)}")
            old = source_text(cell)
            if old == source and cell_type == cell.get("cell_type"):
                raise NotebookError("the new source is identical to the current one: no change")
            self._check_source(notebook, cell_type, source)
            cell["source"] = source_lines(source)
            if cell_type != cell.get("cell_type"):
                cell["cell_type"] = cell_type
                if cell_type == "code":
                    cell.setdefault("outputs", [])
                    cell.setdefault("execution_count", None)
                else:
                    cell.pop("outputs", None)
                    cell.pop("execution_count", None)
            if cell_type == "code":                     # stale outputs of the old code
                cell["outputs"], cell["execution_count"] = [], None
            diff = "\n".join(difflib.unified_diff(old.splitlines(), source.splitlines(), f"cell {index + 1} (before)",
                                                  f"cell {index + 1} (after)", lineterm="", n=2))
            return notebook, f"cell {index + 1} edited", ([index] if cell_type == "code" else []), diff
        # insert
        cell_type = str(arguments.get("cell_type") or "code")
        if cell_type not in CELL_TYPES:
            raise NotebookError(f"cell_type must be one of {', '.join(CELL_TYPES)}")
        self._check_source(notebook, cell_type, source)
        position = str(arguments.get("position") or "after")
        if position == "end" or (arguments.get("cell") is None and not arguments.get("cell_id")):
            index = len(cells)
        else:
            anchor = self._targets(notebook, arguments, several=False)[0]
            index = anchor if position == "before" else anchor + 1
        cells.insert(index, new_cell(cell_type, source, notebook))
        return (notebook, f"new {cell_type} cell {index + 1} inserted", ([index] if cell_type == "code" else []),
                f"New cell {index + 1} [{cell_type}]:\n{source[:1500]}")

    # -- running ----------------------------------------------------------- #
    async def _run_cells(self, path: Path, text: str, notebook: dict, targets: list[int], context: ToolContext,
                         arguments: dict, prefix: str) -> ToolResult:
        """
        Runs the cells up to the last target in the agent's kernel, sandboxed, and stores the targets' outputs.
        `arguments` are the call's own: the approval (call_sandbox), the guard's confirmation and the deletion
        snapshot are keyed by them.
        """
        from engine.coding.workspace.scratch import scratch_dir
        from engine.security.guards.deletion_runtime import net_guard, open_net, settle_into
        from engine.security.guards.destructive_guard import guard_tool_call
        from engine.tools.code.python_session import python_prefix
        from engine.sandbox.core import PURPOSE_SCRIPT, call_sandbox, complete_home_deletes, plan_for, run_sandboxed

        targets = [index for index in targets if notebook["cells"][index].get("cell_type") == "code"]
        if not targets:
            return ToolResult(prefix + "Nothing to run: the chosen cells are not code cells.")
        last = max(targets)
        cells = [source_text(cell) for cell in notebook["cells"][:last + 1] if cell.get("cell_type") == "code"]
        # destructive code: explicit confirmation; per cell, shell lines and %%bash cells too (review 2026-10-29)
        refusal = await guard_tool_call(self, arguments, context, cells=cells, cwd=path.parent)
        if refusal:
            return ToolResult(prefix + refusal.output, ok=False)
        services: SettingsView = context.services
        agent = services.settings.agent
        python = Path(str(agent.python_executable))
        scratch = scratch_dir(context)
        runtime = scratch / "jupyter"
        runtime.mkdir(parents=True, exist_ok=True)
        result_file = scratch / f"notebook_run_{datetime.now():%Y%m%d_%H%M%S_%f}.json"
        folder = path.parent
        opened = call_sandbox(context, self.name, arguments)
        writable = [*opened.writable, *([folder] if is_freely_writable(folder, context) else [])]
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, writable=writable,
                        readable=[*opened.readable, folder, HELPER, python_prefix(python)], cwd=folder,
                        network=opened.network, network_reason=opened.network_reason, isolate=opened.isolate,
                        host_reasons=opened.host_reasons)
        net, refusal = await open_net(self, arguments, context, plan)
        if refusal:
            return ToolResult(prefix + refusal.output, ok=False)
        timeout = float(agent.command_timeout_s)
        try:
            async with net_guard(net):                  # settled also when the run fails or is stopped
                await context.status(msg("Running notebook cells of {name}", name=path.name))
                run = await run_sandboxed(plan, [str(python), "-I", str(HELPER), str(path), str(result_file),
                                                 ",".join(str(i) for i in targets), str(int(timeout)),
                                                 kernel_name(notebook)],
                                          folder, timeout + 30, workspace=context.workspace,
                                          extra_env={"JUPYTER_RUNTIME_DIR": str(runtime),
                                                     "IPYTHONDIR": str(runtime / "ipython"), "MPLBACKEND": "Agg"},
                                          label=f"edit_notebook run {path.name}")
        except asyncio.CancelledError:
            result_file.unlink(missing_ok=True)                   # CarlEgid's own scratch file
            raise
        try:
            report = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report = None
        finally:
            result_file.unlink(missing_ok=True)                   # CarlEgid's own scratch file
        if report is None or report.get("missing"):
            why = (f"{report['missing']} is not installed in the agent's Python environment ({python})"
                   if report else f"the kernel could not run (exit {run.code}): {run.output.strip()[-800:]}")
            result = ToolResult(prefix + f"Cells NOT run: {why}." + (f"\n{run.note()}" if run.note() else ""),
                                ok=False)
            return await settle_into(net, result)
        output, files = self._run_report(path, report, targets, context)
        failed = any(item.get("error") for item in report.get("cells") or [] if item.get("index") in targets)
        result = ToolResult(prefix + output, ok=bool(report.get("ok")) and not failed, files=files)
        completed = complete_home_deletes(opened, run.output, plan)
        if completed:
            result.output += f"\n{completed}"
        if run.note():
            result.output += f"\n{run.note()}"
        # The deletion snapshot is settled BEFORE the outputs are written: its hard links would block the atomic write
        result = await settle_into(net, result)
        if self._merge_outputs(notebook, report, targets):
            written = await write_and_report(path, text, dump_notebook(notebook, text), context, "Notebook outputs saved")
            if written.ok:
                result.output += "\nThe outputs of the run cells were saved in the notebook."
                result.edit_texts = written.edit_texts
            else:
                result.output += f"\nOutputs NOT saved in the notebook: {written.output}"
        result.output = truncate(result.output, agent.max_tool_output_chars)
        return result

    @staticmethod
    def _merge_outputs(notebook: dict, report: dict, targets: list[int]) -> bool:
        changed = False
        for item in report.get("cells") or []:
            index = item.get("index")
            if index in targets and item.get("execution_count") is not None:
                cell = notebook["cells"][index]
                cell["outputs"], cell["execution_count"] = item.get("outputs") or [], item["execution_count"]
                changed = True
        return changed

    def _run_report(self, path: Path, report: dict, targets: list[int], context: ToolContext) -> tuple[str, list[Path]]:
        lines, files = [], []
        if report.get("error"):
            lines.append(f"Run stopped: {report['error']}")
        outputs_dir = context.workspace / "outputs"
        for item in report.get("cells") or []:
            index = item.get("index")
            if item.get("error") and index not in targets:
                lines.append(f"cell {index + 1} (run before the requested ones) failed: {item['error']}")
            if index not in targets:
                continue
            if item.get("execution_count") is None:
                lines.append(f"cell {index + 1}: not run")
                continue
            texts = []
            for number, output in enumerate(item.get("outputs") or [], 1):
                image = (output.get("data") or {}).get("image/png")
                if image:
                    outputs_dir.mkdir(parents=True, exist_ok=True)
                    # an earlier result is never overwritten
                    target = free_file(outputs_dir, f"{path.stem}_cell{index + 1}_{number}", ".png", separator="-",
                                       mkdir=False)
                    try:
                        target.write_bytes(base64.b64decode("".join(image) if isinstance(image, list) else image))
                        files.append(target)
                        texts.append(f"[image: {target}]")
                    except (OSError, ValueError):
                        texts.append("[image]")
                text = output_text(output)
                if text:
                    texts.append(text if len(text) <= OUTPUT_TEXT_CHARS else text[:OUTPUT_TEXT_CHARS] + " ...")
            status = f"error {item['error']}" if item.get("error") else "ok"
            lines.append(f"cell {index + 1} In[{item['execution_count']}] {status}" +
                         ("\n" + "\n".join(texts) if texts else " (no output)"))
        return "\n".join(lines) or "Run finished (no output).", files
