"""
Coding strategy switches per model / family (agent.strategy_overrides) and the scope of a turn's strategies.

The coding strategies are global switches in agent.* (family_sampling, fresh_restart, fix_rounds_adaptive,
architect_editor, failing_test_prefetch, probe_nudge, probe_cap, code_mode, helper_tools, and the harness profile). A strategy
that wins its A/B on the bench often wins only for some models and some kinds of task, so the override table turns it
on (or off) only there:

  agent.strategy_overrides:
    qwen3-coder:                    # a model name without its tag (qwen3-coder:30b, library/qwen3-coder:latest...)
      fix_rounds_adaptive: true
      tasks:
        bug: {fresh_restart: true}  # only bug-fix coding turns of that model
    qwen: {family_sampling: "on"}   # a model family (engine/llm/catalogue/model_families.py)
    devstral:24b: {harness: lean}   # an exact model name

Keys of an entry: an exact model name, the name without its tag ("qwen3-coder"), or a family ("qwen"). The entries
that match the turn's model are merged from the least to the most specific (family, name without tag, exact name),
each one's general switches before its `tasks` ones, so the most specific value of a switch wins. Kinds of coding task
(`tasks`): bug (bug fixes, failing tests, tracebacks: engine/agents/modes/debug_mode.py is_bug_task) | change (any other
coding request). The overrides apply to CODING turns only, to the whole turn (side calls and delegated steps
included), and only to the switches in STRATEGIES; an unknown switch or a value of the wrong type is ignored with a
warning.

Mechanism: at the start of a coding turn chat_runner calls begin_turn(), which stores the turn's view of the agent
settings (a copy of settings.agent with the overrides applied) in a context variable of the turn's task. The readers
of these switches ask agent_of(settings) instead of settings.agent: inside such a turn they get the overridden view,
everywhere else (and with no matching override) the settings object itself, so with an empty table the values read,
the prompts and the behaviour are exactly today's. The harness profile is chosen at the same point
(engine/agents/strategy/harness_choice.py for agent.harness: auto).
"""

from __future__ import annotations


from engine.core.turn_agent import TURN, agent_of  # noqa: F401  (moved down: the same objects)
import copy
import logging
from dataclasses import dataclass, field
from typing import Any

from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

BOOL, MODE, COUNT = "bool", "mode", "count"
# Switch -> (type, accepted text values). Bool switches accept true / false; mode switches their words (an unquoted
# YAML on / off arrives as a boolean: the readers already accept it); count switches a whole number >= 0
STRATEGIES: dict[str, tuple[str, tuple[str, ...]]] = {
    "family_sampling": (MODE, ("on", "off")),
    "fresh_restart": (BOOL, ()),
    "fix_rounds_adaptive": (BOOL, ()),
    "architect_editor": (MODE, ("off", "auto", "on")),
    "failing_test_prefetch": (MODE, ("auto", "on", "off")),
    "probe_nudge": (MODE, ("auto", "on", "off")),
    "probe_cap": (COUNT, ()),
    "code_mode": (BOOL, ()),
    "helper_tools": (BOOL, ()),
    "harness": (MODE, ("full", "lean", "auto")),
    "coding_lean_tools": (BOOL, ()),
    "coding_short_method": (BOOL, ()),
}
TASKS_KEY = "tasks"
BUG, CHANGE = "bug", "change"
TASK_KINDS = (BUG, CHANGE)


@dataclass
class TurnStrategies:
    """The strategies of one turn: the settings they derive from, the overridden agent view, what was applied."""
    settings: Any
    agent: Any
    applied: dict[str, tuple[Any, str]] = field(default_factory=dict)   # switch -> (value, table entry)
    kind: str = ""                                                      # bug | change ("" = not a coding turn)
    profile: str = "full"                                               # harness profile of the turn
    cap_verification: bool = False                                      # lean chosen by hand: verification <= light
    token: Any = None


_TURN = TURN                        # engine/core/turn_agent.py: the same context variable (agent_of reads it there)


# --------------------------------------------------------------------------- #
# Reading the switches
# --------------------------------------------------------------------------- #

def current() -> TurnStrategies | None:
    return _TURN.get()


# --------------------------------------------------------------------------- #
# Resolution
# --------------------------------------------------------------------------- #

def task_kind(text: str) -> str:
    """bug | change: the kind of a coding request."""
    from engine.agents.modes.debug_mode import is_bug_task

    return BUG if is_bug_task(text or "") else CHANGE


def model_keys(model: Any) -> list[str]:
    """Table keys of a model from the least to the most specific: family, name without tag, exact name."""
    name = str(getattr(model, "name", "") or "")
    keys: list[str] = []
    try:
        from engine.llm.catalogue.model_families import family_of

        family = family_of(model)
    except Exception:
        family = ""
    base = name.rsplit("/", 1)[-1].split(":", 1)[0]
    for key in (family, base, name):
        if key and key not in keys:
            keys.append(key)
    return keys


def valid_value(switch: str, value: Any) -> bool:
    kind, words = STRATEGIES[switch]
    if kind == BOOL:
        return isinstance(value, bool)
    if kind == COUNT:
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0
    if isinstance(value, bool):
        return switch != "harness"
    return str(value).strip().lower() in words


def _normalized(switch: str, value: Any) -> Any:
    kind, _ = STRATEGIES[switch]
    return value if kind in (BOOL, COUNT) or isinstance(value, bool) else str(value).strip().lower()


def _merge(entry: Any, source: str, into: dict[str, tuple[Any, str]]) -> None:
    if not isinstance(entry, dict):
        return
    for switch, value in entry.items():
        if switch == TASKS_KEY:
            continue
        if switch not in STRATEGIES:
            logger.warning("agent.strategy_overrides[%s]: unknown switch %r ignored", source, switch)
            continue
        if not valid_value(switch, value):
            logger.warning("agent.strategy_overrides[%s].%s: value %r ignored", source, switch, value)
            continue
        into[switch] = (_normalized(switch, value), source)


def resolve(settings: Any, model: Any, kind: str) -> dict[str, tuple[Any, str]]:
    """switch -> (value, table entry) for this model and kind of coding task ({} with no matching entry). Never raises."""
    applied: dict[str, tuple[Any, str]] = {}
    try:
        table = getattr(getattr(settings, "agent", None), "strategy_overrides", None) or {}
        if not isinstance(table, dict) or not table:
            return {}
        for key in model_keys(model):
            entry = table.get(key)
            if not isinstance(entry, dict):
                continue
            _merge(entry, key, applied)
            tasks = entry.get(TASKS_KEY)
            if kind and isinstance(tasks, dict):
                _merge(tasks.get(kind), f"{key}.{TASKS_KEY}.{kind}", applied)
    except Exception as exc:
        logger.debug("Strategy overrides not resolved: %s", exc)
        return {}
    return applied


def overridden_agent(agent: Any, applied: dict[str, tuple[Any, str]]) -> Any:
    view = copy.copy(agent)
    for switch, (value, _) in applied.items():
        setattr(view, switch, value)
    return view


def describe(applied: dict[str, tuple[Any, str]]) -> str:
    def word(value: Any) -> str:
        return ("on" if value else "off") if isinstance(value, bool) else str(value)
    return ", ".join(f"{switch} {word(value)} ({source})" for switch, (value, source) in applied.items())


# --------------------------------------------------------------------------- #
# Scope of a turn (chat_runner)
# --------------------------------------------------------------------------- #

async def begin_turn(services: ModelAccess, model: Any, coding: bool, text: str, requested_harness: str | None,
                     recorder: Any = None, harness: Any = None) -> TurnStrategies:
    """
    The strategies of the turn starting now: overrides of the model (coding turns), then the harness profile
    (request > override > agent.harness, `auto` decided by engine/agents/strategy/harness_choice.py, or by the strategy
    selector's plan when it made one: `harness`, a harness_choice.Choice). Records the decisions on the run; sets the
    turn's context only when an override applies. Never raises.
    """
    from engine.agents.strategy import harness_profile

    settings = getattr(services, "settings", None)
    state = TurnStrategies(settings=settings, agent=getattr(settings, "agent", None))
    try:
        if coding:
            state.kind = task_kind(text)
            state.applied = resolve(settings, model, state.kind)
            if state.applied:
                state.agent = overridden_agent(state.agent, state.applied)
                state.token = _TURN.set(state)
                if recorder is not None:
                    recorder.decision("strategy_overrides", f"strategy overrides for {getattr(model, 'name', '')}: "
                                      f"{describe(state.applied)}", task_kind=state.kind,
                                      switches={switch: value for switch, (value, _) in state.applied.items()})
        await _choose_harness(services, model, coding, requested_harness, state, recorder, harness)
    except Exception as exc:
        logger.warning("Turn strategies not resolved (defaults kept): %s", exc)
        state.profile = harness_profile.resolve(settings, requested_harness, coding)
        state.cap_verification = state.profile == harness_profile.LEAN
    return state


async def _choose_harness(services: ModelAccess, model: Any, coding: bool, requested: str | None, state: TurnStrategies,
                          recorder: Any, planned: Any = None) -> None:
    from engine.agents.strategy import harness_choice, harness_profile

    if not coding:
        state.profile = harness_profile.FULL
        return
    configured = harness_profile.setting_of(state.agent)
    wanted = harness_profile.choice_of(requested) if requested else configured
    if wanted == harness_profile.AUTO:
        choice = planned or await harness_choice.choose(services, model, state.kind)
        state.profile, state.cap_verification = choice.profile, False      # tests and fix rounds never cut
        if recorder is not None:
            recorder.decision("harness", choice.text, harness=choice.profile, auto=True, task_kind=state.kind,
                              reasons=choice.reasons, evidence=choice.evidence)
    else:
        state.profile = harness_profile.LEAN if wanted == harness_profile.LEAN else harness_profile.FULL
        state.cap_verification = state.profile == harness_profile.LEAN
        if recorder is not None and state.profile == harness_profile.LEAN:
            recorder.decision("harness", "lean harness profile", harness=harness_profile.LEAN)
    if recorder is not None:
        # measurement only (engine/agents/strategy/harness_choice.py record_turn): profile, kind, start of the turn
        harness_choice.mark_turn(recorder, state.profile, state.kind, auto=wanted == harness_profile.AUTO)


def end_turn(state: TurnStrategies | None) -> None:
    """Leaves the turn's scope (the context variable back to its previous value). Never raises."""
    if state is None or state.token is None:
        return
    try:
        _TURN.reset(state.token)
    except (ValueError, RuntimeError):            # another context (a resumed task): the task ends anyway
        _TURN.set(None)
    state.token = None
