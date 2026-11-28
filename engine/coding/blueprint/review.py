"""
One call that reads everything a blueprint's audit needs from the project: the charter and its checks, the trace,
the drift of settled needs, the orphan tags. The project's file list is read once and shared by all of them.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from engine.coding.blueprint import audit as auditing, charter as charters, listing, store, trace as tracing
from engine.coding.blueprint.audit import AuditReport
from engine.coding.blueprint.model import Blueprint


@dataclass
class Review:
    blueprint: Blueprint
    report: AuditReport
    trace: tracing.TraceIndex
    drifted: dict[str, list[str]]
    states: dict[str, str]                 # need -> "settled" | "drifted" | "open"
    millis: dict[str, float]

    def to_dict(self) -> dict:
        return {"blueprint": self.blueprint.slug, **self.report.to_dict(), "states": self.states,
                "millis": self.millis}


def states_of(blueprint: Blueprint, drifted: dict[str, list[str]]) -> dict[str, str]:
    return {need.id: ("drifted" if need.id in drifted else "settled" if need.id in blueprint.settled else "open")
            for need in blueprint.needs}


def review(project: Path | str, slug: str, run_commands: bool = False, use_cache: bool = True) -> Review:
    root = Path(project)
    clock = time.perf_counter()
    millis: dict[str, float] = {}

    def lap(name: str) -> None:
        nonlocal clock
        now = time.perf_counter()
        millis[name] = round((now - clock) * 1000, 2)
        clock = now

    blueprint = store.load(root, slug)
    others = [store.load(root, name) for name in store.slugs(root) if name != slug]
    files = listing.source_files(root)
    lap("list")
    charter, problems = charters.load(root)
    problems += charters.check(root, charter, files, run_commands)
    lap("charter")
    trace = tracing.index(root, files, use_cache)
    view = trace.view(slug)
    drifted = tracing.drift(root, blueprint, view)
    orphans = tracing.orphans(trace, [blueprint, *others])
    lap("trace")
    report = auditing.audit(blueprint, charter, problems, trace, drifted, len(orphans), several=bool(others))
    lap("audit")
    return Review(blueprint, report, trace, drifted, states_of(blueprint, drifted), millis)


__all__ = ["Review", "review", "states_of"]
