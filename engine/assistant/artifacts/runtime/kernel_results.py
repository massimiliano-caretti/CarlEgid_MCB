"""
The results of a CodiCEBook's runs that finished while no page followed the kernel, written into notebook.ipynb by
the ENGINE (engine/tools/code/notebook_kernel.py calls the hook made here): a new version of the artifact, author
"kernel", so the version before stays restorable from the history, instead of results kept 24 h in memory and lost.

Each written cell says where its outputs came from in its metadata.codicebook: {kernel: "machine", session, run,
written_by: "engine", finished_at (the run's end, ISO with the offset)}; the page labels it "Ran on this machine at
<time>, written in by CarlEgid while no page was open". Never written twice: a cell already holding that run (by
the page or an earlier write) is left alone, a written run is acknowledged (the kernel forgets it, a page opening
later gets no resync of it), and the page skips a run its cell already holds (notebook_kernel.js finish).

A run is written only into the code cell it ran (its id, else its "cell-N" place) whose code is still the code that
ran (the page's own hash); a cell changed or deleted meanwhile gets nothing (its outputs would describe other code):
that run is dropped, and logged. Only the changed cells are written again, in the notebook's own layout (the page's
notebook_model.js rules): every other byte of the file stays as it was.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
from datetime import datetime
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

AUTHOR = "kernel"
ENTRY = "notebook.ipynb"


# --------------------------------------------------------------------------- #
# The hook the kernel calls
# --------------------------------------------------------------------------- #

def results_writer(services: ConversationStorage, artifact_id: str, owner_id: str | None):
    """The kernel's on_unseen hook: writes the runs given, returns the ids of those handled (written, already there,
    or dropped)."""
    async def write(kernel: Any, runs: list) -> list[str]:
        session = str((getattr(kernel, "info", None) or {}).get("session", ""))
        return await asyncio.to_thread(write_runs, services, artifact_id, owner_id, session, list(runs))
    return write


def write_runs(services: ConversationStorage, artifact_id: str, owner_id: str | None, session: str, runs: list) -> list[str]:
    from engine.assistant.artifacts.runtime.access import core
    from engine.assistant.artifacts.service import artifact_service

    store = artifact_service(services).store
    record = store.get(artifact_id)
    if record is None:                                      # the notebook was deleted: nothing to write into
        return [run.run_id for run in runs]
    version = int(record["current_version"])
    text = store.read_file(artifact_id, version, ENTRY)[0].decode("utf-8")
    written, handled, ended = apply_runs(text, runs, session)
    if written != text:
        when = datetime.fromtimestamp(ended).astimezone().strftime("%Y-%m-%d %H:%M")
        core(services).publish(record, {ENTRY: written}, label=msg("Results of a run on this machine, {time}",
                                                                   time=when)[:60],
                               author=AUTHOR, user_id=owner_id, base_version=version)
        logger.info("CodiCEBook %s: %d run(s) written into the notebook by the engine (no page open)", artifact_id,
                    len(handled))
    return handled


# --------------------------------------------------------------------------- #
# The notebook text with the runs written in (pure)
# --------------------------------------------------------------------------- #

def apply_runs(text: str, runs: list, session: str) -> tuple[str, list[str], float]:
    """(the new notebook text, the run ids handled, the latest end written): each run into its cell, only the
    changed cells written again."""
    from engine.formats import ipynb
    from engine.tools.code.notebook_kernel import code_hash

    pieces = ipynb.split(text)
    cells = [json.loads(raw) for raw in pieces.cells]
    changed: set[int] = set()
    handled: list[str] = []
    ended = 0.0
    for run in sorted(runs, key=lambda kept: kept.finished_at):
        handled.append(run.run_id)
        if run.status == "aborted":
            continue                                        # it never ran: nothing to say
        index = _cell_of(cells, run, code_hash, ipynb.source_text)
        if index is None:
            logger.info("CodiCEBook run %s not written: its cell changed or is gone", run.run_id)
            continue
        cell = cells[index]
        mark = (cell.get("metadata") or {}).get("codicebook")
        if isinstance(mark, dict) and mark.get("run") == run.run_id:
            continue                                        # written already (the page, or an earlier write)
        cell["outputs"] = [_output(output) for output in run.outputs]
        cell["execution_count"] = run.count if run.status != "dead" and isinstance(run.count, int) else None
        mark = {"kernel": "machine", "session": session, "run": run.run_id, "written_by": "engine",
                "finished_at": datetime.fromtimestamp(run.finished_at).astimezone().isoformat(timespec="seconds")}
        if run.cut:
            mark["cut"] = {"shown": run.cut.get("shown"), "total": run.total, "file": run.cut.get("file")}
        cell.setdefault("metadata", {})["codicebook"] = mark
        changed.add(index)
        ended = max(ended, run.finished_at)
    if not changed:
        return text, handled, ended
    layout = ipynb.layout_of(text)
    texts = [_cell_text(cells[at], layout.indent, pieces.opening) if at in changed else raw
             for at, raw in enumerate(pieces.cells)]
    body = "".join(texts[at] + (pieces.separators[at] if at < len(pieces.separators) else "")
                   for at in range(len(texts)))
    return pieces.head + pieces.opening + body + pieces.closing + pieces.tail, handled, ended


def _cell_of(cells: list[dict], run: Any, code_hash: Any, source_text: Any) -> int | None:
    """The code cell the run ran: by its id, else by its "cell-N" place, its code unchanged; else the first code cell
    holding exactly that code (as the page finds it)."""
    def same(at: int) -> bool:
        return cells[at].get("cell_type") == "code" and code_hash(source_text(cells[at])) == run.code_hash

    anchor = str(run.cell_id)
    for at, cell in enumerate(cells):
        if cell.get("id") and str(cell["id"]) == anchor:
            return at if same(at) else None
    if anchor.startswith("cell-") and anchor[5:].isdigit() and 0 < int(anchor[5:]) <= len(cells):
        at = int(anchor[5:]) - 1
        if same(at):
            return at
    return next((at for at in range(len(cells)) if same(at)), None)


def _output(output: dict) -> dict:
    """An output as nbformat keeps it (the page's setOutputs): no transient part, a stream's text as lines."""
    from engine.formats import ipynb
    kept = copy.deepcopy(output)
    kept.pop("transient", None)
    if kept.get("output_type") == "stream" and isinstance(kept.get("text"), str):
        kept["text"] = ipynb.source_lines(kept["text"])
    return kept


def _cell_text(cell: dict, indent: int | str | None, opening: str) -> str:
    """A cell written as the page writes it (notebook_model.js cellText): the file's indent, at the cells' depth."""
    if indent is None:
        return json.dumps(cell, ensure_ascii=False, separators=(",", ":"))
    text = json.dumps(cell, ensure_ascii=False, indent=indent)
    unit = indent if isinstance(indent, str) else " " * indent
    depth = opening.split("\n", 1)[1] if "\n" in opening else ""
    return text.replace("\n", "\n" + (depth or unit + unit))
