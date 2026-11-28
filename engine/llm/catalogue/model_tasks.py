"""
Model x task table: how often each local model SUCCEEDED per kind of task, measured on THIS machine.

Every finished turn is counted once for the model that finished it, under one kind of task:

  coding      a coding turn (engine/coding/turn/task_detection.py) that worked on code: it changed files or used a
              code tool (CODE_TOOLS). The turn's coding flag alone follows the chat: "ciao" or the weather after a
              coding turn is a follow-up, and only 7 of 57 flagged runs changed files. Those count under the kinds below
  documents   the turn used the user's documents (document tools, excerpts in the context, "documents only")
  research    the turn searched or read the web (web_search, fetch_webpage, deep_research, browser...)
  tools       any other turn that called tools
  chat        a plain answer

Outcome of a turn (turn_result; turn_success is its True / False / None view):
  failure     the turn stopped badly (stuck, step limit, strategy stop, its model calls kept failing), its last tests
              failed, or it ended the way the router counts as failed (invalid tool calls, tool errors:
              engine/llm/catalogue/route_outcomes.py failure_cause)
  unverified  it finished without a failure but nothing proves it worked: it changed files, or it is a coding turn
              (or one whose kind is not known) that called no tool at all, and no test run after its last change
              passed (completion is not verification: audit 2026-10-29, I220). Neither a success nor a failure:
              counted apart, outside every rate
  success     it finished otherwise: tests passed after its last change, it used tools that all worked without
              changing files (an explanation, a search: no code test applies), or it is a pure chat turn (not a
              coding turn, no tool call, no file changed) that finished cleanly: no error, not interrupted (owner
              2026-10-29: a clean plain answer is the chat kind's success, so "chat" gets a rate; the regenerate
              amendment below is what tells a bad one)
  not counted the user stopped it, it asked a question, the engine crashed or raised (not the model's fault)

Later signals amend a success into a failure, once per turn: the user regenerated the answer, or undid the turn's file
changes (restore point). An unverified turn that gets such a signal becomes "rejected" (counted apart too): moving it
into the failures while the unverified turns nobody rejects stay out of the rate would bias the rate downward. The
turn's run keeps what was counted (task_state part "task_outcome") so an amendment never counts twice.

Stored counts: {"ok", "failed"} per kind (version 1 files), plus "unverified" and "rejected" from version 2 (0 when
absent). Counts of a version 1 file include the unverified turns among the successes (the old rule): they are kept
as they are, not migrated.

The counts live in data/model_tasks.json keyed "model|machine" (machine = GPU memory class, as the other measured
stores: engine/llm/speeds/). The model card shows a rate per kind only from MIN_SAMPLES counted turns;
before that it says "not enough data". Nothing here changes a prompt or a decision: it is measurement only.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from engine.core.service_views import ModelAccess, SettingsView

logger = logging.getLogger(__name__)

STATS_FILE = "model_tasks.json"
PART = "task_outcome"
MIN_SAMPLES = 8
MAX_ENTRIES = 300

CODING, DOCUMENTS, RESEARCH, TOOLS, CHAT = "coding", "documents", "research", "tools", "chat"
KINDS = (CODING, DOCUMENTS, RESEARCH, TOOLS, CHAT)
DOCUMENT_TOOLS = {"search_documents", "summarize_document", "ocr_document", "add_knowledge_source",
                  "list_knowledge_sources"}
RESEARCH_TOOLS = {"web_search", "fetch_webpage", "view_webpage", "deep_research", "browser"}
CODE_TOOLS = frozenset({"edit_file", "multi_edit", "write_file", "replace_symbol", "apply_patch", "refactor",
                        "run_tests", "search_code", "code_navigation", "git_diff", "git_status", "git_log"})
FAILED_STATUSES = ("stuck", "step_limit", "strategy_stop")
SUCCESS, FAILURE, UNVERIFIED = "success", "failure", "unverified"
STORE_VERSION = 2


def task_kind(coding: bool, tool_names: list[str] | tuple[str, ...], documents: bool = False) -> str:
    names = set(tool_names or ())
    if coding:
        return CODING
    if documents or names & DOCUMENT_TOOLS:
        return DOCUMENTS
    if names & RESEARCH_TOOLS:
        return RESEARCH
    return TOOLS if names else CHAT


def turn_result(status: str, loop: Any) -> str | None:
    """SUCCESS / FAILURE / UNVERIFIED for a turn that counts, None when it does not (see the module docstring)."""
    if loop is None:
        return None
    if status in FAILED_STATUSES:
        return FAILURE
    if status == "error":
        # the model's calls kept failing (loop stop reason) = the model's failure; an engine exception is not
        return FAILURE if getattr(loop, "stop_reason", "") == "error" else None
    if status != "finished":
        return None
    last_test_ok = getattr(loop, "last_test_ok", None)
    if last_test_ok is False:
        return FAILURE
    from engine.llm.catalogue import route_outcomes

    if route_outcomes.failure_cause({"outcome": route_outcomes.turn_outcome(loop, status), "status": status}):
        return FAILURE
    # tests that passed AFTER the last change are the evidence (a pass before a later edit proves nothing of it)
    if last_test_ok is True and getattr(loop, "tests_after_last_edit", True):
        return SUCCESS
    if getattr(loop, "modified_files", None):
        return UNVERIFIED
    if getattr(loop, "tool_log", None):
        return SUCCESS
    # no tool, no change: a pure chat turn succeeds, a coding turn (or unknown kind) proved nothing (owner 2026-10-29)
    return SUCCESS if getattr(getattr(loop, "_config", None), "coding", None) is False else UNVERIFIED


def turn_success(status: str, loop: Any) -> bool | None:
    """True for a success, False for a failure, None for an unverified turn or one that does not count."""
    result = turn_result(status, loop)
    return True if result == SUCCESS else False if result == FAILURE else None


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

class TaskStatsStore:
    """Success / failure counts per "model|machine" and kind of task, in a small JSON file (thread-safe)."""

    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._data: dict[str, dict] | None = None

    @staticmethod
    def key(model: str, machine: str) -> str:
        return f"{model}|{machine}"

    def _load(self) -> dict[str, dict]:
        if self._data is None:
            self._data = {}
            if self.path is not None and self.path.is_file():
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    entries = data.get("entries") if isinstance(data, dict) else None
                    # Entries of an unexpected shape (an edited or older file) are dropped, never a crash later
                    self._data = {key: entry for key, entry in (entries or {}).items()
                                  if isinstance(entry, dict) and isinstance(entry.get("kinds"), dict)} \
                        if isinstance(entries, dict) else {}
                except (OSError, ValueError) as exc:
                    logger.warning("Model task statistics not read (%s): starting again", exc)
        return self._data

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"version": STORE_VERSION, "entries": self._data}, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as exc:
            logger.warning("Model task statistics not saved: %s", exc)

    def _change(self, model: str, machine: str, kind: str, ok: int, failed: int, unverified: int = 0,
                rejected: int = 0) -> None:
        if not model or kind not in KINDS:
            return
        with self._lock:
            data = self._load()
            entry = data.setdefault(self.key(model, machine), {"model": model, "machine": machine, "kinds": {}})
            counts = entry["kinds"].setdefault(kind, {"ok": 0, "failed": 0})
            counts["ok"] = max(0, int(counts.get("ok") or 0) + ok)
            counts["failed"] = max(0, int(counts.get("failed") or 0) + failed)
            for key, step in (("unverified", unverified), ("rejected", rejected)):
                if step or key in counts:                # absent in older files and in kinds that never had one
                    counts[key] = max(0, int(counts.get(key) or 0) + step)
            entry["updated_at"] = time.time()
            if len(data) > MAX_ENTRIES:
                for name in sorted(data, key=lambda k: data[k].get("updated_at", 0))[:len(data) - MAX_ENTRIES]:
                    data.pop(name, None)
            self._save()

    def record(self, model: str, machine: str, kind: str, success: bool | None) -> None:
        """success: True / False, None = unverified (counted apart, outside the rate)."""
        if success is None:
            self._change(model, machine, kind, 0, 0, unverified=1)
        else:
            self._change(model, machine, kind, 1 if success else 0, 0 if success else 1)

    def amend(self, model: str, machine: str, kind: str, unverified: bool = False) -> None:
        """A turn counted as a success turned out to be a failure (regenerated, reverted); an unverified one: rejected."""
        if unverified:
            self._change(model, machine, kind, 0, 0, unverified=-1, rejected=1)
        else:
            self._change(model, machine, kind, -1, 1)

    def table(self, model: str, machine: str, min_samples: int = MIN_SAMPLES) -> dict:
        with self._lock:
            entry = dict(self._load().get(self.key(model, machine)) or {})
        kinds = {}
        for kind in KINDS:
            counts = (entry.get("kinds") or {}).get(kind) or {}
            ok, failed = int(counts.get("ok") or 0), int(counts.get("failed") or 0)
            turns = ok + failed                          # the rate's denominator: turns with a known outcome
            kinds[kind] = {"turns": turns, "ok": ok, "failed": failed, "measured": turns >= min_samples,
                           "success_rate": round(ok / turns, 3) if turns >= min_samples else None}
            for key in ("unverified", "rejected"):
                if counts.get(key):
                    kinds[kind][key] = int(counts[key])
        return {"min_samples": min_samples, "kinds": kinds}


_stores: dict[str, TaskStatsStore] = {}
_stores_lock = threading.Lock()


def store_for(services: SettingsView) -> TaskStatsStore:
    """The engine's store (data_dir/model_tasks.json); in memory only without a data folder."""
    try:
        directory = Path(services.settings.paths.data_dir)
    except (AttributeError, TypeError):
        directory = None
    key = str(directory or "")
    with _stores_lock:
        store = _stores.get(key)
        if store is None:
            store = _stores[key] = TaskStatsStore(directory / STATS_FILE if directory else None)
        return store


def forget_stores() -> None:
    """Tests: the next store_for() reads the file again."""
    with _stores_lock:
        _stores.clear()


# --------------------------------------------------------------------------- #
# End of a turn and later amendments
# --------------------------------------------------------------------------- #

async def record_turn(services: ModelAccess, task_store: Any, run_id: str | None, loop: Any, status: str, *,
                      documents: bool = False) -> dict | None:
    """Counts the finished turn for its model and keeps what was counted in the run. Never raises."""
    try:
        result = turn_result(status, loop)
        if result is None:
            return None
        success = result == SUCCESS
        from engine.llm.speeds.machine import current_machine

        model = loop._config.model.name
        machine = await current_machine(services)
        names = [name for name, _ in loop.tool_log]
        coding = bool(loop._config.coding and (getattr(loop, "modified_files", None) or CODE_TOOLS.intersection(names)))
        kind = task_kind(coding, names, documents or bool(getattr(loop, "documents_in_context", False)))
        store_for(services).record(model, machine, kind, None if result == UNVERIFIED else success)
        counted = {"model": model, "machine": machine, "kind": kind, "success": success, "outcome": result,
                   "amended": ""}
        if task_store is not None and run_id:
            task_store.write(run_id, parts={PART: counted})
        return counted
    except Exception as exc:
        logger.debug("Model task outcome not recorded: %s", exc)
        return None


def amend_run(services: SettingsView, task_store: Any, run_id: str, reason: str) -> bool:
    """
    A counted success of this run becomes a failure, an unverified one rejected (once). True when something changed.
    A record without "outcome" (written before version 2) is a success or a failure by its "success". Never raises.
    """
    try:
        counted = (task_store.state(run_id) or {}).get(PART) or {}
        unverified = counted.get("outcome") == UNVERIFIED
        if not (counted.get("success") or unverified) or counted.get("amended"):
            return False
        store_for(services).amend(counted["model"], counted["machine"], counted["kind"], unverified=unverified)
        task_store.write(run_id, parts={PART: {**counted, "amended": reason}})
        return True
    except Exception as exc:
        logger.debug("Model task outcome not amended: %s", exc)
        return False


def card_section(services: SettingsView, model: str, machine: str) -> dict:
    """The "tasks" section of the measured model card (engine/llm/catalogue/model_card.py)."""
    return store_for(services).table(model, machine, MIN_SAMPLES)
