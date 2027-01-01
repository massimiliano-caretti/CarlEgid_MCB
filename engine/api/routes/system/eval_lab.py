"""
The evaluation lab (LAB-1, engine/agents/lab/, docs/LAB.md), owner only: the lab's section of the Model Arena page.

  GET    /api/lab                          verified correct solutions per hour over time, the conquered cases, the
                                           offers (better replays), the last release gate, the A/B verdicts and the
                                           idle runs' switch (shown, never turned on here)
  POST   /api/lab/gate                     the release gate run now: scripts/ci/check_lab_gate.py in a CHILD process
                                           (an isolated engine with the scripted model: the live engine's memory,
                                           models and data are untouched), its report saved and returned
  POST   /api/lab/offers/{replay}/pin      the offered replay's turn pinned as a conquered case (the user's click);
                                           body {expect, set}; answers the cases as GET /api/replay/cases does
  DELETE /api/lab/offers/{replay}          the offer dismissed (not offered again)

Nothing here runs by itself: an ordinary turn never imports the lab. An unseen case (EV-9, case_sets.py) is listed by
its id, set and results only: its content never reaches these answers.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import TYPE_CHECKING, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.lab import LabGateRun, LabOfferDismissed, LabView
from engine.api.contracts.replay import ReplayCases
from engine.api.dependencies import get_access, get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import SettingsView, ToolJobs
from engine.core.settings.config_files import PROJECT_ROOT
from engine.security.auth.access_policy import Access

if TYPE_CHECKING:
    from engine.agents.lab.lab_files import LabFiles
    from engine.agents.replay.records import ReplayFiles

# The lab and replay packages load at the first lab request, not at start-up (tests/tooling/test_profile_budget.py).

router = APIRouter(prefix="/api/lab", tags=["evaluation lab"], dependencies=[Depends(require_owner)])

GATE_SCRIPT = PROJECT_ROOT / "scripts" / "ci" / "check_lab_gate.py"
GATE_TIMEOUT_S = 900
AB_FIELDS = ("id", "switch", "off", "on", "live", "decision", "worse_cases", "better_cases", "not_run", "cost",
             "finished_at", "unseen_lost", "problems", "sets")
_gate_running: set[str] = set()          # the users whose gate runs now


class PinOfferBody(BaseModel):
    expect: Literal["not_worse", "same", "better"] = "not_worse"
    set: Literal["development", "regression", "unseen"] = "regression"    # case_sets.SETS (EV-9)


def _files(services: SettingsView, access: Access) -> tuple[ReplayFiles, LabFiles]:
    from engine.agents.lab.lab_files import LabFiles
    from engine.agents.replay.records import ReplayFiles
    data_dir = services.settings.paths.data_dir
    return ReplayFiles(data_dir, access.user_id), LabFiles(data_dir, access.user_id)


# --------------------------------------------------------------------------- #
# The overview
# --------------------------------------------------------------------------- #

def overview(services: SettingsView, access: Access) -> dict:
    from engine.agents.lab import case_sets, ledger, metric
    from engine.agents.lab import scripted as sc
    from engine.agents.replay import suite
    from engine.agents.replay.records import read_lines
    replay_files, lab_files = _files(services, access)
    cases, broken = sc.load([(sc.REPOSITORY_CASES, "repository"), (lab_files.cases_dir, "yours")])
    pinned = suite.cases(replay_files)
    points = metric.series(read_lines(replay_files.results_file),
                           {c["id"]: (c.get("source") or {}).get("model") for c in pinned})
    last_gate = lab_files.last_gate()
    lab = services.settings.lab
    idle_runs = lab_files.idle_runs()
    return {"metric": {"headline": metric.headline(points), "series": points},
            "ledger": ledger.entries(cases, replay_files, last_gate), "sets": case_sets.counts([*cases, *pinned]),
            "offers": ledger.offers(replay_files, lab_files),
            "gate": last_gate, "gate_running": _key(access) in _gate_running,
            "ab": [{k: v.get(k) for k in AB_FIELDS} for v in lab_files.verdicts()],
            "idle": {"enabled": bool(lab.idle_runs), "window": lab.idle_window, "max_minutes": lab.idle_max_minutes,
                     "last": idle_runs[-1] if idle_runs else None},
            "problems": broken}


def _key(access: Access) -> str:
    return access.user_id or "guest"


@router.get("", **typed(LabView))
async def view(access: Access = Depends(get_access), services: SettingsView = Depends(get_services)):
    return await asyncio.to_thread(overview, services, access)


# --------------------------------------------------------------------------- #
# The release gate, in a child process
# --------------------------------------------------------------------------- #

@router.post("/gate", **typed(LabGateRun))
async def run_gate(access: Access = Depends(get_access), services: SettingsView = Depends(get_services)):
    key = _key(access)
    if key in _gate_running:
        raise HTTPException(status_code=409, detail=msg("The release gate is already running"))
    _gate_running.add(key)
    command = [sys.executable, str(GATE_SCRIPT), "--json", "--save", "--data-dir", str(services.settings.paths.data_dir)]
    command += ["--user", access.user_id] if access.user_id else []
    try:
        from engine.core.platform import spawn            # the child spawned off the event loop (PERF1)
        process = await spawn.start(*command, cwd=str(PROJECT_ROOT), stdout=asyncio.subprocess.PIPE,
                                    stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(process.communicate(), timeout=GATE_TIMEOUT_S)
        except asyncio.TimeoutError:
            process.kill()
            raise HTTPException(status_code=504, detail=msg("The release gate did not finish in time")) from None
    finally:
        _gate_running.discard(key)
    lines = out.decode("utf-8", "replace").strip().splitlines()
    try:
        return json.loads(lines[-1])
    except (IndexError, ValueError):
        detail = err.decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
        raise HTTPException(status_code=500, detail=msg("The release gate could not run: {error}",
                                                         error=detail[0][:300])) from None


# --------------------------------------------------------------------------- #
# Offers: a better replay becomes a conquered case by the user's click
# --------------------------------------------------------------------------- #

@router.post("/offers/{replay_id}/pin", **typed(ReplayCases))
async def pin_offer(replay_id: str, body: PinOfferBody, access: Access = Depends(get_access),
                    services: ToolJobs = Depends(get_services)):
    from engine.agents.lab import ledger
    from engine.agents.replay import suite
    replay_files, _ = _files(services, access)
    if ledger.pin_offer(services, replay_files, replay_id, body.expect, body.set) is None:
        raise HTTPException(status_code=404, detail=msg("Run not found"))
    latest = suite.last_results(replay_files)
    return {"cases": [suite.case_view(c) for c in suite.cases(replay_files)],
            "last": {case_id: {k: r.get(k) for k in ("passed", "verified", "regression", "verdict", "seconds")}
                     for case_id, r in latest.items()}}


@router.delete("/offers/{replay_id}", **typed(LabOfferDismissed))
async def dismiss_offer(replay_id: str, access: Access = Depends(get_access),
                        services: SettingsView = Depends(get_services)):
    replay_files, lab_files = _files(services, access)
    if replay_files.read_run(replay_id) is None:
        raise HTTPException(status_code=404, detail=msg("Run not found"))
    lab_files.dismiss(replay_id)
    return {"dismissed": True}
