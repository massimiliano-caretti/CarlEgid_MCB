"""
Executable simulation and counterfactuals (RSN-3, switch reasoning.simulation, OFF; needs problem_structure): when the
structure fits, a small Python model is built from it and RUN in the task sandbox with the mathematical laboratory
(carlegid_math), and its computed result takes the single hint slot (slot.py: a simulation outranks the bare method,
whose solver it runs on the problem's own numbers).

  fits      an ADMISSIBLE method card (RSN-2's matcher: every applicability condition held) that has a builder below,
            whose arguments the structure gives: its quantities by the solver's argument names (and their aliases),
            or its relation pairs (the conflict graph of graph colouring)
  model     Model: the solver call with those arguments, its Python source (shown in the exposure: the model can rerun
            it with run_python), the assumptions it rests on (the card's first limitation, the constraints, the
            quantities it did not use)
  searched  an argument the problem MINIMISES (its objective is min and the argument is not given, or named in what
            is minimised) is searched before the run: the queue's smallest stable server count (utilisation < 1),
            instead of failing at the default of one server
  what if   "what if <quantity> is <number>" in the request (English or Italian): the SAME model with that one
            parameter changed; every other assumption is listed as held
  bounds    with reasoning.edge_probes too (RSN-7 on the math side, edge_probes.model_bounds): the model at its
            arguments' degenerate, minimal and maximal values, and where its answer changes regime
  run       one sandboxed call of engine/sandbox/helpers/mathlab_engine.py ("simulate": carlegid_math/simulation.py),
            the model and its counterfactual together, bounded by SANDBOX_S; any failure leaves the slot as it was

No model call, nothing on a simple turn; the time is recorded (exposure.item_ms["simulation"]).
"""

from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Awaitable, Callable

from engine.agents.reasoning.representation import ProblemStructure
from engine.agents.reasoning.slot import HINT_CHARS, PREFIX

logger = logging.getLogger(__name__)

SANDBOX_S = 15.0                                 # the sandboxed run of the model and its counterfactual
SHOWN_ITEMS = 4                                  # result items shown in the hint
HINT_ROOM = HINT_CHARS - len(PREFIX)             # the slot line's room for the text


@dataclass(frozen=True)
class Builder:
    card: str                                    # the method card's id
    call: str                                    # methods.<function> | lab.<operation> (carlegid_math/simulation.py)
    args: dict[str, tuple[str, ...]] = field(default_factory=dict)   # solver argument -> quantity names (aliases)
    defaults: dict[str, float] = field(default_factory=dict)         # optional arguments the structure may omit
    pairs_of: str = ""                           # a relation kind whose pairs become the "edges" argument
    searched: tuple[str, str] = ()               # (argument, search) when the problem may minimise that argument
    integers: tuple[str, ...] = ()               # the arguments that only take whole values


def stable_servers(args: dict) -> int | None:
    """The smallest server count c with utilisation arrival_rate / (c service_rate) < 1 (None without positive
    rates or past MAX_SEARCHED)."""
    arrival, service = float(args.get("arrival_rate") or 0), float(args.get("service_rate") or 0)
    if arrival <= 0 or service <= 0:
        return None
    servers = max(1, math.floor(arrival / service) + 1)
    while arrival / (servers * service) >= 1:            # a ratio that floors exactly on an integer
        servers += 1
    return servers if servers <= MAX_SEARCHED else None


SEARCHES = {"stable_servers": (stable_servers, "the smallest stable (utilisation < 1)")}
MAX_SEARCHED = 100_000

BUILDERS = (
    Builder("queueing", "methods.queue_mmc", {"arrival_rate": ("arrival_rate", "arrivals", "lambda"),
                                              "service_rate": ("service_rate", "mu"),
                                              "servers": ("servers", "workers", "c")}, {"servers": 1},
            searched=("servers", "stable_servers"), integers=("servers",)),
    Builder("divide_and_conquer", "methods.master_theorem", {"a": ("a", "subproblems"), "b": ("b", "split_factor"),
                                                             "d": ("d", "combine_exponent")}),
    Builder("graph_colouring", "lab.coloring", pairs_of="conflict"),
)
WHAT_IF = re.compile(r"\b(?:what if|what happens if|and if|if instead|e se|cosa succede se|se invece)\b"
                     r"(?P<rest>[^?;\n]{0,160})", re.IGNORECASE)
SETTING = re.compile(r"(?P<name>[A-Za-z_][\w ]{0,40}?)\s*(?:=|is|were|was|becomes|goes to|rises to|drops to|fosse|"
                     r"fossero|diventa|passa a|sale a|scende a)\s*(?P<value>-?\d+(?:[.,]\d+)?)", re.IGNORECASE)


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


@dataclass
class Model:
    card: str
    name: str                                    # the card's name (shown)
    call: str
    args: dict[str, Any]
    params: dict[str, str]                       # solver argument -> the quantity it came from (what may change)
    assumptions: list[str] = field(default_factory=list)
    changed: tuple[str, Any, Any] | None = None  # (argument, before, after) of a counterfactual
    key: str = ""                                # the card's id@version
    searched: dict[str, str] = field(default_factory=dict)          # argument -> how its value was searched
    integers: tuple[str, ...] = ()

    def source(self) -> str:
        """The model as Python (what the sandbox runs, through carlegid_math/simulation.py)."""
        kind, _, function = self.call.partition(".")
        arguments = ", ".join(f"{k}={v!r}" for k, v in self.args.items())
        if kind == "methods":
            return f"from carlegid_math import methods\nresult = methods.{function}({arguments})"
        return f"import carlegid_math as gm\nresult = gm.run({function!r}, {self.args!r})"

    def counterfactual(self, argument: str, value: float) -> "Model":
        """The same model with ONE parameter changed; every other assumption held (and listed)."""
        held = [f"{k}={v:g}" for k, v in self.args.items() if k != argument and isinstance(v, (int, float))]
        number = int(value) if float(value).is_integer() and isinstance(self.args.get(argument), int) else value
        return replace(self, args={**self.args, argument: number}, changed=(argument, self.args.get(argument), number),
                       assumptions=held + self.assumptions)


# --------------------------------------------------------------------------- #
# Building the model
# --------------------------------------------------------------------------- #

def _fill(builder: Builder, structure: ProblemStructure) -> tuple[dict, dict] | None:
    quantities = {_key(k): v for k, v in structure.quantities.items()}
    args: dict[str, Any] = {}
    params: dict[str, str] = {}
    for argument, names in builder.args.items():
        found = next((n for n in names if _key(n) in quantities), None)
        if found is None and argument not in builder.defaults:
            return None
        value = quantities[_key(found)] if found else builder.defaults[argument]
        args[argument] = int(value) if float(value).is_integer() else value
        if found:
            params[argument] = found
    if builder.pairs_of:
        pairs = [r["between"][:2] for r in structure.relations if r["kind"] == builder.pairs_of and len(r["between"]) >= 2]
        if not pairs:
            return None
        args["edges"] = pairs
    return args, params


def _search(builder: Builder, structure: ProblemStructure, args: dict, params: dict) -> dict[str, str]:
    """The minimised argument's searched value put in args ({argument: how}; {} when nothing is minimised)."""
    if not builder.searched or structure.objective != "min":
        return {}
    argument, rule = builder.searched
    aliases = {_key(a) for a in builder.args.get(argument, (argument,)) if len(a) > 1}
    named = aliases & set(_key(structure.objective_of).split("_"))
    if argument in params and not named:
        return {}
    search, how = SEARCHES[rule]
    value = search(args)
    if value is None:
        return {}
    args[argument] = value
    return {argument: how}


def build(structure: ProblemStructure, admissible: list[str] | None = None) -> Model | None:
    """The model of the most specific admissible card that has a builder and whose arguments the structure gives."""
    from engine.agents.reasoning.methods import matcher

    found = matcher.match(structure)
    keys = admissible if admissible is not None else found.admissible
    verdicts = sorted((v for v in found.candidates if v.key in keys), key=lambda v: (-v.atoms, -v.positive, v.card.id))
    for verdict in verdicts:
        builder = next((b for b in BUILDERS if b.card == verdict.card.id), None)
        filled = _fill(builder, structure) if builder is not None else None
        if filled is None:
            continue
        args, params = filled
        searched = _search(builder, structure, args, params)
        used = {_key(n) for n in params.values()}
        assumptions = [f"{a}={args[a]:g}: {how} (searched)" for a, how in searched.items()]
        assumptions += [str(verdict.card["limitations"][0])] if verdict.card["limitations"] else []
        assumptions += [c["text"] or c["kind"] for c in structure.constraints]
        assumptions += [f"{k}={v:g}" for k, v in structure.quantities.items() if _key(k) not in used]
        return Model(verdict.card.id, verdict.card["name"], builder.call, args, params, assumptions, key=verdict.key,
                     searched=searched, integers=builder.integers)
    return None


def what_if(request: str, model: Model) -> tuple[str, float] | None:
    """(argument, value) of the first "what if <quantity> is <number>" that names one of the model's parameters."""
    names = {_key(alias): argument for builder in BUILDERS if builder.card == model.card
             for argument, aliases in builder.args.items() for alias in aliases}
    names.update({_key(quantity): argument for argument, quantity in model.params.items()})
    for clause in WHAT_IF.finditer(request or ""):
        for setting in SETTING.finditer(clause.group("rest")):
            words = _key(setting.group("name")).split("_")
            for start in range(len(words)):                       # "the arrival rate" -> arrival_rate
                argument = names.get("_".join(words[start:]))
                if argument is not None:
                    return argument, float(setting.group("value").replace(",", "."))
    return None


# --------------------------------------------------------------------------- #
# The hint and the turn
# --------------------------------------------------------------------------- #

def summary(result: Any) -> str:
    if isinstance(result, dict):
        items = [(k, v) for k, v in result.items() if isinstance(v, (int, float, str)) and not isinstance(v, bool)]
        return ", ".join(f"{k} {v:.4g}" if isinstance(v, float) else f"{k} {v}" for k, v in items[:SHOWN_ITEMS])
    if isinstance(result, list):
        return ", ".join(str(item) for item in result[:SHOWN_ITEMS])
    return str(result)[:80]


def hint_with(model: Model, counter: Model | None, answers: list[dict], regimes: str = "") -> str:
    searched = "".join(f"; {a}={model.args[a]:g} searched, {how}" for a, how in model.searched.items())
    text = f"{model.name} run on your numbers ({model.call}, sandboxed{searched}): {summary(answers[0]['result'])}"
    if counter is not None and len(answers) > 1 and answers[1].get("ok"):
        argument, _before, after = counter.changed
        text += f"; if {argument}={after:g}: {summary(answers[1]['result'])} (the rest held)"
    if regimes and len(text) + len(regimes) + 18 <= HINT_ROOM:
        text += f"; regime changes: {regimes}"
    return text


Runner = Callable[[list[dict]], Awaitable[list[dict]]]


def sandbox_runner(loop: Any) -> Runner:
    """The models' run in the task sandbox (the Mathematics agent's helper, engine/domains/science/mathematics)."""
    async def run(runs: list[dict]) -> list[dict]:
        from engine.domains.science.mathematics import run_helper

        answer = await run_helper(loop._ctx, "simulate", {"runs": runs}, timeout_s=SANDBOX_S)
        if not answer.get("ok"):
            raise RuntimeError(str(answer.get("error") or answer.get("missing") or "the model did not run"))
        return list(answer.get("result") or [])
    return run


async def apply_turn(loop: Any, contract: Any, structure: ProblemStructure, exposure: Any,
                     runner: Runner | None = None) -> Model | None:
    """Build, run, record, and offer the computed result to the slot. Never raises (a help, not a turn's failure)."""
    from engine.agents.reasoning import edge_probes, slot
    from engine.agents.reasoning.turn import timed

    started = time.perf_counter()
    try:
        model = build(structure, exposure.admissible if exposure.matched else None)
        if model is None:
            exposure.simulation = {"fits": False}
            return None
        change = what_if(getattr(loop, "_request_text", "") or "", model)
        counter = model.counterfactual(*change) if change else None
        runs = [{"call": m.call, "args": m.args} for m in (model, counter) if m is not None]
        probed = edge_probes.enabled(getattr(getattr(loop, "_services", None), "settings", None))
        if probed:                                       # RSN-7 on the math side: the same run, the model's bounds
            runs.append({"call": model.call, "args": model.args,
                         "bounds": edge_probes.model_bounds(model.args, structure, model.integers)})
        exposure.simulation = {"fits": True, "card": model.card, "call": model.call, "args": model.args,
                               "source": model.source(), "assumptions": model.assumptions[:8],
                               "searched": model.searched,
                               "what_if": {"argument": counter.changed[0], "before": counter.changed[1],
                                           "after": counter.changed[2], "held": counter.assumptions[:8]}
                               if counter else {}}
        answers = await (runner or sandbox_runner(loop))(runs)
        bounds = {}
        if probed and len(answers) == len(runs):
            last = answers.pop()
            bounds = (last.get("result") or {}) if last.get("ok") else {}
        exposure.simulation["results"] = [{"ok": a.get("ok"), "status": a.get("status"), "error": a.get("error"),
                                           "summary": summary(a.get("result"))} for a in answers[:2]]
        regimes = edge_probes.regime_line(bounds) if bounds else ""
        if probed:
            exposure.simulation["bounds"], exposure.simulation["regimes"] = bounds, regimes
        if answers and answers[0].get("ok"):
            slot.place(contract, exposure, slot.SIMULATION, model.key, hint_with(model, counter, answers, regimes))
        return model
    except Exception as exc:
        exposure.simulation = {**exposure.simulation, "error": f"{type(exc).__name__}: {exc}"[:300]}
        logger.debug("Simulation not run: %s", exc)
        return None
    finally:
        timed(exposure, "simulation", started)
