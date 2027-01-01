"""
The ledger of conquered capabilities (LAB-1): every case that must keep passing, with where it comes from and whether
the gate can run it alone.

  scripted   deterministic (scripted.py): the repository's eval/lab/cases and the user's <data>/lab/<user>/cases;
             the release gate runs them
  replay     the SG-4 cases the user pinned (data/replay/<user>/cases.jsonl): model-dependent, "needs a live run"
             (the suite, an idle run or an A/B with the model)

SETS (EV-9, case_sets.py): every case is development, regression (the default) or unseen; an unseen case is listed with
its id, set and last result only, never its content.

OFFERS: a replay whose quality verdict is "better" (a failure fixed, or simply a better answer) is offered to become a
permanent case; it becomes one only by the user's click (pin_offer: the replay's own turn pinned with SG-4's pin, so
the improved result is the new baseline), never silently. A dismissed offer is not offered again.
"""

from __future__ import annotations

from typing import Any

from engine.agents.lab import case_sets
from engine.agents.lab.lab_files import LabFiles
from engine.agents.replay import suite
from engine.agents.replay.compare import BETTER
from engine.agents.replay.records import ReplayFiles, read_json
from engine.agents.replay.replay_run import DONE
from engine.core.service_views import ToolJobs

MAX_OFFER_RECORDS = 60                 # the newest replay records looked at for offers


def entries(scripted: list[dict[str, Any]], replay_files: ReplayFiles, last_gate: dict | None) -> list[dict]:
    """Every conquered case as the lab lists it: {id, kind, origin, title, deterministic, expect, model, last, set}
    (an unseen case without its title: "hidden")."""
    gate_rows = {r["case_id"]: r for r in (last_gate or {}).get("per_case") or [] if r.get("case_id")}
    rows = []
    for case in scripted:
        last = gate_rows.get(case["id"]) or {}
        rows.append(case_sets.redacted({
            "id": case["id"], "kind": "scripted", "origin": case.get("origin") or "", "deterministic": True,
            "title": case.get("title") or case["id"], "expect": case.get("expect") or "not_worse",
            "model": None, "baseline": bool(case.get("baseline")),
            "last": {"passed": last.get("passed"), "skipped": last.get("skipped") or "",
                     "at": (last_gate or {}).get("started_at")} if last else None}, case_sets.set_of(case)))
    latest = suite.last_results(replay_files)
    for case in suite.cases(replay_files):
        view, last = suite.case_view(case), latest.get(case["id"])
        rows.append({"id": view["id"], "kind": "replay", "origin": "yours", "deterministic": False,
                     "title": view["title"], "expect": view["expect"], "model": view["model"], "baseline": True,
                     "set": view["set"], **({"hidden": True} if view.get("hidden") else {}),
                     "last": {"passed": last.get("passed"), "verified": last.get("verified"),
                              "at": last.get("started_at")} if last else None})
    return rows


# --------------------------------------------------------------------------- #
# Offers: a better replay becomes a case by the user's click
# --------------------------------------------------------------------------- #

def _pinned_turns(replay_files: ReplayFiles) -> set[str]:
    return {str((c.get("source") or {}).get("message_id")) for c in suite.cases(replay_files)}


def _problems(snapshot: dict) -> int:
    return sum(int(v or 0) for v in (snapshot.get("problems") or {}).values())


def offer_of(record: dict[str, Any]) -> dict[str, Any] | None:
    """The offer a replay record makes (None: not better, not finished, or no turn to pin)."""
    after, before = record.get("after") or {}, record.get("before") or {}
    if record.get("status") != DONE or (record.get("comparison") or {}).get("verdict") != BETTER:
        return None
    if not after.get("message_id"):
        return None
    fixed = before.get("status") != "finished" or _problems(before) > _problems(after)
    return {"replay_id": record["id"], "conversation_id": record.get("conversation_id"),
            "message_id": after["message_id"], "title": str((record.get("source") or {}).get("request") or "")[:120],
            "model": (record.get("source") or {}).get("model"), "at": record.get("finished_at"),
            "fixed_failure": fixed,
            "better": [d["dimension"] for d in (record.get("comparison") or {}).get("dimensions") or []
                       if d.get("verdict") == BETTER]}


def offers(replay_files: ReplayFiles, lab_files: LabFiles) -> list[dict[str, Any]]:
    """The replays offered as new conquered cases, newest first (module docstring)."""
    try:
        paths = sorted(replay_files.runs_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    pinned, dismissed = _pinned_turns(replay_files), set(lab_files.dismissed())
    found = []
    for path in paths[:MAX_OFFER_RECORDS]:
        record = read_json(path)
        if not record or record.get("user_id") != replay_files.user_id or record.get("id") in dismissed:
            continue
        offer = offer_of(record)
        if offer and offer["message_id"] not in pinned:
            found.append(offer)
    return found


def pin_offer(services: ToolJobs, replay_files: ReplayFiles, replay_id: str, expect: str = "not_worse",
              case_set: str = case_sets.DEFAULT) -> dict | None:
    """The offer's replay turn pinned as a case of a set (its improved result is the baseline); None: no such offer."""
    record = replay_files.read_run(replay_id)
    offer = offer_of(record) if record else None
    if offer is None:
        return None
    note = f"conquered: better than the original turn (replay {replay_id})"
    return suite.pin(services, offer["conversation_id"], offer["message_id"], replay_files.user_id, expect, note,
                     case_set)
