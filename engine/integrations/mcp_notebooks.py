"""
CodiCEBook over MCP: the owner's notebooks (the notebook AppliCE) for the clients of `carlegid mcp-serve`, so another
agent reads, edits and runs a notebook with no CarlEgid-specific code. Offered only with
integrations.mcp_serve.codicebook on (off by default) and the notebook kind on (interface.notebook); never added to a
chat's tools, so the schema a chat's model receives is unchanged. The calls take the MCP server's own permission path
(mcp_server.run_call: the audit, the secret masking, the dialogs relayed to the client).

  notebook_list   the owner's CodiCEBooks: id, title, version, last change (reads only)
  notebook_read   the cells numbered from 1 with their ids, the outputs summarised, and where each cell's outputs come
                  from: run on this machine by CarlEgid, or only stored in the file (reads only; runtime/notebook_cells.py)
  notebook_runs   what ran: the run records of this machine (runtime/provenance_view.py: code hash, the files read
                  and written with their hashes, the environment, the cells each run depended on, whether a cell's
                  saved outputs still match their run), the runs the live kernel still keeps and the cells' run marks
  notebook_edit   edit / insert / delete ONE cell: a new version of the notebook by "assistant" (the version before
                  stays restorable in its history), only that cell written again; a changed code cell loses its stale
                  outputs. Changes something: offered only when allow_modifying names it, and it asks by default
  notebook_run    runs the code cells first..last in the notebook's machine kernel (runtime/kernel.py), under EVERY rule
                  of the page, unchanged: interface.notebook_kernel on (off by default), the owner only, the
                  notebook's own Run cells switch turned on in its page (runtime/kernel_switch.py; MCP never turns it
                  on: off is a refusal with the reason), Python only, the kernel budget, the cell time limit, the
                  sandbox plan. The call asks every time (always_ask, even with full access: the dialog shows the
                  code); a cell the destructive-action guard flags is not
                  run (that question is answered only in the interface's own dialog) and nothing after it is queued.
                  It waits up to wait_seconds for the results, without counting as a page that follows the kernel, so
                  the results are written into the notebook as usual: by the page if one is open, else by the engine
                  (runtime/kernel_results.py). Changes something: offered only when allow_modifying names it.
What a run reports is computed on this machine, not measured: the tool says so with every result.
"""

from __future__ import annotations

import asyncio
from typing import Any

from engine.assistant.artifacts.runtime import notebook_cells as cells
from engine.core.service_views import ConversationStorage, McpTools
from engine.tools.framework.base import PermissionPlan, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

KIND = "notebook"
GROUP = "artifacts"
READ_TOOLS = ("notebook_list", "notebook_read", "notebook_runs")
CHANGE_TOOLS = ("notebook_edit", "notebook_run")
POLICIES = {"notebook_list": "auto", "notebook_read": "auto", "notebook_runs": "auto", "notebook_edit": "ask",
            "notebook_run": "ask"}
WAIT_S, MAX_WAIT_S = 60, 600
SHOWN_CODE_CHARS = 1500                 # the code shown in the dialog of notebook_run
MAX_LISTED = 200
NOT_MEASURED = "Computed on this machine by the notebook's own code: a computed value is not a measurement."
READING = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
EDITING = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
RUNNING = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False)
ID = {"type": "string", "description": "The CodiCEBook's id (notebook_list)."}
CELL = {"type": "integer", "minimum": 1, "description": "A cell's number from 1 (notebook_read)."}


def enabled(settings: Any, options: dict) -> bool:
    """integrations.mcp_serve.codicebook on, and the notebook kind offered at all (interface.notebook)."""
    return options.get("codicebook") is True and getattr(getattr(settings, "interface", None), "notebook", True) is not False


def mcp_tools(services: McpTools, options: dict) -> dict[str, Tool]:
    """name -> tool for `carlegid mcp-serve` (empty while integrations.mcp_serve.codicebook is off)."""
    if not enabled(services.settings, options):
        return {}
    permissions = getattr(services, "permissions", None)
    if permissions is not None and hasattr(permissions, "set_default_policy"):
        for name, policy in POLICIES.items():
            permissions.set_default_policy(name, policy)          # a policy the owner set in settings.yaml wins
    built = (NotebookListTool(), NotebookReadTool(), NotebookRunsTool(), NotebookEditTool(), NotebookRunTool())
    return {tool.name: tool for tool in built}


# --------------------------------------------------------------------------- #
# The notebook of a call
# --------------------------------------------------------------------------- #

class Refused(Exception):
    """The call cannot go on: its message goes back to the client as the failure."""


def _viewer(context: ToolContext):
    from engine.assistant.artifacts.service import Viewer
    return Viewer(user_id=context.user_id, local=not getattr(context, "restricted", False))


def _load(context: ToolContext, notebook_id: Any) -> tuple[dict, int, str]:
    """(the record, its current version, the text of notebook.ipynb) of a CodiCEBook this account may read."""
    from engine.assistant.artifacts.service import artifact_service
    from engine.assistant.artifacts.store import ArtifactError

    services: ConversationStorage = context.services
    if getattr(context, "restricted", False):
        raise Refused("the notebooks are the owner's: not available to this account")
    service = artifact_service(services)
    try:
        record = service.get_as(str(notebook_id or ""), _viewer(context))
    except ArtifactError:
        raise Refused(f"no CodiCEBook with id {str(notebook_id)[:64]!r} (notebook_list gives the ids)") from None
    if record.get("kind") != KIND:
        raise Refused(f"{record.get('title') or record['id']!r} is not a CodiCEBook (a {record.get('kind')} AppliCE)")
    version = int(record["current_version"])
    text = service.store.read_file(record["id"], version, cells.ENTRY)[0].decode("utf-8", errors="replace")
    return record, version, text


def _opened(context: ToolContext, artifact_id: str):
    """The runtime's view of the notebook for this caller (runtime/access.py): the same checks as the page's."""
    from engine.assistant.artifacts.runtime.access import open_artifact
    from engine.security.auth.access_policy import user_is_owner

    services: ConversationStorage = context.services
    user = services.users.get(context.user_id) if context.user_id else None
    return open_artifact(services, artifact_id, user, local=True, admin=user_is_owner(user))


def _failure(error: Exception) -> ToolResult:
    return ToolResult.failure(str(getattr(error, "message", "") or error))


class _NotebookTool(Tool):
    group = GROUP
    owner_only = True

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.assistant.artifacts.runtime.access import RuntimeRefused
        from engine.formats.ipynb import NotebookError

        try:
            return await self.work(arguments, context)
        except (Refused, RuntimeRefused, cells.CellError, NotebookError) as error:
            return _failure(error)

    async def work(self, arguments: dict, context: ToolContext) -> ToolResult:
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

class NotebookListTool(_NotebookTool):
    name = "notebook_list"
    read_only = True
    description = ("Lists the owner's CodiCEBooks (Jupyter notebooks kept in CarlEgid): id, title, version and last "
                   "change, newest first. Local, reads only.")
    input_schema = {"type": "object", "properties": {"query": {"type": "string", "description": "Words of the title."}},
                    "additionalProperties": False}
    annotations = READING

    async def work(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.assistant.artifacts.service import artifact_service

        services: ConversationStorage = context.services
        if getattr(context, "restricted", False):
            raise Refused("the notebooks are the owner's: not available to this account")
        found = await asyncio.to_thread(artifact_service(services).list, _viewer(context), "mine", KIND,
                                        str(arguments.get("query") or "") or None, None, MAX_LISTED)
        if not found:
            return ToolResult("No CodiCEBook yet.")
        lines = [f"{len(found)} CodiCEBook(s):"]
        lines += [f"- {item['id']}  {item.get('title') or '(untitled)'}  (version {item.get('current_version')}, "
                  f"changed {str(item.get('updated_at') or '')[:16]})" for item in found]
        return ToolResult("\n".join(lines))


class NotebookReadTool(_NotebookTool):
    name = "notebook_read"
    read_only = True
    description = ("Reads a CodiCEBook: its cells numbered from 1 with ids, the source, the outputs summarised and "
                   "where they come from (run on this machine by CarlEgid, or only stored in the file and never "
                   "checked). Local, reads only.")
    input_schema = {"type": "object", "properties": {"notebook": ID, "first": CELL, "last": CELL},
                    "required": ["notebook"], "additionalProperties": False}
    annotations = READING

    async def work(self, arguments: dict, context: ToolContext) -> ToolResult:
        record, version, text = await asyncio.to_thread(_load, context, arguments.get("notebook"))
        shown = cells.describe(text, arguments.get("first"), arguments.get("last"))
        return ToolResult(f"{record.get('title') or 'CodiCEBook'} (id {record['id']}, version {version})\n{shown}")


class NotebookRunsTool(_NotebookTool):
    name = "notebook_runs"
    read_only = True
    description = ("The run records of a CodiCEBook on this machine: per run the cell, status, time, code hash, the "
                   "files read and written with their hashes, the environment and the cells it depended on; whether "
                   "each cell's saved outputs match their run; the live kernel's runs. Local, reads only.")
    input_schema = {"type": "object", "properties": {"notebook": ID}, "required": ["notebook"],
                    "additionalProperties": False}
    annotations = READING

    async def work(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.assistant.artifacts.runtime import kernel as runtime
        from engine.assistant.artifacts.runtime.access import RuntimeRefused
        from engine.formats import ipynb

        services: ConversationStorage = context.services
        record, version, text = await asyncio.to_thread(_load, context, arguments.get("notebook"))
        lines = [f"{record.get('title') or 'CodiCEBook'} (id {record['id']}, version {version})"]
        try:
            runtime.check(services, _opened(context, record["id"]))
            kernel = runtime.running(record["id"])
            lines += await asyncio.to_thread(self._records, services, record["id"], text)
        except RuntimeRefused as refused:
            kernel, lines = None, lines + [f"Live kernel and run records: not shown ({refused.message})"]
        if kernel is not None:
            info = kernel.describe()
            lines.append(f"Live kernel: session {info.get('session')}, {'busy' if info.get('busy') else 'idle'}, "
                         f"up {info.get('uptime_s')} s, network {info.get('network')}")
            for run in list(kernel.runs.values())[-50:]:
                lines.append(f"- run {run.run_id} cell {run.cell_id}: {run.status}"
                             + (f" In[{run.count}]" if isinstance(run.count, int) else "")
                             + (f" {run.seconds:.1f} s" if run.seconds else ""))
        elif not any(line.startswith("Live kernel") for line in lines):
            lines.append("Live kernel: none running")
        written = [(index, cell) for index, cell in enumerate(ipynb.parse(text).data["cells"])
                   if cell.get("cell_type") == "code" and cell.get("outputs")]
        lines.append(f"In the file: {len(written)} code cell(s) with outputs")
        lines += [f"- cell {index + 1} (id {cells.anchor(cell, index)}): {cells.origin(cell)}" for index, cell in written]
        return ToolResult("\n".join(lines + [NOT_MEASURED]))

    @staticmethod
    def _records(services: ConversationStorage, artifact_id: str, text: str) -> list[str]:
        from engine.assistant.artifacts.runtime.provenance_view import mcp_lines
        from engine.formats import ipynb

        numbers = {cells.anchor(cell, index): index + 1 for index, cell in enumerate(ipynb.parse(text).data["cells"])}
        return mcp_lines(services, artifact_id, text, lambda anchor: numbers.get(anchor))


# --------------------------------------------------------------------------- #
# Changing
# --------------------------------------------------------------------------- #

class NotebookEditTool(_NotebookTool):
    name = "notebook_edit"
    read_only = False
    description = ("Changes ONE cell of a CodiCEBook: edit (its whole new source), insert (a new cell before or after "
                   "a cell, or at the end) or delete. Saved as a new version; the previous one stays restorable. "
                   "Read the notebook first (notebook_read).")
    input_schema = {"type": "object", "properties": {
        "notebook": ID, "action": {"type": "string", "enum": list(cells.ACTIONS)}, "cell": CELL,
        "cell_id": {"type": "string", "description": "Or the cell's id (notebook_read)."},
        "source": {"type": "string", "description": "edit / insert: the cell's whole text."},
        "cell_type": {"type": "string", "enum": list(cells.CELL_TYPES)},
        "position": {"type": "string", "enum": ["before", "after"], "description": "insert: next to `cell`."}},
        "required": ["notebook", "action"], "additionalProperties": False}
    annotations = EDITING

    def permission_summary(self, arguments: dict) -> str:
        what = f"cell {arguments.get('cell') or arguments.get('cell_id') or '(end)'}"
        source = str(arguments.get("source") or "")
        return (f"{arguments.get('action')} {what} of the CodiCEBook {arguments.get('notebook')} (a new version)"
                + (f":\n{source[:SHOWN_CODE_CHARS]}" if source else ""))

    async def work(self, arguments: dict, context: ToolContext) -> ToolResult:
        record, version, text = await asyncio.to_thread(_load, context, arguments.get("notebook"))
        written, done = cells.change(text, str(arguments.get("action") or ""), arguments.get("cell"),
                                     str(arguments.get("cell_id") or ""), arguments.get("source"),
                                     str(arguments.get("cell_type") or ""), str(arguments.get("position") or "after"))
        if written == text:
            return ToolResult(f"Nothing changed: {done}.")
        saved = await asyncio.to_thread(self._publish, context, record, written, version, done)
        return ToolResult(f"CodiCEBook {record['id']}: {done}; saved as version {saved.get('current_version')}"
                          + (" (merged with a save made meanwhile)" if saved.get("merged_with") else "")
                          + f". Version {version} stays restorable.")

    @staticmethod
    def _publish(context: ToolContext, record: dict, text: str, version: int, done: str) -> dict:
        from engine.assistant.artifacts.service import artifact_service
        from engine.assistant.artifacts.store import ArtifactError

        services: ConversationStorage = context.services
        try:
            return artifact_service(services).publish(record["id"], _viewer(context), [{"path": cells.ENTRY,
                                                      "content": text}], author="assistant",
                                                      label=f"MCP: {done}"[:60], base_version=version)
        except ArtifactError as error:
            raise Refused(f"not saved: {getattr(error, 'message', error)}") from None


class NotebookRunTool(_NotebookTool):
    name = "notebook_run"
    read_only = False
    description = ("Runs the code cells first..last of a CodiCEBook in its kernel on this machine and returns their "
                   "outputs. Only for a notebook its owner allowed to run, in its page; asks every time. "
                   "Results are computed, not measured.")
    input_schema = {"type": "object", "properties": {
        "notebook": ID, "first": CELL, "last": CELL,
        "wait_seconds": {"type": "integer", "minimum": 0, "maximum": MAX_WAIT_S,
                         "description": f"How long to wait for the results (default {WAIT_S})."}},
        "required": ["notebook"], "additionalProperties": False}
    annotations = RUNNING

    def permission_plan(self, arguments: dict, context: ToolContext) -> PermissionPlan | None:
        """The dialog every time (full access too), with the code that would run."""
        try:
            record, _, text = _load(context, arguments.get("notebook"))
            chosen = cells.code_cells(text, arguments.get("first"), arguments.get("last"))
        except Exception as error:                        # the run itself refuses it with the reason
            return PermissionPlan(always_ask=True, summary=f"Run cells of a CodiCEBook on this machine ({error})")
        code = "\n\n".join(f"# cell {number}\n{source}" for number, _, source in chosen if source.strip())
        shown = code[:SHOWN_CODE_CHARS] + (" ..." if len(code) > SHOWN_CODE_CHARS else "")
        return PermissionPlan(always_ask=True, summary=(
            f"Run {len(chosen)} code cell(s) of the CodiCEBook \"{record.get('title') or record['id']}\" in its "
            f"kernel on this machine (its sandbox: its own folder, no secrets, the network only if you opened it):\n"
            f"{shown}"))

    async def work(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.assistant.artifacts.runtime import kernel as runtime
        from engine.formats import ipynb

        services: ConversationStorage = context.services
        record, _, text = await asyncio.to_thread(_load, context, arguments.get("notebook"))
        opened = _opened(context, record["id"])
        runtime.check_allowed(services, opened)          # the switch, the owner, the owner's permission here
        chosen = [cell for cell in cells.code_cells(text, arguments.get("first"), arguments.get("last"))
                  if cell[2].strip()]
        if not chosen:
            raise Refused("no code to run in those cells")
        everything = "\n".join(source for _, _, source in cells.code_cells(text))
        before = runtime.running(record["id"])
        await runtime.open_kernel(services, opened, everything, ipynb.language_key(ipynb.parse(text).data))
        if before is None and (started := runtime.running(record["id"])) is not None:
            started.unfollowed()                         # no page opened it: the engine writes its results in
        queued, stopped = [], ""
        for number, anchor, source in chosen:
            answer = await runtime.execute(services, opened, anchor, source)
            if answer.get("needs_confirmation"):
                stopped = (f"cell {number} was NOT run, nor anything after it: the destructive-action guard flagged it "
                           f"({(answer.get('confirm') or {}).get('warning') or 'a destructive action'}); run it from "
                           "the CodiCEBook's page, where you can confirm it")
                break
            kernel = runtime.running(record["id"])
            run = kernel.runs.get(answer["run"]) if kernel is not None else None
            if run is not None:
                queued.append((number, run))
        wait = arguments.get("wait_seconds")
        wait = WAIT_S if not isinstance(wait, int) else max(0, min(wait, MAX_WAIT_S))
        kernel = runtime.running(record["id"])
        finished = True
        if kernel is not None and queued:
            finished = await kernel.settled([run.run_id for _, run in queued], float(wait))
        return ToolResult(self._report(record, queued, stopped, finished))

    @staticmethod
    def _report(record: dict, queued: list, stopped: str, finished: bool) -> str:
        lines = [f"CodiCEBook {record['id']}: {len(queued)} cell(s) queued in its kernel on this machine. "
                 + NOT_MEASURED]
        for number, run in queued:
            head = f"--- cell {number}: {run.status}" + (f" In[{run.count}]" if isinstance(run.count, int) else "")
            head += f" {run.seconds:.1f} s" if run.seconds else ""
            outputs = [cells.output_line(output) for output in run.outputs[:8]]
            lines.append(head + ("\n" + "\n".join(outputs) if outputs else ""))
        if stopped:
            lines.append(stopped)
        if not finished:
            lines.append("Still running: notebook_runs shows how it goes; the results go into the notebook when done.")
        lines.append("The results are written into the notebook as a new version: by its page if it is open, else "
                     "by CarlEgid within seconds.")
        return "\n".join(lines)
