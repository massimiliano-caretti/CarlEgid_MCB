"""
One replay (SG-4): the same request runs again as a normal chat turn in a NEW chat, and the result is compared.

  1. prepare   a new chat of the same user with the source's model, project, folder and chat settings (its title is
               the original's with "↻ " before it); the request's files copied into it; the ChatTurnRequest built
               from the source's options, with the replay's permission rules (permission_policy.request_rules) and
               self_note off (a replay never takes the one-time notes meant for the person's own turns). Never full
               access, never a turn's tool dialect. The record is written "running".
  2. run       the turn goes through ChatRunner.stream_turn, the path of the web chat (the person can open the new
               chat and watch it: the page reattaches to the running turn and shows its dialogs); each permission
               dialog is decided by the policy (permission_policy.decide) or left to the person, and noted
  3. compare   the new turn's snapshot against the source's (compare.py); the answers judged by the model only when
               code cannot decide and the replay asked for it; a contact sheet of the first video of each side
               (SG-1's visual_sheet, bounded) for the card; the record written "done" (or "failed" with the error);
               a small card (kind "replay_comparison", file-less: never part of the model's context) on the new
               answer opens the comparison

Notes of a record (codes the interface words): earlier_messages (the original turn had a history; the replay starts
from an empty chat), attachments_missing (a file of the request no longer exists), options_unknown (an older turn:
its options were not recorded), project_files_current (the project's files are as they are now, not as they were).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.agents.chat.request import ChatTurnRequest
from engine.agents.replay import permission_policy
from engine.agents.replay.compare import compare, needs_judge
from engine.agents.replay.records import ReplayFiles
from engine.agents.replay.snapshot import snapshot
from engine.agents.replay.turn_source import ReplaySource, find_turn, turn_store
from engine.core import stream_events
from engine.core.ids import new_id, utc_now_iso
from engine.core.service_views import ToolJobs

logger = logging.getLogger(__name__)

RUNNING, DONE, FAILED = "running", "done", "failed"
RECORD_FORMAT = 1
CARD_KIND = "replay_comparison"
TITLE_MARK = "↻ "
SHEET_SIDE = 480                 # pixels of a contact sheet's side in the record
MAX_ERRORS = 5
NOTE_EARLIER, NOTE_ATTACHMENTS, NOTE_OPTIONS, NOTE_PROJECT = ("earlier_messages", "attachments_missing",
                                                              "options_unknown", "project_files_current")
# (model, request, answer before, answer after) -> {"verdict", "reason", "votes"} or None (no verdict)
Judge = Callable[[str | None, str, str, str], Awaitable[dict | None]]


@dataclass
class ReplayOptions:
    policy: str = permission_policy.ASK
    allow_irreversible: bool = False
    judge: bool = True


# --------------------------------------------------------------------------- #
# 1. Prepare
# --------------------------------------------------------------------------- #

def _new_chat(services: ToolJobs, source: ReplaySource, user_id: str | None) -> dict:
    chat = services.conversations.create_conversation(model=source.model, user_id=user_id,
                                                      project_id=source.project_id)
    title = f"{TITLE_MARK}{source.title.removeprefix(TITLE_MARK)}"[:200] if source.title else None
    return services.conversations.update_conversation(chat["id"], title=title, **source.chat) or chat


def _copied_files(services: ToolJobs, source: ReplaySource, conversation_id: str) -> tuple[list[str], bool]:
    """The request's files copied into the new chat: (their ids, some were missing)."""
    ids, missing = [], False
    for item in source.attachments:
        path = Path(str(item.get("path") or ""))
        if not path.is_file():
            missing = True
            continue
        info = services.files.import_file(conversation_id, path, origin="upload", name=item.get("name") or None)
        ids.append(info["id"])
    return ids, missing


def build_request(source: ReplaySource, conversation_id: str, attachment_ids: list[str], *, user_id: str | None,
                  display_name: str | None = None, restricted: bool = False, remote: bool = False) -> ChatTurnRequest:
    """The chat request of a replay (step 1 of the module docstring)."""
    options = {key: value for key, value in source.options.items() if key != "computer_access"}
    return ChatTurnRequest(
        conversation_id=conversation_id, message=source.request, attachment_ids=attachment_ids, model=source.model,
        user_id=user_id, user_display_name=display_name, restricted=restricted, remote=remote,
        computer_access=bool(source.options.get("computer_access", True)) and not restricted,
        permission_rules=permission_policy.request_rules(), self_note=False, cards=list(source.cards), **options)


def prepare(services: ToolJobs, runner: Any, source: ReplaySource, before: dict, options: ReplayOptions, *,
            user_id: str | None, display_name: str | None = None, restricted: bool = False, remote: bool = False,
            case_id: str | None = None) -> tuple[dict, ChatTurnRequest]:
    """The new chat, its request (checked by the runner: ChatAccessError as for a chat request) and the record."""
    chat = _new_chat(services, source, user_id)
    attachment_ids, missing = _copied_files(services, source, chat["id"])
    request = build_request(source, chat["id"], attachment_ids, user_id=user_id, display_name=display_name,
                            restricted=restricted, remote=remote)
    try:
        runner.validate(request)
    except Exception:                                 # refused (a quota, too many answers): no empty chat is left
        services.files.delete_conversation_files(chat["id"])
        services.conversations.delete_conversation(chat["id"])
        raise
    notes = [code for code, present in ((NOTE_EARLIER, source.earlier_messages > 0), (NOTE_ATTACHMENTS, missing),
                                        (NOTE_OPTIONS, not source.recorded_options),
                                        (NOTE_PROJECT, bool(source.chat.get("code_folder") or source.project_id)))
             if present]
    record = {"format": RECORD_FORMAT, "id": new_id(), "user_id": user_id, "status": RUNNING,
              "created_at": utc_now_iso(), "finished_at": None, "conversation_id": chat["id"], "case_id": case_id,
              "source": {"conversation_id": source.conversation_id, "message_id": source.message_id,
                         "request": source.request[:2000], "model": source.model},
              "options": asdict(options), "notes": notes, "permissions": [], "errors": [],
              "before": before, "after": None, "comparison": None, "sheets": {}, "seconds": None}
    ReplayFiles(services.settings.paths.data_dir, user_id).write_run(record)
    return record, request


# --------------------------------------------------------------------------- #
# 2. Run, 3. compare
# --------------------------------------------------------------------------- #

async def _turn(services: ToolJobs, runner: Any, request: ChatTurnRequest, source: ReplaySource,
                options: ReplayOptions, record: dict) -> None:
    """The turn through the chat runner, its dialogs decided by the policy (or left to the person)."""
    allowed, denied = set(source.allowed), set(source.denied)
    async for sse in runner.stream_turn(request):
        try:
            event = stream_events.from_sse(sse)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "permission_request":
            decision = permission_policy.decide(event, options.policy, options.allow_irreversible, allowed, denied)
            record["permissions"].append(decision.note())
            if decision.decision is not None:
                services.permissions.resolve(event["request_id"], decision.decision, by="script")
        elif kind == "error" and len(record["errors"]) < MAX_ERRORS:
            record["errors"].append(str(event.get("text") or "")[:500])


async def _sheets(before: dict, after: dict) -> dict[str, dict]:
    """The contact sheet of the first video of each side (SG-1's), for the card; {} without ffmpeg or videos."""
    from engine.agents.loop.visual_sheet import Sheet, video_sheet

    sheets = {}
    for side, shot in (("before", before), ("after", after)):
        video = next((f for f in shot.get("files") or [] if f.get("kind") == "video" and f.get("exists")), None)
        if video is None:
            continue
        try:
            sheet = await asyncio.wait_for(video_sheet(Path(video["path"]), SHEET_SIDE), timeout=90)
        except Exception as exc:                      # a help for the eye: the comparison stands without it
            logger.info("Replay contact sheet not made: %s", exc)
            continue
        if isinstance(sheet, Sheet):
            sheets[side] = {"image": sheet.image, "frames": sheet.frames, "duration": round(sheet.duration, 2),
                            "file": video.get("name")}
    return sheets


def after_snapshot(services: ToolJobs, conversation_id: str, user_id: str | None) -> dict | None:
    """The snapshot of the replay's turn: the first request of its chat."""
    messages = services.conversations.list_messages(conversation_id)
    first = next((m for m in messages if m["role"] == "user"), None)
    found = find_turn(services, conversation_id, first["id"], user_id, turn_store(services)) if first else None
    return snapshot(found) if found is not None else None


async def finish(services: ToolJobs, runner: Any, record: dict, request: ChatTurnRequest, source: ReplaySource,
                 options: ReplayOptions, judge: Judge | None = None) -> dict:
    """Runs the prepared replay to its end and returns its record ("done", or "failed" with the error). Never raises
    (but a cancellation)."""
    files = ReplayFiles(services.settings.paths.data_dir, record["user_id"])
    started = time.monotonic()
    try:
        await _turn(services, runner, request, source, options, record)
        await asyncio.sleep(0)                        # the runner's end-of-turn callbacks
        after = after_snapshot(services, record["conversation_id"], record["user_id"])
        if after is None:
            raise RuntimeError("the replay's turn left no request in its chat")
        judged = None
        if options.judge and judge is not None and needs_judge(record["before"], after):
            judged = await judge(source.model, source.request, record["before"]["answer"], after["answer"])
        record.update(after=after, comparison=compare(record["before"], after, judged), status=DONE,
                      sheets=await _sheets(record["before"], after))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Replay %s failed: %s", record["id"], exc)
        record.update(status=FAILED, errors=[*record["errors"], str(exc)[:500]][-MAX_ERRORS:])
    record.update(finished_at=utc_now_iso(), seconds=round(time.monotonic() - started, 3))
    files.write_run(record)
    _card(services, record)
    return record


def _card(services: ToolJobs, record: dict) -> None:
    """The comparison's card on the replay's answer (the interface fetches the record itself)."""
    answer_id = (record.get("after") or {}).get("answer_id")
    if not answer_id or record["status"] != DONE:
        return
    comparison = record["comparison"] or {}
    try:
        services.conversations.append_attachment(answer_id, {
            "id": f"replay-{record['id']}", "kind": CARD_KIND, "name": CARD_KIND, "replay_id": record["id"],
            "verdict": comparison.get("verdict"), "cost": comparison.get("cost"),
            "source_conversation_id": record["source"]["conversation_id"]})
    except Exception as exc:
        logger.warning("Replay card not attached: %s", exc)


def start(services: ToolJobs, runner: Any, source: ReplaySource, before: dict, options: ReplayOptions,
          judge: Judge | None = None, **who: Any) -> tuple[dict, asyncio.Task]:
    """prepare() then finish() in the background (the runner keeps the task); the record as it starts, and the task."""
    record, request = prepare(services, runner, source, before, options, **who)
    task = runner._spawn_background(finish(services, runner, record, request, source, options, judge))
    return dict(record), task
