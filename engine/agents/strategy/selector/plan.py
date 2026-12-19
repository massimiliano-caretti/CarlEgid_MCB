"""
The strategy plan of a coding turn (LAB-2, lab.strategy_selector): made once in the preparation, before the harness
profile, from the turns measured for the model x kind of coding task (bug | change) x machine.

Per strategy, the OLD BEHAVIOUR is the baseline arm, and only the lab's rule replaces it (scoring.best_arm, LAB-2c:
a paired lab A/B kept the arm, quality non-inferior, then more verified solutions per hour at a fixed look; a CUSUM
alarm or a lost case at the last release gate reverts the measured picks, a line in the plan's ledger):
  route       an automatic effort estimated "normal": normal, or deep (thinking, thorough verification and the extra
              attempts of a deep turn) when deep is measured better; applied here, before the turn's context
  harness     with harness auto only: full | lean measured on verified solutions per hour; no decision = harness
              auto's own choice (harness_choice.choose), exactly as before
  search      at the end of the turn: none | best-of-N | tree search (only the arms its settings allow: tree search
              only when agent.tree_search is on and the effort is deep, best-of-N unless agent.best_of_n is off; a
              request's own best_of_n or tree_search keeps the plan out)
  delegation  the gate of delegate_task / delegate_parallel (gate.py): refused when measured not to pay its cost
  arena       the gate of arena run, the same rule
  plan        plan first (the turn's plan gate: no file written before update_todos holds the plan, in the turn itself,
              no extra model call) or direct work; the baseline is today's rule (the gate on a task the difficulty
              estimate marks for a plan, agent.plan_gate on); plan first is allowed only with agent.plan_gate on.
              Decided only for a request worth an analysis (initial_analysis_min_words, the same test as the written
              analysis): a short request, a resumed turn and a plan mode the user chose keep today's rule. Applied by
              the procedure gates (engine/agents/chat/turn_phases/loop_run.py), never on a work question or a
              read-only turn
heavy mode and team_task are measured (arms.py) and never changed: both run only on the user's own choice.

SAFE EXPLORATION: a deterministic share of the turns (lab.strategy_explore_share, at most MAX_SHARE; the roll is a hash
of the run id, so a replay of the record says why) tries the less measured arm of ONE strategy, while that arm has
fewer than EXPLORE_MAX_SAMPLES turns, only an arm a paired lab A/B kept (allow by evidence), and only towards more work (route deep, search best-of-N, an extra agent let
through, plan first; harness both ways, since an auto lean turn keeps its verification level). Never on a turn the
user marked IMPORTANT (important_reason: an effort, a strategy or plan mode he chose, a regenerated answer, a resumed
turn, fast mode), never on a replay, a scripted run, a turn with a deadline or an automated one (no_explore_reason:
their measured choices still apply), never an arm the lab's regression gate barred, never while the last release gate
lost a case (ledger_feed.py). An important turn keeps every baseline (harness auto's own choice included) and every
extra agent.

FORCED ARMS (the lab's A/B of route, delegation, team and arena, which have no setting of their own): lab.strategy_force
{route, delegation, team, arena} ("" = not forced, the default) forces that arm on every coding turn, also with the
selector off; only scripts/eval/lab_ab.py's isolated engine sets it (the pseudo-switch lab.strategy_force.<dimension>).
An extra agent can be forced "unused" (refused), not "used" (the model decides to call it). With SNAPSHOT_ENV set (the
A/B's arm processes), the measured turns are read from that read-only copy of data/solution_costs.json, the same for
both arms, never from the arm's own turns.

Every plan is a "strategy_selector" decision of the run (Run page) and its part, with the evidence. Never raises: any
error leaves the turn exactly as without the selector.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from engine.agents.strategy.selector import arms as A
from engine.agents.strategy.selector import gate, ledger_feed, scoring
from engine.core.service_views import ModelAccess, SettingsView

logger = logging.getLogger(__name__)

PART = "strategy_selector"
MAX_SHARE = 0.2
EXPLORE_MAX_SAMPLES_FACTOR = 4          # an arm is explored while it has fewer than this x the needed turns
GATED_AGENTS = (A.DELEGATION, A.ARENA)
SNAPSHOT_ENV = "CARLEGID_SELECTOR_SNAPSHOT"       # scripts/eval/lab_ab.py: the arms' read-only solution-cost snapshot
FORCED_ARMS = {A.ROUTE: (A.NORMAL, A.DEEP), A.DELEGATION: (A.UNUSED,), A.TEAM: (A.UNUSED,), A.ARENA: (A.UNUSED,)}


@dataclass
class AgentVerdict:
    """Whether an extra agent may start in this turn (gate.py)."""
    blocked: bool
    reason: str
    explored: bool = False
    evidence: dict = field(default_factory=dict)


@dataclass
class TurnPlan:
    model: str
    machine: str
    kind: str
    important: str = ""
    no_explore: str = ""
    explored: str = ""                                        # the dimension explored ("" = none)
    picks: dict[str, scoring.Pick] = field(default_factory=dict)
    agents: dict[str, AgentVerdict] = field(default_factory=dict)
    harness: Any = None                                       # harness_choice.Choice of an auto turn (None = not auto)
    forced: dict[str, str] = field(default_factory=dict)      # lab.strategy_force (the lab's A/B arms)
    ledger: list[str] = field(default_factory=list)
    recorder: Any = None
    token: Any = None

    def plan_first(self, default: bool) -> bool:
        """Plan first (the plan gate) in this turn: the selector's pick when it changed the baseline, else `default`."""
        pick = self.picks.get(A.PLAN)
        return pick.arm == A.PLAN_FIRST if pick is not None and pick.changed else default

    def search_mode(self) -> str | None:
        """The search arm at the end of the turn (None = decided as before)."""
        pick = self.picks.get(A.SEARCH)
        return pick.arm if pick is not None and pick.changed else None

    def note_refusal(self, dimension: str, verdict: AgentVerdict) -> None:
        if self.recorder is not None:
            self.recorder.decision("strategy_selector", f"{dimension} not started: {verdict.reason}",
                                   dimension=dimension, evidence=verdict.evidence)

    def as_part(self) -> dict:
        return {"model": self.model, "machine": self.machine, "task_kind": self.kind, "important": self.important,
                "no_explore": self.no_explore, "explored": self.explored, "picks": {k: p.as_dict() for k, p in self.picks.items()},
                "agents": {k: {"blocked": v.blocked, "reason": v.reason, "explored": v.explored}
                           for k, v in self.agents.items()},
                "harness": getattr(self.harness, "profile", None), "ledger": list(self.ledger),
                **({"forced": dict(self.forced)} if self.forced else {})}

    def summary(self) -> str:
        changed = [f"{p.dimension} {p.arm}{' (exploring)' if p.explored else ''}" for p in self.picks.values()
                   if p.changed]
        changed += [f"{d} {'blocked' if v.blocked else 'let through (exploring)'}" for d, v in self.agents.items()
                    if v.blocked or v.explored]
        return "strategy selector: " + (", ".join(changed) if changed else "measured choices keep the usual strategies")


# --------------------------------------------------------------------------- #
# The turn's facts
# --------------------------------------------------------------------------- #

def important_reason(request: Any, turn: Any) -> str:
    """Why the user marked this turn important ("" = he did not): his own choices are never explored."""
    checks = (
        (turn.effort_decision is None, "the user chose the effort"),
        (request.harness is not None, "the request chose the harness"),
        (request.best_of_n is not None or request.best_of_n_budget is not None, "the request chose best-of-N"),
        (request.tree_search is not None, "the request chose the tree search"),
        (bool(request.arena_attempts), "the user asked for several approaches"),
        (bool(request.plan_mode or request.plan_approved), "the user chose plan mode"),
        (bool(request.regenerate), "the user regenerates an answer"),
        (bool(request.resume), "the turn resumes an interrupted one"),
        (bool(request.fast_mode), "fast mode"),
    )
    return next((why for hit, why in checks if hit), "")


def no_explore_reason(request: Any) -> str:
    """Why this turn measures the choices without exploring ("" = it may explore): the measured choices apply, so a
    replay, the lab's A/B and the coding bench see the selector's picks, never a random arm."""
    checks = (
        (request.permission_rules is not None, "a replay or a scripted run"),
        (bool(request.time_budget_s), "the turn has a deadline"),
        (bool(request.autonomous), "nobody is watching (an automated turn)"),
    )
    return next((why for hit, why in checks if hit), "")


def explore_roll(run_id: str) -> float:
    """A number in [0, 1) fixed by the run id: the same turn always rolls the same."""
    return int(hashlib.sha256(str(run_id).encode("utf-8")).hexdigest()[:8], 16) / 0x100000000


def share_of(settings: Any) -> float:
    try:
        value = float(getattr(getattr(settings, "lab", None), "strategy_explore_share", 0) or 0)
    except (TypeError, ValueError):
        return 0.0
    return min(MAX_SHARE, max(0.0, value))


def forced_arms(settings: Any) -> dict[str, str]:
    """lab.strategy_force: dimension -> the arm forced on every coding turn (module docstring; {} = none, the default)."""
    raw = getattr(getattr(settings, "lab", None), "strategy_force", None)
    if not isinstance(raw, dict):
        return {}
    return {d: str(raw.get(d) or "").strip().lower() for d, arms in FORCED_ARMS.items()
            if str(raw.get(d) or "").strip().lower() in arms}


_snapshots: dict[str, Any] = {}


def _entries(services: SettingsView, model: str, machine: str, kind: str) -> list[dict]:
    """The solution-cost entries of this model x machine x kind: the engine's store, or the A/B's read-only snapshot."""
    from engine.agents.runs import solution_cost

    snapshot = os.environ.get(SNAPSHOT_ENV, "")
    if snapshot:
        store = _snapshots.get(snapshot) or _snapshots.setdefault(snapshot, solution_cost.SolutionCostStore(snapshot))
        return store.select(model, machine, kind)
    return solution_cost.store_for(services).select(model, machine, kind)


def _measured(services: SettingsView, model: str, machine: str, kind: str, user_id: str | None):
    """(scores, ledger view): the solution-cost entries of this model x machine x kind, the lab's ledger (a thread)."""
    entries = _entries(services, model, machine, kind)
    data_dir = getattr(getattr(services.settings, "paths", None), "data_dir", None)
    return scoring.buckets(entries), ledger_feed.read(data_dir, user_id)


def _harness_auto(services: SettingsView, request: Any, model: Any, kind: str) -> bool:
    from engine.agents.strategy import harness_profile, strategy_overrides

    if request.harness:
        return harness_profile.choice_of(request.harness) == harness_profile.AUTO
    override = strategy_overrides.resolve(services.settings, model, kind).get("harness")
    agent = SimpleNamespace(harness=override[0]) if override else services.settings.agent
    return harness_profile.setting_of(agent) == harness_profile.AUTO


def _plan_arms(settings: Any, turn: Any, request: Any) -> tuple[str, tuple[str, ...]] | None:
    """(baseline arm, allowed arms) of plan first vs direct; None = today's rule alone (the module docstring)."""
    from engine.agents.loop.common import analysis_worthwhile

    if request.plan_mode or request.plan_approved or request.resume_note or turn.fast \
            or not analysis_worthwhile(turn.user_text, getattr(settings.agent, "initial_analysis_min_words", 0)):
        return None
    gate_on = plan_gate_on(settings)
    suggested = bool(getattr(turn.effort_decision, "suggest_plan", False))
    return (A.PLAN_FIRST if gate_on and suggested else A.DIRECT), ((A.DIRECT, A.PLAN_FIRST) if gate_on else (A.DIRECT,))


def _search_arms(settings: Any, effort: str) -> tuple[str, list[str]]:
    """(baseline arm, allowed arms) of the search at this effort, from today's rules (finalize)."""
    from engine.agents.strategy import best_of_n, tree_search

    agent = settings.agent
    mode = best_of_n.mode_of(agent)
    deep = effort in ("deep", "heavy")
    tree_on = tree_search.mode_of(agent, None) == tree_search.MODE_ON      # it runs at deep / heavy effort only
    allowed = [A.NONE] + ([A.BEST_OF_N] if mode != best_of_n.MODE_OFF else []) + (
        [A.TREE_SEARCH] if tree_on and deep else [])
    if deep and tree_on:
        baseline = A.TREE_SEARCH
    elif mode == best_of_n.MODE_ON or (deep and mode == best_of_n.MODE_AUTO):
        baseline = A.BEST_OF_N
    else:
        baseline = A.NONE
    return baseline, allowed


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

async def plan_turn(services: ModelAccess, turn: Any, request: Any, routing_part: dict | None = None) -> TurnPlan | None:
    """The plan of a coding turn (module docstring); None = the turn runs as without the selector. Never raises."""
    forced = forced_arms(services.settings)
    if not (gate.enabled(services.settings) or forced) or not turn.coding_task or turn.recorder is None:
        return None
    if request.restricted or turn.plan_turn or turn.fast:
        return None
    try:
        from engine.agents.strategy import harness_choice, strategy_overrides
        from engine.agents.strategy.strategy_budget import current_machine
        from engine.core.temporary_scope import keeps_nothing

        if keeps_nothing():                          # a temporary chat measures nothing: nothing to choose from
            return None
        model = str(getattr(turn.model, "name", "") or "")
        machine = await current_machine(services)
        kind = strategy_overrides.task_kind(turn.user_text)
        if not gate.enabled(services.settings):          # the lab's A/B forces arms, the selector itself is off
            return _install(TurnPlan(model=model, machine=machine, kind=kind, recorder=turn.recorder), forced, turn,
                            request, routing_part)
        scores, view = await asyncio.to_thread(_measured, services, model, machine, kind, request.user_id)
        if view.selector_rejected:
            turn.recorder.decision("strategy_selector", f"strategy selector off: {view.selector_rejected}")
            return None
        plan = TurnPlan(model=model, machine=machine, kind=kind, important=important_reason(request, turn),
                        no_explore=no_explore_reason(request), ledger=list(view.reasons), recorder=turn.recorder)
        needed = harness_choice.min_samples()
        harness_auto = _harness_auto(services, request, turn.model, kind)
        _decide(plan, scores, view, needed, request, turn, services.settings)
        if harness_auto:
            baseline = await harness_choice.choose(services, turn.model, kind)
            plan.harness = _harness(plan, scores, view, needed, baseline)
        _explore(plan, scores, view, needed, services.settings, getattr(turn.recorder, "run_id", "") or "",
                 harness_auto)
        if plan.harness is not None and plan.explored == A.HARNESS:
            plan.harness = _flipped(plan.harness)
        _ledger_reverts(plan, view)
        return _install(plan, forced, turn, request, routing_part)
    except Exception as exc:
        logger.warning("Strategy selector not applied (the usual strategies run): %s", exc)
        return None


def _install(plan: TurnPlan, forced: dict[str, str], turn: Any, request: Any, routing_part: dict | None) -> TurnPlan:
    """The forced arms applied over the plan, the route raised when deep, the plan installed and recorded."""
    plan.forced = dict(forced)
    for dimension, arm in forced.items():
        why = f"forced by the lab's A/B ({ledger_feed.FORCE}.{dimension} = {arm})"
        if dimension == A.ROUTE:
            if request.effort == A.NORMAL:
                plan.picks[A.ROUTE] = scoring.Pick(A.ROUTE, arm, A.NORMAL, why)
        else:
            plan.agents[dimension] = AgentVerdict(blocked=arm == A.UNUSED, reason=why)
    route = plan.picks.get(A.ROUTE)
    if route is not None and route.changed:
        _raise_route(turn, request, routing_part)
    plan.token = gate.install(plan)
    turn.recorder.decision("strategy_selector", plan.summary(), **plan.as_part())
    turn.recorder.set_part(PART, plan.as_part())
    return plan


def _ledger_reverts(plan: TurnPlan, view: ledger_feed.LedgerView) -> None:
    """A line in the plan's ledger for every measured pick reverted (step 4, or a lost case at the release gate)."""
    if view.revert and not plan.important:
        plan.ledger.append(f"measured picks reverted: {view.revert}")
    for pick in plan.picks.values():
        reverted = pick.evidence.get("reverted")
        if reverted and reverted != view.revert:
            plan.ledger.append(f"{pick.dimension}: {reverted}")


def _decide(plan: TurnPlan, scores: dict, view: ledger_feed.LedgerView, needed: int, request: Any, turn: Any,
            settings: Any) -> None:
    """The measured choices (route, search, the gated agents); an important turn keeps every baseline."""
    decision = turn.effort_decision
    if getattr(decision, "effort", None) == A.NORMAL and request.effort == A.NORMAL:
        plan.picks[A.ROUTE] = _pick(plan, A.ROUTE, scores, A.NORMAL, (A.NORMAL, A.DEEP), view, needed)
    if request.best_of_n is None and request.tree_search is None:
        effort = A.DEEP if A.ROUTE in plan.picks and plan.picks[A.ROUTE].arm == A.DEEP else request.effort
        baseline, allowed = _search_arms(settings, effort)
        plan.picks[A.SEARCH] = _pick(plan, A.SEARCH, scores, baseline, allowed, view, needed)
    arms = _plan_arms(settings, turn, request)
    if arms is not None:
        plan.picks[A.PLAN] = _pick(plan, A.PLAN, scores, arms[0], arms[1], view, needed)
    if plan.important:
        return
    for dimension in GATED_AGENTS:
        verdict, why, evidence = scoring.pays(scores[dimension], A.USED, A.UNUSED, needed,
                                              proven=A.UNUSED in view.proven_in(dimension), revert=view.revert)
        plan.agents[dimension] = AgentVerdict(blocked=verdict is False, reason=why, evidence=evidence)
        if evidence.get("reverted") and evidence["reverted"] != view.revert:
            plan.ledger.append(f"{dimension}: {evidence['reverted']}")


def _pick(plan: TurnPlan, dimension: str, scores: dict, baseline: str, allowed, view, needed: int) -> scoring.Pick:
    if plan.important:
        return scoring.Pick(dimension, baseline, baseline, f"kept: {plan.important}")
    return scoring.best_arm(dimension, scores[dimension], baseline, allowed, view.barred_in(dimension), needed,
                            proven=view.proven_in(dimension), revert=view.revert)


def _harness(plan: TurnPlan, scores: dict, view, needed: int, baseline: Any) -> Any:
    """Harness auto: the selector's measured win, else harness auto's own choice (baseline) unchanged."""
    from engine.agents.strategy.harness_choice import Choice

    pick = _pick(plan, A.HARNESS, scores, baseline.profile, A.COMPARED[A.HARNESS], view, needed)
    plan.picks[A.HARNESS] = pick
    if not pick.changed:
        return baseline
    text = f"harness auto: {pick.arm} (strategy selector: {pick.reason})"
    return Choice(pick.arm, text, [*baseline.reasons, pick.reason], {**baseline.evidence, "selector": pick.evidence})


def _flipped(choice: Any) -> Any:
    from engine.agents.strategy.harness_choice import FULL, LEAN, Choice

    profile = LEAN if choice.profile == FULL else FULL
    return Choice(profile, f"harness auto: {profile} (strategy selector: exploring the less measured profile)",
                  list(choice.reasons), {**choice.evidence, "explored": True})


def _explore(plan: TurnPlan, scores: dict, view, needed: int, settings: Any, run_id: str, harness_auto: bool) -> None:
    """At most ONE strategy tries its less measured arm (module docstring)."""
    share = share_of(settings)
    if plan.important or plan.no_explore or view.explore_stop or share <= 0 or not run_id \
            or explore_roll(run_id) >= share:
        if view.explore_stop:
            plan.ledger.append(f"no exploration: {view.explore_stop}")
        return
    limit = EXPLORE_MAX_SAMPLES_FACTOR * needed
    candidates: list[tuple[int, str, str]] = []

    def consider(dimension: str, arm: str) -> None:
        turns = (scores[dimension].get(arm) or scoring.ArmScore(arm)).turns
        proven = dimension in plan.agents or arm in view.proven_in(dimension)   # letting an agent through: as before
        if proven and arm not in view.barred_in(dimension) and turns < limit:
            candidates.append((turns, dimension, arm))

    route, search, planned = plan.picks.get(A.ROUTE), plan.picks.get(A.SEARCH), plan.picks.get(A.PLAN)
    if route is not None and route.arm == A.NORMAL:
        consider(A.ROUTE, A.DEEP)
    if search is not None and search.arm == A.NONE and search.baseline == A.NONE:
        _, allowed = _search_arms(settings, "")
        if A.BEST_OF_N in allowed:
            consider(A.SEARCH, A.BEST_OF_N)
    if planned is not None and planned.arm == A.DIRECT and planned.baseline == A.DIRECT \
            and plan_gate_on(settings):
        consider(A.PLAN, A.PLAN_FIRST)
    if harness_auto and plan.harness is not None:
        consider(A.HARNESS, A.LEAN if plan.harness.profile == A.FULL else A.FULL)
    for dimension, verdict in plan.agents.items():
        if verdict.blocked:
            consider(dimension, A.USED)
    if not candidates:
        return
    _, dimension, arm = min(candidates)
    plan.explored = dimension
    why = f"exploring the less measured arm ({arm})"
    if dimension in plan.agents:
        verdict = plan.agents[dimension]
        plan.agents[dimension] = AgentVerdict(False, why, explored=True, evidence=verdict.evidence)
    elif dimension in (A.ROUTE, A.SEARCH, A.PLAN):
        current = plan.picks[dimension]
        plan.picks[dimension] = scoring.Pick(dimension, arm, current.baseline, why, explored=True,
                                             evidence=current.evidence)
    else:
        plan.picks[A.HARNESS] = scoring.Pick(A.HARNESS, arm, plan.harness.profile, why, explored=True)


def plan_gate_on(settings: Any) -> bool:
    """agent.plan_gate (the model's override wins): plan first is an arm only with it on."""
    from engine.coding.strategies import procedure_gates

    return bool(procedure_gates.setting(settings, "plan_gate", False))


def _raise_route(turn: Any, request: Any, routing_part: dict | None) -> None:
    """The route "deep" applied before the turn's context: the effort, the thinking, the verification raised."""
    from engine.agents.strategy import turn_classification as turn_classes
    from engine.agents.strategy.difficulty import auto_verification_level

    request.effort = A.DEEP
    turn.deep = True
    turn.tool_context.effort = A.DEEP
    if hasattr(turn.delegation_turn, "effort"):
        turn.delegation_turn.effort = A.DEEP
    raised = auto_verification_level(SimpleNamespace(coding=True, verification="thorough"),
                                     turn.tool_context.verification_level)
    if raised:
        turn.tool_context.verification_level = raised
    turn.complex_task = turn_classes.complex_task_of(turn.fast, turn.deep, routing_part or {}, turn.effort_decision)
    turn.classification = turn_classes.begin(request.effort, turn.effort_decision, routing_part, turn.complex_task)


def end_turn(plan: TurnPlan | None) -> None:
    """Leaves the plan's scope (cleanup). Never raises."""
    if plan is not None:
        gate.uninstall(plan.token)
        plan.token = None
