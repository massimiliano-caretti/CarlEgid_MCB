"""
SBML (Systems Biology Markup Language) models: read, simulate, write.

Reading (any level / version: the tags are matched by their local names): compartments, species (initial amount or
concentration, boundary / constant), global and local parameters, reactions (reactants, products, modifiers,
stoichiometry, kinetic law as MathML), rules, events, function definitions. The XML is untrusted: entity declarations
are refused before parsing.

Simulation, built in: the ODEs d[S]/dt = sum(stoichiometry x rate) / compartment size (SBML rates are amounts per
time) integrated with the fixed-step RK4 of numeric.integrate. The kinetic laws are evaluated by a small MathML
interpreter (plus, minus, times, divide, power, root, exp, ln, log, abs, the constants and the time symbol): never
Python's eval. Models with rules, events, function definitions, delays or algebraic constraints are refused by the
built-in simulator with the reason: libRoadRunner / Tellurium (optional, agent environment) or COPASI simulate them.

Writing: a mass-action network (species, parameters, reactions with a rate constant) -> SBML Level 3 Version 2, one
compartment; the kinetic law of each reaction is k x product(reactant concentrations) x compartment size.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

import numpy as np

from engine.domains.science.biology.numeric import BiologyError, Report, Series, integrate
from engine.formats.common.safety import UnsafeDocument, safe_xml

SBML_NS = "http://www.sbml.org/sbml/level3/version2/core"
MATHML_NS = "http://www.w3.org/1998/Math/MathML"
MAX_BYTES = 50 * 1024 * 1024


def local(tag: str) -> str:
    return tag.split("}")[-1]


def children(element, name: str) -> list:
    return [child for child in element.iter() if local(child.tag) == name]


def first(element, name: str):
    return next((child for child in element if local(child.tag) == name), None)


@dataclass
class Reaction:
    id: str
    name: str
    reactants: dict[str, float]
    products: dict[str, float]
    modifiers: list[str]
    law: object | None                       # the <math> element of the kinetic law
    local_parameters: dict[str, float]
    reversible: bool


@dataclass
class Model:
    id: str
    name: str
    level: str
    compartments: dict[str, float]
    species: dict[str, dict]                 # id -> {name, compartment, initial (conc.), boundary, constant}
    parameters: dict[str, float]
    reactions: list[Reaction]
    unsupported: list[str] = field(default_factory=list)


def _float(value, default: float = float("nan")) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def read_sbml(path: Path) -> Model:
    data = Path(path).read_bytes()
    if len(data) > MAX_BYTES:
        raise BiologyError("the SBML file is larger than 50 MB")
    try:
        root = safe_xml(data)                               # entity declarations refused in any encoding
    except UnsafeDocument as exc:
        raise BiologyError(f"the file declares XML entities: refused (unsafe XML): {exc}") from exc
    except ElementTree.ParseError as exc:
        raise BiologyError(f"not valid XML: {exc}") from exc
    if local(root.tag) != "sbml":
        raise BiologyError("not an SBML document (the root element is not <sbml>)")
    model_el = first(root, "model")
    if model_el is None:
        raise BiologyError("the SBML document has no <model>")
    level = f"Level {root.get('level', '?')} Version {root.get('version', '?')}"
    compartments = {c.get("id"): _float(c.get("size") or c.get("volume"), 1.0) for c in children(model_el, "compartment")}
    parameters = {}
    list_params = first(model_el, "listOfParameters")
    for p in (list(list_params) if list_params is not None else []):
        parameters[p.get("id")] = _float(p.get("value"))
    species = {}
    for s in children(model_el, "species"):
        compartment = s.get("compartment") or ""
        size = compartments.get(compartment, 1.0) or 1.0
        if s.get("initialConcentration") is not None:
            initial = _float(s.get("initialConcentration"), 0.0)
        elif s.get("initialAmount") is not None:
            initial = _float(s.get("initialAmount"), 0.0) / size if s.get("hasOnlySubstanceUnits") != "true" else \
                _float(s.get("initialAmount"), 0.0)
        else:
            initial = float("nan")
        species[s.get("id")] = {"name": s.get("name") or "", "compartment": compartment, "initial": initial,
                                "boundary": s.get("boundaryCondition") == "true", "constant": s.get("constant") == "true",
                                "amounts": s.get("hasOnlySubstanceUnits") == "true"}
    reactions = []
    for r in children(model_el, "reaction"):
        def refs(list_name):
            holder = first(r, list_name)
            result = {}
            for ref in (list(holder) if holder is not None else []):
                result[ref.get("species")] = result.get(ref.get("species"), 0.0) + _float(ref.get("stoichiometry"), 1.0)
            return result
        law_el = first(r, "kineticLaw")
        math_el = first(law_el, "math") if law_el is not None else None
        local_params = {}
        if law_el is not None:
            for holder_name in ("listOfLocalParameters", "listOfParameters"):
                holder = first(law_el, holder_name)
                for p in (list(holder) if holder is not None else []):
                    local_params[p.get("id")] = _float(p.get("value"))
        modifiers_el = first(r, "listOfModifiers")
        reactions.append(Reaction(r.get("id") or "", r.get("name") or "", refs("listOfReactants"), refs("listOfProducts"),
                                  [m.get("species") for m in (list(modifiers_el) if modifiers_el is not None else [])],
                                  math_el, local_params, r.get("reversible") == "true"))
    unsupported = []
    for list_name, what in (("listOfRules", "rules"), ("listOfEvents", "events"),
                            ("listOfFunctionDefinitions", "function definitions"),
                            ("listOfInitialAssignments", "initial assignments"), ("listOfConstraints", "constraints")):
        holder = first(model_el, list_name)
        if holder is not None and len(holder):
            unsupported.append(f"{len(holder)} {what}")
    return Model(model_el.get("id") or "", model_el.get("name") or "", level, compartments, species, parameters,
                 reactions, unsupported)


def describe(model: Model) -> Report:
    report = Report()
    report.lines.append(f"SBML {model.level}, model {model.id or '?'}" + (f" ({model.name})" if model.name else "")
                        + f": {len(model.compartments)} compartment(s), {len(model.species)} species, "
                        f"{len(model.parameters)} global parameters, {len(model.reactions)} reactions")
    for sid, info in model.species.items():
        report.lines.append(f"- species {sid}" + (f" ({info['name']})" if info["name"] else "")
                            + f" in {info['compartment']}: initial {info['initial']:g}"
                            + (" [boundary]" if info["boundary"] else "") + (" [constant]" if info["constant"] else ""))
    for reaction in model.reactions:
        left = " + ".join(f"{v:g} {k}" if v != 1 else k for k, v in reaction.reactants.items()) or "∅"
        right = " + ".join(f"{v:g} {k}" if v != 1 else k for k, v in reaction.products.items()) or "∅"
        law = to_infix(reaction.law) if reaction.law is not None else "no kinetic law"
        report.lines.append(f"- reaction {reaction.id}: {left} {'<->' if reaction.reversible else '->'} {right}; "
                            f"rate = {law}")
    if model.parameters:
        report.lines.append("parameters: " + ", ".join(f"{k} = {v:g}" for k, v in model.parameters.items()))
    if model.unsupported:
        report.lines.append("also contains: " + ", ".join(model.unsupported) + " (the built-in simulator does not "
                            "handle them: libRoadRunner / Tellurium or COPASI do)")
    return report


# --------------------------------------------------------------------------- #
# MathML
# --------------------------------------------------------------------------- #

CONSTANTS = {"pi": math.pi, "exponentiale": math.e, "true": 1.0, "false": 0.0, "infinity": math.inf}


def _cn(element) -> float:
    kind = element.get("type", "real")
    parts = [t.strip() for t in element.itertext() if t.strip()]
    if kind == "e-notation" and len(parts) == 2:
        return float(parts[0]) * 10 ** float(parts[1])
    if kind == "rational" and len(parts) == 2:
        return float(parts[0]) / float(parts[1])
    return float("".join(parts))


def evaluate(element, names: dict[str, float], time: float = 0.0) -> float:
    tag = local(element.tag)
    if tag == "math":
        inner = [c for c in element]
        if len(inner) != 1:
            raise BiologyError("a <math> element must hold one expression")
        return evaluate(inner[0], names, time)
    if tag == "cn":
        return _cn(element)
    if tag == "ci":
        name = (element.text or "").strip()
        if name not in names:
            raise BiologyError(f"unknown symbol {name!r} in a kinetic law")
        return names[name]
    if tag == "csymbol":
        if (element.get("definitionURL") or "").endswith("/time"):
            return time
        raise BiologyError(f"unsupported MathML symbol {element.get('definitionURL')}")
    if tag in CONSTANTS:
        return CONSTANTS[tag]
    if tag != "apply":
        raise BiologyError(f"unsupported MathML element <{tag}>")
    items = list(element)
    if not items:
        raise BiologyError("empty <apply>")
    op = local(items[0].tag)
    qualifiers = {local(i.tag): i for i in items[1:] if local(i.tag) in ("degree", "logbase")}
    args = [evaluate(i, names, time) for i in items[1:] if local(i.tag) not in ("degree", "logbase")]
    if op == "plus":
        return sum(args)
    if op == "times":
        return math.prod(args)
    if op == "minus":
        return -args[0] if len(args) == 1 else args[0] - args[1]
    if op == "divide":
        return args[0] / args[1] if args[1] != 0 else math.inf
    if op == "power":
        return args[0] ** args[1]
    if op == "root":
        degree = evaluate(list(qualifiers["degree"])[0], names, time) if "degree" in qualifiers else 2.0
        return args[0] ** (1.0 / degree)
    if op == "exp":
        return math.exp(args[0])
    if op == "ln":
        return math.log(args[0])
    if op == "log":
        base = evaluate(list(qualifiers["logbase"])[0], names, time) if "logbase" in qualifiers else 10.0
        return math.log(args[0], base)
    if op == "abs":
        return abs(args[0])
    raise BiologyError(f"unsupported MathML operator <{op}> (use libRoadRunner / Tellurium for this model)")


def to_infix(element) -> str:
    tag = local(element.tag)
    if tag == "math":
        return " ".join(to_infix(c) for c in element)
    if tag == "cn":
        return f"{_cn(element):g}"
    if tag == "ci":
        return (element.text or "").strip()
    if tag == "csymbol":
        return "time"
    if tag != "apply":
        return tag
    items = list(element)
    op = local(items[0].tag)
    args = [to_infix(i) for i in items[1:] if local(i.tag) not in ("degree", "logbase")]
    symbols = {"plus": " + ", "times": "*", "divide": "/", "power": "^"}
    if op in symbols:
        return "(" + symbols[op].join(args) + ")" if op in ("plus",) else symbols[op].join(args)
    if op == "minus":
        return f"-{args[0]}" if len(args) == 1 else f"({args[0]} - {args[1]})"
    return f"{op}({', '.join(args)})"


# --------------------------------------------------------------------------- #
# Simulation
# --------------------------------------------------------------------------- #

def simulate(model: Model, t_end: float, dt: float | None = None, points: int = 201,
             overrides: dict[str, float] | None = None) -> Report:
    if model.unsupported:
        raise BiologyError("the built-in simulator handles kinetic laws only; this model also has "
                           + ", ".join(model.unsupported) + ": simulate it with libRoadRunner / Tellurium or COPASI")
    if not model.reactions:
        raise BiologyError("the model has no reactions to simulate")
    overrides = {str(k): float(v) for k, v in (overrides or {}).items()}
    dynamic = [sid for sid, info in model.species.items() if not info["boundary"] and not info["constant"]]
    fixed = {sid: info["initial"] for sid, info in model.species.items() if sid not in dynamic}
    for reaction in model.reactions:
        if reaction.law is None:
            raise BiologyError(f"reaction {reaction.id} has no kinetic law")
    initial = [overrides.get(sid, model.species[sid]["initial"]) for sid in dynamic]
    if any(not math.isfinite(v) for v in initial):
        raise BiologyError("some species have no initial value: give them in `initial`")
    base = {**model.compartments, **model.parameters, **fixed}
    base.update({k: v for k, v in overrides.items() if k not in dynamic})
    index = {sid: i for i, sid in enumerate(dynamic)}

    def rhs(t, y):
        names = dict(base)
        names.update({sid: y[i] for sid, i in index.items()})
        change = np.zeros(len(dynamic))
        for reaction in model.reactions:
            rate = evaluate(reaction.law, {**names, **reaction.local_parameters}, t)
            for sid, stoich in reaction.reactants.items():
                if sid in index:
                    change[index[sid]] -= stoich * rate / _size(model, sid)
            for sid, stoich in reaction.products.items():
                if sid in index:
                    change[index[sid]] += stoich * rate / _size(model, sid)
        return change

    t_end = float(t_end)
    times, states = integrate(rhs, initial, t_end, float(dt) if dt else t_end / 5000.0, points)
    report = Report(x_label="time", y_label="concentration", title=f"SBML {model.id}")
    report.series = [Series(sid, times.tolist(), states[:, i].tolist()) for i, sid in enumerate(dynamic)]
    report.rows = [{"time": float(t), **{sid: float(states[j, i]) for i, sid in enumerate(dynamic)}}
                   for j, t in enumerate(times)]
    report.lines.append(f"Simulated {t_end:g} time units with CarlEgid's built-in SBML simulator (RK4, kinetic laws "
                        "evaluated from MathML):")
    report.lines += [f"- {sid}: {states[0, i]:.6g} -> {states[-1, i]:.6g} (max {states[:, i].max():.6g})"
                     for i, sid in enumerate(dynamic)]
    return report


def _size(model: Model, sid: str) -> float:
    info = model.species[sid]
    if info["amounts"]:
        return 1.0
    return model.compartments.get(info["compartment"], 1.0) or 1.0


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _check_id(value: str, what: str) -> str:
    text = str(value or "").strip()
    if not IDENT.match(text):
        raise BiologyError(f"{what} {value!r}: SBML ids are letters, digits and _ (not starting with a digit)")
    return text


def write_mass_action(path: Path, model_id: str, species: dict[str, float], parameters: dict[str, float],
                      reactions: list[dict], volume: float = 1.0) -> None:
    """reactions: [{"id": "r1", "reactants": {"A": 1}, "products": {"B": 1}, "k": "k1"}]; never overwrites."""
    # Plain tags with the xmlns attributes written literally (no global namespace registration)
    root = ElementTree.Element("sbml", {"xmlns": SBML_NS, "level": "3", "version": "2"})
    model = ElementTree.SubElement(root, "model", {"id": _check_id(model_id or "model", "model id")})
    compartments = ElementTree.SubElement(model, "listOfCompartments")
    ElementTree.SubElement(compartments, "compartment", {"id": "cell", "size": repr(float(volume)),
                                                            "spatialDimensions": "3", "constant": "true"})
    species_list = ElementTree.SubElement(model, "listOfSpecies")
    for sid, value in species.items():
        ElementTree.SubElement(species_list, "species", {
            "id": _check_id(sid, "species"), "compartment": "cell", "initialConcentration": repr(float(value)),
            "hasOnlySubstanceUnits": "false", "boundaryCondition": "false", "constant": "false"})
    if parameters:
        params = ElementTree.SubElement(model, "listOfParameters")
        for pid, value in parameters.items():
            ElementTree.SubElement(params, "parameter", {"id": _check_id(pid, "parameter"),
                                                            "value": repr(float(value)), "constant": "true"})
    reaction_list = ElementTree.SubElement(model, "listOfReactions")
    for number, item in enumerate(reactions, 1):
        rid = _check_id(item.get("id") or f"r{number}", "reaction")
        rate = _check_id(item.get("k") or "", f"rate constant of {rid}")
        if rate not in parameters:
            raise BiologyError(f"reaction {rid}: the rate constant {rate!r} is not among the parameters")
        reaction = ElementTree.SubElement(reaction_list, "reaction", {"id": rid, "reversible": "false"})
        for list_name, refs in (("listOfReactants", item.get("reactants") or {}),
                                ("listOfProducts", item.get("products") or {})):
            if refs:
                holder = ElementTree.SubElement(reaction, list_name)
                for sid, stoich in refs.items():
                    if sid not in species:
                        raise BiologyError(f"reaction {rid}: unknown species {sid!r}")
                    ElementTree.SubElement(holder, "speciesReference", {"species": sid,
                                                                           "stoichiometry": repr(float(stoich)),
                                                                           "constant": "true"})
        law = ElementTree.SubElement(reaction, "kineticLaw")
        math_el = ElementTree.SubElement(law, "math", {"xmlns": MATHML_NS})
        apply = ElementTree.SubElement(math_el, "apply")
        ElementTree.SubElement(apply, "times")
        for name in [rate, "cell"] + [sid for sid, s in (item.get("reactants") or {}).items() for _ in range(int(s))]:
            ElementTree.SubElement(apply, "ci").text = f" {name} "
    ElementTree.indent(root)
    with Path(path).open("xb") as handle:
        handle.write(b'<?xml version="1.0" encoding="UTF-8"?>\n' + ElementTree.tostring(root, encoding="utf-8"))
