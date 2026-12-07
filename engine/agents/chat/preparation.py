"""
Preparation of a chat turn, before the agent loop starts.

The conversation (created or updated with the options of the turn), the user message (saved, edited or
regenerated), the behaviour profile with the persona, the model (chosen or routed, model "auto") and the
effort "auto" (a cheap estimate of the request, engine/agents/strategy/difficulty.py).
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from engine.agents.strategy import route_outcomes
from engine.agents.chat.request import ChatTurnRequest
from engine.agents.strategy.difficulty import AUTO_EFFORT, DifficultyDecision, auto_verification_level, plan_suggestion, resolve_effort
from engine.agents.strategy.heavy_mode import HEAVY_EFFORT
from engine.agents.modes.plan_mode import approved_plan_message
from engine.core import stream_events
from engine.core.i18n import mark, msg
from engine.llm.catalogue.model_router import AUTO_MODEL
from engine.llm.catalogue.model_registry import runs_locally
from engine.assistant.style.output_styles import conversation_default_style
from engine.assistant.style.personas import effective_profile
from engine.core.service_views import ModelAccess
from engine.storage.conversation_store.turn_snapshot import chat_messages

logger = logging.getLogger(__name__)


def routable(services: ModelAccess, info, restricted: bool = False) -> bool:
    """
    The router may pick this model by itself: installed, and a remote one (remote_models) only when its endpoint
    allows the router (remote_models.endpoints.<name>.router) and, for a user connected from the network, network_users.
    """
    if info is None:
        return False
    if getattr(info, "source", "") != "remote":
        return True
    backend = getattr(services, "remote_models", None)
    return bool(backend is not None and backend.routable(info.name)
                and (not restricted or backend.network_allowed(info.name)))

class TurnPreparationMixin:
    """Preparation of the turn (mixin of ChatRunner: the state is set in its __init__)."""

    # ------------------------------------------------------------------ #
    # Preparation
    # ------------------------------------------------------------------ #

    def _prepare_conversation(self, request: ChatTurnRequest) -> dict:
        store = self._services.conversations
        conversation = store.get_conversation(request.conversation_id) if request.conversation_id else None
        created = not conversation
        if not conversation:
            # Never create a chat with an id chosen by the client: if it does not exist a new one is created
            project = self._services.projects.get(request.project_id) if request.project_id else None
            conversation = store.create_conversation(
                model=request.model, user_id=request.user_id, temporary=request.temporary,
                project_id=project["id"] if self._services.projects.can_use(project, request.user_id) else None,
            )
        conversation = store.update_conversation(conversation["id"], model=request.model, profile=request.profile,
                                                 persona=request.persona)
        mode = self._turn_permission_mode(request, conversation, created)
        conversation = store.update_conversation(conversation["id"], plan_mode=request.plan_mode,   # remembered per chat
                                                 permission_mode=mode.stored)
        if request.knowledge_collection is not None:            # document collection chosen in the composer
            knowledge = self._services.knowledge
            wanted = request.knowledge_collection
            if wanted and (knowledge is None or not knowledge.get_collection(wanted, request.user_id)):
                wanted = ""                                     # deleted meanwhile, or not the user's: all documents
            conversation = store.update_conversation(conversation["id"], knowledge_collection=wanted)
        self._services.permissions.set_full_access(conversation["id"], mode.full_access)
        self._services.permissions.set_accept_edits(conversation["id"], mode.accept_edits)
        self._services.permissions.set_auto_mode(conversation["id"], mode.auto)
        return conversation

    def _turn_permission_mode(self, request: ChatTurnRequest, conversation: dict, created: bool):
        """
        The turn's permission mode (engine/security/permissions/permission_modes.py): request.plan_mode and
        request.full_access are set from it, so everything after reads them as before. A project preset may ignore
        "approve all" (and with it accept_edits).
        """
        from engine.agents.tool_choice import toolbox
        from engine.security.permissions import permission_modes

        wants_more = permission_modes.normalise(request.permission_mode) in (permission_modes.FULL,
                                                                              permission_modes.ACCEPT_EDITS,
                                                                              permission_modes.AUTO)
        blocked = (request.full_access or wants_more or conversation.get("permission_mode") != permission_modes.ASK) \
            and toolbox.blocks(toolbox.policy_for_conversation(self._services, conversation), "full_access")
        mode = permission_modes.turn_mode(request, conversation, created,
                                          permission_modes.profile_for(self._services, conversation), blocked,
                                          permission_modes.auto_enabled(self._services.settings))
        request.plan_mode, request.full_access, request.permission_mode = mode.plan_mode, mode.full_access, mode.mode
        return mode

    def _turn_profile(self, request: ChatTurnRequest, conversation: bool = False):
        """
        The behaviour profile of the turn: the chat's profile, or the persona's, with the persona and output style
        directives. conversation=True (a conversation turn, never a coding one): the default output style of the
        conversation turns (agent.default_output_style_conversation) when the request chose none.
        """
        services = self._services
        default_style = conversation_default_style(
            getattr(services.settings.agent, "default_output_style_conversation", ""), conversation)
        return effective_profile(services.profiles, services.personas, request.profile, request.persona,
                                 request.user_id, request.voice_mode,
                                 styles=getattr(services, "output_styles", None), style_id=request.output_style,
                                 default_style_id=default_style)

    def _record_user_message(self, request: ChatTurnRequest, conversation_id: str) -> str:
        """Saves (or reuses) the user message; returns the text of the request."""
        store = self._services.conversations
        messages = chat_messages(store, conversation_id)

        short_term = self._services.short_term_memory
        if request.edit_message_id:
            # The edited message and what follows it remain as an alternative branch (browsable with < 1/2 >)
            short_term.invalidate_from(conversation_id, store.archive_branch(conversation_id, request.edit_message_id))
        elif request.regenerate:
            last_user = next((m for m in reversed(messages) if m["role"] == "user"), None)
            if not last_user:
                return ""
            # The current answer is not deleted: it becomes a version that can be consulted (< 1/2 >)
            short_term.invalidate_from(conversation_id, store.archive_answer_variant(conversation_id, last_user))
            return last_user["content"]

        attachments = self._owned_attachments(request.attachment_ids, conversation_id)
        attachments += self._message_cards(request)
        # Approved plan: the plan text becomes the task of a normal turn
        text = approved_plan_message(request.message) if request.plan_approved else request.message
        store.add_message(conversation_id, "user", text, attachments=attachments)
        if request.resume_request:           # resume turn: the original request drives tools, coding mode and memory
            return f"{request.resume_request}\n\n{text}"
        return text

    async def _route(self, request: ChatTurnRequest, conversation_id: str, user_text: str,
                     project_open: bool | None = None) -> tuple[str, str | None, dict]:
        """
        The routing choice (_route_choice), then the precision policy (engine/llm/residency/precision.py,
        ollama.precision_variant): "prefer" runs the installed higher-precision variant of the same model that fits;
        the default "suggest" never changes the model (one advice line per model in the log).
        """
        from engine.llm.residency.precision import turn_model

        model, note, part = await self._route_choice(request, conversation_id, user_text, project_open)
        from engine.security.auth.user_groups import model_gate
        gated = await asyncio.to_thread(model_gate, self._services, getattr(request, "user_id", None), model)   # FEAT-19
        if gated != model:
            note = msg("Model {model}: the one your groups allow", model=gated)
            model, part = gated, {**part, "group_model": gated}
        variant, variant_note = await turn_model(self._services, model)
        if variant != model:
            part = {**part, "precision_variant": variant}
            return variant, variant_note if not note else f"{note}. {variant_note}", part
        return model, note, part

    async def _route_choice(self, request: ChatTurnRequest, conversation_id: str, user_text: str,
                            project_open: bool | None = None) -> tuple[str, str | None, dict]:
        """
        (model, status note, routing part of the run): the model chosen by the user, or (model "auto") the one the
        router indicates, plus what the run keeps of the decision and the escalation from the previous outcome
        (engine/agents/strategy/route_outcomes.py). router.coding_to_agent_model: a coding request goes to the agent
        model from the first step (still subject to the cost-aware check below); project_open None = read from the chat.
        """
        services = self._services
        task_store = getattr(self, "task_store", None)
        previous = route_outcomes.previous_route(task_store, conversation_id) if task_store is not None else {}
        router_settings = services.settings.router
        # The user's message corrects the answer of an "auto" fast-model turn: a signal, and (escalation on) the agent
        correction = (not request.regenerate and route_outcomes.after_fast_auto(previous, router_settings.fast_model)
                      and route_outcomes.is_correction(user_text, self._previous_answer(conversation_id)))

        def part(model: str, reason: str, auto: bool = True, escalated: str | None = None) -> dict:
            return route_outcomes.route_part(auto=auto, model=model, reason=reason, fast_model=router_settings.fast_model,
                                             agent_model=router_settings.agent_model, previous=previous,
                                             regenerate=bool(request.regenerate), escalated=escalated,
                                             correction=correction)

        # Recipes (goose_model) and custom assistants: a model chosen in the chat wins; their own model (installed,
        # fitting this computer) applies only when the chat model is "Auto" or no chat chose one (an unattended recipe
        # run). An agent FILE's frontmatter model applies over the chat's choice too (owner 2026-11-06), when it is
        # installed, has tool support and fits; otherwise the chat's model, with a log line (custom/turn.py)
        from engine.agents.custom.turn import agent_model, own_model_wins
        definition = getattr(request, "agent_definition", None)
        if request.model and request.model != AUTO_MODEL:
            if own_model_wins(definition) and (own := await agent_model(services, definition)) is not None:
                if own.has_tools:
                    return own.name, None, part(own.name, "custom agent model", auto=False)
                logger.info("Custom agent %s: its model %s has no tool support: the chat's model %s runs it",
                            definition.name, own.name, request.model)
            return request.model, None, part(request.model, "chosen", auto=False)
        chosen = await agent_model(services, definition)
        if chosen is not None:                     # custom agent / recipe with an installed model of its own
            return chosen.name, None, part(chosen.name, "custom agent model", auto=False)
        assistant_model = self._turn_profile(request).model
        if assistant_model and await services.models.get(assistant_model):
            return assistant_model, None, part(assistant_model, "assistant model", auto=False)   # custom assistant
        loaded = await self._loaded_for_network(request)      # a network user: the model already in memory
        if loaded:
            return loaded, None, part(loaded, "network user: the model already loaded")
        requested = request.model or services.settings.ollama.default_model
        if requested != AUTO_MODEL:
            return requested, None, part(requested, "chosen", auto=False)
        if not services.router or request.effort == "fast":
            fast_model = router_settings.fast_model
            talk = await self._conversation_model(user_text, conversation_id,
                                                  self._project_open(request, conversation_id),
                                                  person=self._person_talk(request))
            if talk:
                return talk, None, part(talk, "personal conversation")
            return fast_model, None, part(fast_model, "fast effort")      # fast effort: always the fast model
        if request.effort in ("deep", HEAVY_EFFORT):
            agent_model = router_settings.agent_model
            if routable(services, await services.models.get(agent_model), request.restricted):
                return agent_model, msg("Model chosen: {model} (in-depth answer)", model=agent_model), part(agent_model, "in-depth answer")
        if route_outcomes.enabled(services.settings):
            # The fast model's answer is regenerated or corrected, or its previous turn failed: this turn goes to the
            # agent model
            escalated = route_outcomes.escalation(previous, bool(request.regenerate), services.router.fast_model,
                                                  correction)
            agent_model = services.router.agent_model
            if escalated and routable(services, await services.models.get(agent_model), request.restricted):
                reason, cause = escalated
                logger.info("Router: %s (escalation: %s)", agent_model, cause)
                return (agent_model, msg("Model chosen: {model} ({reason})", model=agent_model, reason=reason),
                        part(agent_model, reason, escalated=cause))
        messages = chat_messages(services, conversation_id)
        last_user = next((m for m in reversed(messages) if m["role"] == "user"), {})
        previous_assistant = next((m for m in reversed(messages) if m["role"] == "assistant" and m.get("model")), {})
        available = {m.name for m in await services.models.list_models() if runs_locally(m)
                     or (m.source == "remote" and routable(services, m, request.restricted))}
        from engine.llm.catalogue.model_router import REASON_CODING, RoutingDecision
        if (getattr(router_settings, "coding_to_agent_model", False) and services.router.agent_model in available
                and _coding_request(user_text, self._project_open(request, conversation_id) if project_open is None
                                    else project_open, self._person_talk(request))):
            decision = RoutingDecision(services.router.agent_model, REASON_CODING)
        else:
            decision = await services.router.choose(user_text, last_user.get("attachments") or [],
                                                    previous_assistant.get("model"), available)
        # The fast model is loaded and the agent model cannot stay beside it: a switch must be worth its measured cost
        from engine.llm.catalogue import route_cost
        # ... except a coding turn with pasted pictures whose agent model sees them: it reads them itself
        kept = None if await _coding_sees_pictures(services, decision, last_user) else await route_cost.keep_resident(
            services, decision.reason, decision.model, services.router.fast_model, services.router.agent_model)
        if kept is not None:
            decision = RoutingDecision(services.router.fast_model, route_cost.REASON_KEPT)
        if decision.model == services.router.fast_model and kept is None:    # kept: a task the router sent on
            talk = await self._conversation_model(user_text, conversation_id, bool(
                self._project_open(request, conversation_id) if project_open is None else project_open),
                person=self._person_talk(request))
            if talk:
                decision = RoutingDecision(talk, mark("personal conversation"))
        logger.info("Router: %s (%s)", decision.model, decision.reason)
        return (decision.model, msg("Model chosen: {model} ({reason})", model=decision.model, reason=decision.reason),
                part(decision.model, decision.reason))

    async def _loaded_for_network(self, request: ChatTurnRequest) -> str:
        """router.network_uses_loaded_model (the owner, 2026-11-06: "essendo in rete ... deve usare il motore caricato
        ... per risparmiare le risorse del mio computer che fa da server"): a network user with the model on Auto uses
        the chat model already loaded, never one loaded for him ("" when off, chosen, or none is loaded)."""
        services = self._services
        if not (request.restricted and getattr(services.settings.router, "network_uses_loaded_model", False)):
            return ""
        if request.model and request.model != AUTO_MODEL:
            return ""
        residency = getattr(services, "residency", None)
        try:
            resident = await residency.resident_model() if residency is not None else None
        except Exception:                                # a help: the usual route decides
            return ""
        return resident.name if resident is not None and await services.models.get(resident.name) else ""

    async def _conversation_model(self, user_text: str, conversation_id: str, project_open: bool = False,
                                  person: bool = False) -> str:
        """router.conversation_model for a CONVERSATION the fast model would take, "" when it keeps the fast model:
        not set or not installed, the turn has images or asks for the camera or the microphone (the fast model sees
        images), or it is work: a coding request (2026-11-05: "fix parser.py" went to the conversation model)."""
        services = self._services
        name = str(getattr(services.settings.router, "conversation_model", "") or "")
        if not name or name == services.settings.router.fast_model or _coding_request(user_text, project_open, person):
            return ""
        from engine.agents.loop.sense_consent import ASKED
        if ASKED.search(user_text or ""):
            return ""
        try:
            last_user = next((m for m in reversed(chat_messages(services, conversation_id))
                              if m["role"] == "user"), {})
            if any(str(a.get("kind") or "") in ("image", "video", "file") or str(a.get("mime") or "").startswith("image")
                   for a in last_user.get("attachments") or []):
                return ""
            return name if await services.models.get(name) else ""
        except Exception as exc:
            logger.debug("Conversation model not checked: %s", exc)
            return ""

    def _previous_answer(self, conversation_id: str) -> str:
        """The last assistant answer before the user's current message ("" when there is none)."""
        try:
            messages = chat_messages(self._services, conversation_id)
        except Exception as exc:
            logger.debug("Previous answer not read: %s", exc)
            return ""
        seen_user = False
        for message in reversed(messages):
            if message["role"] == "user":
                seen_user = True
            elif message["role"] == "assistant" and seen_user and (message.get("content") or "").strip():
                return message.get("content") or ""
        return ""

    async def _resolve_auto_effort(self, request: ChatTurnRequest, conversation: dict, user_text: str,
                                   emit) -> DifficultyDecision | None:
        """
        Effort "auto": a cheap estimate of the request (no model call, engine/agents/strategy/difficulty.py) chooses the effort
        of this turn, a minimum verification level for code and maybe suggests "Plan first" (never forced).
        The request is updated in place (the journal keeps "auto" for a resume); explicit efforts are untouched.
        """
        if (request.effort or "").strip().lower() != AUTO_EFFORT:
            return None
        services = self._services
        try:
            messages = chat_messages(services, conversation["id"])
            last_user = next((m for m in reversed(messages) if m["role"] == "user"), None)
            history = messages[:messages.index(last_user)] if last_user else messages
            project_root = None if request.restricted else self._code_folder(conversation)
            effort, decision = await asyncio.to_thread(
                resolve_effort, AUTO_EFFORT, user_text, attachments=(last_user or {}).get("attachments") or [],
                history=history, project_root=project_root, plan_mode=request.plan_mode or request.plan_approved,
                person_chat=self._person_talk(request))
        except Exception as exc:                       # the estimate is a help: normal effort as before
            logger.warning("Automatic effort not estimated: %s", exc)
            request.effort = "normal"
            return None
        request.effort = effort
        if request.verification is None and decision is not None:
            configured = getattr(services.settings.agent, "verification", None)
            request.verification = auto_verification_level(decision, configured) or request.verification
        logger.info("Auto effort: %s (%s, score %s)", effort, decision.reason if decision else "-", decision.score if decision else "-")
        if decision is not None:
            from engine.agents.runs import activity
            tracker = activity.current()
            if tracker is not None and isinstance(getattr(tracker, "turn_extra", None), dict):
                tracker.turn_extra["effort"] = decision.as_stats()      # stored with the turn statistics of the answer
            await emit(stream_events.status(decision.status))
            if decision.suggest_plan and not request.plan_mode and not request.plan_approved:
                await emit(stream_events.status(plan_suggestion()))
        return decision

    def _person_talk(self, request: ChatTurnRequest) -> bool:
        """A person answering the turn as herself (engine/coding/turn/work_talk.py): never in CarlEgid, which has no
        persons, only its Entity; kept as the one seam the turn's coding decisions read."""
        return False

    def _message_cards(self, request: ChatTurnRequest) -> list[dict]:
        """Cards of the user message: a shared location (validated) and the remote channel it was written on."""
        from engine.integrations.channels.cards import channel_card, sanitize_user_cards

        cards = sanitize_user_cards(request.cards)
        if request.channel:
            adapter = getattr(getattr(self._services, "channels", None), "get", lambda name: None)(request.channel)
            cards.append(channel_card(request.channel, getattr(adapter, "label", None) or request.channel.capitalize()))
        if request.callback:                     # set by the scheduler only (scheduler/callbacks.py)
            cards.append(dict(request.callback))
        if request.chat_message:                 # set by chat_links only: the message from another chat that woke it
            cards.append(dict(request.chat_message))
        if request.background_task:              # set by background_wake only: the finished tasks that woke it
            card = dict(request.background_task)
            results = card.pop("result_cards", None) or []           # their result cards (a container task's comparison)
            cards += [card, *(dict(result) for result in results if isinstance(result, dict))]
        return cards

    def _owned_attachments(self, file_ids: list[str], conversation_id: str) -> list[dict]:
        """Only the files uploaded in THIS chat can be attached to it."""
        files = (self._services.files.get(file_id) for file_id in file_ids or [])
        return [f for f in files if f and f.get("conversation_id") == conversation_id]

    def _last_user_message_time(self, conversation_id: str) -> str | None:
        messages = chat_messages(self._services, conversation_id)
        last_user = next((m for m in reversed(messages) if m["role"] == "user"), None)
        return last_user["created_at"] if last_user else None

    def _project_open(self, request: ChatTurnRequest, conversation_id: str) -> bool:
        """A code folder is open for this chat (a restricted turn never counts); never raises."""
        if getattr(request, "restricted", False):
            return False
        try:
            conversation = self._services.conversations.get_conversation(conversation_id)
            return bool(conversation) and self._code_folder(conversation) is not None
        except Exception as exc:
            logger.debug("Code folder not read for routing: %s", exc)
            return False

    def _code_folder(self, conversation: dict) -> Path | None:
        """
        Code folder open for this chat (open_project) or for its project; while the chat runs in an isolated worktree
        (engine/coding/workspace/chat_worktree.py) the copy instead, so the user's own folder is never touched.
        """
        folder = conversation.get("code_folder")
        if not folder and conversation.get("project_id"):
            project = self._services.projects.get(conversation["project_id"])
            folder = project.get("folder") if project else None
        path = Path(folder) if folder else None
        path = path if path and path.is_dir() else None
        if path is not None:
            from engine.coding.workspace.chat_worktree import active_root
            return active_root(self._services, conversation, path) or path
        return path


def _coding_request(user_text: str, project_open: bool, person: bool = False) -> bool:
    """The keyword rules of a coding request (engine/coding/turn/task_detection.py; in a person's chat the talk about
    one's own work is not one, engine/coding/turn/work_talk.py); never raises."""
    try:
        from engine.coding.turn.work_talk import coding_request
        return bool(coding_request(user_text, project_open=project_open, person=person))
    except Exception as exc:
        logger.debug("Coding routing check skipped: %s", exc)
        return False


async def _coding_sees_pictures(services: ModelAccess, decision, last_user: dict) -> bool:
    """
    A coding turn (router.coding_to_agent_model) whose message carries pictures, routed to an agent model with vision:
    it stays there (the main coding model reads the screenshot itself) instead of the loaded fast model the cost check
    may keep. An agent model without vision, or any other turn, keeps the usual route. Never raises.
    """
    from engine.llm.catalogue.model_router import REASON_CODING

    attachments = last_user.get("attachments") or []
    if decision.reason != REASON_CODING or not any(
            a.get("kind") == "image" or str(a.get("mime") or "").startswith("image/") for a in attachments):
        return False
    try:
        info = await services.models.get(decision.model)
    except Exception as exc:
        logger.debug("Agent model capabilities not read: %s", exc)
        return False
    return bool(info is not None and info.has_vision)
