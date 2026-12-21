"""
End of a chat turn: what is attached to the answer, what is recorded, what runs in the background.

Cards attached to the last answer (web sources, plan, automatic preview), the run of the turn in the task
store and its usage statistics, skills / lessons / project knowledge learned from the turn, the user's to-do
proposals, and the background work (title, corrections, memory extraction, recall indexing, short-term
summary). Nothing here delays the answer, and a failure never breaks the turn.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from pathlib import Path

from engine.agents.strategy import route_outcomes
from engine.agents.runs import task_store as runs
from engine.agents.chat.request import ChatTurnRequest
from engine.agents.modes.plan_mode import looks_like_plan, plan_attachment
from engine.agents.chat.title_generator import fallback_title
from engine.agents.runs.transcripts import SUMMARY_TOKEN_RESERVE
from engine.agents.runs.turn_journal import turn_options
from engine.agents.runs.turn_trace import TurnTrace
from engine.agents.virtual_context import decisions, decisions_why
from engine.core import stream_events
from engine.core.ids import new_id, utc_now_iso
from engine.llm.context.context_builder.window import session_index_reserve
from engine.memory.correction_learner import clean_user_text
from engine.storage.conversation_store import is_default_title
from engine.storage.temporary_chat import keeps_nothing
from engine.tools.orchestration.presentation import automatic_preview
from engine.storage.conversation_store.turn_snapshot import chat_messages

logger = logging.getLogger(__name__)

# Room a side call continuing the chat's prompt needs at the end (its request + its short answer), D86 (a)
SIDE_CALL_EXTENSION_TOKENS = 2500


def next_request(history: list[dict]) -> dict:
    """
    A stand-in for the request that will start the next turn (memory.next_cut_with_request): the next cut is simulated
    as the turn start makes it, with a new request after the answer (its note not yet saved), so the past turn's note
    goes as it will then (ollama.latest_note_only). Without it the simulation kept that note (~600 tokens) and cut 1-3
    messages past the real cut: the prepared summary was thrown away (measured 2026-12-21). Empty: the shortest
    request, the earliest cut it can make. Never stored, never in the messages left out (it is past the cut).
    """
    last = max((stored["seq"] for stored in history), default=0)
    return {"id": "#next-request", "seq": last + 1, "role": "user", "content": "", "created_at": utc_now_iso()}


def _log_background_failure(task: asyncio.Task) -> None:
    """Background work after a turn (titles, memories, indexing) must never fail silently or unretrieved."""
    if not task.cancelled() and task.exception() is not None:
        logger.warning("Background work after the turn failed: %r", task.exception())


class PostTurnMixin:
    """End of the turn (mixin of ChatRunner: the state is set in its __init__)."""

    async def _learn_skill(self, loop, user_text: str, user_id: str | None, conversation_id: str | None = None,
                           emit=None) -> None:
        """
        Task accomplished with a script: the script is PROPOSED as a reusable skill on a card (the user confirms:
        engine/memory/learning_proposals.py); without a chat to show the card (specialists) it is saved as before.
        """
        if not loop.successful_scripts or not self._services.skills or loop.tool_log[-1][1] is False:
            return
        script = loop.successful_scripts[-1]
        code = str(script.get("code", ""))
        if len(code.strip().splitlines()) < 5:
            return                          # too trivial to be a skill
        name = str(script.get("filename") or user_text[:40]).rsplit(".", 1)[0]
        try:
            if conversation_id and emit is not None:
                from engine.memory.learning_proposals import propose_skill
                await propose_skill(self._services, conversation_id, user_id, name, user_text[:300], code, emit)
            else:
                await self._services.skills.save(name, user_text[:300], code, user_id)
        except Exception as exc:
            logger.warning("Skill not proposed: %s", exc)

    def _begin_run(self, request: ChatTurnRequest, conversation_id: str,
                   git_head: str | None = None) -> "runs.TaskRecorder | None":
        """
        The run of this turn in the task store (Run page, durable task state). Never raises. git_head: read by the
        caller in a thread (a `git rev-parse` of up to 20 s blocked the event loop here; review 2026-10-29).
        """
        try:
            messages = chat_messages(self._services, conversation_id)
            last_user = next((m for m in reversed(messages) if m["role"] == "user"), None)
            options = {**turn_options(request), "verification": request.verification, "think": request.think,
                       "hints": request.hints, "git_head": self._git_head(conversation_id) if git_head is None else git_head}
            previous = (request.resume_state or {}).get("run") or {}
            run_id = self.task_store.begin_run(
                conversation_id, request.user_id,
                request_text=request.resume_request or (last_user or {}).get("content") or request.message,
                request_seq=(last_user or {}).get("seq"), request_message_id=(last_user or {}).get("id"),
                options=options, resumed_from=previous.get("id"))
            if previous.get("id") and previous.get("status") == runs.RUNNING:
                self.task_store.mark(previous["id"], runs.CRASH)       # cut and not recovered yet: it is over now
            return runs.TaskRecorder(self.task_store, run_id, conversation_id,
                                     file_reads=getattr(self._services, "file_reads", None))
        except Exception as exc:
            logger.warning("Run of the turn not recorded: %s", exc)
            return None

    def _git_head(self, conversation_id: str) -> str:
        """The commit the open project was at when the turn started ("" without a project or outside git)."""
        try:
            from engine.coding.repo_index.gitinfo import head_of

            conversation = self._services.conversations.get_conversation(conversation_id) or {}
            folder = conversation.get("code_folder")
            return head_of(Path(folder)) if folder else ""
        except Exception:
            return ""

    def _record_delegation(self, request, recorder, delegation_turn, conversation_id: str) -> None:
        """End of the turn: offers chosen / ignored and delegation outcomes on the run page; kept runs dropped."""
        if delegation_turn is None:
            return
        from engine.agents.delegation import offers as delegation_offers
        try:
            regenerate = bool(getattr(request, "regenerate", False))
            previous = delegation_offers.previous_part(self.task_store, conversation_id) if regenerate else None
            delegation_offers.record(recorder, delegation_turn, self._services.settings, previous, regenerate)
        finally:
            delegation_turn.close()

    def _finish_run(self, recorder, loop, status: str, detail: str, error) -> None:
        if recorder is None:
            return
        if status == runs.FINISHED and loop is not None and loop.stop_reason and loop.stop_reason != runs.FINISHED:
            status = loop.stop_reason                    # step limit, stuck, strategy stop, question to the user
        route_outcomes.record_outcome(recorder, loop, status)   # what the next routing decision reads
        meta = {}
        trace = getattr(loop, "trace", None)
        if trace is not None and getattr(trace, "written", False) and trace.path is not None:
            meta["trace_files"] = [trace.path.name]
        phases = trace.phases() if isinstance(trace, TurnTrace) else None
        if phases:                                       # where the time went (phase_split.py): the Run page's bar
            recorder.set_part("phases", phases)
        recorder.finish(status, detail, loop, error, **meta)

    async def _record_turn_outcome(self, request: ChatTurnRequest, recorder, loop, status: str) -> None:
        """
        Measurement only (no prompt changes): the turn counted in the model x task table (engine/llm/catalogue/model_tasks.py),
        a regenerated previous answer amended into a failure, the trajectory label of a coding turn
        (engine/agents/runs/trajectory_labels.py, agent.trajectory_labels) and its outcome per harness profile
        (engine/agents/strategy/harness_choice.py) with its cost to an accepted change (engine/agents/runs/solution_cost.py).
        Never raises.
        """
        if recorder is None or keeps_nothing():          # a temporary chat's turn is never measured
            return
        from engine.agents.runs import trajectory_labels
        from engine.llm.catalogue import model_tasks

        try:
            if status == runs.FINISHED and loop is not None and loop.stop_reason and loop.stop_reason != runs.FINISHED:
                status = loop.stop_reason
            from engine.agents.runs import solution_cost
            from engine.agents.strategy import harness_choice
            if request.regenerate:
                earlier = [run for run in self.task_store.runs(recorder.conversation_id) if run["id"] != recorder.run_id]
                if earlier:
                    model_tasks.amend_run(self._services, self.task_store, earlier[-1]["id"], "regenerated")
                    harness_choice.amend_run(self._services, self.task_store, earlier[-1]["id"], "regenerated")
                    solution_cost.amend_run(self._services, earlier[-1]["id"], "regenerated")
                    from engine.agents.runs import delivery_outcome     # EV-7: the delivered change was reopened
                    delivery_outcome.on_regenerated(self._services, self.task_store, earlier[-1]["id"])
            await model_tasks.record_turn(self._services, self.task_store, recorder.run_id, loop, status,
                                          documents=bool(getattr(request, "documents_only", False)))
            trajectory_labels.record_label(self._services, self.task_store, recorder.run_id, status, loop)
            # coding turns: passed / failed and time per harness profile (engine/agents/strategy/harness_choice.py)
            counted = await harness_choice.record_turn(self._services, recorder, loop, status, self.task_store)
            # seconds per phase, accepted or not, and the strategies the turn ran with (the strategy selector's input,
            # engine/agents/strategy/selector/): the JSON write off the event loop
            entry = await asyncio.to_thread(solution_cost.record_turn, self._services, recorder, loop, status,
                                            (counted or {}).get("machine") or "")
            if (entry or {}).get("outcome") == solution_cost.ACCEPTED:     # LAB-4: what the verified fix really changed
                from engine.coding.analysis.localization import fix_records
                await asyncio.to_thread(fix_records.record_turn, self._services, request.user_id, loop, entry, recorder)
        except Exception as exc:
            logger.debug("Turn outcome not recorded: %s", exc)

    def _record_usage(self, request: ChatTurnRequest, conversation_id: str, model, loop, coding_task: bool,
                      started_at: str, seconds: float) -> None:
        """One row of usage statistics per answered turn (never lets a statistics error break the turn)."""
        if loop is None or model is None or not self._services.usage or keeps_nothing():
            return
        try:
            self._services.usage.record_turn(
                conversation_id, request.user_id, model.name, started_at, seconds, loop.steps,
                len(loop.tool_log), sum(1 for _, ok in loop.tool_log if not ok), loop.prompt_tokens, loop.output_tokens,
                coding_task, request.effort)
        except Exception as exc:
            logger.warning("Usage statistics not recorded: %s", exc)

    async def _attach_sources(self, conversation_id: str, final_text: str, emit) -> None:
        """Web sources cited (or read) in the turn: attached to the last answer, shown as clickable pills."""
        items = self._services.sources.for_conversation(conversation_id).for_answer(final_text)
        self._services.sources.end_turn(conversation_id)
        if not items:
            return
        messages = chat_messages(self._services, conversation_id)
        last_assistant = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
        if not last_assistant:
            return
        sources = {"id": new_id(), "kind": "sources", "name": "sources", "items": items}
        self._services.conversations.append_attachment(last_assistant["id"], sources)
        await emit(stream_events.attachment(sources))

    async def _attach_evidence(self, conversation_id: str, grounding_report, documents_only: bool, emit) -> list:
        """Document evidence of the turn (searches, excerpts with ranks, citations, document check): a card on the answer.
        Returns the searches it took (EV-3's evidence label reads them)."""
        from engine.knowledge.evidence import evidence_card, grounding_summary

        registry = getattr(self._services.knowledge, "evidence", None)
        if registry is None:
            return []
        records = registry.take(conversation_id)
        card = evidence_card(records, grounding_summary(grounding_report, documents_only), documents_only)
        if card is None:
            return records
        messages = chat_messages(self._services, conversation_id)
        answer = next((m for m in reversed(messages) if m["role"] == "assistant" and not str(m.get("content") or "").startswith("> **")),
                      None)
        if not answer:
            return records
        self._services.conversations.append_attachment(answer["id"], card)
        await emit(stream_events.attachment(card))
        return records

    async def _attach_plan(self, conversation_id: str, final_text: str, emit) -> None:
        """Plan mode: the final answer becomes a plan card (approve / edit / discard) attached to it."""
        if not looks_like_plan(final_text):
            return                                       # a question to the user or an error: nothing to approve
        messages = chat_messages(self._services, conversation_id)
        last_assistant = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
        if not last_assistant:
            return
        plan = plan_attachment(final_text, last_assistant["id"])
        self._services.conversations.append_attachment(last_assistant["id"], plan)
        await emit(stream_events.attachment(plan))

    async def _show_automatic_preview(self, conversation_id: str, user_text: str, final_text: str, loop, emit) -> None:
        """Opens the preview if the user wanted to see a video and the model only wrote the link."""
        if any(f.get("kind") == "preview" for f in loop.produced_previews):
            return
        preview = automatic_preview(user_text, final_text, loop.tool_outputs)
        if not preview:
            return
        messages = chat_messages(self._services, conversation_id)
        last_assistant = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
        if last_assistant:
            self._services.conversations.append_attachment(last_assistant["id"], preview)
        await emit(stream_events.StreamEvent("preview", {"preview": preview}))
        await emit(stream_events.attachment(preview))

    async def _knowledge_from_turn(self, loop, tool_context, user_text: str, emit) -> None:
        """Strategy resets and regressions of a coding turn -> Decisions / Incidents proposals (never written silently)."""
        try:
            from engine.coding.turn.project_knowledge import propose_from_turn
            await propose_from_turn(self._services, loop, tool_context, user_text, emit)
        except Exception as exc:                            # a help: never breaks the turn
            logger.warning("Project knowledge proposals not created: %s", exc)

    async def _user_actions_after_turn(self, request: ChatTurnRequest, conversation: dict, user_text: str,
                                       final_text: str, loop, emit) -> None:
        """Hand-offs of the answer -> "Add to your to-do list?" cards; "remind me" -> items at once (a help only)."""
        try:
            from engine.memory.user_actions import after_turn
            await after_turn(self._services, conversation["id"], request.user_id, user_text, final_text, emit,
                             tool_names=[name for name, _ in loop.tool_log], project_id=conversation.get("project_id"),
                             reminders=not request.autonomous)
        except Exception as exc:
            logger.warning("To-do proposals not created: %s", exc)

    # ------------------------------------------------------------------ #
    # Pre-turn and post-turn helpers (nothing here delays the answer)
    # ------------------------------------------------------------------ #

    def _spawn_background(self, coroutine) -> asyncio.Task:
        task = asyncio.create_task(coroutine)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        task.add_done_callback(_log_background_failure)
        return task

    async def _update_summary(self, conversation_id: str, transcript, model, build_prompt, tools: list) -> None:
        """
        After the turn (never before the answer), and only when the window cut moves:
          1. messages that already left the window during the turn and are not summarised: summary updated now;
          2. the cut the NEXT turn start will make (simulated on a copy of the window decisions): its summary is
             prepared now and adopted only when that cut really happens, so the summary changes together with
             the trimming of the history (the prompt prefix changes once, not twice).
        One update per chat at a time: the next turn's waits for this one, and a newer one supersedes one still
        waiting (ShortTermMemory.serial_update; measured 2026-12-21, two updates of a long chat folded it side by side).
        """
        services = self._services
        if not hasattr(services.context_builder, "window_state"):
            return
        serial = getattr(services.short_term_memory, "serial_update", None)
        update = lambda: self._fold_and_prepare(conversation_id, transcript, model, build_prompt, tools)  # noqa: E731
        try:
            await (serial(conversation_id, model.name, update) if serial is not None else update())
        except Exception as exc:
            logger.warning("Summary update after the turn failed: %s", exc)

    async def _fold_and_prepare(self, conversation_id: str, transcript, model, build_prompt, tools: list) -> None:
        """The update of _update_summary (its inputs read when it runs: history, window, stored summary)."""
        services = self._services
        builder, short_term = services.context_builder, services.short_term_memory
        try:
            # read in a thread: the chat's messages and notes are a database read (200-280 ms on the loop for a
            # long chat, measured in the loop-stall log 2026-10-26)
            history = await asyncio.to_thread(transcript._history) if hasattr(transcript, "_history") else \
                await asyncio.to_thread(chat_messages, services, conversation_id)
            state = builder.window_state(conversation_id, model.name)
            dropped = [m for m in history if m["seq"] < state.cut_seq] if state.initialized else []
            if short_term.needs_update(conversation_id, dropped):
                await short_term.summary_for(conversation_id, dropped, main_model=model.name, wait=True)
            parts = await build_prompt()
            num_ctx, reserved = await self._planned_context(model, parts, tools,
                                                            self._reply_tokens.get(conversation_id))
            decisions_on = getattr(transcript, "pin_decisions", False)     # its room, as the next turn start keeps it
            budget = builder.history_budget(model, parts.stable, num_ctx) - SUMMARY_TOKEN_RESERVE - reserved
            budget -= decisions.room(history, budget) if decisions_on else 0   # as the next turn start computes it
            preview_key = f"{conversation_id}#next-turn"
            preview = builder.window_state(preview_key, model.name)
            preview.__dict__.update(copy.deepcopy(state.__dict__))
            reasoning = transcript.reasoning_argument() if hasattr(transcript, "reasoning_argument") else {}
            ahead = history
            if getattr(services.settings.memory, "next_cut_with_request", False) is True:
                ahead = [*history, next_request(history)]
                if preview.session_index:            # the room the turn start keeps for the chat's session index
                    budget -= session_index_reserve(budget)
            split = await builder.convert_and_split(ahead, model, budget, state_key=preview_key, turn_start=True,
                                                    **reasoning)
            if short_term.needs_update(conversation_id, split.dropped_stored):
                await short_term.prepare_next(conversation_id, split.dropped_stored, main_model=model.name)
            if decisions_on and split.dropped_stored and decisions_why.wanted(services.settings):
                # "deterministic+model": the next cut's decisions condensed while the chat is idle (a D86 side call)
                self._spawn_background(decisions_why.refine(services, conversation_id, split.dropped_stored, model.name))
        except Exception as exc:
            logger.warning("Summary update after the turn failed: %s", exc)

    @staticmethod
    def _chat_prefix_provider(loop):
        """
        D86 (a): the chat's prompt as the next turn will start it (system, tools, history up to the final answer),
        built exactly like the steps of the turn (AgentLoop._step_messages, as side_query does). A side call that
        appends its request to it leaves the cached prefix in place for the next turn on full-attention models.
        """
        async def provider() -> dict | None:
            if loop is None or not hasattr(loop, "_step_messages"):
                return None
            parts = await loop._prompt_parts()
            options, messages = await loop._step_messages(parts, loop._turn_note_for(parts),
                                                          extra_tokens=SIDE_CALL_EXTENSION_TOKENS)
            if not messages or messages[-1].get("role") != "assistant":
                return None                              # the turn did not end with an answer: nothing to continue
            return {"messages": messages, "tools": loop._tool_schemas(), "options": dict(options)}

        return provider

    async def _learn_lessons(self, solved_errors, user_id: str | None, main_model: str) -> None:
        services = self._services
        aux = services.settings.ollama.title_model
        residency = getattr(services, "residency", None)
        if residency is None:
            await services.lessons.learn(services.ollama, aux, solved_errors, user_id)
            return

        async def run(choice) -> None:
            await services.lessons.learn(services.ollama, choice.model, solved_errors, user_id)

        await residency.run_aux(aux, run, main_model=main_model, yields=True)

    async def _write_title(self, conversation_id: str, provisional: str, user_text: str, final_text: str,
                           main_model: str | None) -> None:
        """Model title, written after the answer; it replaces the provisional one unless the user renamed the chat."""
        services = self._services
        generator = services.title_generator
        try:
            if hasattr(generator, "generate_when_possible"):
                title = await generator.generate_when_possible(user_text, final_text, main_model)
            else:
                title = await generator.generate(user_text, final_text)
        except Exception as exc:
            logger.warning("Automatic title not generated: %s", exc)
            return
        current = services.conversations.get_conversation(conversation_id)
        if title and current and current["title"] == provisional and title != provisional:
            services.conversations.update_conversation(conversation_id, title=title)

    async def _rule_note_before_answer(self, turn) -> str:
        """
        A rule in the user's message, recognised before the answer (correction_learner/early.py): saved now and
        named in the turn note, so the answer confirms it. "" when nothing is learned in this turn.
        """
        services, request = self._services, turn.request
        if (not turn.learn or request.autonomous or not turn.conversation
                or not getattr(services.settings.memory, "learn_corrections", True)):
            return ""
        if getattr(turn.written_for, "mode", "") == "correction":    # SG-10: an audience corrected, never a rule
            self.__dict__.setdefault("_audience_corrections", {})[turn.conversation_id] = turn.written_for
            return ""                                    # handled after the turn (written_for/standing.py)
        try:
            if getattr(self, "_corrections", None) is None:
                from engine.memory.correction_learner import CorrectionLearner
                self._corrections = CorrectionLearner(services)
            can_remember = any(getattr(tool, "name", "") == "remember" for tool in turn.tools or [])
            return await self._corrections.before_turn(turn.conversation_id, clean_user_text(turn.user_text), turn.emit,
                                                       request.user_id, can_remember)
        except Exception as exc:                                    # a help: never breaks the turn
            logger.warning("Rule before the answer failed: %s", exc)
            return ""

    async def _rule_note_for_interjection(self, conversation_id: str, text: str, emit) -> str:
        """
        A rule in a message sent while the turn ran ("parla con me sempre in italiano"): saved now, as the first
        message's rule is (_rule_note_before_answer), and named in a note so the next text confirms it. "" = none.
        """
        services = self._services
        if not getattr(services.settings.memory, "learn_corrections", True):
            return ""
        try:
            if getattr(self, "_corrections", None) is None:
                from engine.memory.correction_learner import CorrectionLearner
                self._corrections = CorrectionLearner(services)
            user_id = getattr(self, "_turn_users", {}).get(conversation_id)
            return await self._corrections.before_turn(conversation_id, clean_user_text(text), emit, user_id, True)
        except Exception as exc:                                    # a help: never breaks the turn
            logger.warning("Rule of a message sent during the turn not saved: %s", exc)
            return ""

    async def _learn_from_corrections(self, conversation: dict | None, user_text: str, final_text: str, emit,
                                      user_id: str | None, main_model: str | None) -> bool:
        """Post-turn hook of the correction learner; a failure never affects the turn."""
        services = self._services
        if not conversation or not getattr(services.settings.memory, "learn_corrections", True):
            return False
        try:
            if getattr(self, "_corrections", None) is None:
                from engine.memory.correction_learner import CorrectionLearner
                self._corrections = CorrectionLearner(services)
            project_root = self._code_folder(conversation)
            project = services.projects.get(conversation["project_id"]) if conversation.get("project_id") else None
            label = (project or {}).get("name") or (project_root.name if project_root else "")
            from engine.agents.intent.written_for import standing
            corrected = self.__dict__.get("_audience_corrections", {}).pop(conversation["id"], None)
            if await standing.propose(self._corrections, conversation["id"], user_text, corrected, emit, user_id):
                return True                              # SG-10: for that piece only, or proposed when standing
            from engine.memory import label_meanings
            if await label_meanings.propose(self._corrections, conversation["id"], user_text, emit, user_id,
                                            project_root, label):       # R25.7 (memory.label_meanings; off: False)
                return True
            return await self._corrections.after_turn(conversation["id"], user_text, final_text, emit, user_id, main_model,
                                                      project_root, label, self._spawn_background)
        except Exception as exc:
            logger.warning("Learning from corrections failed: %s", exc)
            return False

    async def _after_turn(self, conversation_id: str, user_text: str, final_text: str, emit, user_id: str | None = None,
                          main_model: str | None = None, learn: bool = True) -> None:
        """Title, then (unless memory is frozen for this turn) corrections, memory extraction and recall indexing."""
        services = self._services
        # his own words only: a channel's note ("[Message sent from Telegram: you cannot use the computer from
        # here...]") is the engine's, and the memory extractor took it for a fact of his (live 2026-11-02: "the user
        # cannot use the computer from his location")
        user_text = clean_user_text(user_text)
        conversation = services.conversations.get_conversation(conversation_id)
        if conversation and is_default_title(conversation["title"]):
            # Provisional title at once (first words of the request); the model title follows in the background
            provisional = fallback_title(user_text)
            services.conversations.update_conversation(conversation_id, title=provisional)
            await emit(stream_events.StreamEvent("title", {"conversation_id": conversation_id, "title": provisional,
                                                           "provisional": True}))
            self._spawn_background(self._write_title(conversation_id, provisional, user_text, final_text, main_model))
        if not learn:
            return
        from engine.memory.memory_extractor import learning_blocked
        if learning_blocked(getattr(services, "database", None), conversation_id):
            # Automation / scheduled-task chat (or a temporary one): nothing becomes a memory; still searchable
            if services.recall:
                self._spawn_background(services.recall.index_pending(conversation_id))
            return
        # Corrections and lasting preferences -> feedback memories (memory/correction_learner.py)
        correction = await self._learn_from_corrections(conversation, user_text, final_text, emit, user_id, main_model)
        if services.settings.memory.auto_extract:
            extra = {"skip_types": {"feedback"}} if correction else {}      # the correction learner owns that rule
            if getattr(services.memory_extractor, "proposals", False) is None:
                from engine.memory.proposals import proposal_store
                services.memory_extractor.proposals = proposal_store(services)   # inferred rules -> proposals
            self._spawn_background(services.memory_extractor.consolidate(conversation_id, user_text, final_text, user_id,
                                                                         main_model=main_model, **extra))
        if services.recall:
            # The exchange that just ended becomes searchable by the future chats (search_conversations)
            self._spawn_background(services.recall.index_pending(conversation_id))
