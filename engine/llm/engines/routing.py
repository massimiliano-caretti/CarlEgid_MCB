"""
The engine of a chat turn (the engine selector, engines.selector; called at the start of the turn by
engine/agents/chat/turn_phases/prepare.py, before the GPU room is made for the model).

  the user's choice for the model (preferences.py)
    manual engine  -> that engine: colibrì / vLLM / Strata started when needed (lifecycle.py) and the turn's model
                      becomes the name the engine serves these weights as ("<id>@colibri"); Ollama / llama.cpp bound
                      for the turn (turn_route.py). When the engine cannot serve the turn (not installed, other
                      weights, a start that failed) the turn goes on the default path, exactly as today, with a status
                      event saying why
    "auto"         -> choose_engine(model, context). Until a calibration of this machine is installed, and for every
                      model it does not cover, it returns today's choice and nothing at all happens: no option read,
                      no binding, no probe

Block E2 (calibration.py): set_calibration(table) installs a function ChoiceContext -> engine | None (proposals.
AutoTable: only engines the owner accepted, still measured faster, and only when the switch pays). Its inputs are the
prompt length, the engine holding the GPU now and the cost of a switch per engine (seconds; the table fills them from
its own measurements); its answer is honoured only when that engine can serve these weights now (context.options).
A table with a covers(model) method is asked first: a model it does not cover is today's path, read nothing.

Leaving colibrì / vLLM / Strata (RT-1): a turn answered on this computer's GPU by Ollama or llama.cpp first gives back
the GPU of the servers CarlEgid started, through the same lifecycle (a Strata unloads, colibrì / vLLM stop; a busy
Strata is left as it is, never signalled): two runtimes never hold the card for one turn. A remote model moves nothing;
with no server of CarlEgid's running this reads owned.json and nothing else.

A colibrì / vLLM / Strata model its stopped server alone would list (model_states.py: startable, not loaded) reaches
the selector as a stand-in: whatever the choice, its own server is started for it, as a manual choice would be.
Every turn records its attribution (turn_route.attribute, RT-3): the logical model, the engine requested, the runtime
id and the weights identity of the stable mapping, and the reason when the turn falls back.

With engines.runtime_coordinator on (RT-2) the turn's engine is reserved for the whole turn and the GPU is handed
over through the coordinator instead (handover.py: drained, never cut, confirmed, a busy server re-plans the turn; a
server that fails before serving gives the turn back to the engine that served the model last).

With engines.total_time_selector on (RT-6) the chat turn hands apply() its workload (turn_workload.py: the kind of
task, the prompt's and the answer's tokens, the capabilities it needs) and "auto" decides on the turn's total time on
each engine the owner accepted (total_time_select.py: queue, release, load, prompt, generation, likely restarts;
hysteresis and a minimum residency), every decision with its numbers in the turn's trace. Off: no workload, the rule
above exactly as before. A manual choice is honoured either way.

llama.cpp's name of an Ollama model is its twin when the owner declared one (registry.twin: another file of the same
model with a speculative draft, e.g. its MTP head): a manual or accepted llama.cpp turn answers with the twin, and a
message with attachments stays on the default path when the twin reads no pictures and the model does.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable

from engine.core.service_views import ModelAccess
from engine.llm.engines import AUTO, ENGINES, LABELS, LLAMACPP, OLLAMA, SERVERS
from engine.llm.engines import turn_route
from engine.llm.engines.registry import EngineSelector, selector_of

logger = logging.getLogger(__name__)


@dataclass
class ChoiceContext:
    """What "auto" decides from (block E2's calibration table reads it)."""
    model: str
    kind: str                                    # the engine the model natively belongs to
    today: str                                   # the engine today's code would use
    options: tuple[str, ...] = ()                # the engines that can serve these weights now
    prompt_tokens: int = 0                       # the turn's prompt so far (0 = not known yet)
    loaded_engine: str = ""                      # the engine holding the GPU now ("" = none / not known)
    switch_cost_s: dict[str, float] = field(default_factory=dict)   # engine -> seconds to switch to it (E2)
    targets: dict[str, str] = field(default_factory=dict)  # engine -> the name it would serve the turn as ({} = not
                                                           # known): a twin's measure is used only for the twin
    workload: Any = None                         # RT-6: total_time.Workload (None = the rule of E2 decides)


@dataclass
class EngineChoice:
    engine: str
    calibrated: bool                             # False = today's choice
    reason: str


Calibration = Callable[[ChoiceContext], "str | None"]
_calibration: Calibration | None = None


def set_calibration(table: Calibration | None) -> None:
    """Block E2: the measured table of this machine (None = none: "auto" is today's choice)."""
    global _calibration
    _calibration = table


def calibrated() -> bool:
    return _calibration is not None


def covers(model: str) -> bool:
    """The installed table may answer for `model` (a table without covers() is asked for every model)."""
    table = _calibration
    if table is None:
        return False
    check = getattr(table, "covers", None)
    try:
        return True if check is None else bool(check(model))
    except Exception:                            # a broken table never breaks a turn: today's choice
        return False


def choose_engine(model: str, context: ChoiceContext) -> EngineChoice:
    """The engine "auto" picks for this turn: the calibration's answer when it is one of context.options, else
    today's choice (always today's while no calibration is installed)."""
    table = _calibration
    if table is not None:
        try:
            picked = table(context)
        except Exception as exc:                 # a broken table never breaks a turn
            logger.warning("Engine calibration failed for %s: %s", model, exc)
            picked = None
        if picked in context.options and picked != context.today:
            return EngineChoice(str(picked), True, "measured faster on this machine")
    return EngineChoice(context.today, False, "today's choice")


@dataclass
class Route:
    model: str                                   # the model the turn asked for
    engine: str                                  # the engine that serves it in this turn
    target: str                                  # the name of these weights on that engine
    manual: bool                                 # the user's choice (False = auto)
    fallback: str = ""                           # why the choice is not honoured ("" = honoured)
    weights: str = ""                            # the identity of the file that engine reads (registry.py)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


async def _loaded_engine(selector: EngineSelector, model: str = "") -> str:
    """The engine holding the GPU now: a server CarlEgid started (a Strata it released holds none), its llama-server,
    else Ollama when it holds `model` on the GPU (Ollama's /api/ps as the client keeps it for a few seconds); "" =
    none, or not known."""
    for engine in SERVERS:
        if engine not in selector.lifecycle.released and selector.lifecycle.owned(engine) is not None:
            return engine
    backend = getattr(selector._services, "llamacpp", None)
    if getattr(backend, "_server", None) is not None:
        return LLAMACPP
    reader = getattr(getattr(selector._services, "ollama", None), "loaded_models", None)
    if not model or reader is None:
        return ""
    from engine.llm.engines.ollama_owners import variants

    try:
        entries = await reader()
    except Exception as exc:                     # Ollama not answering: not known
        logger.debug("Ollama's loaded models not read: %s", exc)
        return ""
    names = variants(model)
    return OLLAMA if any(int(entry.get("size_vram") or 0) > 0
                         and (variants(entry.get("name")) | variants(entry.get("model"))) & names
                         for entry in entries or []) else ""


async def resolve(selector: EngineSelector, model: str, *, user_id: str | None, restricted: bool,
                  prompt_tokens: int = 0, workload: Any = None) -> Route | None:
    """The turn's route for `model`; None = today's path, untouched."""
    choice = selector.preferences.get(user_id, model)
    if choice not in ENGINES and choice != AUTO:
        return None
    if choice == AUTO and not covers(model):
        return None                              # today's choice: nothing is read or bound
    kind = await selector.kind(model)
    if not kind:
        return None
    today = selector.today(model, kind)
    if choice == AUTO:
        options = [option for option in await selector.options(model, restricted=restricted, probe=False)
                   if option.available]
        context = ChoiceContext(model=model, kind=kind, today=today, options=tuple(o.engine for o in options),
                                prompt_tokens=getattr(workload, "prompt_tokens", 0) or prompt_tokens,
                                targets={option.engine: option.target for option in options},
                                loaded_engine=await _loaded_engine(selector, model), workload=workload)
        decided = choose_engine(model, context) if workload is None else await _on_total_time(selector, context)
        if not decided.calibrated:
            return None
        engine, manual = decided.engine, False
    else:
        engine, manual = choice, True
    option = await selector.option(model, engine, restricted=restricted, probe=engine in SERVERS)
    if not option.available:
        return Route(model=model, engine=today, target=model, manual=manual, fallback=option.reason)
    return Route(model=model, engine=engine, target=option.target, manual=manual, weights=option.weights)


async def _on_total_time(selector: EngineSelector, context: ChoiceContext) -> EngineChoice:
    """RT-6: the engine of least total time (total_time_select.py); a failure is today's choice."""
    from engine.llm.engines import total_time_select

    try:
        engine, calibrated, reason = await total_time_select.choose(selector, _calibration, context)
    except Exception as exc:                     # never a broken turn: today's choice
        logger.warning("Total-time engine choice failed for %s: %s", context.model, exc, exc_info=True)
        return EngineChoice(context.today, False, "today's choice")
    if calibrated and engine in context.options:
        return EngineChoice(engine, True, reason)
    return EngineChoice(context.today, False, reason)


def _status(text: str):
    from engine.core import stream_events

    return stream_events.status(text)


async def apply(services: ModelAccess, info: Any, request: Any, emit: Callable[[Any], Awaitable[None]],
                workload: Any = None) -> Any:
    """
    The turn's model after its engine is chosen (the ModelInfo to use: `info` itself on today's path). With the
    selector off nothing happens. Never raises: any failure is the default path with a status event. `workload`
    (RT-6, engines.total_time_selector on): what the turn asks of an engine, "auto" then decides on total time.
    """
    selector = selector_of(services)
    if not selector.on:
        return info
    turn_route.clear()                           # this turn's routes only
    if workload is not None:
        turn_route.note_workload(workload.task)  # its records carry the turn and its kind (turn_workload.output)
    try:
        chosen = await _routed(services, selector, info, request, emit, workload)
    except Exception as exc:                     # never a broken turn: today's path
        logger.warning("Engine selector failed for %s: %s", info.name, exc, exc_info=True)
        chosen = info
    try:
        coordinator = _coordinator(selector)
        if coordinator is None:
            await _give_back(selector, chosen)
        else:                                    # RT-2: reserved for the turn, the GPU handed over (handover.py)
            from engine.llm.engines import handover

            chosen = await handover.settle(services, selector, coordinator, info, chosen, request, emit)
    except Exception as exc:                     # a release that fails never breaks the turn
        logger.warning("The GPU of the servers CarlEgid started not given back: %s", exc, exc_info=True)
    return chosen


def _coordinator(selector: EngineSelector) -> Any:
    """The runtime coordinator while engines.runtime_coordinator is on (None: nothing of it imported)."""
    on = getattr(getattr(selector._services.settings, "engines", None), "runtime_coordinator", False)
    if not on and getattr(selector, "_coordinator", None) is None:
        return None
    from engine.llm.engines.coordinator import coordinator_of

    return coordinator_of(selector)


async def _routed(services: ModelAccess, selector: EngineSelector, info: Any, request: Any, emit,
                  workload: Any = None) -> Any:
    model = info.name
    route = await resolve(selector, model, user_id=getattr(request, "user_id", None),
                          restricted=bool(getattr(request, "restricted", False)), workload=workload)
    route = route or _own_server(selector, info)
    if route is None:
        turn_route.attribute(turn_route.Attribution(model, turn_route.AUTO))
        return info
    turn_route.attribute(turn_route.Attribution(model, route.engine if not route.fallback else _requested(
        selector, request, model), route.target, route.weights, route.fallback))
    attachments = bool(getattr(request, "attachment_ids", None))
    if route.fallback:
        if route.manual:
            await emit(_status(f"{LABELS.get(route.engine, route.engine)} is used for {model}: the chosen engine "
                               f"cannot serve it ({route.fallback})."))
        own = _own_server(selector, info)           # a stand-in has no other path than its own server
        return info if own is None else await _on_server(services, selector, info, own, emit, attachments)
    if route.engine in SERVERS:
        return await _on_server(services, selector, info, route, emit, attachments)
    return await _on_local(services, info, route, emit, attachments)


def _own_server(selector: EngineSelector, info: Any) -> Route | None:
    """A stand-in for a model its stopped server would list (model_states.py): served by its own server."""
    engine = selector.server_of(info.name) if getattr(info, "startable_only", False) else ""
    return Route(model=info.name, engine=engine, target=info.name, manual=False) if engine else None


def _requested(selector: EngineSelector, request: Any, model: str) -> str:
    return str(selector.preferences.get(getattr(request, "user_id", None), model))


async def _give_back(selector: EngineSelector, model: Any) -> None:
    """The turn runs on Ollama / llama.cpp on this GPU: the servers CarlEgid started give their GPU back (module
    docstring). A start or stop in progress is not waited for (it may take minutes): left to it."""
    if getattr(model, "source", "") == "remote" or selector.lifecycle.busy:
        return
    for engine in selector.lifecycle.holding():
        outcome = await selector.lifecycle.release(engine, drain=False)
        logger.info("%s gives the GPU back for %s: %s", LABELS[engine], getattr(model, "name", model),
                    "done" if outcome.ok else outcome.reason)


async def _fall_back(emit, info: Any, engine: str, reason: str) -> Any:
    turn_route.attribute(turn_route.Attribution(info.name, engine, reason=reason))     # the turn's own name answers
    await emit(_status(f"{LABELS.get(engine, engine)} not used for {info.name} ({reason}): answering on the default "
                       f"path."))
    return info


async def _on_server(services: ModelAccess, selector: EngineSelector, info: Any, route: Route, emit,
                     attachments: bool = False) -> Any:
    """colibrì / vLLM / Strata: running (started when needed; a Strata CarlEgid released: the GPU made free for its
    model first), then the turn's model is the server's name of these weights, when it has what the turn needs
    (model_states.missing: tools, pictures for a message with attachments)."""
    label, model_id = LABELS[route.engine], route.target.rpartition("@")[0]
    if not await selector.lifecycle.probe.healthy(selector.lifecycle.url(route.engine)):
        await emit(_status(f"Starting {label} for {info.name} (CarlEgid's other models leave the GPU first)..."))
    outcome = await selector.lifecycle.ensure(route.engine, model_id)
    if not outcome.ok:
        return await _not_served(services, selector, info, route.engine, outcome.reason, emit)
    remote = getattr(services, "remote_models", None)
    if remote is not None and route.engine in getattr(remote, "endpoints", {}):
        await remote.probe(route.engine)         # its model list read now (it may have just started)
        services.models.sync_extra()
    found = await services.models.get(route.target)
    if found is None:
        return await _not_served(services, selector, info, route.engine, f"{label} does not list {model_id}", emit)
    from engine.llm.engines.model_states import missing

    lacking = missing(info, found, attachments)
    if lacking:
        return await _fall_back(emit, info, route.engine, f"{found.name} {lacking}")
    if found.name != info.name:
        await emit(_status(f"Answering with {label} ({found.name})."))
    return found


async def _not_served(services: ModelAccess, selector: EngineSelector, info: Any, engine: str, reason: str, emit) -> Any:
    """The server failed before serving: with the runtime coordinator the engine that served the model last takes it
    back (handover.rollback), else (and when there is none) the default path."""
    coordinator = getattr(selector, "_coordinator", None)
    if coordinator is not None:
        from engine.llm.engines import handover

        found = await handover.rollback(services, selector, coordinator, info, engine, reason, emit)
        if found is not None:                    # RT-3's attribution: the engine requested and the one that answers
            turn_route.attribute(turn_route.Attribution(info.name, engine, found.name, reason=reason))
            return found
    return await _fall_back(emit, info, engine, reason)


async def _on_local(services: ModelAccess, info: Any, route: Route, emit, attachments: bool = False) -> Any:
    """Ollama / llama.cpp: the weights' name on that engine, bound for this turn (turn_route.py). A message with
    attachments stays on the default path when that name reads no pictures and the model does (a twin without its
    projector, registry.twin: as llama.cpp leaves the pictures of an Ollama model to Ollama)."""
    found = info if route.target == info.name else await services.models.get(route.target)
    if found is None:
        return await _fall_back(emit, info, route.engine, f"{route.target} is not listed")
    if attachments and getattr(info, "has_vision", False) and not getattr(found, "has_vision", False):
        return await _fall_back(emit, info, route.engine, f"{found.name} reads no pictures, and the message has "
                                                          f"attachments")
    if route.engine == LLAMACPP:
        backend = getattr(services, "llamacpp", None)
        if backend is None:
            return await _fall_back(emit, info, route.engine, "no llama.cpp backend")
        backend.route_turns()                    # it asks turn_route from now on (the Ollama client calls it)

    async def told(reason: str) -> None:
        await emit(_status(f"{LABELS[route.engine]} did not serve {found.name} ({reason}): answered by Ollama."))

    turn_route.bind(turn_route.Binding(model=found.name, engine=route.engine,
                                       on_fallback=told if route.engine != OLLAMA else None))
    if found.name != info.name:
        await emit(_status(f"Answering with {LABELS[route.engine]} ({found.name})."))
    return found


__all__ = ["ChoiceContext", "EngineChoice", "Route", "apply", "calibrated", "choose_engine", "covers", "resolve",
           "set_calibration"]
