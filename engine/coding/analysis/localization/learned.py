"""
The localization ranking learned per project from the verified fix records (LAB-4, EV26-07; fix_records.py).

Measured always (scripts/eval/repo_understanding.py, the lab): recall@k of the ranking on the HELD-OUT (unseen) fixes,
the share of the files a fix really changed that the ranking put in its first k, averaged over the fixes, with n. No
fix = n 0 and recall None (unknown, never zero). Three rankings are measured on the same held-out fixes:

  shown     the files the turn showed, in its order
  baseline  the recorded signals with today's weights (every kind 1, no history): the ranking as it is
  learned   the signals with the weights fitted on the DEVELOPMENT fixes only, plus `history`: how many earlier verified
            development fixes changed the file (at most HISTORY_CAP)

and, at symbol level, the symbols the turn picked against the symbols the fix changed.

Fitting (deterministic, no model): a coordinate search over GRID per signal kind (history starts at 0, the others at
1), two passes, keeping a change only when the mean of recall@1, @3 and @5 on the development fixes rises; each
development fix is ranked with the history of the fixes before it only. Cached in the project's file by a fingerprint
of its records.

Used (lab.learned_localization, OFF by default: it changes what the model sees) only when the project's own held-out
fixes say so: at least MIN_FIT development and MIN_HELD_OUT held-out verified fixes, the learned ranking no worse than
the baseline at any k and better at one. Otherwise, and always with the switch off, the ranking is exactly today's.
On: the turn's candidates are scored again with the learned weights and history (only files the ranking already
found: a file fixed often never joins a request that does not point at it), "learned" joins the sources.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

KS = (1, 3, 5)
GRID = (0.0, 0.5, 1.0, 2.0)
HISTORY = "history"
HISTORY_UNIT = 6.0                  # a file in HISTORY_CAP earlier fixes gets the score of a callee (W_CALLEE 6.5)
HISTORY_CAP = 3
MIN_FIT, MIN_HELD_OUT = 5, 3
PASSES = 2
SETTING = "learned_localization"


def enabled(settings: Any) -> bool:
    return getattr(getattr(settings, "lab", None), SETTING, False) is True


# --------------------------------------------------------------------------- #
# Scoring the recorded candidates (pure)
# --------------------------------------------------------------------------- #

def history_score(count: int) -> float:
    return HISTORY_UNIT * min(max(0, count), HISTORY_CAP) / HISTORY_CAP


def score(signals: dict[str, float], weights: dict[str, float], history: int = 0, factor: float = 1.0) -> float:
    total = sum(weights.get(kind, 1.0) * value for kind, value in signals.items())
    return factor * (total + weights.get(HISTORY, 0.0) * history_score(history))


def ranked(record: dict, weights: dict[str, float], history: dict[str, int] | None = None) -> list[str]:
    """The record's candidates ordered by these weights (the ranking's own order: score, then path)."""
    history = history or {}
    scored = [(score(c.get("s") or {}, weights, history.get(c["path"], 0), float(c.get("f", 1.0))), c["path"])
              for c in (record.get("ranking") or {}).get("candidates") or [] if c.get("path")]
    return [path for value, path in sorted(scored, key=lambda item: (-item[0], item[1])) if value > 0]


def truth_files(record: dict) -> set[str]:
    return {f["path"] for f in record.get("files") or [] if f.get("path")}


def recall_at(truth: set[str], order: list[str], k: int) -> float:
    return len(truth & set(order[:k])) / len(truth) if truth else 0.0


def usable(record: dict) -> bool:
    """A verified fix with a ranking and at least one file to find."""
    return record.get("verified") is True and bool((record.get("ranking") or {}).get("candidates") or
                                                   (record.get("ranking") or {}).get("shown")) and bool(truth_files(record))


def history_before(records: list[dict], at: float | None = None) -> dict[str, int]:
    """How many verified development fixes (before `at`, all without it) changed each file."""
    from engine.agents.lab.case_sets import DEVELOPMENT

    counts: dict[str, int] = {}
    for record in records:
        if record.get("verified") is not True or record.get("set") != DEVELOPMENT:
            continue
        if at is not None and float(record.get("at") or 0.0) >= at:
            continue
        for path in truth_files(record):
            counts[path] = counts.get(path, 0) + 1
    return counts


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def _objective(records: list[dict], weights: dict[str, float], histories: list[dict[str, int]]) -> float:
    total = 0.0
    for record, history in zip(records, histories):
        order, truth = ranked(record, weights, history), truth_files(record)
        total += sum(recall_at(truth, order, k) for k in KS) / len(KS)
    return total / len(records) if records else 0.0


def baseline_weights(records: list[dict]) -> dict[str, float]:
    kinds = sorted({kind for r in records for c in (r.get("ranking") or {}).get("candidates") or []
                    for kind in (c.get("s") or {})})
    return {**{kind: 1.0 for kind in kinds}, HISTORY: 0.0}


def fit(development: list[dict], records: list[dict] | None = None) -> dict[str, float]:
    """The weights that rank the development fixes best (module docstring); today's weights when nothing helps.
    records: where the history comes from (every verified development fix; default the development fixes)."""
    weights = baseline_weights(development)
    source = development if records is None else records
    histories = [history_before(source, float(r.get("at") or 0.0)) for r in development]
    best = _objective(development, weights, histories)
    for _ in range(PASSES):
        moved = False
        for kind in sorted(weights):
            for value in GRID:
                if value == weights[kind]:
                    continue
                trial = {**weights, kind: value}
                found = _objective(development, trial, histories)
                if found > best + 1e-9:
                    best, weights, moved = found, trial, True
        if not moved:
            break
    return weights


# --------------------------------------------------------------------------- #
# Measuring one project
# --------------------------------------------------------------------------- #

def _recalls(rows: list[tuple[set[str], list[str]]]) -> dict[str, float | None]:
    return {f"@{k}": _mean([recall_at(truth, order, k) for truth, order in rows]) for k in KS}


def _symbol_rows(records: list[dict]) -> list[tuple[set[str], list[str]]]:
    rows = []
    for record in records:
        wanted = {f"{f['path']}::{s['name']}" for f in record.get("files") or [] for s in f.get("symbols") or []}
        if record.get("symbols_known") and wanted:
            picked = [f"{s['path']}::{s['name']}" for s in (record.get("ranking") or {}).get("symbols") or []]
            rows.append((wanted, picked))
    return rows


def fingerprint(records: list[dict]) -> str:
    rows = [(r.get("id"), r.get("set"), r.get("verified"), sorted(truth_files(r))) for r in records]
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:16]


def measure(records: list[dict]) -> dict[str, Any]:
    """Recall@k on the held-out fixes (shown, baseline, learned, symbols), the fitted weights and whether the learned
    ranking may be used (module docstring)."""
    from engine.agents.lab.case_sets import DEVELOPMENT, UNSEEN

    verified = [r for r in records if r.get("verified") is True]
    development = [r for r in verified if r.get("set") == DEVELOPMENT and usable(r)]
    held = [r for r in verified if r.get("set") == UNSEEN and usable(r)]
    weights = fit(development, records) if len(development) >= MIN_FIT else None
    base = baseline_weights(records)
    shown = [(truth_files(r), list((r.get("ranking") or {}).get("shown") or [])) for r in held]
    baseline = [(truth_files(r), ranked(r, base)) for r in held]
    learned = [(truth_files(r), ranked(r, weights, history_before(records, float(r.get("at") or 0.0))))
               for r in held] if weights is not None else []
    result = {"fixes": len(records), "verified": len(verified), "not_verified": len(records) - len(verified),
              "development": len(development), "held_out": {"n": len(held), "shown": _recalls(shown),
                                                            "baseline": _recalls(baseline),
                                                            "learned": _recalls(learned) if weights else None},
              "symbols": {"n": len(_symbol_rows(held)), "recall": _recalls(_symbol_rows(held))},
              "weights": weights, "use": False, "why": ""}
    if weights is None:
        result["why"] = f"too few development fixes ({len(development)} of {MIN_FIT})"
    elif len(held) < MIN_HELD_OUT:
        result["why"] = f"too few held-out fixes ({len(held)} of {MIN_HELD_OUT})"
    else:
        before, after = result["held_out"]["baseline"], result["held_out"]["learned"]
        worse = [k for k in before if after[k] < before[k]]
        better = [k for k in before if after[k] > before[k]]
        result["use"] = not worse and bool(better)
        result["why"] = (f"worse at {', '.join(worse)}" if worse else f"better at {', '.join(better)}" if better
                         else "no gain")
    return result


def measured(data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """The project's measurement, cached in its file by the records' fingerprint: (measurement, changed)."""
    stamp = fingerprint(data.get("records") or [])
    cached = data.get("fitted") or {}
    if cached.get("on") == stamp and isinstance(cached.get("measure"), dict):
        return cached["measure"], False
    result = measure(data.get("records") or [])
    data["fitted"] = {"on": stamp, "measure": result}
    return result, True


# --------------------------------------------------------------------------- #
# In a turn (lab.learned_localization on)
# --------------------------------------------------------------------------- #

@dataclass
class Learned:
    weights: dict[str, float]
    history: dict[str, int] = field(default_factory=dict)

    def apply(self, result) -> None:
        """The turn's candidates scored again (module docstring): result.files re-ordered, "learned" in its sources."""
        from engine.coding.analysis.localization.model import MAX_FILES, FileCandidate

        if not result.signals:
            return
        known = {c.path: c for c in (*result.pool, *result.files)}
        rescored = []
        for path, signals in result.signals.items():
            candidate = known.get(path) or FileCandidate(path)
            count = self.history.get(path, 0)
            candidate.score = score(signals, self.weights, count, result.factors.get(path, 1.0))
            if count and self.weights.get(HISTORY, 0.0) > 0:
                reason = f"changed by {count} earlier verified fix{'es' if count > 1 else ''} of this project"
                if reason not in candidate.reasons:
                    candidate.reasons.append(reason)
            rescored.append(candidate)
        result.files = sorted((c for c in rescored if c.score > 0), key=lambda c: (-c.score, c.path))[:MAX_FILES]
        if "learned" not in result.sources:
            result.sources.append("learned")


def for_turn(services: "SettingsView", user_id: str | None, root: Path) -> Learned | None:
    """The project's learned ranking for this user's turn, or None (too few fixes, not better on its held-out fixes,
    an error). Refreshes the records first (renames, branch, local edits). Never raises."""
    try:
        from engine.agents.lab.case_sets import DEVELOPMENT
        from engine.agents.runs import solution_cost
        from engine.coding.analysis.localization import fix_records

        root = Path(root).resolve()
        path = fix_records.file_for(services.settings.paths.data_dir, user_id, root)
        if not path.is_file():
            return None
        with fix_records._lock:
            data = fix_records.load(path)
            changed = fix_records.refresh(data, root)
            changed = fix_records.join_ledger(data, solution_cost.store_for(services).entries()) or changed
            result, fitted = measured(data)
            if changed or fitted:
                fix_records.save(path, data)
        if not result.get("use") or not result.get("weights"):
            return None
        history = history_before(data["records"])
        live = {f["path"] for r in data["records"] if r.get("set") == DEVELOPMENT for f in r.get("files") or []
                if f.get("present", True)}
        return Learned(dict(result["weights"]), {p: n for p, n in history.items() if p in live})
    except Exception as exc:
        logger.debug("Learned localization not available: %s", exc, exc_info=True)
        return None


def report(data_dir: Path | str, user_id: str | None) -> list[dict[str, Any]]:
    """Every project of this user (read only: nothing refreshed or saved): its key, folder and measurement."""
    from engine.agents.lab.lab_files import LabFiles
    from engine.coding.analysis.localization import fix_records

    found = []
    for file in sorted((LabFiles(data_dir, user_id).folder / fix_records.FOLDER).glob("*.json")):
        data = fix_records.load(file)
        found.append({"project": data.get("project") or {"key": file.stem}, "state": data.get("state") or {},
                      **measure(data["records"])})
    return found
