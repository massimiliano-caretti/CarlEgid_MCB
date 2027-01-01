"""
What of a blueprint goes into a coding turn's note: only the slice the work needs now, never the whole document.

    to_do(blueprint, states)        the needs still to deliver: open or drifted (a settled need whose wording or files
                                    changed is checked again), never the settled ones
    affected(blueprint, needs)      the steps to (re)do for those needs: the steps serving them and every step after
                                    them in the graph - the re-plan touches only that subgraph
    current_wave(blueprint, steps)  the first layer of those steps whose earlier steps are all outside the set: the
                                    steps that may start now (in parallel when more than one)
    note(...)                       the note: the wave's steps (what, files), their needs with scenarios and measures,
                                    the charter rules that concern those files, the proofs' file, the tag to write,
                                    and the parallel hint (delegate_parallel, each step's files as its own set) when
                                    the wave has several steps; a blocked blueprint gets the reasons instead of work

A light blueprint (no steps) lists its open needs and the proofs. Pure: no I/O, no model.
"""

from __future__ import annotations

from engine.coding.blueprint import graph as steps_graph, listing
from engine.coding.blueprint.charter import Charter
from engine.coding.blueprint.finding import Finding
from engine.coding.blueprint.model import Blueprint, Need, Step

TITLE = "[Blueprint {slug}] {settled}/{total} needs settled ({size})."
BLOCKED = ("Do not edit yet: the blueprint is blocked by {count} problem(s). Settle them first (ask the person when "
           "it is a question):")
WORK = "Work now on:"
TAG = ('Mark the code that delivers a need with a comment "need: {slug}/N-xx" and make its proofs in {proofs} '
       "pass: a need is settled only when its proofs pass, never by saying so.")
PARALLEL = ("These {count} steps have no order between them and touch different files: you may run them with "
            "delegate_parallel, one task per step, each owning only its own files.")
MAX_NEEDS_IN_NOTE = 6


def to_do(blueprint: Blueprint, states: dict[str, str]) -> list[str]:
    return [need.id for need in blueprint.needs if states.get(need.id, "open") != "settled"]


def affected(blueprint: Blueprint, needs: list[str]) -> list[str]:
    wanted = set(needs)
    graph = steps_graph.build(blueprint.steps)
    start = {step.id for step in blueprint.steps if wanted & set(step.serves)}
    after: dict[str, set[str]] = {}
    for step in blueprint.steps:
        for earlier in step.after:
            after.setdefault(earlier, set()).add(step.id)
    found, frontier = set(start), list(start)
    while frontier:                                     # every step downstream of a step to redo
        for later in after.get(frontier.pop(), ()):
            if later not in found:
                found.add(later)
                frontier.append(later)
    order = [step for layer in steps_graph.layers(graph) for step in layer] if not graph.cycle else \
        [step.id for step in blueprint.steps]
    return [step for step in order if step in found]


def current_wave(blueprint: Blueprint, steps: list[str]) -> list[str]:
    chosen = set(steps)
    by_id = {step.id: step for step in blueprint.steps}
    return [step for step in steps if not (set(by_id[step].after) & chosen)] if steps else []


def _need_lines(need: Need) -> list[str]:
    lines = [f"- {need.id} (priority {need.priority}): {need.text}"]
    for case, scenario in enumerate(need.scenarios, 1):
        lines.append(f"  scenario {case}: given {scenario.given or '-'}; when {scenario.when or '-'}; "
                     f"then {scenario.then or '-'}")
    for measure in need.measures:
        lines.append(f"  measure: {measure.what} {measure.target}".rstrip())
    return lines


def _rules_for(charter: Charter | None, files: list[str]) -> list[str]:
    if charter is None:
        return []
    found = []
    for rule in charter.rules:
        where = str(rule.options.get("where") or "")
        if rule.says and (not where or any(listing.matches(path, where) for path in files)):
            found.append(f"- {rule.id}: {rule.says}")
    return found


def note(blueprint: Blueprint, states: dict[str, str], size: str, blocking: list[Finding], proofs_file: str,
         charter: Charter | None = None) -> str:
    total = len(blueprint.needs)
    settled = sum(states.get(need.id) == "settled" for need in blueprint.needs)
    lines = [TITLE.format(slug=blueprint.slug, settled=settled, total=total, size=size)]
    if blocking:
        lines.append(BLOCKED.format(count=len(blocking)))
        lines += [f"- {item.subject}: {item.message}" for item in blocking[:6]]
        return "\n".join(lines)
    needs = to_do(blueprint, states)
    if not needs:
        return ""
    by_id = {step.id: step for step in blueprint.steps}
    wave: list[Step] = [by_id[step] for step in current_wave(blueprint, affected(blueprint, needs))] \
        if blueprint.steps else []
    shown = list(dict.fromkeys(need for step in wave for need in step.serves if need in needs)) or needs
    lines.append(WORK)
    for step in wave:
        lines.append(f"- {step.id}: {step.does}" + (f" (files: {', '.join(step.files)})" if step.files else ""))
    for need_id in shown[:MAX_NEEDS_IN_NOTE]:
        need = blueprint.need(need_id)
        if need is not None:
            lines += _need_lines(need)
    if len(shown) > MAX_NEEDS_IN_NOTE:
        lines.append(f"- ... {len(shown) - MAX_NEEDS_IN_NOTE} more needs after these")
    rules = _rules_for(charter, [path for step in wave for path in step.files])
    if rules:
        lines.append("Project principles for these files:")
        lines += rules
    lines.append(TAG.format(slug=blueprint.slug, proofs=proofs_file))
    if len(wave) > 1:
        lines.append(PARALLEL.format(count=len(wave)))
    return "\n".join(lines)


def parallel_tasks(blueprint: Blueprint, wave: list[str]) -> list[dict]:
    """The wave as delegate_parallel tasks: one per step, its needs' text, its files as the owned set."""
    by_id = {step.id: step for step in blueprint.steps}
    tasks = []
    for step_id in wave:
        step = by_id[step_id]
        texts = [need.text for need in blueprint.needs if need.id in step.serves]
        tasks.append({"task": f"{step.does}. Needs: " + "; ".join(texts), "files": list(step.files),
                      "step": step.id})
    return tasks


__all__ = ["affected", "current_wave", "note", "parallel_tasks", "to_do"]
