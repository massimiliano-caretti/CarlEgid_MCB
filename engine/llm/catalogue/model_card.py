"""
Measured model card: what CarlEgid has MEASURED about a model on THIS machine, in one place.

  tool_calls   how its tool calls arrive (engine/agents/tool_choice/tool_telemetry.py): native / repaired / invalid shares,
               the outcomes and the text formats seen; "measured" once MIN_SAMPLES calls are known
  edits        accepted / rejected edits per edit tool (engine/llm/catalogue/edit_stats.py EditStats)
  speeds       prefill / generation tokens per second (engine/llm/speeds/store.py SpeedStore)
  context      the calibration points of its KV cache and the latest context decision of this session
               (engine/llm/residency/memory_planner/)
  benchmarks   the latest coding benchmark run naming it (data/bench/results.jsonl: resolved_model when the run
               used "auto") and the latest capability eval (data/eval/eval_*.json)
  tasks        the measured capability matrix (engine/llm/catalogue/model_tasks.py, EV-8): one row per weights digest,
               runtime and context bucket, never summed; per kind of task (coding, documents, research, tools, chat)
               its state (untested / unsupported / verified / failed / unverified), sample size and last update; a
               rate only from model_tasks.MIN_SAMPLES turns of that kind
  tool_reliability  of the last steps that offered tools, the share that called one (engine/llm/catalogue/tool_reliability.py);
               None below agent.tool_reliability_min_calls steps

The stores key models differently (model|machine, model|quantization|cache, the bare name, "auto" + resolved_model):
this module normalises them. Two judgements are read by the adaptive policies:
  measured_weak()  a model is weak at tool calls when, with at least tool_telemetry.MIN_SAMPLES calls measured on this
                   machine, the invalid share is at least WEAK_INVALID or the repaired + invalid share at least
                   WEAK_NOT_NATIVE (rates: no threshold is tied to a particular computer). Before enough samples it is
                   never weak: nothing changes.
  loop_fit()       whether the model is fit for the open agent loop or needs the agentless safe mode on bug fixes
                   (engine/coding/strategies/agentless.py, agent.agentless_mode: auto): the measured tool-call
                   reliability and edit statistics when they exist, the size class otherwise.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.service_views import ModelAccess, SettingsView

logger = logging.getLogger(__name__)

WEAK_INVALID = 0.15               # share of invalid tool calls that makes a model "weak at tool calls"
WEAK_NOT_NATIVE = 0.30            # or: share of calls that needed repair or were invalid
MAX_EVAL_FILES = 30               # eval result files read (newest first)


@dataclass
class MeasuredProfile:
    """The judgement of the adaptive policies (False = as before: not measured, or measured fine)."""
    weak: bool = False
    measured: bool = False
    calls: int = 0
    invalid: float = 0.0
    repaired: float = 0.0
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"weak": self.weak, "measured": self.measured, "calls": self.calls, "invalid": self.invalid,
                "repaired": self.repaired, "reasons": list(self.reasons)}


def judge(validity: dict | None) -> MeasuredProfile:
    """A model's tool-call rates (TelemetryStore.validity, None below MIN_SAMPLES) -> its measured profile."""
    if not validity:
        return MeasuredProfile()
    invalid, repaired = float(validity.get("invalid") or 0), float(validity.get("repaired") or 0)
    reasons = []
    if invalid >= WEAK_INVALID:
        reasons.append(f"{invalid:.0%} of its tool calls were invalid (threshold {WEAK_INVALID:.0%})")
    if invalid + repaired >= WEAK_NOT_NATIVE:
        reasons.append(f"{invalid + repaired:.0%} needed repair or were invalid (threshold {WEAK_NOT_NATIVE:.0%})")
    return MeasuredProfile(weak=bool(reasons), measured=True, calls=int(validity.get("calls") or 0), invalid=invalid,
                           repaired=repaired, reasons=reasons)


async def measured_weak(services: ModelAccess, model_name: str) -> MeasuredProfile:
    """The measured profile of the model on this machine (never raises: unmeasured = not weak)."""
    try:
        from engine.llm.catalogue import tool_telemetry
        from engine.llm.speeds.machine import current_machine

        if not tool_telemetry.enabled(services):
            return MeasuredProfile()
        machine = await current_machine(services)
        return judge(tool_telemetry.store_for(services).validity(model_name, machine, tool_telemetry.MIN_SAMPLES))
    except Exception as exc:
        logger.debug("Measured profile not available: %s", exc)
        return MeasuredProfile()


# --------------------------------------------------------------------------- #
# Fit for the open agent loop
# --------------------------------------------------------------------------- #

DEFAULT_MIN_RELIABILITY = 0.6     # agent.run_model_min_reliability: below it a model is weak at calling tools at all


# A model nothing was measured for yet gets the safe mode only up to this size (billions of parameters). In the first
# tasks of a new installation a 9B was "small, not measured": in 11 recorded bug fixes (2026-12-23/25) the safe mode took
# 83 s of 300 and solved none, 8 times with the same patch in the caller of the faulty function; the same model in an
# open loop solved that task 6 times of 6
UNMEASURED_MAX_B = 5.0


@dataclass
class LoopFit:
    """Whether a model needs the agentless safe mode on bug fixes: measured where possible, by size otherwise."""
    size_class: str
    tiny: bool = True                 # small enough for the safe mode while nothing is measured (UNMEASURED_MAX_B)
    measured: bool = False            # at least one statistic of the model had enough samples
    weak: bool = False                # measured weak (reliability or edits)
    reliability: float | None = None
    edit_failure: float | None = None
    reasons: list[str] = field(default_factory=list)

    @property
    def safe_mode(self) -> bool:
        from engine.llm.catalogue.model_profile import SMALL

        return self.weak if self.measured else self.size_class == SMALL and self.tiny


def loop_fit(services: SettingsView, model: Any, settings: Any = None) -> LoopFit:
    """
    The fit of a model for the open agent loop on this machine. Measured first (agent.agentless_measured, on by
    default): the tool-call reliability of its steps (engine/llm/catalogue/tool_reliability.py; below
    agent.run_model_min_reliability = weak) and the failure rate of its search/replace edits (edit_stats.EditStats;
    at or above edit_stats.HIGH_FAILURE = weak), each only once it has enough samples. With no measurement at all,
    the size decides (SMALL and at most UNMEASURED_MAX_B = safe mode; without agentless_measured the class alone). Never raises; nothing measured on a failure.
    """
    from engine.llm.catalogue.model_profile import profile_of

    agent = settings if settings is not None else getattr(getattr(services, "settings", None), "agent", None)
    profile = profile_of(model, agent)
    fit = LoopFit(size_class=profile.size_class)
    if not bool(getattr(agent, "agentless_measured", True)):
        return fit
    fit.tiny = profile.params_b is None or profile.params_b <= UNMEASURED_MAX_B
    name = str(getattr(model, "name", "") or "")
    try:
        from engine.llm.catalogue.edit_stats import DEFAULT_MIN_SAMPLES, HIGH_FAILURE, SEARCH_REPLACE, stats_for
        from engine.llm.catalogue.tool_reliability import tool_call_reliability

        minimum = float(getattr(agent, "run_model_min_reliability", DEFAULT_MIN_RELIABILITY) or DEFAULT_MIN_RELIABILITY)
        fit.reliability = tool_call_reliability(name, services)
        if fit.reliability is not None:
            fit.measured = True
            if fit.reliability < minimum:
                fit.reasons.append(f"tool-call reliability {fit.reliability:.0%} (below {minimum:.0%})")
        samples = int(getattr(agent, "edit_format_min_samples", DEFAULT_MIN_SAMPLES) or DEFAULT_MIN_SAMPLES)
        fit.edit_failure = stats_for(services).failure_rate(name, SEARCH_REPLACE, samples) if name else None
        if fit.edit_failure is not None:
            fit.measured = True
            if fit.edit_failure >= HIGH_FAILURE:
                fit.reasons.append(f"search/replace edits failed {fit.edit_failure:.0%} (threshold {HIGH_FAILURE:.0%})")
        fit.weak = bool(fit.reasons)
    except Exception as exc:                        # a reader of statistics: the size class decides, as before
        logger.debug("Loop fit of %s not measured: %s", name, exc)
        fit.measured, fit.weak, fit.reasons = False, False, []
    return fit


# --------------------------------------------------------------------------- #
# The card
# --------------------------------------------------------------------------- #

def _tool_calls(services: SettingsView, model: str, machine: str) -> dict:
    from engine.llm.catalogue import tool_telemetry

    entry = tool_telemetry.store_for(services).entry(model, machine)
    outcomes = dict(entry.get("outcomes") or {})
    measured = tool_telemetry.rates(outcomes)
    return {**measured, "outcomes": outcomes, "formats": dict(entry.get("formats") or {}),
            "measured": measured["calls"] >= tool_telemetry.MIN_SAMPLES, "min_samples": tool_telemetry.MIN_SAMPLES}


def _edits(services: SettingsView, model: str) -> dict:
    from engine.llm.catalogue.edit_stats import stats_for

    snapshot = stats_for(services).snapshot(model)
    ok = sum(counts[0] for counts in snapshot.values())
    failed = sum(counts[1] for counts in snapshot.values())
    return {"tools": snapshot, "accepted": ok, "rejected": failed,
            "reject_rate": round(failed / (ok + failed), 4) if ok + failed else None}


def _speeds(services: SettingsView, model: str, machine: str) -> dict | None:
    from engine.llm.speeds.store import Speeds, store_for
    from engine.llm.speeds.machine import cold_prefill_stats

    entry = store_for(services).entry(model, machine)
    if not entry:
        return None
    cold = cold_prefill_stats(getattr(services, "settings", None))
    speeds = Speeds.from_entry(entry, cold)
    # The reading speed of the uncached prompt part (a cache hit inflates the whole-prompt ratio many times over)
    prefill, samples = ("cold_prefill_tps", "cold_prefill_samples") if cold else ("prefill_tps", "prefill_samples")
    return {"prefill_tps": entry.get(prefill), "gen_tps": entry.get("gen_tps"),
            "prefill_samples": entry.get(samples, 0), "gen_samples": entry.get("gen_samples", 0),
            "turns": entry.get("turns", 0), "measured": speeds is not None}


def _context(services: ModelAccess, model: str) -> dict:
    planner = getattr(services, "memory_planner", None)
    calibration = getattr(planner, "calibration", None)
    points = []
    if calibration is not None:
        try:
            for key, entry in (calibration.entries() or {}).items():
                if str(key).split("|")[0] == model:
                    points.append({"key": key, "points": len(entry.get("points") or [])})
        except Exception:
            points = []
    decision = {}
    try:
        decision = dict((planner.context_decisions() or {}).get(model) or {}) if planner is not None else {}
    except Exception:
        decision = {}
    keep = ("num_ctx", "limit", "reason", "cost_source", "cost_kb_per_token", "cost_points", "kv_cache_mb")
    return {"calibrations": points, "decision": {key: decision[key] for key in keep if key in decision}}


def _coding_bench(data_dir: Path, model: str) -> dict | None:
    """The latest coding benchmark run that names the model (resolved_model when the run used "auto")."""
    path = data_dir / "bench" / "results.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        name = row.get("resolved_model") if row.get("model") in (None, "", "auto") else row.get("model")
        if name == model and not row.get("skipped") and row.get("run"):
            rows.append(row)
    if not rows:
        return None
    latest = max(row["run"] for row in rows)
    run_rows = [row for row in rows if row["run"] == latest]
    by_category: dict[str, list[bool]] = {}
    for row in run_rows:
        by_category.setdefault(str(row.get("category") or "v1"), []).append(bool(row.get("passed")))
    return {"run": latest, "label": run_rows[0].get("label"), "tasks": len(run_rows),
            "pass_rate": round(sum(bool(r.get("passed")) for r in run_rows) / len(run_rows), 3),
            "by_category": {k: round(sum(v) / len(v), 3) for k, v in sorted(by_category.items())}}


def _eval(data_dir: Path, model: str) -> dict | None:
    """The latest capability eval with a summary row for the model."""
    files = sorted((data_dir / "eval").glob("eval_*.json"), reverse=True)[:MAX_EVAL_FILES]
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        summary = data.get("summary") if isinstance(data, dict) else None
        rows = [row for row in summary or [] if isinstance(row, dict) and row.get("model") == model]
        if rows:
            total = sum(int(row.get("total") or 0) for row in rows)
            passed = sum(int(row.get("passed") or 0) for row in rows)
            return {"file": path.name, "started": data.get("started"), "total": total, "passed": passed,
                    "pass_rate": round(passed / total, 3) if total else None}
    return None


def _tasks(services: SettingsView, model: str, machine: str) -> dict:
    from engine.llm.catalogue.model_tasks import card_section

    return card_section(services, model, machine)


def _tool_reliability(services: SettingsView, model: str, machine: str) -> dict:
    """Of the last steps that offered tools, the share that called one (engine/llm/catalogue/tool_reliability.py)."""
    from engine.llm.catalogue.tool_reliability import summary_for

    return summary_for(services, model, machine)


async def build_card(services: ModelAccess, model: str) -> dict:
    """The measured card of the model on this machine (sections missing their data are empty, never an error)."""
    from engine.llm.speeds.machine import current_machine

    machine = await current_machine(services)
    data_dir = Path(services.settings.paths.data_dir)
    card: dict[str, Any] = {"model": model, "machine": machine}
    # The benchmark and eval files are read in a worker thread (results.jsonl grows with every run)
    reads_files = {"coding_bench", "eval", "tool_reliability"}     # the last: its one-time trace backfill (review 2026-10-29)
    for name, build in (("tool_calls", lambda: _tool_calls(services, model, machine)), ("edits", lambda: _edits(services, model)),
                        ("speeds", lambda: _speeds(services, model, machine)), ("context", lambda: _context(services, model)),
                        ("coding_bench", lambda: _coding_bench(data_dir, model)), ("eval", lambda: _eval(data_dir, model)),
                        ("tasks", lambda: _tasks(services, model, machine)),
                        ("tool_reliability", lambda: _tool_reliability(services, model, machine))):
        try:
            card[name] = await asyncio.to_thread(build) if name in reads_files else build()
        except Exception as exc:                        # one missing source never hides the others
            logger.debug("Model card section %s not built: %s", name, exc)
            card[name] = None
    card["profile"] = judge(card["tool_calls"] if (card.get("tool_calls") or {}).get("measured") else None).as_dict()
    return card
