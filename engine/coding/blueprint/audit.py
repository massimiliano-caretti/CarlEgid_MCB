"""
The audit: is the blueprint whole, consistent and buildable? Rules only, no model call, deterministic.

What it checks (each finding's code):
  ids          an id that is not "N-01" / "S-01" shaped, or used twice                          ids.shape  ids.twice
  needs        no sentence, no scenario, a scenario without its outcome, no step serving it,
               no proof (with the trace), a measure with no number, the same need twice,
               vague words ("robust", "veloce", "TODO", "???"...), no need of the first priority
  steps        no need served, a need or a step that does not exist, waiting on itself, no file named
  questions    more than MAX_QUESTIONS, a question still open (it blocks the work), no suggested answer
  graph        a dependency cycle; two steps with no order between them touching the same file
  trace        drift of a settled need; tags of needs that do not exist; unqualified tags among several blueprints
  charter      whatever charter.check found, and proof_per_need raising "no proof" to high

The report carries the waves of steps that may run side by side (graph.layers) and the coverage numbers. The same
blueprint, charter findings and trace give the same report, in the same order, byte for byte.
"""

from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass, field

from engine.coding.blueprint import graph as steps_graph
from engine.coding.blueprint.charter import Charter
from engine.coding.blueprint.finding import Finding, ordered
from engine.coding.blueprint.model import MAX_QUESTIONS, NEED_ID, STEP_ID, Blueprint
from engine.coding.blueprint.trace import TraceIndex

VAGUE = re.compile(
    r"(?<!\w)(?:fast|quick(?:ly)?|robust|intuitive|user[- ]friendly|appropriate(?:ly)?|easy|easily|simple|simply|"
    r"efficient(?:ly)?|flexible|scalable|seamless(?:ly)?|nice|properly|as needed|if possible|etc\.?|and/or|"
    r"veloce|rapid[oa]|robust[oa]|intuitiv[oa]|adeguat[oa]|appropriat[oa]|semplice|facile|efficiente|flessibile|"
    r"scalabile|opportun[oa]|ecc\.?|eccetera|se possibile|e/o|tbd|todo|fixme)(?!\w)|\?\?+", re.IGNORECASE)
NUMBER = re.compile(r"\d")
SMALL_WORDS = {"a", "an", "the", "of", "to", "and", "or", "il", "lo", "la", "i", "gli", "le", "un", "una", "di",
               "e", "o", "che", "per", "the", "is", "be", "deve", "must", "should"}


@dataclass
class AuditReport:
    findings: list[Finding]
    waves: list[list[str]]
    coverage: dict
    millis: float = 0.0
    counts: dict = field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        return any(item.severity == "stop" for item in self.findings)

    def to_dict(self) -> dict:
        return {"findings": [item.to_dict() for item in self.findings], "waves": self.waves,
                "coverage": self.coverage, "counts": self.counts, "blocked": self.blocked}


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    words = re.findall(r"[a-z0-9]+", text.encode("ascii", "ignore").decode())
    return " ".join(word for word in words if word not in SMALL_WORDS)


def _vague(found: list[Finding], subject: str, where: str, text: str) -> None:
    words = sorted({match.group(0).lower() for match in VAGUE.finditer(text or "")})
    if words:
        found.append(Finding("low", "need.vague", subject, f"{where}: say it with a fact or a number "
                                                           f"instead of {', '.join(repr(w) for w in words)}"))


def _ids(blueprint: Blueprint, found: list[Finding]) -> None:
    for kind, items, shape in (("need", blueprint.needs, NEED_ID), ("step", blueprint.steps, STEP_ID)):
        seen: set[str] = set()
        for item in items:
            if not shape.match(item.id):
                found.append(Finding("stop", "ids.shape", item.id or "?", f"a {kind} id looks like "
                                                                           f"{'N-01' if kind == 'need' else 'S-01'}"))
            if item.id in seen:
                found.append(Finding("stop", "ids.twice", item.id, f"two {kind}s share this id"))
            seen.add(item.id)


def _needs(blueprint: Blueprint, found: list[Finding], served: set[str], view: TraceIndex | None,
           proofs_required: bool) -> None:
    seen: dict[str, str] = {}
    for need in blueprint.needs:
        if not need.text:
            found.append(Finding("high", "need.no_text", need.id, "a need says what is wanted in one sentence"))
        if not need.scenarios:
            found.append(Finding("high", "need.no_scenario", need.id, "no scenario: nothing says how it is seen"))
        for case, scenario in enumerate(need.scenarios, 1):
            if not scenario.then:
                found.append(Finding("medium", "need.no_outcome", f"{need.id} case {case}",
                                     "a scenario without its 'then' cannot be proved"))
            _vague(found, need.id, f"case {case}", scenario.then)
        for measure in need.measures:
            if not NUMBER.search(measure.target):
                found.append(Finding("medium", "need.unmeasured", need.id,
                                     f"measure {measure.what!r}: its target has no number"))
            _vague(found, need.id, f"measure {measure.what!r}", measure.what)
        _vague(found, need.id, "sentence", need.text)
        if need.id not in served:
            found.append(Finding("high", "need.no_step", need.id, "no step serves it"))
        if view is not None and not view.proofs.get(need.id):
            found.append(Finding("high" if proofs_required else "medium", "need.no_proof", need.id,
                                 "no test proves it yet"))
        plain = _plain(need.text)
        if plain and plain in seen:
            found.append(Finding("medium", "need.twice", f"{seen[plain]}={need.id}", "the same need, said twice"))
        seen.setdefault(plain, need.id)
    if blueprint.needs and not any(need.priority == 1 for need in blueprint.needs):
        found.append(Finding("low", "needs.no_first", blueprint.slug,
                             "no need of priority 1: which is the smallest useful delivery?"))


def _steps(blueprint: Blueprint, found: list[Finding]) -> None:
    needs = {need.id for need in blueprint.needs}
    steps = {step.id for step in blueprint.steps}
    for step in blueprint.steps:
        if not step.does:
            found.append(Finding("high", "step.no_text", step.id, "a step says what is done"))
        if not step.serves:
            found.append(Finding("high", "step.no_need", step.id, "it serves no need: why is it here?"))
        for need in step.serves:
            if need not in needs:
                found.append(Finding("high", "step.unknown_need", step.id, f"serves {need}, which does not exist"))
        for before in step.after:
            if before == step.id:
                found.append(Finding("medium", "step.self", step.id, "it waits for itself"))
            elif before not in steps:
                found.append(Finding("high", "step.unknown_step", step.id, f"waits for {before}, which does not exist"))
        if not step.files:
            found.append(Finding("low", "step.no_files", step.id,
                                 "no file named: whether it can run beside another step is unknown"))


def _questions(blueprint: Blueprint, found: list[Finding]) -> None:
    if len(blueprint.questions) > MAX_QUESTIONS:
        found.append(Finding("high", "questions.too_many", blueprint.slug,
                             f"{len(blueprint.questions)} questions: keep the {MAX_QUESTIONS} that change the work, "
                             "take an assumption for the rest"))
    for number, question in enumerate(blueprint.questions, 1):
        if not question.answer:
            found.append(Finding("stop", "question.open", f"Q{number}", f"still open: {question.ask}"))
        if not question.suggested:
            found.append(Finding("low", "question.no_suggestion", f"Q{number}", "no suggested answer to accept"))


def audit(blueprint: Blueprint, charter: Charter | None = None, charter_findings: list[Finding] | None = None,
          trace: TraceIndex | None = None, drifted: dict[str, list[str]] | None = None,
          orphan_count: int = 0, several: bool = False) -> AuditReport:
    started = time.perf_counter()
    found: list[Finding] = list(charter_findings or [])
    view = trace.view(blueprint.slug) if trace is not None else None
    served = {need for step in blueprint.steps for need in step.serves}
    _ids(blueprint, found)
    _needs(blueprint, found, served, view, bool(charter and charter.of("proof_per_need")))
    _steps(blueprint, found)
    _questions(blueprint, found)
    graph = steps_graph.build(blueprint.steps)
    if graph.cycle:
        found.append(Finding("stop", "steps.cycle", "->".join(graph.cycle), "the steps wait for each other in a ring"))
    for a, b, files in steps_graph.shared_files(graph, blueprint.steps):
        found.append(Finding("high", "steps.shared_files", f"{a}+{b}",
                             f"no order between them, both touch {', '.join(files)}: make one wait for the other"))
    for need, reasons in sorted((drifted or {}).items()):
        found.append(Finding("high", "trace.drift", need, "settled, but " + "; ".join(reasons)))
    if orphan_count:
        found.append(Finding("medium", "trace.orphans", blueprint.slug,
                             f"{orphan_count} tags name a need that no blueprint has"))
    if several and trace is not None and trace.unqualified():
        found.append(Finding("low", "trace.unqualified", blueprint.slug,
                             "several blueprints: tag as 'need: <blueprint>/N-01' so a tag has one owner"))
    findings = ordered(found)
    needs = [need.id for need in blueprint.needs]
    coverage = {"needs": len(needs), "with_steps": sum(need in served for need in needs),
                "with_proofs": sum(bool(view and view.proofs.get(need)) for need in needs) if view else None,
                "settled": sum(need in blueprint.settled and need not in (drifted or {}) for need in needs)}
    counts = {severity: sum(item.severity == severity for item in findings) for severity in ("stop", "high", "medium",
                                                                                            "low")}
    return AuditReport(findings, steps_graph.layers(graph), coverage,
                       round((time.perf_counter() - started) * 1000, 3), counts)


__all__ = ["AuditReport", "VAGUE", "audit"]
