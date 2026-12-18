"""
Quality after delivery (EV-7, EV26-17): what happened to a coding turn's change AFTER the turn ended.

  accepted  an explicit approval by the user, reusing the signals that already exist: a thumbs up on the turn's answer
            (POST /api/chat/messages/{id}/feedback) or "accept everything" of its restore point in the editor's review
            (POST /api/editor/changes/{chat}/accept with no file and no hunk). Removing the thumbs up, or a thumbs down,
            withdraws it
  reopened  the same problem came back within REOPEN_WINDOW_S of the turn: its request was regenerated, or a later
            coding turn changed at least one of the same files AND met at least one of the same failing tests or error
            signatures. An unrelated later edit of the same files (no shared failure) is not a reopening
  (absent)  unknown: no signal is never counted as a success

Each outcome is counted once: an entry carries at most one (`after_delivery` {outcome, reason, at}), "reopened" is
final, and a second matching turn changes nothing. It lives on the turn's entry of data/solution_costs.json
(engine/agents/runs/solution_cost.py) and, with agent.trajectory_labels on, on the turn's label
(engine/agents/runs/trajectory_labels.py). A turn's files and failures are kept as short one-way hashes (`delivered`
{files, failures}), never as paths or text. A temporary chat's turn has no entry (post_turn measures nothing there) and
its ratings change nothing; the entries follow solution_cost's retention (the newest MAX_ENTRIES).

Pure bookkeeping: nothing here changes a turn. The strategy selector (LAB-2, lab.strategy_selector, off) counts a
reopened turn as not verified (engine/agents/strategy/selector/scoring.py).
"""

from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path
from typing import Any, Iterable

from engine.core.service_views import ChatAgenda, ConversationStorage, SettingsView

logger = logging.getLogger(__name__)

ACCEPTED, REOPENED = "accepted", "reopened"
OUTCOMES = (ACCEPTED, REOPENED)
FIELD = "after_delivery"
EVIDENCE = "delivered"
REOPEN_WINDOW_S = 3 * 24 * 3600            # the declared observation window: three days after the turn
MAX_FILES, MAX_FAILURES = 40, 24
RATED_UP, ACCEPTED_IN_EDITOR, REGENERATED, SAME_FAILURE = (
    "thumbs up on the answer", "all its changes accepted in the editor review", "its request was regenerated",
    "a later turn changed the same files and met the same failure")


# --------------------------------------------------------------------------- #
# What a turn delivered: its files and the failures it met (hashes)
# --------------------------------------------------------------------------- #

def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]


def _resolved(path: Any) -> str:
    try:
        return str(Path(path).resolve())
    except (OSError, RuntimeError, TypeError, ValueError):
        return str(path)


def failures_of(events: Iterable[dict], request: str = "") -> list[str]:
    """The failures a run met, normalised: "test:<id>" of each failing test, "error:<signature>" of the error the
    request quotes and of each failed tool's error (engine/coding/turn/lessons.py error_signature: quoted values, paths
    and numbers left out)."""
    from engine.coding.turn.lessons import error_signature

    quoted = error_signature(request) if request else None
    if quoted and quoted.split(":", 1)[0].lower() in ("error", "errore"):
        quoted = None                          # a request's plain word "error" is not a quoted error: a typed one only
    found: list[str] = [f"error:{quoted}"] if quoted else []
    for event in events:
        kind = event.get("kind")
        if kind == "test" and event.get("ok") is False:
            found += [f"test:{str(name).strip()}" for name in event.get("failing") or [] if str(name).strip()]
        elif kind == "tool" and event.get("ok") is False and not event.get("denied"):
            signature = error_signature(str(event.get("output_head") or ""))
            if signature:
                found.append(f"error:{signature}")
    return list(dict.fromkeys(found))


def delivered(loop: Any, events: Iterable[dict], request: str = "") -> dict:
    """{files, failures} of a finished coding turn as hashes: the files its edit tools changed (absolute paths, so two
    projects never share one) and the failures it met."""
    files = list(dict.fromkeys(_digest(_resolved(p)) for p in getattr(loop, "modified_files", None) or []))
    failures = [_digest(item) for item in failures_of(events, request)]
    return {"files": files[:MAX_FILES], "failures": failures[:MAX_FAILURES]}


# --------------------------------------------------------------------------- #
# The outcome of an entry (pure)
# --------------------------------------------------------------------------- #

def outcome_of(entry: dict) -> str:
    """accepted | reopened | unknown."""
    value = (entry.get(FIELD) or {}).get("outcome")
    return value if value in OUTCOMES else "unknown"


def followed(entry: dict) -> bool:
    """A delivered attempt (a costed turn: accepted or failed by code, also when amended later), so its quality after
    delivery can be observed; no-change and interrupted turns are not."""
    return entry.get("outcome") in ("accepted", "failed")


def set_outcome(entry: dict, outcome: str, reason: str, now: float | None = None) -> bool:
    """Marks the entry once (True when it changed): reopened is final; accepted does not replace it."""
    if not followed(entry) or outcome not in OUTCOMES:
        return False
    current = outcome_of(entry)
    if current == REOPENED or current == outcome:
        return False
    entry[FIELD] = {"outcome": outcome, "reason": reason, "at": round(now if now is not None else time.time(), 1)}
    return True


def withdraw_acceptance(entry: dict) -> bool:
    """A thumbs up removed (or turned down): the entry is unknown again. A reopening stays."""
    if outcome_of(entry) != ACCEPTED:
        return False
    entry.pop(FIELD, None)
    return True


def reopened_by(entries: list[dict], entry: dict, window_s: float = REOPEN_WINDOW_S) -> list[dict]:
    """The earlier entries (within the window) whose problem `entry` reopens: at least one shared file AND at least one
    shared failure. An entry already reopened is not counted again."""
    evidence = entry.get(EVIDENCE) or {}
    files, failures = set(evidence.get("files") or ()), set(evidence.get("failures") or ())
    if not files or not failures:
        return []
    since = float(entry.get("at") or time.time()) - window_s
    found = []
    for earlier in entries:
        if earlier.get("run_id") == entry.get("run_id") or not followed(earlier) or outcome_of(earlier) == REOPENED:
            continue
        if float(earlier.get("at") or 0.0) < since:
            continue
        before = earlier.get(EVIDENCE) or {}
        if files & set(before.get("files") or ()) and failures & set(before.get("failures") or ()):
            found.append(earlier)
    return found


def counts(entries: list[dict]) -> dict:
    """accepted / reopened / unknown of the followed entries, and the share with a known outcome (the follow-up
    coverage)."""
    seen = [entry for entry in entries if followed(entry)]
    found = {name: sum(1 for entry in seen if outcome_of(entry) == name) for name in (*OUTCOMES, "unknown")}
    known = found[ACCEPTED] + found[REOPENED]
    return {**found, "coverage": round(known / len(seen), 3) if seen else None}


# --------------------------------------------------------------------------- #
# The signals (never raise)
# --------------------------------------------------------------------------- #

def _labelled(services: SettingsView, task_store: Any, run_ids: Iterable[str], outcome: str | None,
              reason: str) -> None:
    """The trajectory labels of these runs follow (agent.trajectory_labels on; a run without a label is left alone)."""
    from engine.agents.runs import trajectory_labels

    if task_store is None or not trajectory_labels.enabled(getattr(services, "settings", None)):
        return
    for run_id in run_ids:
        trajectory_labels.mark_after_delivery(task_store, run_id, outcome, reason)


def _mark(services: SettingsView, task_store: Any, run_id: str | None, outcome: str | None, reason: str) -> bool:
    from engine.agents.runs import solution_cost

    if not run_id:
        return False
    changed = solution_cost.store_for(services).after_delivery(run_id, outcome, reason)
    if changed:
        _labelled(services, task_store, [run_id], outcome, reason)
    return changed


def _temporary(services: ConversationStorage, conversation_id: str | None) -> bool:
    chat = services.conversations.get_conversation(conversation_id) if conversation_id else None
    return chat is None or bool(chat.get("temporary"))


def on_rating(services: ChatAgenda, message: dict, rating: str | None) -> bool:
    """A rating of an answer: up = the turn accepted; down or removed = an acceptance withdrawn. True when changed."""
    try:
        store = getattr(services, "task_store", None)
        conversation_id = message.get("conversation_id")
        if store is None or _temporary(services, conversation_id):
            return False
        run = store.run_for_seq(conversation_id, int(message.get("seq") or 0))
        if run is None:
            return False
        return _mark(services, store, run["id"], ACCEPTED if rating == "up" else None, RATED_UP)
    except Exception as exc:
        logger.debug("Rating not counted after delivery: %s", exc)
        return False


def on_accepted_point(services: ChatAgenda, conversation_id: str, number: int) -> bool:
    """Every change of a restore point accepted in the editor review: its turn accepted. True when changed."""
    try:
        from engine.agents.runs.trajectory_labels import run_of_checkpoint

        store = getattr(services, "task_store", None)
        if store is None or _temporary(services, conversation_id):
            return False
        run = run_of_checkpoint(store, conversation_id, number)
        return run is not None and _mark(services, store, run["id"], ACCEPTED, ACCEPTED_IN_EDITOR)
    except Exception as exc:
        logger.debug("Editor acceptance not counted after delivery: %s", exc)
        return False


def on_regenerated(services: SettingsView, task_store: Any, run_id: str) -> bool:
    """The request of this run was regenerated: reopened. True when changed."""
    try:
        return _mark(services, task_store, run_id, REOPENED, REGENERATED)
    except Exception as exc:
        logger.debug("Regenerated turn not counted after delivery: %s", exc)
        return False


def on_recorded(services: SettingsView, task_store: Any, reopened: list[str]) -> None:
    """A new entry reopened these runs (solution_cost.record): their labels follow."""
    if reopened:
        try:
            _labelled(services, task_store, reopened, REOPENED, SAME_FAILURE)
        except Exception as exc:
            logger.debug("Reopened turns not labelled: %s", exc)
