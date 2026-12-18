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

The counts live in data/model_tasks.json (machine = GPU memory class, as the other measured stores: engine/llm/speeds/).

MEASURED CAPABILITY MATRIX (EV-8, EV26-19; store version 3): one ROW per model identity on a machine, never mixed:
  digest     the first 12 characters of the weights' digest (engine/llm/speeds/identity.py parts, the speed identity's)
  runtime    the engine that served the model ("ollama", "llamacpp", ...: the speed identity's backend)
  context    the turn's context window as a bucket (context_bucket: "8k" = 4097..8192 tokens, ...)
each "unknown" when it could not be told. Rows are keyed "model|machine|digest|runtime|context"; the row whose three
parts are all unknown keeps the old key "model|machine": the rows of versions 1 and 2 become it unchanged (an automatic,
idempotent migration: their identity fields are added "unknown" at load), so a previous version still reads and
updates them. Each cell (row x kind) carries its sample size n and its last update, and one state kept apart:
  untested     no turn counted                         unsupported  none counted and the model declared no tool calls
  verified     at least one success                    failed       outcomes counted, no success
  unverified   only unverified turns
A count the row never recorded (unverified / rejected of a version 1 or 2 row, a cell's update time) is null, never
zero. The model card shows the rows (card_section); the router's cost check (route_cost.py) still reads table(), the
sum of a model's rows on a machine, as before EV-8. The card shows a rate per kind only from MIN_SAMPLES counted turns;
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
STORE_VERSION = 3
UNKNOWN = "unknown"
IDENTITY = ("digest", "runtime", "context")
TOOL_KINDS = (CODING, RESEARCH, TOOLS)                # kinds a model without tool calls cannot do
UNTESTED, UNSUPPORTED, VERIFIED, FAILED, NOT_VERIFIED = "untested", "unsupported", "verified", "failed", "unverified"
COUNTS = ("ok", "failed", "unverified", "rejected")
CONTEXT_BUCKETS = (4096, 8192, 16384, 32768, 65536, 131072)


def context_bucket(num_ctx: Any) -> str:
    """The context window as a bucket: the smallest of CONTEXT_BUCKETS that holds it ("8k"), "256k+" past them,
    UNKNOWN without a number."""
    try:
        tokens = int(num_ctx or 0)
    except (TypeError, ValueError):
        return UNKNOWN
    if tokens <= 0:
        return UNKNOWN
    return next((f"{size // 1024}k" for size in CONTEXT_BUCKETS if tokens <= size), "256k+")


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
    """Success / failure counts per row (model, machine, digest, runtime, context) and kind of task, in a small JSON
    file (thread-safe; module docstring)."""

    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._data: dict[str, dict] | None = None

    @staticmethod
    def key(model: str, machine: str, digest: str = UNKNOWN, runtime: str = UNKNOWN, context: str = UNKNOWN) -> str:
        """The row's key: "model|machine" for an unknown identity (the rows of versions 1 and 2), else the five parts."""
        if digest == runtime == context == UNKNOWN:
            return f"{model}|{machine}"
        return f"{model}|{machine}|{digest}|{runtime}|{context}"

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
                    for key, entry in self._data.items():   # versions 1 and 2: the identity unknown (idempotent)
                        model, _, machine = key.partition("|")
                        entry.setdefault("model", model)
                        entry.setdefault("machine", machine.split("|", 1)[0])
                        for field in IDENTITY:
                            entry.setdefault(field, UNKNOWN)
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
                rejected: int = 0, identity: dict[str, str] | None = None, tool_calls: bool | None = None) -> None:
        if not model or kind not in KINDS:
            return
        parts = {field: str((identity or {}).get(field) or UNKNOWN) for field in IDENTITY}
        legacy = all(value == UNKNOWN for value in parts.values())
        with self._lock:
            data = self._load()
            entry = data.setdefault(self.key(model, machine, **parts),
                                    {"model": model, "machine": machine, **parts, "kinds": {}})
            # a new row counts all four from its first turn; a version 1 / 2 row keeps "absent = never recorded"
            counts = entry["kinds"].setdefault(kind, {"ok": 0, "failed": 0} if legacy else dict.fromkeys(COUNTS, 0))
            counts["ok"] = max(0, int(counts.get("ok") or 0) + ok)
            counts["failed"] = max(0, int(counts.get("failed") or 0) + failed)
            for key, step in (("unverified", unverified), ("rejected", rejected)):
                if step or key in counts:                # absent in older files and in kinds that never had one
                    counts[key] = max(0, int(counts.get(key) or 0) + step)
            counts["updated_at"] = entry["updated_at"] = time.time()
            if tool_calls is not None:
                entry["tool_calls"] = bool(tool_calls)
            if len(data) > MAX_ENTRIES:
                for name in sorted(data, key=lambda k: data[k].get("updated_at", 0))[:len(data) - MAX_ENTRIES]:
                    data.pop(name, None)
            self._save()

    def record(self, model: str, machine: str, kind: str, success: bool | None, *,
               identity: dict[str, str] | None = None, tool_calls: bool | None = None) -> None:
        """success: True / False, None = unverified (counted apart, outside the rate). identity: {digest, runtime,
        context} of the row (missing = unknown); tool_calls: whether the model declares tool calls (None = not known)."""
        if success is None:
            self._change(model, machine, kind, 0, 0, unverified=1, identity=identity, tool_calls=tool_calls)
        else:
            self._change(model, machine, kind, 1 if success else 0, 0 if success else 1, identity=identity,
                         tool_calls=tool_calls)

    def amend(self, model: str, machine: str, kind: str, unverified: bool = False,
              identity: dict[str, str] | None = None) -> None:
        """A turn counted as a success turned out to be a failure (regenerated, reverted); an unverified one: rejected.
        identity: the row the turn was counted in."""
        if unverified:
            self._change(model, machine, kind, 0, 0, unverified=-1, rejected=1, identity=identity)
        else:
            self._change(model, machine, kind, -1, 1, identity=identity)

    def _rows(self, model: str, machine: str) -> list[dict]:
        with self._lock:
            return [json.loads(json.dumps(entry)) for entry in self._load().values()
                    if entry.get("model") == model and entry.get("machine") == machine]

    def table(self, model: str, machine: str, min_samples: int = MIN_SAMPLES) -> dict:
        """Every row of the model on the machine summed per kind: the router's cost check's view (route_cost.py), the
        same numbers as before EV-8. The card never shows this sum (matrix)."""
        kinds = {}
        rows = self._rows(model, machine)
        for kind in KINDS:
            cells = [(row.get("kinds") or {}).get(kind) or {} for row in rows]
            ok, failed = (sum(int(c.get(key) or 0) for c in cells) for key in ("ok", "failed"))
            turns = ok + failed                          # the rate's denominator: turns with a known outcome
            kinds[kind] = {"turns": turns, "ok": ok, "failed": failed, "measured": turns >= min_samples,
                           "success_rate": round(ok / turns, 3) if turns >= min_samples else None}
            for key in ("unverified", "rejected"):
                total = sum(int(c.get(key) or 0) for c in cells)
                if total:
                    kinds[kind][key] = total
        return {"min_samples": min_samples, "kinds": kinds}

    def matrix(self, model: str, machine: str, min_samples: int = MIN_SAMPLES) -> list[dict]:
        """The model's rows on the machine, newest first, each kept apart (module docstring): {digest, runtime,
        context, tool_calls, updated_at, cells {kind: {state, n, turns, ok, failed, unverified, rejected, measured,
        success_rate, updated_at}}}."""
        rows = sorted(self._rows(model, machine), key=lambda row: row.get("updated_at") or 0, reverse=True)
        return [{**{field: row.get(field) or UNKNOWN for field in IDENTITY}, "tool_calls": row.get("tool_calls"),
                 "updated_at": row.get("updated_at"),
                 "cells": {kind: cell((row.get("kinds") or {}).get(kind) or {}, kind, row.get("tool_calls"), min_samples)
                           for kind in KINDS}}
                for row in rows]


def cell(counts: dict, kind: str, tool_calls: bool | None, min_samples: int = MIN_SAMPLES) -> dict:
    """One cell of the matrix: its state, sample size and rate; a count never recorded stays null (module docstring)."""
    known = {key: (int(counts[key]) if counts.get(key) is not None else None) for key in COUNTS}
    n = sum(value or 0 for value in known.values())
    turns = (known["ok"] or 0) + (known["failed"] or 0)
    if n == 0:
        state = UNSUPPORTED if tool_calls is False and kind in TOOL_KINDS else UNTESTED
    elif known["ok"]:
        state = VERIFIED
    elif known["failed"] or known["rejected"]:
        state = FAILED
    else:
        state = NOT_VERIFIED
    return {"state": state, "n": n, "turns": turns, **known, "measured": turns >= min_samples,
            "success_rate": round((known["ok"] or 0) / turns, 3) if turns >= min_samples else None,
            "updated_at": counts.get("updated_at")}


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
        identity = await turn_identity(services, loop)
        capabilities = getattr(loop._config.model, "capabilities", None)
        store_for(services).record(model, machine, kind, None if result == UNVERIFIED else success, identity=identity,
                                   tool_calls=None if capabilities is None else "tools" in capabilities)
        counted = {"model": model, "machine": machine, "kind": kind, "success": success, "outcome": result,
                   "amended": "", **identity}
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
        store_for(services).amend(counted["model"], counted["machine"], counted["kind"], unverified=unverified,
                                  identity={field: counted.get(field) or UNKNOWN for field in IDENTITY})
        task_store.write(run_id, parts={PART: {**counted, "amended": reason}})
        return True
    except Exception as exc:
        logger.debug("Model task outcome not amended: %s", exc)
        return False


async def turn_identity(services: ModelAccess, loop: Any) -> dict[str, str]:
    """{digest, runtime, context} of the turn's row: the speed identity's digest and backend (cached; no model call)
    and the context window of the turn's last model call (else of its options). UNKNOWN where not known."""
    from engine.llm.speeds.identity import parts

    found = await parts(services, loop._config.model.name)
    last = getattr(loop, "_last_request", None)
    options = (last[1] if isinstance(last, tuple) and len(last) == 2 and isinstance(last[1], dict) else None) \
        or getattr(loop._config, "options", None) or {}
    return {"digest": (found[0] if found else "") or UNKNOWN,
            "runtime": UNKNOWN if found is None else found[1] or "ollama",
            "context": context_bucket(options.get("num_ctx"))}


def card_section(services: SettingsView, model: str, machine: str) -> dict:
    """The "tasks" section of the measured model card (engine/llm/catalogue/model_card.py): the matrix's rows of the
    model on this machine, each configuration apart (never their sum)."""
    return {"min_samples": MIN_SAMPLES, "rows": store_for(services).matrix(model, machine, MIN_SAMPLES)}
