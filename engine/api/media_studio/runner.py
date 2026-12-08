"""
One Media studio action (UNS-11): the chat tool called as the account, in the background, its files registered in
the studio chat.

  start(services, access, operation_id, args, file_ids, chat, language) -> Job
      checks what can be checked at once (the action exists for this account, its files belong to the chat, the
      network user's text and job limits) and raises HTTPException with the reason; then runs in a task:
        1. the network user's heavy-job slot (engine/api/network_limits.py), or the speech slot for recognition
        2. the GPU admission of engine/api/compat/gpu_admission.py: a generation first waits for the chat turns in
           progress (then the tool queues on GpuCoordinator.exclusive, unloading the language models as in a chat);
           the cloned voice waits for them too and then holds shared GPU use; recognition on CUDA holds shared
           use; separate_audio takes the GPU itself only when it is free (else the CPU). A person's answer is never
           evicted by the studio
        3. a temporary studio chat's scope (engine/storage/temporary_chat: its writes stay in its folder)
        4. invoke_tool(..., ORIGIN_API): the page's click is the consent, as for the Training page
        5. the produced files registered in the chat; the text without this computer's folders
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from engine.api.media_studio import jobs as studio_jobs
from engine.api.media_studio.operations import GENERATION, OPERATIONS, RECOGNITION, SHARED, Operation, arguments
from engine.api.media_studio.readiness import tool_for
from engine.api.network_limits import DEFAULT_HEAVY_JOBS_PER_USER, check_tts_text, heavy_slot
from engine.core.i18n import localization_fields, msg
from engine.core.ids import new_id
from engine.core.service_views import ConversationStorage, ModelAccess, SettingsView, ToolTurn
from engine.security.auth.access_policy import Access

MAX_TEXT_CHARS = 20_000                 # the result text the page shows (the files hold everything)
SPOKEN = ("text_to_audio", "speak_with_voice")


def tool_context(services: SettingsView, chat: dict, access: Access, language: str, emit: Any) -> Any:
    from engine.tools.framework.base import ToolContext

    return ToolContext(conversation_id=chat["id"], model_name="", services=services, emit=emit,
                       computer_access=access.owner, user_id=access.user_id, restricted=access.restricted,
                       language=language or "", learn=not chat.get("temporary"))


def _paths(services: ConversationStorage, chat: dict, file_ids: dict[str, str], operation: Operation) -> dict[str, str]:
    """The chat's own files the action reads: an id of another chat, or a file gone from disk, is refused."""
    found = {}
    for name in operation.files:
        file_id = str(file_ids.get(name) or "")
        if not file_id:
            continue
        info = services.files.get(file_id)
        if not info or info.get("conversation_id") != chat["id"] or not Path(info["path"]).is_file():
            raise HTTPException(status_code=404, detail=msg("File not found"))
        found[name] = info["path"]
    return found


def _job_limit(services: SettingsView) -> int:
    server = getattr(services.settings, "server", None)
    return int(getattr(server, "network_heavy_jobs_per_user", DEFAULT_HEAVY_JOBS_PER_USER) or 0)


def plain(text: str, paths: list[Path], services: SettingsView) -> str:
    """The tool's text for the page: the produced files by name, this computer's data folder left out."""
    for path in sorted(paths, key=lambda p: len(str(p)), reverse=True):
        text = text.replace(str(path), path.name)
    for folder in (services.settings.paths.data_dir, Path.home()):
        text = text.replace(str(Path(folder)) + "/", "")
    text = text[len("ERROR: "):] if text.startswith("ERROR: ") else text
    return text[:MAX_TEXT_CHARS]


def drafts_of(text: str) -> list[dict] | None:
    """translation_mt's drafts ([{source, draft}...] after its notice), or None."""
    start = text.find("\n[")
    try:
        found = json.loads(text[start + 1:]) if start >= 0 else None
    except ValueError:
        return None
    return [item for item in found if isinstance(item, dict)] if isinstance(found, list) else None


@contextlib.asynccontextmanager
async def _admitted(services: ModelAccess, access: Access, operation: Operation, waiting: Any):
    from engine.api.compat import gpu_admission

    slot = gpu_admission.speech_slot(services, access, True) if operation.gpu == RECOGNITION else \
        heavy_slot(services.settings, access)
    async with slot:
        if operation.gpu in (GENERATION, SHARED):
            if getattr(getattr(services, "residency", None), "turn_active", False):
                waiting()
            await gpu_admission.wait_for_chat_turns(services)
        if operation.gpu == SHARED:
            async with services.ollama.gpu.shared():
                yield
        else:
            yield


def start(services: ToolTurn, access: Access, operation_id: str, args: dict, file_ids: dict, chat: dict,
          language: str = "") -> studio_jobs.Job:
    operation = OPERATIONS.get(operation_id)
    if operation is None:
        raise HTTPException(status_code=404, detail=msg("Unknown action"))
    registry, key = studio_jobs.registry(), studio_jobs.owner_key(access.user_id)
    job = studio_jobs.Job(new_id(), operation.id, operation.tab, chat["id"], temporary=bool(chat.get("temporary")))

    async def emit(event: Any) -> None:
        if getattr(event, "type", "") == "status":
            data = dict(getattr(event, "data", {}) or {})
            registry.status(key, job, str(data.pop("text", "")), data)

    context = tool_context(services, chat, access, language, emit)
    tool = tool_for(services, operation, context)
    if tool is None:
        raise HTTPException(status_code=409, detail=msg("This action is not available here"))
    paths = _paths(services, chat, file_ids or {}, operation)
    try:
        called = arguments(operation, args or {}, paths)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if operation.tool in SPOKEN:
        check_tts_text(services.settings, access, str(called.get("text") or ""))
    limit = _job_limit(services)
    if access.restricted and limit > 0 and registry.running(key) >= limit:
        raise HTTPException(status_code=429, headers={"Retry-After": "5"}, detail=msg(
            "Another request of yours of this kind is still running: try again when it has finished"))

    async def work(job: studio_jobs.Job) -> None:
        from engine.agents.loop.invoke import ORIGIN_API, invoke_tool
        from engine.storage import temporary_chat

        waiting = msg("Waiting for the chat to finish its answer")
        try:
            async with _admitted(services, access, operation, lambda: registry.status(
                    key, job, waiting, localization_fields(waiting))):
                registry.update(key, job, state=studio_jobs.RUNNING)
                with temporary_chat.turn(temporary_chat.layout_of(chat["id"])):
                    result = await invoke_tool(services, context, tool.name, called, ORIGIN_API, tool=tool)
                    produced = [Path(p) for p in result.files or [] if Path(p).is_file()]
                    files = [services.files.register(chat["id"], path, origin="generated") for path in produced]
        except HTTPException as refused:             # a limit or the GPU wait: its reason is the job's error
            registry.update(key, job, error=str(refused.detail), state=studio_jobs.FAILED)
            return
        text = plain(str(result.output or ""), produced, services)
        public = [{k: info.get(k) for k in ("id", "name", "mime", "kind", "url", "created_at")} for info in files]
        drafts = drafts_of(str(result.output or "")) if operation.id == "translate_text" and result.ok else None
        registry.update(key, job, text=text if result.ok else "", files=public, drafts=drafts,
                        error="" if result.ok else text, state=studio_jobs.DONE if result.ok else studio_jobs.FAILED)

    return registry.start(key, job, work)
