"""
Redo the same request and compare (SG-4), and the personal regression suite built on it (docs/REPLAY.md):

  POST   /api/chat/{chat}/turns/{message}/replay   the turn holding the message runs again in a new chat (same model,
                                                   options, files) and is compared with the original; body {policy:
                                                   ask | same_as_original, allow_irreversible, judge, wait}. wait=false:
                                                   the record as it starts (the page opens the new chat and follows the
                                                   turn); wait=true: the finished record (scripts)
  GET    /api/replay/runs/{replay}                 a replay's record: running, or done with its comparison
  POST   /api/chat/{chat}/turns/{message}/pin      the turn pinned as a conquered case; body {expect, note, set}
  GET    /api/replay/cases                         the user's cases and the latest result of each
  DELETE /api/replay/cases/{case}                  a case unpinned
  POST   /api/replay/suite                         every case replayed and compared with its baseline; body {policy
                                                   (default same_as_original), allow_irreversible, judge, wait}
  GET    /api/replay/suite/{run}                   a suite run's progress, then its report

Only the user's own chats and records (another user's chat answers 404, as everywhere). Nothing runs unless asked.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.agents.chat.runner import ChatAccessError, ChatRunner
from engine.api.contracts import typed
from engine.api.contracts.replay import ReplayCaseRemoved, ReplayCases, ReplayRun, ReplaySuiteRun
from engine.api.dependencies import get_access, get_chat_runner, get_services, owned_conversation
from engine.core.i18n import msg
from engine.core.service_views import ToolJobs
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api", tags=["replay"])

# The replay package (9 modules) and the judge load at the first replay, not at start-up: most sessions never use them.


class ReplayBody(BaseModel):
    policy: Literal["ask", "same_as_original"] = "ask"              # permission_policy.ASK
    allow_irreversible: bool = False      # sending, purchases, deletions, installs: refused unless this is true
    judge: bool = True                    # the model judges the answers where code cannot decide
    wait: bool = False                    # answer when the replay has finished (scripts)


class SuiteBody(ReplayBody):
    policy: Literal["ask", "same_as_original"] = "same_as_original"  # permission_policy.SAME_AS_ORIGINAL


class PinBody(BaseModel):
    expect: Literal["not_worse", "same", "better"] = "not_worse"
    note: str = Field(default="", max_length=500)
    set: Literal["development", "regression", "unseen"] = "regression"    # the lab's sets (EV-9, case_sets.py)


def _options(body: ReplayBody):
    from engine.agents.replay import replay_run
    return replay_run.ReplayOptions(policy=body.policy, allow_irreversible=body.allow_irreversible, judge=body.judge)


def _who(access: Access) -> dict:
    return {"display_name": access.user["display_name"] if access.user else None, "restricted": access.restricted,
            "remote": not access.local}


# --------------------------------------------------------------------------- #
# One replay
# --------------------------------------------------------------------------- #

@router.post("/chat/{conversation_id}/turns/{message_id}/replay", **typed(ReplayRun))
async def replay_turn(conversation_id: str, message_id: str, body: ReplayBody, access: Access = Depends(get_access),
                      runner: ChatRunner = Depends(get_chat_runner), services: ToolJobs = Depends(get_services)):
    from engine.agents.replay import replay_run
    from engine.agents.replay.snapshot import snapshot
    from engine.agents.replay.turn_source import find_turn, source_of, turn_store
    from engine.api.replay_judge import make_judge
    owned_conversation(services, conversation_id, access.user_id)
    found = find_turn(services, conversation_id, message_id, access.user_id, turn_store(services))
    if found is None:
        raise HTTPException(status_code=404, detail=msg("Run not found"))
    latest = services.conversations.list_messages(conversation_id)[-1]["id"]
    if runner.is_busy(conversation_id) and found.messages[-1]["id"] == latest:
        raise HTTPException(status_code=409, detail=msg("CarlEgid is already answering in this chat"))
    try:
        record, task = replay_run.start(services, runner, source_of(found), snapshot(found), _options(body),
                                        make_judge(services), user_id=access.user_id, **_who(access))
    except ChatAccessError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message, headers=exc.headers) from exc
    return await task if body.wait else record


@router.get("/replay/runs/{replay_id}", **typed(ReplayRun))
async def replay_record(replay_id: str, access: Access = Depends(get_access), services: ToolJobs = Depends(get_services)):
    from engine.agents.replay.records import ReplayFiles
    record = ReplayFiles(services.settings.paths.data_dir, access.user_id).read_run(replay_id)
    if record is None:
        raise HTTPException(status_code=404, detail=msg("Run not found"))
    return record


# --------------------------------------------------------------------------- #
# The regression suite
# --------------------------------------------------------------------------- #

def _cases(services: ToolJobs, access: Access) -> dict:
    from engine.agents.replay import suite
    from engine.agents.replay.records import ReplayFiles
    files = ReplayFiles(services.settings.paths.data_dir, access.user_id)
    latest = suite.last_results(files)
    return {"cases": [suite.case_view(case) for case in suite.cases(files)],
            "last": {case_id: {key: result.get(key) for key in ("passed", "verified", "regression", "verdict", "cost",
                                                                "seconds", "replay_id", "started_at")}
                     for case_id, result in latest.items()}}


@router.post("/chat/{conversation_id}/turns/{message_id}/pin", **typed(ReplayCases))
async def pin_turn(conversation_id: str, message_id: str, body: PinBody, access: Access = Depends(get_access),
                   services: ToolJobs = Depends(get_services)):
    from engine.agents.replay import suite
    owned_conversation(services, conversation_id, access.user_id)
    if suite.pin(services, conversation_id, message_id, access.user_id, body.expect, body.note, body.set) is None:
        raise HTTPException(status_code=404, detail=msg("Run not found"))
    return _cases(services, access)


@router.get("/replay/cases", **typed(ReplayCases))
async def list_cases(access: Access = Depends(get_access), services: ToolJobs = Depends(get_services)):
    return _cases(services, access)


@router.delete("/replay/cases/{case_id}", **typed(ReplayCaseRemoved))
async def unpin_case(case_id: str, access: Access = Depends(get_access), services: ToolJobs = Depends(get_services)):
    from engine.agents.replay import suite
    from engine.agents.replay.records import ReplayFiles
    return {"removed": suite.unpin(ReplayFiles(services.settings.paths.data_dir, access.user_id), case_id)}


@router.post("/replay/suite", **typed(ReplaySuiteRun))
async def run_suite(body: SuiteBody, access: Access = Depends(get_access), runner: ChatRunner = Depends(get_chat_runner),
                    services: ToolJobs = Depends(get_services)):
    from engine.agents.replay import suite
    from engine.api.replay_judge import make_judge
    options = _options(body)
    state = suite.begin(services, access.user_id, options)
    if state is None:
        raise HTTPException(status_code=409, detail=msg("A run of your regression suite is already in progress"))
    task = runner._spawn_background(suite.run(services, runner, state, options, make_judge(services), **_who(access)))
    return await task if body.wait else dict(state)


@router.get("/replay/suite/{run_id}", **typed(ReplaySuiteRun))
async def suite_run(run_id: str, access: Access = Depends(get_access), services: ToolJobs = Depends(get_services)):
    from engine.agents.replay.records import ReplayFiles
    state = ReplayFiles(services.settings.paths.data_dir, access.user_id).read_suite(run_id)
    if state is None:
        raise HTTPException(status_code=404, detail=msg("Run not found"))
    return state
