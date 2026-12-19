"""
Chat routes: sending a message (answer streamed over SSE), stop,
reply to the permission requests, rating of the answers (thumbs up/down), the latest answer as JSON that follows
a schema (POST /api/chat/{chat}/structured-output, engine/agents/chat/structured_output.py: `carlegid --output-schema`).
"""

import sys
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from engine.api.disconnect import answer_unless_disconnected
from engine.agents.chat.runner import ChatAccessError, ChatRunner, ChatTurnRequest
from engine.api.dependencies import (current_user_id, get_access, get_chat_runner, get_services, owned_conversation,
                                     require_owner)
from engine.security.auth.access_policy import Access
from engine.security.permissions import request_rules
from engine.integrations import mcp_chat
from engine.security.permissions.permission_rules import PermissionRuleError
from engine.core.i18n import msg
from engine.api.contracts.chat import Ok, Queued, Stopped, Withdrawn
from engine.api.contracts.chat_state import ActiveChats, Busy, StoppedChats
from engine.api.contracts import typed
from engine.core.service_views import ChatModels, ChatWorkspace, ConversationStorage, FeedbackTurn

router = APIRouter(prefix="/api", tags=["chat"])

MAX_FEEDBACK_MEMORY_CHARS = 2000                # a thumbs-down comment kept as a memory, at most


class ArtifactElement(BaseModel):
    """The element pointed at in the artifact's page (engine/assistant/artifacts/element_target.py)."""
    selector: str = Field(default="", max_length=400)
    id: str = Field(default="", max_length=200)
    tag: str = Field(default="", max_length=40)
    html: str = Field(default="", max_length=1500)
    text: str = Field(default="", max_length=300)


class ChatBody(BaseModel):
    conversation_id: str | None = None
    message: str = ""
    attachment_ids: list[str] = Field(default_factory=list)
    model: str | None = None
    think: bool = False
    profile: str | None = None
    computer_access: bool = True
    full_access: bool = False
    regenerate: bool = False
    edit_message_id: str | None = None
    project_id: str | None = None
    # accepted and ignored: older clients (the VS Code extension sends "carlegid") still name who a chat talks with
    interlocutor: str | None = Field(default=None, max_length=80)
    temporary: bool = False
    freeze_memory: bool = False           # evaluation: no learned lessons/skills/rules used, nothing learned (benchmarks)
    autonomous: bool = False              # nobody to ask (benchmark, automation): the agent declares assumptions instead
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)   # every model call of the turn samples with it (S4)
    effort: str = "normal"                # "fast" | "normal" | "deep" | "heavy" (engine/agents/strategy/heavy_mode.py)
    language: str | None = None           # interface language (e.g. "it", "en")
    persona: str | None = None            # voice personality / companion (engine/assistant/style/personas.py)
    output_style: str | None = None       # how the answers are written (engine/assistant/style/output_styles.py)
    voice_mode: bool = False              # voice conversation: spoken style for the answer
    media_state: dict | None = None       # media player next to the chat (engine/assistant/media_player.py)
    artifact_id: str | None = Field(default=None, max_length=64)   # the artifact open beside it (artifacts/chat_turn.py)
    artifact_selection: str | None = Field(default=None, max_length=2000)   # text selected in it ("Ask CarlEgid")
    artifact_action: str | None = Field(default=None, max_length=16)   # improve | explain | shorten | translate | ask | refactor | tests | bugs | fix
    artifact_element: ArtifactElement | None = None    # the element pointed at in it ("Select an element")
    artifact_kind: str | None = Field(default=None, max_length=24)     # the composer's "Artifact" output choice
    plan_mode: bool = False               # "Plan first": read-only exploration, the answer is a plan to approve
    plan_approved: bool = False           # the message is an approved plan to carry out
    permission_mode: str | None = None    # ask | accept_edits | plan | full (None: plan_mode / full_access as before)
    hints: bool = False                   # "Explain my choices": occasional "> **Hint:**" notes (engine/agents/modes/hints.py)
    documents_only: bool = False          # "Documents only": answers from the documents, not-found enforced (documents_only.py)
    resume: bool = False                  # Continue an interrupted turn (same options, resume note: turn_journal.py)
    verification: str | None = None       # coding: off | light | standard | thorough (engine/agents/review/levels.py)
    arena_attempts: int = 0               # "Try N approaches": 2-4 isolated attempts, applied only after approval
    tree_search: bool | None = None       # coding: tree search for this turn (None = setting; engine/agents/strategy/tree_search.py)
    time_budget_s: float | None = None    # caller's time budget of the turn (benchmark): engine/agents/strategy/strategy_budget/
    constrained_recovery: bool | None = None   # A/B of the coding bench (None = setting; engine/agents/loop/constrained_recovery.py)
    blueprints: bool | None = None        # A/B of the coding bench (None = agent.blueprints; engine/agents/modes/blueprint_turn.py)
    # A/B of the coding bench (scripts/bench/harness_compare.py): these agent switches for this turn only
    # (None = the setting; engine/core/settings/agent_coding.py TURN_SWITCHES)
    evidence_ledger: bool | None = None
    task_ledger: bool | None = None
    debug_experiment_gate: Literal["off", "note"] | None = None
    harness: str | None = None            # coding: full | lean for this turn (None = agent.harness; agents/harness_profile.py)
    # coding: the lean mode for this turn only (None = agent.coding_lean_mode; engine/agents/loop/lean_mode.py): the
    # coding bench's lean arm (eval/plans/ca0-lean3.yaml)
    coding_lean_mode: Literal["off", "auto", "on"] | None = None
    # A/B arms of the coding bench and of the tool-choice eval (None = the setting): the tool extras of the turn
    # (agent.tool_extras), best-of-N's attempts (0 = off, 2-4 = exactly N; agent.best_of_n) and their budget
    tool_extras: Literal["full", "core"] | None = None
    best_of_n: int | None = Field(default=None, ge=0, le=4)
    best_of_n_budget: Literal["full", "split"] | None = None
    # coding: the tool dialect of this turn only (None = agent.tool_dialect / tool_dialect_standard_only; the harness
    # A/B's arms, scripts/eval/harness_ab.py). The owner on this computer only
    tool_dialect: Literal["carlegid", "pi", "opencode", "auto"] | None = None
    tool_dialect_standard_only: bool | None = None
    knowledge_collection: str | None = None  # document collection the chat searches ("" = all; None = unchanged)
    cards: list[dict] = Field(default_factory=list)   # a shared location (validated: engine/integrations/channels/cards.py)
    agent: str | None = None              # custom agent of the turn (engine/agents/custom; "@name" in the message works too)
    turn_kind: str | None = None          # "coding": "Redo as coding" of a Conversation turn (coding/turn_kind_votes.py)
    client: str | None = None             # interface sending the turn: "vscode" (no camera in the panel) | None (web)
    self_note: bool = True                # false = a test turn (smoke / eval clients)
    # Headless clients (`carlegid --allowed-tools / --disallowed-tools / --system-prompt / --max-turns`): rules of
    # this request only (engine/security/permissions/request_rules.py: they restrict, or allow within the policy),
    # instructions appended to the stable prompt (engine/agents/prompts/caller_instructions.py), a lower step limit
    permission_rules: dict | None = None
    system_prompt_append: str | None = Field(default=None, max_length=20_000)
    max_steps: int | None = Field(default=None, ge=1, le=500)
    # A script's own tools (carlegid_sdk custom tools): MCP servers on this computer joined for this chat's turn only
    # (engine/integrations/mcp_chat.py: loopback Streamable HTTP, owner only, every call asks)
    mcp_servers: dict | None = None
    preserve_reasoning: bool = False      # the earlier answers keep their reasoning in the history (UNS-13; off = stripped)
    # a deep research with its plan to review (UNS-14): {"step": "plan" | "run", ...}; checked by research_plan.clean_request
    research: dict | None = None


class InterjectionBody(BaseModel):
    message: str
    attachment_ids: list[str] = Field(default_factory=list)


class PermissionDecision(BaseModel):
    decision: str
    by: Literal["user", "script"] = "user"   # "script": an SDK script's can_use_tool callback (the audit log, S2)
    content: dict | None = None           # the values of the form the dialog showed (an MCP elicitation)


class StructuredOutputBody(BaseModel):
    output_schema: dict                   # JSON schema of the wanted answer (checked by structured_output.check_schema)


class FeedbackBody(BaseModel):
    rating: str | None = None            # "up" | "down" | None (removes the rating)
    comment: str | None = None


@router.post("/chat")
async def chat(body: ChatBody, access: Access = Depends(get_access), runner: ChatRunner = Depends(get_chat_runner)):
    if not body.message.strip() and not body.attachment_ids and not body.cards and not body.regenerate and not body.resume:
        raise HTTPException(status_code=400, detail=msg("Empty message"))
    try:
        request_rules.validated(body.permission_rules)
    except PermissionRuleError as exc:
        raise HTTPException(status_code=400, detail=msg("Permission rules of the request not understood: {problems}",
                                                        problems=str(exc))) from exc
    if body.mcp_servers:
        if access.restricted or not access.local:
            raise HTTPException(status_code=403, detail=msg("Only the owner on this computer can add MCP servers to "
                                                            "a chat request"))
        try:
            mcp_chat.validated(body.mcp_servers)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=msg("MCP servers of the request not understood: {problems}",
                                                            problems=str(exc))) from exc
    if (body.tool_dialect is not None or body.tool_dialect_standard_only is not None) \
            and not (access.owner and access.local):
        raise HTTPException(status_code=403, detail=msg("Only the owner on this computer can choose a turn's tool "
                                                        "dialect"))
    fields = body.model_dump()
    try:
        if body.research is not None:             # imported only for a research request (UNS-14)
            from engine.agents.specialists.research_plan import clean_request
            fields["research"] = clean_request(body.research)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Research plan not understood: {problem}",
                                                        problem=str(exc))) from exc
    if access.restricted:
        # From the network no computer access and no automatic approval, whatever the browser asks
        fields.update(computer_access=False, full_access=False, arena_attempts=0,
                      permission_mode="plan" if fields.get("permission_mode") == "plan" else None)
    request = ChatTurnRequest(
        **fields,
        user_id=access.user_id,
        user_display_name=access.user["display_name"] if access.user else None,
        restricted=access.restricted,
        remote=not access.local,                  # from another host: this computer's devices are not the person's
    )
    try:
        runner.validate(request)
    except ChatAccessError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message, headers=exc.headers) from exc
    return StreamingResponse(runner.stream_turn(request), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/chat/{conversation_id}/stop", **typed(Stopped))
async def stop(conversation_id: str, user_id: str | None = Depends(current_user_id),
               runner: ChatRunner = Depends(get_chat_runner), services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    desktop = getattr(sys.modules.get("engine.tools.desktop"), "session", None)   # loaded only once in use
    if desktop is not None:
        desktop.stop_chat(conversation_id, "button")    # DESK-03: the desktop stops first, never waiting for the model
    return {"stopped": runner.stop(conversation_id)}


@router.post("/chat/{conversation_id}/interject", **typed(Queued))
async def interject(conversation_id: str, body: InterjectionBody, user_id: str | None = Depends(current_user_id),
                    runner: ChatRunner = Depends(get_chat_runner), services: ConversationStorage = Depends(get_services)):
    """Message written while the agent works: it is taken in at the first safe point."""
    owned_conversation(services, conversation_id, user_id)
    return {"queued": runner.interject(conversation_id, body.message, body.attachment_ids)}


@router.post("/chat/{conversation_id}/interject/withdraw", **typed(Withdrawn))
async def withdraw_interjection(conversation_id: str, body: InterjectionBody, user_id: str | None = Depends(current_user_id),
                                runner: ChatRunner = Depends(get_chat_runner),
                                services: ConversationStorage = Depends(get_services)):
    """A queued message taken back before the agent read it (the bin and "send now" next to it)."""
    owned_conversation(services, conversation_id, user_id)
    return {"withdrawn": runner.withdraw(conversation_id, body.message)}


@router.get("/chat/{conversation_id}/stream")
async def resume(conversation_id: str, user_id: str | None = Depends(current_user_id),
                 services: ConversationStorage = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    """Reconnection to an answer still in progress (e.g. after closing and reopening the page)."""
    owned_conversation(services, conversation_id, user_id)
    return StreamingResponse(runner.resume_stream(conversation_id), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/chat-active", **typed(ActiveChats))
async def active_chats(user_id: str | None = Depends(current_user_id), runner: ChatRunner = Depends(get_chat_runner)):
    """Chats of the user in which CarlEgid is still working (indicator in the sidebar)."""
    return {"conversation_ids": runner.active_conversations(user_id, all_users=False)}


@router.get("/chat-active/all", dependencies=[Depends(require_owner)])
async def every_active_chat(runner: ChatRunner = Depends(get_chat_runner)):
    """The owner: every user's chats with a turn in progress (the check before a restart; /chat-active sees only the
    caller's own, and a local request without a session is the guest, who sees none of the signed-in users')."""
    return {"conversation_ids": runner.active_conversations()}


@router.post("/chat-active/all/stop", dependencies=[Depends(require_owner)], **typed(StoppedChats))
async def stop_every_chat(runner: ChatRunner = Depends(get_chat_runner)):
    """The owner: stops the running turn of every user's chat at once (python -m engine.app.stop_chats,
    scripts/launch/stop_chats.sh; from this computer with no session too, where the per-chat Stop of a signed-in
    user's chat answers "Conversation not found"). Each turn ends as after its own Stop button."""
    return {"conversation_ids": [cid for cid in runner.active_conversations() if runner.stop(cid)]}


@router.get("/chat/{conversation_id}/busy", **typed(Busy))
async def busy(conversation_id: str, user_id: str | None = Depends(current_user_id),
               runner: ChatRunner = Depends(get_chat_runner), services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    return {"busy": runner.is_busy(conversation_id)}


@router.post("/chat/{conversation_id}/structured-output")
async def structured_output(conversation_id: str, body: StructuredOutputBody, request: Request,
                            user_id: str | None = Depends(current_user_id),
                            runner: ChatRunner = Depends(get_chat_runner), services: ChatModels = Depends(get_services)):
    """The latest answer of the chat as JSON following the schema (one model call after the turn; per-user)."""
    from engine.agents.chat.structured_output import StructuredOutputError, latest_answer, structure_answer
    from engine.llm.catalogue.model_queue import queue_for

    conversation = owned_conversation(services, conversation_id, user_id)
    if runner.is_busy(conversation_id):
        raise HTTPException(status_code=409, detail=msg("Wait for CarlEgid to finish answering"))
    answer = latest_answer(services.conversations.list_messages(conversation_id))
    if answer is None:
        raise HTTPException(status_code=404, detail="No answer to convert in this chat")
    model = str(answer.get("model") or conversation.get("model") or "")      # the model that wrote it: no swap
    if not model or model == "auto":
        model = services.settings.ollama.default_model
    ticket = await queue_for(services).acquire(model, user_id, conversation_id=conversation_id)
    try:
        return await answer_unless_disconnected(       # a client that gave up stops the model call
            request, structure_answer(services.ollama, model, str(answer["content"]), body.output_schema))
    except StructuredOutputError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    except Exception as exc:                          # model server down, model error
        raise HTTPException(status_code=502, detail=f"Model call failed: {str(exc)[:300]}") from exc
    finally:
        await queue_for(services).release(ticket)


@router.post("/permissions/{request_id}", **typed(Ok))
async def resolve_permission(request_id: str, body: PermissionDecision, user_id: str | None = Depends(current_user_id),
                             services: ChatWorkspace = Depends(get_services), access: Access = Depends(get_access)):
    conversation_id = services.permissions.conversation_of(request_id)
    if conversation_id is None:
        raise HTTPException(status_code=404, detail=msg("Permission request not found or already decided"))
    owned_conversation(services, conversation_id, user_id)
    cards = getattr(sys.modules.get("engine.tools.desktop"), "confirm", None)   # DESK-CONFIRM: only once a card exists
    if cards is not None:
        refusal = cards.route_check(request_id, body.decision, body.by, access.local, access.owner)
        if refusal:
            raise HTTPException(status_code=403, detail=refusal)
    try:
        resolved = services.permissions.resolve(request_id, body.decision, body.by, body.content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    if not resolved:
        raise HTTPException(status_code=404, detail=msg("Permission request not found or already decided"))
    return {"ok": True}


@router.post("/messages/{message_id}/feedback", **typed(Ok))
async def message_feedback(message_id: str, body: FeedbackBody, user_id: str | None = Depends(current_user_id),
                           services: FeedbackTurn = Depends(get_services)):
    """
    Thumbs up/down on an answer. A comment on a negative rating becomes a memory
    of type 'feedback' (as in Claude's memory): CarlEgid will take it into account in the future.
    """
    message = services.conversations.get_message(message_id)
    if not message or message["role"] != "assistant":
        raise HTTPException(status_code=404, detail=msg("Message not found"))
    owned_conversation(services, message["conversation_id"], user_id)
    if body.rating not in {None, "up", "down"}:
        raise HTTPException(status_code=400, detail=msg("Invalid rating"))
    services.conversations.set_feedback(message_id, body.rating, body.comment)
    from engine.domains.framework.gate_moves import on_feedback
    on_feedback(services, user_id, message, body.rating)   # a thumbs-down on a turn CarlEgid delegated by itself
    from engine.agents.runs.delivery_outcome import on_rating
    on_rating(services, message, body.rating)                # EV-7: a thumbs up accepts the turn's delivered change
    from engine.memory.memory_extractor import learning_blocked

    # a temporary or automation chat learns nothing (as the extractor), and the comment is bounded
    if body.rating == "down" and body.comment and body.comment.strip() and \
            not learning_blocked(services.database, message["conversation_id"]):
        comment = body.comment.strip()[:MAX_FEEDBACK_MEMORY_CHARS]
        await services.long_term_memory.save(
            content=f"{comment}\n\n**Why:** the user rated an answer negatively.\n"
                    f"**How to apply:** avoid repeating this behaviour in future answers.",
            description=f"Feedback: {comment[:80]}",
            memory_type="feedback", source_conversation_id=message["conversation_id"], user_id=user_id,
            actor="rating",                                      # history.ACTOR_RATING: who wrote it (P32)
        )
    return {"ok": True}
