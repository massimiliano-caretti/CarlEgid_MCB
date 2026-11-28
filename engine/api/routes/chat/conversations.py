"""
Conversation routes: history, creation, renaming, archiving,
deletion and export. Each user sees only their own chats
(the guest sees the ones without an owner).

Also, per chat (its owner only):
  PUT  /order                     the pinned chats in the order the user dragged them to (UNS-19, chat_order.py)
  GET  /{id}/attached             what deleting the chat asks about: its isolated worktree, its recordings
  DELETE /{id}?worktree=&recordings=   the deletion; with a worktree or recordings only with an answer for each
                                       (engine/api/chat_deletion.py), else 409 with what is attached
  DELETE /{id}/messages/{message_id}   one message (a user message, or a whole answer turn with its versions), not what follows
  GET  /{id}/context              context use of the last request broken down by part (engine/agents/chat/context_usage.py)
  POST /{id}/fork                 a new chat continuing from a message (copy of the history up to there, same settings)
  GET  /{id}/mentions, POST /{id}/mentions/resolve   the @file / @folder mentions (engine/api/routes/chat/mentions.py)
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from engine.agents.chat import interlocutors as spaces
from engine.agents.chat.runner import ChatRunner
from engine.api.errors import error_body
from engine.api.dependencies import (
    current_user_id, get_access, get_chat_runner, get_services, owned_conversation, readable_conversation,
)
from engine.security.auth.access_policy import Access
from engine.coding.workspace.project import validate_code_folder
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.llm.context.context_builder import estimate_tokens
from engine.agents.chat.context_ring import idle_context, on_ceiling
from engine.llm.residency.warm_state import chat_state
from engine.app.container import EngineServices
from engine.core.service_views import (
    ChatContext, ChatMedia, ChatMemory, ChatModels, ChatSettings, ChatWorkspace, ConversationStorage,
)
from engine.api.contracts.conversations import (
    Checkpoint, CompactResult, ContextBreakdown, Conversation, ConversationDetail, ConversationListItem,
    DeletedConversation, ForkedConversation, RestoredFiles, WarmState,
)
from engine.api.contracts import conversation_tools as tools, typed

router = APIRouter(prefix="/api/conversations", tags=["conversations"])
MAX_CHAT_NAME_CHARS = 120


class ConversationCreate(BaseModel):
    model: str | None = None
    project_id: str | None = None
    temporary: bool = False
    title: str | None = None                # "New chat with a name...": kept, the automatic title is not applied
    interlocutor: str | None = None         # storage.chat_spaces: "carlegid" | "person:<id>" (GET /api/interlocutors)


class VariantBody(BaseModel):
    position: int


class ForkBody(BaseModel):
    message_id: str                         # the copy goes up to the end of this message's turn
    title: str | None = None                # None: "<title of the source> (fork)"


class PinnedOrderBody(BaseModel):
    ids: list[str]                          # the whole pinned list of the sidebar's view, top first


class ConversationUpdate(BaseModel):
    title: str | None = None
    archived: bool | None = None
    pinned: bool | None = None
    model: str | None = None
    profile: str | None = None
    code_folder: str | None = None          # code folder the agent works on ("" = close)
    plan_mode: bool | None = None           # "Plan first" switch of the chat
    fast_mode: bool | None = None           # "/fast": same model, lower latency (engine/agents/strategy/fast_mode.py)
    knowledge_collection: str | None = None  # document collection the chat searches ("" = all documents)
    documents_only: bool | None = None      # "Documents only" switch of the chat
    # The chat's own toolbox {"allow": [groups], "deny": [groups]} (I217 M4), on top of its project's; {} clears it
    toolbox: dict | None = None
    # A group chat's synthetic persons (docs/GROUP_CHAT.md, friend.group_chat): the user's own person and her living
    # friends; [] makes it an ordinary chat again
    participants: list[str] | None = None


@router.get("", **typed(list[ConversationListItem]))
async def list_conversations(archived: bool | None = None, search: str | None = None, project_id: str | None = None,
                             interlocutor: str | None = None, user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services),
                             runner: ChatRunner = Depends(get_chat_runner)):
    project = services.projects.get(project_id) if project_id else None
    shared = bool(project) and services.projects.can_use(project, user_id) and (
        project["user_id"] != user_id or bool(services.projects.members(project_id)))
    conversations = spaces.listed(services, interlocutor, services.conversations.list_conversations(
        user_id=user_id, archived=archived, search=search, project_id=project_id, all_project_users=shared,
        with_spaces=spaces.enabled(services)))           # storage.chat_spaces: every space, each chat's interlocutor
    names: dict[str | None, str] = {}
    interrupted = runner.journal.interrupted_ids()                        # crash-safe resume: chats to continue
    for conversation in conversations:
        conversation["working"] = runner.is_busy(conversation["id"])       # answer still in progress on the engine
        conversation["interrupted"] = conversation["id"] in interrupted and not conversation["working"]   # cut by a crash/stop
        if conversation["user_id"] != user_id:                              # chat of another member of the shared project
            owner_id = conversation["user_id"]
            if owner_id not in names:
                owner = services.users.get(owner_id) if owner_id else None
                names[owner_id] = owner["display_name"] if owner else ""
            conversation["owner_name"] = names[owner_id]
            conversation["read_only"] = True
    return conversations


@router.put("/order", **typed(tools.PinnedOrder))
async def order_pinned(body: PinnedOrderBody, user_id: str | None = Depends(current_user_id),
                       services: ConversationStorage = Depends(get_services)):
    """The user's pinned chats in this order (a chat not yet pinned is pinned there: dropped among the pinned); the
    chats of others are skipped, the dates are not touched. Unpinned chats keep their date order."""
    from engine.storage.conversation_store import chat_order

    if len(body.ids) > chat_order.MAX_PLACED:
        raise HTTPException(status_code=400, detail=msg("Too many chats to order"))
    return {"placed": chat_order.place(services.conversations, user_id, body.ids)}


@router.get("/archive", **typed(tools.ChatArchive))
async def chat_archive(q: str = "", from_: str | None = Query(None, alias="from"), to: str | None = None,
                       project: str | None = None, has: str | None = None, pinned: bool | None = None,
                       archived: bool | None = None, sort: str | None = None, limit: int = 50, offset: int = 0,
                       tz: str | None = None, lang: str | None = None, interlocutor: str | None = None,
                       user_id: str | None = Depends(current_user_id), services: ChatContext = Depends(get_services)):
    """
    Chat archive: index of the chats (newest created first) with a hybrid search (title, topics, text, meaning)
    and dates in natural language inside q ("ieri", "last week", "a marzo"...). See engine/memory/chat_archive.py.
    `interlocutor` ("carlegid" | "person:<id>"): only that side's chats (CHS-1: the side the interface is on).
    """
    from engine.memory.chat_archive import search_archive

    return await search_archive(services, user_id, q=q[:500], date_from=from_, date_to=to, project=project, has=has,
                                pinned=pinned, archived=archived, sort=sort, limit=limit, offset=offset, tz=tz, language=lang,
                                keep=spaces.keeps_side(services, interlocutor))


@router.post("", **typed(Conversation))
async def create_conversation(body: ConversationCreate, user_id: str | None = Depends(current_user_id),
                              services: ConversationStorage = Depends(get_services)):
    project = services.projects.get(body.project_id) if body.project_id else None
    if body.project_id and not services.projects.can_use(project, user_id):
        raise HTTPException(status_code=404, detail=msg("Project not found"))
    title = " ".join((body.title or "").split())[:MAX_CHAT_NAME_CHARS]
    spaces.enter(services, None, user_id, body.interlocutor)        # the new chat in its interlocutor's space
    return spaces.annotate(services, services.conversations.create_conversation(
        model=body.model, user_id=user_id, project_id=body.project_id, temporary=body.temporary,
        **({"title": title} if title else {})))


@router.get("/{conversation_id}", **typed(ConversationDetail))
async def get_conversation(conversation_id: str, user_id: str | None = Depends(current_user_id),
                           services: ChatMemory = Depends(get_services)):
    conversation = readable_conversation(services, conversation_id, user_id)
    if conversation["user_id"] != user_id:
        conversation = {**conversation, "read_only": True}             # chat of another member of a shared project
    messages = services.conversations.list_messages(conversation_id)
    # Edited messages: how many alternative branches exist and which one is shown (< 1/2 > in the interface)
    for message_id, branches in services.conversations.branch_info(conversation_id, messages).items():
        next(m for m in messages if m["id"] == message_id)["branches"] = branches
    return {
        **spaces.annotate(services, conversation),
        "messages": messages,
        "working_memory": services.working_memory.get(conversation_id),
    }


@router.patch("/{conversation_id}", **typed(Conversation))
async def update_conversation(conversation_id: str, body: ConversationUpdate, access: Access = Depends(get_access),
                              services: ChatSettings = Depends(get_services)):
    conversation = owned_conversation(services, conversation_id, access.user_id)
    fields = body.model_dump()
    if body.code_folder:
        if not access.owner:
            raise HTTPException(status_code=403, detail=msg("Only the owner can open folders of this computer"))
        try:
            fields["code_folder"] = str(validate_code_folder(body.code_folder))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=exc.args[0]) from exc
        from engine.coding.repo_index import start_background_build
        start_background_build(fields["code_folder"])            # repository index built in the background
    if body.knowledge_collection and (services.knowledge is None
                                      or not services.knowledge.get_collection(body.knowledge_collection, access.user_id)):
        raise HTTPException(status_code=404, detail=msg("Collection not found"))
    if body.toolbox is not None:
        from engine.agents.tool_choice.toolbox import known_groups, validate_toolbox
        from engine.security.permissions.permission_rules import PermissionRuleError
        try:                                                                         # "" = cleared
            fields["toolbox"] = validate_toolbox(body.toolbox, known_groups(services), conversation.get("toolbox"))
        except PermissionRuleError as exc:
            raise HTTPException(status_code=400, detail=msg("Permission rule not understood: {rules}", rules=str(exc))) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=msg("Unknown tool group: {groups}", groups=str(exc))) from exc
    if body.participants:                     # group chats were the synthetic persons': CarlEgid has none
        raise HTTPException(status_code=400, detail=msg("Group chats are not available in CarlEgid"))
    if body.pinned is not None and body.pinned != conversation["pinned"]:      # pinned or unpinned from its menu: on top
        from engine.storage.conversation_store import chat_order
        chat_order.forget(services.conversations, conversation_id)
    return spaces.annotate(services, services.conversations.update_conversation(conversation_id, **fields))


@router.get("/{conversation_id}/attached", **typed(tools.AttachedToChat))
async def attached_to_conversation(conversation_id: str, user_id: str | None = Depends(current_user_id),
                                   services: ChatMedia = Depends(get_services)):
    """What deleting the chat asks about: its isolated worktree and its recordings (engine/api/chat_deletion.py)."""
    from engine.api import chat_deletion

    conversation = owned_conversation(services, conversation_id, user_id)
    return await asyncio.to_thread(chat_deletion.attached, services, conversation)


@router.delete("/{conversation_id}", **typed(DeletedConversation))
async def delete_conversation(conversation_id: str, worktree: str | None = None, recordings: str | None = None,
                              access: Access = Depends(get_access), services: EngineServices = Depends(get_services),
                              runner: ChatRunner = Depends(get_chat_runner)):
    """
    Deletes the chat. A chat with an isolated worktree or recordings is deleted only when the request says what to do
    with them (worktree=merge|discard|keep, recordings=delete|keep); otherwise 409 with what is attached, nothing removed.
    """
    from engine.api import chat_deletion

    # a temporary chat is found in any chat space, so it can always be deleted (chat_deletion.temporary_of)
    conversation = chat_deletion.temporary_of(services, conversation_id, access.user_id) or \
        owned_conversation(services, conversation_id, access.user_id)
    if worktree is not None and worktree not in chat_deletion.WORKTREE_CHOICES:
        raise HTTPException(status_code=400, detail=msg("Invalid choice for the worktree: {choice}", choice=worktree))
    if recordings is not None and recordings not in chat_deletion.RECORDING_CHOICES:
        raise HTTPException(status_code=400, detail=msg("Invalid choice for the recordings: {choice}", choice=recordings))
    found = await asyncio.to_thread(chat_deletion.attached, services, conversation)
    absent = chat_deletion.missing(found, worktree, recordings)
    if absent:
        detail = msg("This chat has an isolated worktree or recordings: say what to do with them before deleting it")
        return JSONResponse({**error_body(409, detail), "attached": found, "missing": absent}, status_code=409)
    if found["worktree"] and worktree in ("merge", "discard") and not access.owner:
        raise HTTPException(status_code=403, detail=msg("Only the owner can open folders of this computer"))
    try:
        chat_deletion.check_recordings(found, recordings)
    except chat_deletion.ChatDeletionError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    await runner.stop_and_wait(conversation_id)   # a running turn must not write to a deleted chat
    from engine.coding.workspace.hook_events import outside_turn
    await outside_turn(services, conversation, access.owner, "session_end", {"reason": "chat_deleted"})
    try:
        settled = await chat_deletion.settle(services, conversation_id, found, worktree, recordings)
    except chat_deletion.ChatDeletionError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    if conversation.get("temporary"):                 # its TEMPORARY_CHAT folder and every row of it go too
        settled.update(await chat_deletion.remove_temporary(services, conversation_id))   # left / outside: reported
    else:
        await chat_deletion.forget_chat(services, conversation_id)
    return {"deleted": True, **settled}


# --------------------------------------------------------------------------- #
# Read-only link to share a conversation
# --------------------------------------------------------------------------- #

class ShareOptionsBody(BaseModel):
    expires_at: str | None = None            # ISO date-time (or YYYY-MM-DD = end of that day UTC); None = never
    exclude_attachments: bool = False        # files and images are not shown
    exclude_sources: bool = False            # the source documents of the answers are not shown


@router.get("/{conversation_id}/share", **typed(tools.ShareState))
async def get_share_link(conversation_id: str, user_id: str | None = Depends(current_user_id),
                         services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    link = services.shares.link_for(conversation_id)
    return {"token": link["token"] if link else None, "link": link}


@router.post("/{conversation_id}/share", **typed(tools.ShareState))
async def create_share_link(conversation_id: str, body: ShareOptionsBody | None = None,
                            user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    """
    Creates (or returns) the link: whoever has it can read the chat, without signing in, from the local network.
    With options (expiry, no attachments, no source documents) they are set on the chat's link, new or existing.
    """
    owned_conversation(services, conversation_id, user_id)
    options = body.model_dump() if body is not None else {}
    try:
        token = services.shares.create(conversation_id, user_id, **options)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Invalid expiry: {reason}", reason=str(exc))) from exc
    return {"token": token, "link": services.shares.link_for(conversation_id)}


@router.delete("/{conversation_id}/share", **typed(tools.ShareState))
async def delete_share_link(conversation_id: str, user_id: str | None = Depends(current_user_id),
                            services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    services.shares.revoke(conversation_id)
    return {"token": None}


@router.post("/{conversation_id}/suggestions", **typed(tools.FollowUps))
async def follow_up_suggestions(conversation_id: str, user_id: str | None = Depends(current_user_id),
                                services: ChatModels = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    """Suggestions to continue after the last answer (generated on the spot, then saved with the answer)."""
    from engine.agents.chat.followups import suggest_followups

    owned_conversation(services, conversation_id, user_id)
    if runner.is_busy(conversation_id):
        return {"suggestions": []}
    return {"suggestions": await suggest_followups(services, conversation_id)}


@router.post("/{conversation_id}/compact", **typed(CompactResult))
async def compact_conversation(conversation_id: str, user_id: str | None = Depends(current_user_id),
                               access: Access = Depends(get_access), services: EngineServices = Depends(get_services),
                               runner: ChatRunner = Depends(get_chat_runner)):
    """
    "/compact": the chat's main model summarises the conversation now (engine/agents/chat/compaction.py). The owner of the
    chat only; no stored message is changed. Returns the summary and a notice for the user.
    """
    from engine.agents.chat.compaction import compact_chat
    from engine.core.i18n import localization_fields

    conversation = owned_conversation(services, conversation_id, user_id)
    if runner.is_busy(conversation_id):
        raise HTTPException(status_code=409, detail=msg("Wait for the answer to finish"))
    result = await compact_chat(services, conversation, owner=access.owner)
    return {**result, **localization_fields(result["message"], "message_")}


@router.get("/{conversation_id}/summary")
async def conversation_summary(conversation_id: str, user_id: str | None = Depends(current_user_id),
                               services: ChatMemory = Depends(get_services)):
    """The summary of the part of the chat outside the context window (automatic or made by "/compact")."""
    owned_conversation(services, conversation_id, user_id)
    summary, covered_seq = services.short_term_memory.get_summary(conversation_id)
    return {"summary": summary, "covered_seq": covered_seq,
            "compacted_seq": services.short_term_memory.compact_floor(conversation_id)}


@router.post("/{conversation_id}/branches/{message_id}", **typed(tools.BranchChanged))
async def select_branch(conversation_id: str, message_id: str, body: VariantBody,
                        user_id: str | None = Depends(current_user_id), services: ChatMemory = Depends(get_services),
                        runner: ChatRunner = Depends(get_chat_runner)):
    """Switches to another branch of the conversation (created by editing the given message)."""
    owned_conversation(services, conversation_id, user_id)
    if runner.is_busy(conversation_id):
        raise HTTPException(status_code=409, detail=msg("Wait for the answer to finish"))
    message = services.conversations.get_message(message_id)
    if not message or message["conversation_id"] != conversation_id or message["role"] != "user":
        raise HTTPException(status_code=404, detail=msg("Message not found"))
    changed = services.conversations.select_branch(conversation_id, message, body.position)
    services.short_term_memory.reset(conversation_id)
    return {"changed": changed}


# --------------------------------------------------------------------------- #
# Restore points of the file changes (undo)
@router.get("/{conversation_id}/warm-state", **typed(WarmState))
async def warm_state_of(conversation_id: str, user_id: str | None = Depends(current_user_id),
                        services: ChatModels = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    """
    Memory clock of the chat bar: how long the chat's model stays loaded (Ollama's own expiry), whether the
    conversation is still in the model's cache, the last known context fill (engine/llm/residency/warm_state.py).
    Read-only: asks /api/ps (cached briefly), never sends a request to a model.
    """
    readable_conversation(services, conversation_id, user_id)
    if not getattr(services.settings.interface, "memory_clock", True):
        return {"enabled": False}
    messages = services.conversations.list_messages(conversation_id)
    conversation = services.conversations.get_conversation(conversation_id) or {}
    chosen = conversation.get("model") if conversation.get("model") not in (None, "", "auto") else None
    answered = next((m.get("model") for m in reversed(messages) if m.get("role") == "assistant" and m.get("model")), None)
    model = chosen or answered or services.settings.ollama.default_model
    estimated = sum(estimate_tokens(m) for m in messages)
    state = await chat_state(services.ollama, conversation_id, model, estimated_tokens=estimated)
    if state.get("context") is None:
        state["context"] = idle_context(messages, estimated, int(getattr(services.settings.ollama, "num_ctx", 0) or 0))
    planner, models = getattr(services, "memory_planner", None), getattr(services, "models", None)
    state["context"] = await on_ceiling(planner, models, model, state["context"])
    return {"enabled": True, "busy": runner.is_busy(conversation_id), **state}


# --------------------------------------------------------------------------- #

@router.get("/{conversation_id}/checkpoints", **typed(list[Checkpoint]))
async def list_checkpoints(conversation_id: str, user_id: str | None = Depends(current_user_id),
                           services: ChatWorkspace = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    return services.checkpoints.list(conversation_id) if services.checkpoints else []


@router.post("/{conversation_id}/checkpoints/{checkpoint_id}/restore", **typed(RestoredFiles))
async def restore_checkpoint(conversation_id: str, checkpoint_id: int, user_id: str | None = Depends(current_user_id),
                             services: ChatWorkspace = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    """Brings the files back to before the given point (also undoes the following turns)."""
    owned_conversation(services, conversation_id, user_id)
    if runner.is_busy(conversation_id):
        raise HTTPException(status_code=409, detail=msg("Wait for CarlEgid to finish answering"))
    if not services.checkpoints or checkpoint_id not in {c["id"] for c in services.checkpoints.list(conversation_id)}:
        raise HTTPException(status_code=404, detail=msg("Restore point not found"))
    restored = services.checkpoints.restore(conversation_id, checkpoint_id)
    services.file_reads.forget(conversation_id, restored)          # the restored files must be read again
    return {"restored": restored}


@router.get("/{conversation_id}/export")
async def export_conversation(conversation_id: str, format: str = "md", versions: bool = False, lang: str = "",
                              user_id: str | None = Depends(current_user_id),
                              services: ConversationStorage = Depends(get_services)):
    """Exports the chat as a download: Markdown (readable), JSON (complete), HTML (one offline page), JSONL (one
    message per line), PDF (the page printed) or pdf_latex (typeset); versions=true adds the earlier versions."""
    from engine.api import chat_export

    conversation = readable_conversation(services, conversation_id, user_id)
    return await chat_export.export(services, conversation, user_id, format, versions, lang)


@router.delete("/{conversation_id}/messages/{message_id}", **typed(tools.MessageDeleted))
async def delete_message(conversation_id: str, message_id: str, user_id: str | None = Depends(current_user_id),
                         services: ChatMemory = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    """Deletes one message (the bin under it; the interface asks for confirmation first), never what follows it."""
    owned_conversation(services, conversation_id, user_id)
    if runner.is_busy(conversation_id):
        raise HTTPException(status_code=409, detail=msg("Wait for the answer to finish"))
    removed = services.conversations.delete_message(conversation_id, message_id)
    if removed is None:
        raise HTTPException(status_code=404, detail=msg("Message not found"))
    services.short_term_memory.invalidate_from(conversation_id, removed["from_seq"])
    return {"deleted": removed["deleted"]}


@router.get("/{conversation_id}/variants/{message_id}", **typed(tools.AnswerVariants))
async def answer_variants(conversation_id: str, message_id: str, user_id: str | None = Depends(current_user_id),
                          services: ConversationStorage = Depends(get_services)):
    """Available versions of the answer to the given user message."""
    owned_conversation(services, conversation_id, user_id)
    return services.conversations.variants_info(conversation_id, message_id)


@router.post("/{conversation_id}/variants/{message_id}", **typed(tools.AnswerVariants))
async def select_answer_variant(conversation_id: str, message_id: str, body: VariantBody,
                                user_id: str | None = Depends(current_user_id), services: ChatMemory = Depends(get_services),
                                runner: ChatRunner = Depends(get_chat_runner)):
    owned_conversation(services, conversation_id, user_id)
    if runner.is_busy(conversation_id):
        raise HTTPException(status_code=409, detail=msg("Wait for the answer to finish"))
    message = services.conversations.get_message(message_id)
    if not message or message["conversation_id"] != conversation_id or message["role"] != "user":
        raise HTTPException(status_code=404, detail=msg("Message not found"))
    services.conversations.select_variant(conversation_id, message, body.position)
    services.short_term_memory.reset(conversation_id)
    return services.conversations.variants_info(conversation_id, message_id)


# --------------------------------------------------------------------------- #
# "/context", fork, @file / @folder mentions
# --------------------------------------------------------------------------- #

@router.get("/{conversation_id}/context", **typed(ContextBreakdown))
async def context_breakdown(conversation_id: str, user_id: str | None = Depends(current_user_id),
                            services: ConversationStorage = Depends(get_services)):
    """Context use of the chat's last request to its model, by part (token estimates; nothing of the prompt itself)."""
    from engine.agents.chat import context_usage

    owned_conversation(services, conversation_id, user_id)
    if context_usage.latest(conversation_id) is not None:
        return context_usage.breakdown(conversation_id)
    return context_usage.breakdown(conversation_id, services.conversations.list_messages(conversation_id))


@router.post("/{conversation_id}/fork", **typed(ForkedConversation))
async def fork_conversation(conversation_id: str, body: ForkBody, user_id: str | None = Depends(current_user_id),
                            services: ChatMemory = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    """
    "Continue in a new chat from this message": a new chat of the same user with the same folder and settings and a
    copy of the history up to the end of that message's turn. The source chat is never changed.
    """
    from engine.storage.conversation_store import is_default_title

    source = owned_conversation(services, conversation_id, user_id)
    if runner.is_busy(conversation_id):
        raise HTTPException(status_code=409, detail=msg("Wait for the answer to finish"))
    messages = services.conversations.list_messages(conversation_id)
    end = services.conversations.fork_point(messages, body.message_id)
    if end is None:
        raise HTTPException(status_code=404, detail=msg("Message not found"))
    if source.get("project_id"):
        project = services.projects.get(source["project_id"])
        if not services.projects.can_use(project, user_id):
            source = {**source, "project_id": None}             # a project no longer shared with the user
    title = " ".join((body.title or "").split())[:MAX_CHAT_NAME_CHARS]
    if not title:
        title = source["title"] if is_default_title(source["title"]) else f"{source['title']} (fork)"[:MAX_CHAT_NAME_CHARS]
    copied = messages[:end + 1]
    if not getattr(services.settings.safety, "fork_copies_attachments", False):
        fork = services.conversations.fork_conversation(source, copied, title)
        shared: list[str] = []
    else:
        # The fork gets its own copies of the attachments (engine/storage/fork_files.py): deleting the source never
        # breaks it. Copies first, then one transaction; on any failure the fork's fresh folder is removed.
        from engine.api.routes.files.files import MAX_UPLOAD_BYTES
        from engine.storage import fork_files

        fork_id = new_id()
        if source.get("temporary"):                           # its copies go to its own TEMPORARY_CHAT folder
            from engine.storage.temporary_chat import mark
            mark(fork_id)
        try:
            copies = await asyncio.to_thread(fork_files.copy_attachments, services.files, services.settings.paths.files_dir,
                                             conversation_id, fork_id, copied, MAX_UPLOAD_BYTES)
        except fork_files.ForkCopyError as exc:
            raise HTTPException(status_code=507, detail=exc.args[0]) from exc
        try:
            fork = services.conversations.fork_conversation(source, copies.rewrite(copied), title, conversation_id=fork_id,
                                                            on_insert=copies.insert)
        except Exception:
            copies.discard()
            raise
        shared = copies.shared
    working = services.working_memory.get(conversation_id)
    if working:
        services.working_memory.set(fork["id"], working)          # the task in progress continues in the fork too
    notebook = services.investigations.get(conversation_id)
    if notebook is not None:
        services.investigations.save(fork["id"], notebook)        # so does an investigation
    return {**spaces.annotate(services, fork), "copied": end + 1, **({"attachments_shared": shared} if shared else {})}

