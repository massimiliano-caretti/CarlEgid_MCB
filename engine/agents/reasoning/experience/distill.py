"""
Idle-time distillation of subtask experiences by the MAIN model (RSN-9, switch reasoning.idle_distillation, OFF):
while the computer is idle and the GPU free, the main model reads CarlEgid's own verified lab runs (sources.py: never
a chat, never an unseen or held-out task, never the scripted reference agent) and writes candidate RSN-8 entries in a
strict schema. A candidate is never retrieved: only the LAB-2c validation on held-out development tasks
(promotion.py) makes it active. Nothing learned here edits a rule, a setting or a permission: the only write is a
candidate row of subtask_experiences.

  when      may_start(): the lab's idle rules (engine/agents/lab/idle.py decide: the night window and budget shared
            with the lab's idle runs, nobody chatting on the live CarlEgid, no owner's pause of the trials, a machine
            not busy) and gpu_reason(): the main model already loaded or nothing loaded at all, so loading it evicts
            no chat model; scripts/eval/reasoning_distill.py adds the shared GPU lock and stops the run AT ONCE when
            a chat starts (lab idle.supervise)
  what      prompt(): one verified run as structure atoms, the hint it had, the steps that worked and the outcome;
            parse(): the answer's EXPERIENCE lines, each checked by entry.validate with the run's own names forbidden
            (task id, file and symbol names), its structure atoms filled by the code (never by the model)
  how much  at most MAX_PER_RUN candidates per run; a run is distilled once (done keys)

Pure functions with the model passed in (ask): the tests use a fake model; no GPU is needed to test any of it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from engine.agents.reasoning import representation as rep
from engine.agents.reasoning.experience import entry as ex
from engine.agents.reasoning.experience import sources

MAX_PER_RUN = 2
ANSWER_TOKENS = 600
LINE = re.compile(r"^\s*(?:[-*]\s*)?EXPERIENCE\s*:\s*(\{.*\})\s*$", re.IGNORECASE)
NAMES = re.compile(r"\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+\b|\b[a-z]+[A-Z]\w+\b|[\w-]+\.\w{1,4}\b")
Ask = Callable[[str], Awaitable[str]]

# Model-facing (English): the distillation request of one verified run
PROMPT = (
    "You review one subtask that CarlEgid solved and verified. Write at most {limit} lessons that would help on a "
    "DIFFERENT task with the same structure. Each lesson is ONE line: EXPERIENCE: {{\"category\": C, \"intent\": "
    "what the subtask wanted, in general words, \"principle\": why the approach works, \"prerequisite\": when it "
    "applies, \"counterexample\": when it would be wrong, \"requires\": [atoms that must hold], \"excludes\": [atoms "
    "that make it wrong]}}. C: {categories}. Atoms only from: {atoms}. Never write code, a patch, a file name, a "
    "line number, a test name or a detail of this task's tests; never a name from the steps. Texts under 200 "
    "characters. If nothing general was learned, answer NONE.\n\n"
    "Structure: objective {objective}; {structure}\nHint it had: {hint}\nSteps that worked:\n{steps}\n"
    "Outcome: verified by the task's tests in {seconds:g} s.")


def structure_atoms(features: dict) -> tuple[str, list[str]]:
    """(objective, atoms) of a recorded structure (ProblemStructure.features(): "objective=min", "property=x"...)."""
    objective, atoms = "", []
    for key in sorted(features or {}):
        kind, _, value = key.partition("=")
        if kind == "objective":
            objective = value
        elif kind in ex.ATOM_KINDS and value in ex.ATOM_KINDS[kind]:
            atoms.append(f"{kind}:{value}")
    return objective, atoms


def forbidden_terms(record: dict) -> list[str]:
    """The run's own names, never allowed in a lesson: the case id and its task name, the files and symbols of
    its steps."""
    case_id = str(record.get("case_id") or "")
    task = case_id.split("-", 2)[-1] if case_id.count("-") >= 2 else case_id
    found = {case_id, task, task.replace("_", " ")}
    for step in record.get("steps") or []:
        found.update(NAMES.findall(str(step)))
    return sorted(t for t in found if len(t) >= 4)


def prompt(record: dict) -> str | None:
    """The request for one run (None when the run had no checked structure: nothing to align a lesson on)."""
    exposure = record.get("exposure") or {}
    objective, atoms = structure_atoms(exposure.get("features") or {})
    if exposure.get("structure_status") != "valid" or objective not in rep.OBJECTIVES:
        return None
    hint = f"{exposure.get('hint_source')} {exposure.get('chosen')}" if exposure.get("hint_sent") else "none"
    vocabulary = sorted(f"{kind}:{value}" for kind, values in ex.ATOM_KINDS.items() for value in values)
    return PROMPT.format(limit=MAX_PER_RUN, categories="|".join(ex.CATEGORIES), atoms=", ".join(vocabulary),
                         objective=objective, structure=", ".join(atoms) or "no relations or properties",
                         hint=hint, steps="\n".join(f"- {s}" for s in (record.get("steps") or [])[:8]) or "- (none)",
                         seconds=float(record.get("seconds") or 0))


def parse(answer: str, record: dict, model: str) -> tuple[list[ex.Experience], list[str]]:
    """The candidates of an answer and the problems of the lines refused (a line that is not valid is dropped)."""
    exposure = record.get("exposure") or {}
    objective, atoms = structure_atoms(exposure.get("features") or {})
    method = str(exposure.get("chosen") or "").split("@")[0] if exposure.get("hint_source") == "method" else ""
    forbidden = forbidden_terms(record)
    found: list[ex.Experience] = []
    problems: list[str] = []
    for line in str(answer or "").splitlines():
        match = LINE.match(line)
        if not match or len(found) >= MAX_PER_RUN:
            continue
        try:
            data = json.loads(match.group(1))
        except ValueError as exc:
            problems.append(f"invalid JSON ({exc.msg})")
            continue
        if not isinstance(data, dict) or set(data) - {"category", "intent", "principle", "prerequisite",
                                                      "counterexample", "requires", "excludes"}:
            problems.append("unknown fields")
            continue
        entry = ex.Experience(
            category=str(data.get("category") or ""), intent=" ".join(str(data.get("intent") or "").split()),
            principle=" ".join(str(data.get("principle") or "").split()),
            prerequisite=" ".join(str(data.get("prerequisite") or "").split()),
            counterexample=" ".join(str(data.get("counterexample") or "").split()),
            objectives=[objective], atoms=atoms[:ex.MAX_ATOMS],
            requires=[str(a) for a in data.get("requires") or []][:ex.MAX_ATOMS],
            excludes=[str(a) for a in data.get("excludes") or []][:ex.MAX_ATOMS],
            method=method, sources=[sources.source_key(record)], model=model, status=ex.CANDIDATE)
        wrong = ex.validate(entry, forbidden)
        if wrong:
            problems.append("; ".join(wrong))
        else:
            found.append(entry)
    return found, problems


def gpu_reason(loaded: list[Any], model: str) -> str:
    """Why the main model may not run now without evicting a chat model ("" = it may): every loaded model that is
    not an embedding model must be the main model itself (loaded: LoadedModel-like, .name and .is_embedding)."""
    others = sorted({m.name for m in loaded if m.name != model and not getattr(m, "is_embedding", False)})
    return f"would evict {', '.join(others)}" if others else ""


@dataclass
class Report:
    candidates: list[ex.Experience] = field(default_factory=list)
    done: list[str] = field(default_factory=list)                  # source keys distilled (answer read)
    skipped: dict[str, str] = field(default_factory=dict)          # source key -> why it was not asked
    refused: dict[str, list[str]] = field(default_factory=dict)    # source key -> problems of its refused lines
    calls: int = 0


async def distill(records: list[dict], ask: Ask, model: str, done: set[str] | frozenset[str] = frozenset(), *,
                  should_stop: Callable[[], bool] = lambda: False, max_calls: int | None = None,
                  excluded: frozenset[str] | None = None) -> Report:
    """Candidates from the admissible runs not yet distilled, one model call per run; stops before a call when
    should_stop() says so (a chat, the owner's pause) or after max_calls."""
    report = Report()
    for record in records:
        key = sources.source_key(record)
        why = sources.rejection(record, excluded) or ("already distilled" if key in done else "")
        request = None if why else prompt(record)
        if why or request is None:
            report.skipped[key] = why or "no checked structure"
            continue
        if should_stop() or (max_calls is not None and report.calls >= max_calls):
            break
        report.calls += 1
        entries, problems = parse(await ask(request), record, model)
        report.candidates += entries
        report.done.append(key)
        if problems:
            report.refused[key] = problems
    return report
