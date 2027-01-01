"""
A blueprint through a coding turn: which one the chat is working on, its proofs run when the model wants to finish,
the needs settled only by passing proofs, and its findings handed to the turn's review as deterministic evidence.

    active(project, chat) / remember(...)   the chat's blueprint (.carlegid/cache/active.json: chat -> slug, size)
    begin(loop, project, slug, size, ...)   the turn's blueprint state on the loop (loop.blueprint_turn)
    at_end(loop)                            the turn-end gate (verification/loop_hooks.turn_end_gate): after edits, the
                                            trace and drift read again, the open needs' proofs run (one pytest
                                            process), each need settled or left open; open needs with proofs that
                                            still fail send the model back ONCE (MAX_PROVE_ROUNDS) with their names
    findings(loop)                          the audit / trace / drift findings and the proofs' outcome as evidence
                                            rows of the review ({"severity", "message", "evidence", "file"}): no
                                            model call, the review coordinator weighs them with the rest
    status(loop)                            {"slug", "size", "settled", "total"}: the compact line of the turn card

Never raises into the turn: a blueprint is a help, its failure is logged and the turn goes on as without it.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.blueprint import proofs as proving, review as reviewing, store
from engine.core.atomic_write import atomic_write

logger = logging.getLogger(__name__)

ACTIVE_FILE = "active.json"
MAX_ACTIVE = 200
MAX_PROVE_ROUNDS = 1
OPEN_NOTE = ("[Blueprint {slug}] Not finished: these needs' proofs still fail - {needs}. Make them pass ({file}), "
             "or say plainly which need is not delivered and why.")
SEVERITY = {"stop": "high", "high": "high", "medium": "medium", "low": "low"}


@dataclass
class TurnBlueprint:
    project: str
    slug: str
    size: str
    reasons: list[str] = field(default_factory=list)
    drafted: dict = field(default_factory=dict)        # DraftStats.to_dict() when drafted this turn
    proof_rounds: int = 0
    states: dict = field(default_factory=dict)          # need -> settled | open | unproved | drifted
    found: list[dict] = field(default_factory=list)     # evidence rows for the review
    millis: dict = field(default_factory=dict)


def _active_path(project: Path | str) -> Path:
    return store.cache_dir(project) / ACTIVE_FILE


def _read_active(project: Path | str) -> dict:
    try:
        data = json.loads(_active_path(project).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def active(project: Path | str, chat: str) -> dict | None:
    entry = _read_active(project).get(str(chat))
    if not isinstance(entry, dict) or not entry.get("slug"):
        return None
    return entry if store.path_of(project, entry["slug"]).is_file() else None


def remember(project: Path | str, chat: str, slug: str, size: str) -> None:
    data = _read_active(project)
    data[str(chat)] = {"slug": slug, "size": size, "at": time.time()}
    if len(data) > MAX_ACTIVE:
        for key in sorted(data, key=lambda name: float((data[name] or {}).get("at") or 0))[:len(data) - MAX_ACTIVE]:
            data.pop(key, None)
    path = _active_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(data, sort_keys=True, indent=1) + "\n")


def begin(loop, project: Path | str, slug: str, size: str, reasons: list[str] | None = None,
          drafted: dict | None = None) -> TurnBlueprint:
    state = TurnBlueprint(str(project), slug, size, list(reasons or []), dict(drafted or {}))
    loop.blueprint_turn = state
    return state


def _rows(state: TurnBlueprint, review) -> list[dict]:
    rows = []
    for item in review.report.findings:
        if item.severity in ("stop", "high", "medium"):
            rows.append({"severity": SEVERITY[item.severity], "message": f"blueprint {item.code}: {item.message}",
                         "evidence": item.subject, "file": store.FOLDER + "/" + state.slug + store.SUFFIX})
    return rows


async def at_end(loop) -> bool:
    """True = the model must keep working: open needs whose proofs fail, once per turn."""
    state: TurnBlueprint | None = getattr(loop, "blueprint_turn", None)
    if state is None or state.size == "direct":
        return False
    try:
        import asyncio

        return await asyncio.to_thread(_prove, loop, state)
    except Exception as exc:                            # a help: never breaks the turn
        logger.warning("Blueprint proofs not run: %s", exc)
        return False


def _prove(loop, state: TurnBlueprint) -> bool:
    started = time.perf_counter()
    review = reviewing.review(state.project, state.slug)
    state.millis["review"] = round((time.perf_counter() - started) * 1000, 1)
    blueprint, view = review.blueprint, review.trace
    states = dict(review.states)
    wanted = [need for need, status in states.items() if status != "settled"]
    nodes = proving.nodes_of(view, blueprint, wanted)
    runnable = sorted({node for items in nodes.values() for node in items})
    session = getattr(loop, "verification", None)
    if runnable:
        started = time.perf_counter()
        run = proving.run(state.project, runnable, python=getattr(session, "python", None) or None)
        state.millis["proofs"] = round((time.perf_counter() - started) * 1000, 1)
        states.update(proving.settle(state.project, blueprint, view, run, wanted))
    state.states = states
    state.found = _rows(state, review) + [
        {"severity": "medium", "message": f"blueprint need {need} not settled: its proofs fail or are missing",
         "evidence": ", ".join(nodes.get(need) or []) or "no proof", "file": proving.file_of(state.slug)}
        for need, status in sorted(states.items()) if status in ("open", "unproved")]
    failing = [need for need, status in sorted(states.items()) if status == "open"]
    if failing and state.proof_rounds < MAX_PROVE_ROUNDS and getattr(session, "generation", 0):
        state.proof_rounds += 1
        loop.add_note(OPEN_NOTE.format(slug=state.slug, needs=", ".join(failing), file=proving.file_of(state.slug)))
        return True
    return False


def findings(loop) -> list[dict]:
    state: TurnBlueprint | None = getattr(loop, "blueprint_turn", None)
    return [dict(row) for row in (state.found if state is not None else [])]


def status(loop) -> dict:
    state: TurnBlueprint | None = getattr(loop, "blueprint_turn", None)
    if state is None:
        return {}
    return {"slug": state.slug, "size": state.size,
            "settled": sum(value == "settled" for value in state.states.values()), "total": len(state.states)}


__all__ = ["MAX_PROVE_ROUNDS", "OPEN_NOTE", "TurnBlueprint", "active", "at_end", "begin", "findings", "remember",
           "status"]
