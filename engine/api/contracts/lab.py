"""Answers of the evaluation lab's routes (LAB-1, engine/api/routes/system/eval_lab.py; formats in docs/LAB.md): the
fields the lab's section of the Model Arena page reads. The rest passes through unchanged."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class LabView(Contract):
    """GET /api/lab: the metric over time, the conquered cases, the offers, the last gate, the A/B verdicts and the
    idle runs' switch."""

    metric: dict[str, Any]                 # {headline: latest point + delta | null, series: [points]}
    ledger: list[dict[str, Any]]           # {id, kind: scripted | replay, deterministic, title, model, last, set,
                                           #  hidden (an unseen case: no title)}
    sets: dict[str, int]                   # cases per set: development, regression, unseen (EV-9)
    offers: list[dict[str, Any]]           # better replays offered as new cases {replay_id, title, fixed_failure...}
    gate: Any                              # the last gate report, or null
    gate_running: bool
    ab: list[dict[str, Any]]               # the newest A/B verdicts {id, switch, decision, cost...}
    idle: dict[str, Any]                   # {enabled (false by default), window, max_minutes, last}
    problems: list[dict[str, Any]]         # case files that cannot be used {file, problem}


class LabGateRun(Contract):
    """POST /api/lab/gate: the gate's report (docs/LAB.md)."""

    id: str
    ok: bool
    lost: list[dict[str, Any]]
    needs_live_run: list[dict[str, Any]]
    deterministic: dict[str, Any]


class LabOfferDismissed(Contract):
    dismissed: bool
