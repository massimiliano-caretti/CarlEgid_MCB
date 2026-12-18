"""
Propose -> A/B -> keep only if better (LAB-1). A candidate change lives behind a switch (a settings key); the same
cases run with it OFF and ON, on the same model with the same seeds, and each case's two results are compared with
SG-4's compare (OFF is "before", ON is "after"; the answer by the Arena judge only where code cannot decide and a
judge is given). The verdict:

  reject        some case is worse on ANY quality dimension (quality is never traded)
  inconclusive  nothing worse, but a case did not run on one arm (an error, a missing tool)
  keep          nothing worse and at least one case better
  no_gain       every case the same: the change brings nothing measurable (not kept)

Cost (first token, total time, tokens) is reported apart and never changes the decision. Tooling only: nothing here
changes code or settings by itself; the verdict file (<data>/lab/<user>/ab/<id>.json) is for the person who decides.
"""

from __future__ import annotations

import json
from dataclasses import is_dataclass
from typing import Any, Awaitable, Callable

from engine.agents.lab import gate
from engine.agents.lab import scripted as sc
from engine.agents.replay.compare import BETTER, COST, QUALITY, WORSE, compare, needs_judge, overall
from engine.agents.replay.permission_policy import SAME_AS_ORIGINAL
from engine.agents.replay.replay_run import FAILED, ReplayOptions, finish, prepare
from engine.agents.replay.turn_source import ReplaySource
from engine.core.ids import new_id, utc_now_iso
from engine.core.service_views import ToolJobs

VERDICT_FORMAT = 1
KEEP, REJECT, NO_GAIN, INCONCLUSIVE = "keep", "reject", "no_gain", "inconclusive"
DEFAULT_SEED = 42
Judge = Callable[[str | None, str, str, str], Awaitable[dict | None]]


# --------------------------------------------------------------------------- #
# The switch
# --------------------------------------------------------------------------- #

def parse_value(text: str) -> Any:
    """A switch value as typed on the command line: JSON when it parses (true, 3, "x", [..]), else the text."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def set_dotted(target: Any, key: str, value: Any) -> None:
    """Sets "section.name" (any depth) in a raw configuration dict or in the typed settings; KeyError when the key
    does not exist there (a switch is an existing setting, never a new one)."""
    *path, last = key.split(".")
    for part in path:
        target = target[part] if isinstance(target, dict) else getattr(target, part)
    if isinstance(target, dict):
        if last not in target:
            raise KeyError(key)
        target[last] = value
    elif is_dataclass(target) and hasattr(target, last):
        setattr(target, last, value)
    else:
        raise KeyError(key)


# --------------------------------------------------------------------------- #
# One arm: every case once
# --------------------------------------------------------------------------- #

def seeded(case: dict[str, Any], seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """The case's source with a fixed seed (its own when it has one): both arms sample the same way."""
    source = dict(case.get("source") or {})
    source["options"] = {"seed": seed, **(source.get("options") or {})}
    return source


async def run_arm(services: ToolJobs, runner: Any, cases: list[dict], user_id: str | None = None,
                  seed: int = DEFAULT_SEED) -> dict[str, dict[str, Any]]:
    """{case id: {"status", "after", "seconds", "errors", "request", "model"}} of every case run once on this engine
    (scripted cases on the scripted model, pinned SG-4 cases on their model, seeded, the original's permissions)."""
    out = {}
    for case in cases:
        if case.get("kind") == sc.KIND_SCRIPTED:
            if gate.missing_tools(services, case):
                out[case["id"]] = {"status": FAILED, "errors": ["tool missing"], "after": None, "seconds": 0}
                continue
            record, _ = await gate.run_scripted(services, runner, case, case.get("baseline") or {}, user_id)
        else:
            source = ReplaySource.from_dict(seeded(case, seed))
            options = ReplayOptions(policy=SAME_AS_ORIGINAL, allow_irreversible=False, judge=False)
            try:
                record, request = prepare(services, runner, source, case.get("baseline") or {}, options,
                                          user_id=user_id, case_id=case["id"])
            except Exception as exc:                  # a case that cannot start: this arm has no result for it
                out[case["id"]] = {"status": FAILED, "errors": [str(exc)[:300]], "after": None, "seconds": 0}
                continue
            record = await finish(services, runner, record, request, source, options, None)
        out[case["id"]] = {"status": record.get("status"), "after": record.get("after"), "seconds": record.get("seconds"),
                           "errors": record.get("errors") or [], "request": (case.get("source") or {}).get("request"),
                           "model": (case.get("source") or {}).get("model")}
    return out


# --------------------------------------------------------------------------- #
# The comparison and the verdict
# --------------------------------------------------------------------------- #

async def compare_arms(off: dict[str, dict], on: dict[str, dict], judge: Judge | None = None) -> list[dict[str, Any]]:
    """One row per case: its quality and cost verdicts ON against OFF, the dimensions worse and better."""
    rows = []
    for case_id, first in off.items():
        second = on.get(case_id) or {"status": FAILED, "after": None, "errors": ["not run"]}
        row = {"case_id": case_id, "seconds_off": first.get("seconds"), "seconds_on": second.get("seconds")}
        if first.get("after") is None or second.get("after") is None:
            rows.append({**row, "verdict": None, "cost": None, "worse": [], "better": [],
                         "error": "; ".join([*(first.get("errors") or []), *(second.get("errors") or [])])[:300]})
            continue
        judged = None
        if judge is not None and needs_judge(first["after"], second["after"]):
            judged = await judge(first.get("model"), first.get("request") or "", first["after"]["answer"],
                                 second["after"]["answer"])
        result = compare(first["after"], second["after"], judged)
        dims = result["dimensions"]
        rows.append({**row, "verdict": result["verdict"], "cost": result["cost"], "error": "",
                     "worse": [d["dimension"] for d in dims if d["dimension"] in QUALITY and d["verdict"] == WORSE],
                     "better": [d["dimension"] for d in dims if d["dimension"] in QUALITY and d["verdict"] == BETTER],
                     "cost_dimensions": {d["dimension"]: d["verdict"] for d in dims if d["dimension"] in COST}})
    return rows


def decide(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The decision of an A/B (module docstring) with the cases behind it and the cost apart."""
    worse = [r["case_id"] for r in rows if r.get("worse")]
    better = [r["case_id"] for r in rows if r.get("better") and not r.get("worse")]
    missing = [r["case_id"] for r in rows if r.get("verdict") is None]
    decision = REJECT if worse else INCONCLUSIVE if missing else KEEP if better else NO_GAIN
    costs = [{"dimension": "cost", "verdict": r["cost"]} for r in rows if r.get("cost")]
    seconds = {arm: round(sum(float(r.get(f"seconds_{arm}") or 0) for r in rows), 2) for arm in ("off", "on")}
    return {"decision": decision, "worse_cases": worse, "better_cases": better, "not_run": missing,
            "cost": {"verdict": overall(costs, ("cost",)) if costs else None, **{f"seconds_{k}": v for k, v in seconds.items()}}}


def verdict_record(switch: str, off_value: Any, on_value: Any, rows: list[dict], *, started_at: str, seed: int,
                   live: bool, model: str | None = None) -> dict[str, Any]:
    """The verdict file's content (docs/LAB.md)."""
    return {"format": VERDICT_FORMAT, "id": new_id(), "switch": switch, "off": off_value, "on": on_value,
            "live": live, "model": model, "seed": seed, "started_at": started_at, "finished_at": utc_now_iso(),
            **decide(rows), "cases": rows}
