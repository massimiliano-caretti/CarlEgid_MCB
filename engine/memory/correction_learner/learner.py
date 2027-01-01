"""CorrectionLearner: corrections turned into rule proposals after the turn."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.core import stream_events
from engine.core.service_views import SettingsView
from engine.storage.conversation_store.turn_snapshot import chat_messages

if TYPE_CHECKING:
    from engine.app.container import EngineServices

from engine.memory.correction_learner.common import (
    LEARN_PROMPT,
    MAX_PENDING_NOTICES,
    MAX_RULE_CHARS,
    STATED_RULE,
    logger,
)
from engine.memory.correction_learner.rules import (
    LearnedRule,
    feedback_content,
    find_similar_feedback,
    parse_rule,
    save_feedback,
)
from engine.memory.correction_learner.generalise import differs
from engine.memory.correction_learner.signals import (
    CorrectionSignal,
    clean_user_text,
    detect_correction,
    heuristic_rule,
    proposal_text,
)


@dataclass
class _Job:
    conversation_id: str
    user_id: str | None
    signal: CorrectionSignal
    user_text: str
    reply: str
    previous: str
    project: Path | None
    project_label: str
    provisional_id: str | None = None
    provisional_previous: dict | None = None
    main_model: str | None = None
    propose: bool = False                 # implicit correction: the result is a proposal, never a saved rule
    proposal_id: str | None = None        # proposal already shown with the user's words (the model rewords it)
    acknowledged: bool = False            # saved before the answer, which confirmed it to the user (early.py)
    own: str = ""                         # the user's own words of the rule (generalise.py checks the rewrite on them)


PROPOSAL_NOTICE = "rule_proposal"         # queued notice: a proposal written in the background, shown next turn


def implicit_mode(services: SettingsView) -> str:
    """memory.implicit_corrections: propose (default) | off."""
    value = str(getattr(services.settings.memory, "implicit_corrections", "propose") or "propose").lower()
    return "off" if value in ("off", "false", "no", "0") else "propose"


@dataclass
class CorrectionLearner:
    services: "EngineServices"
    _notices: dict[str | None, list[stream_events.StreamEvent]] = field(default_factory=dict)
    _checkpoints: dict[str, dict[int, str]] = field(default_factory=dict)
    _plans_seen: set[str] = field(default_factory=set)
    early: dict[str, Any] = field(default_factory=dict)   # conversation -> the rule saved before its answer (early.py)

    # ---------------------------------------------------------------- before the answer
    async def before_turn(self, conversation_id: str, user_text: str,
                          emit: Callable[[stream_events.StreamEvent], Awaitable[None]], user_id: str | None,
                          can_remember: bool) -> str:
        """The turn note about a rule in the user's message, so the answer can confirm it ("" = none)."""
        from engine.memory.correction_learner.early import before_answer

        return await before_answer(self, conversation_id, user_text, emit, user_id, can_remember)

    # ---------------------------------------------------------------- notices
    def queue_notice(self, user_id: str | None, event: stream_events.StreamEvent) -> None:
        queue = self._notices.setdefault(user_id, [])
        queue.append(event)
        del queue[:-MAX_PENDING_NOTICES]

    def take_notices(self, user_id: str | None) -> list[stream_events.StreamEvent]:
        return self._notices.pop(user_id, [])

    # ---------------------------------------------------------------- signals
    def implicit_signal(self, conversation_id: str, messages: list[dict]) -> CorrectionSignal | None:
        """Undo of the assistant's changes (checkpoint restored) or a plan discarded since the last turn."""
        signal = None
        store = getattr(self.services, "checkpoints", None)
        if store is not None:
            try:
                current = {point["id"]: str(point.get("label") or "") for point in store.list(conversation_id)}
            except Exception:
                current = None
            if current is not None:
                before = self._checkpoints.get(conversation_id)
                if before is not None and set(before) - set(current):
                    signal = CorrectionSignal("implicit", "the user undid the assistant's changes to the files "
                                              "(restored an earlier checkpoint)", "")
                    signal.reverted = [before[number] for number in sorted(set(before) - set(current)) if before[number]]
                self._checkpoints[conversation_id] = current
        # The assistant message before the current request: a plan the user discarded
        previous = _previous_assistant(messages)
        for attachment in (previous or {}).get("attachments") or []:
            if (isinstance(attachment, dict) and attachment.get("kind") == "plan" and attachment.get("status") == "discarded"
                    and attachment.get("id") not in self._plans_seen):
                self._plans_seen.add(str(attachment.get("id")))
                signal = signal or CorrectionSignal("implicit", "the user discarded the plan the assistant proposed",
                                                    str(attachment.get("text") or "")[:400])
        return signal

    # ---------------------------------------------------------------- after a turn
    async def after_turn(self, conversation_id: str, user_text: str, final_text: str,
                         emit: Callable[[stream_events.StreamEvent], Awaitable[None]], user_id: str | None,
                         main_model: str | None, project_root: Path | None, project_label: str,
                         spawn: Callable[[Any], Any]) -> bool:
        """
        Called at the end of every turn. Shows the notices learned in the background since the last turn,
        then looks for a correction in this exchange. Returns True when a correction was found (the memory
        extractor then leaves feedback to this module).
        """
        for event in self.take_notices(user_id):
            if event.type == PROPOSAL_NOTICE:
                await self._show_background_proposal(conversation_id, event.data, emit)
            else:
                await emit(event)
        from engine.agents.modes.plan_mode import APPROVED_PLAN_PREFIX
        try:
            from engine.assistant.scheduler.scheduler_service import AGENT_TASK_NOTE
        except Exception:                                       # pragma: no cover - optional component
            AGENT_TASK_NOTE = "[Scheduled task"
        if user_text.startswith(AGENT_TASK_NOTE[:30]):
            return False                                        # automatic task: nobody corrected anything
        messages = chat_messages(self.services, conversation_id)
        implicit = self.implicit_signal(conversation_id, messages)
        if implicit is not None and getattr(implicit, "reverted", None) and project_root is not None:
            await self._propose_incident(conversation_id, user_id, project_root, implicit.reverted, emit)
        signal = None if user_text.startswith(APPROVED_PLAN_PREFIX[:30]) else detect_correction(user_text)
        said = signal is not None                               # the user's words carry the correction
        if signal is None or (implicit is not None and not signal.strong):
            signal = implicit if signal is None else CorrectionSignal(
                "implicit", f"{implicit.reason}; {signal.reason}", signal.sentence)
        if signal is None:
            return False
        job = _Job(conversation_id, user_id, signal, clean_user_text(user_text), final_text,
                   (_previous_assistant(messages) or {}).get("content") or "", project_root, project_label,
                   main_model=main_model)
        from engine.memory.correction_learner.generalise import own_words
        if said:                                                # the user's words of the rule (generalise.py)
            job.own = own_words(signal.sentence, user_text) if signal.kind == "explicit" else ""
        if signal.kind == "implicit":
            # Curated learning: an implicit correction is only PROPOSED as a rule (saved when the user confirms it)
            if implicit_mode(self.services) == "off":
                return True
            job.propose = True
            stated = STATED_RULE in signal.reason             # the rule's own sentence, not the whole message
            wording = heuristic_rule(signal.sentence) if stated else proposal_text(user_text) if said else ""
            job.own = wording
            if wording:
                proposal = self._create_proposal(job, wording, "", "", "")
                job.proposal_id = proposal["id"]
                await self._show_proposal(conversation_id, proposal, emit)
            spawn(self.refine(job))
            return True
        from engine.memory.correction_learner.early import take_early

        early = take_early(self, conversation_id, signal.sentence) if signal.strong else None
        if early is not None:                                   # saved before the answer, which confirmed it
            job.provisional_id, job.provisional_previous, job.acknowledged = early.memory_id, early.previous, True
        elif signal.strong:
            try:
                learned = await save_feedback(self.services.long_term_memory, heuristic_rule(signal.sentence),
                                              feedback_content(heuristic_rule(signal.sentence)), user_id, conversation_id)
                job.provisional_id = learned.memory["id"]
                job.provisional_previous = learned.previous
                from engine.memory.correction_learner.forward import forward, with_count
                count = forward(conversation_id, user_id, learned.memory.get("description") or "")
                await emit(with_count(learned.notice(conversation_id), count))    # and to the agents at work
            except Exception as exc:
                logger.warning("Provisional rule not saved: %s", exc)
        if job.provisional_id is not None:                      # a rule code can check: offered as a hook (SG-5)
            from engine.memory.rule_hooks.offers import offer_after_rule
            await offer_after_rule(self.services, job.provisional_id, user_id, conversation_id, job.own, emit)
        spawn(self.refine(job))
        return True

    # ---------------------------------------------------------------- proposals
    def _create_proposal(self, job: _Job, rule: str, why: str, how: str, scope: str, **extra: Any) -> dict:
        from engine.memory.proposals import KIND_RULE, proposal_store

        store = proposal_store(self.services)
        existing = store.find_pending(job.user_id, KIND_RULE, rule)
        if existing is not None:
            return existing
        return store.create(KIND_RULE, job.user_id, job.conversation_id, rule[:MAX_RULE_CHARS], why=why, how=how,
                            scope=scope, project_root=str(job.project) if job.project else "",
                            project_label=job.project_label, reason=job.signal.reason, **extra)

    async def _show_proposal(self, conversation_id: str, proposal: dict, emit) -> None:
        from engine.memory.proposals import attach_to_last_answer, proposal_card

        await attach_to_last_answer(self.services, conversation_id, proposal_card(proposal), emit)

    async def _show_background_proposal(self, conversation_id: str, data: dict, emit) -> None:
        from engine.memory.proposals import PENDING, proposal_store

        proposal = proposal_store(self.services).get(str(data.get("proposal_id") or ""))
        if proposal is not None and proposal.get("status") == PENDING:
            await self._show_proposal(conversation_id, proposal, emit)

    async def _propose_incident(self, conversation_id: str, user_id: str | None, root: Path, reverted: list[str],
                                emit) -> None:
        """Changes reverted by the user: an "Incidents" entry for the project knowledge, as a proposal."""
        try:
            from engine.coding.turn.project_knowledge import propose_entry

            labels = "; ".join(label[:120] for label in reverted[:3])
            text = f"{date.today().isoformat()}: the user reverted the changes of \"{labels}\"."
            await propose_entry(self.services, root, "Incidents", text, user_id, conversation_id, emit,
                                reason="changes reverted")
        except Exception as exc:                                # a help: never breaks the turn
            logger.warning("Incident proposal not created: %s", exc)

    # ---------------------------------------------------------------- model step
    async def refine(self, job: _Job) -> LearnedRule | dict | None:
        """Background: the model turns the correction into rule + Why + How to apply, then saves/merges or proposes it."""
        services = self.services
        aux = services.settings.ollama.title_model
        residency = getattr(services, "residency", None)

        async def run(choice) -> dict | None:
            return await self._ask_model(job, choice.model, choice.options, choice)

        try:
            if residency is None:
                data = await self._ask_model(job, aux, {})
            else:
                data = await residency.run_aux(aux, run, main_model=job.main_model, extendable=True, yields=True)
        except Exception as exc:
            logger.warning("Learning from a correction failed: %s", exc)
            data = None
        if job.propose:
            return self._apply_proposal(job, data)
        return await self._apply(job, data)

    async def _ask_model(self, job: _Job, model: str, options: dict, choice=None) -> dict | None:
        existing = await _similar_rules_text(self.services.long_term_memory, job)
        prompt = LEARN_PROMPT.format(
            signal=f"{job.signal.kind}: {job.signal.reason}" + (f" ({job.signal.sentence})" if job.signal.sentence else ""),
            previous=job.previous[:1200] or "(none)", user=job.user_text[:2000], reply=job.reply[:1200] or "(none)",
            project=f"{job.project_label} ({job.project})" if job.project else "(none)", existing=existing or "(none)")
        from engine.llm.residency.residency import AuxChoice, PrefixNotUsable, side_chat

        reply = await side_chat(self.services.ollama, choice or AuxChoice(model, dict(options or {}), "standalone"),
                                prompt, {"temperature": 0.1})
        rule = parse_rule((reply or {}).get("content") or "")
        if rule is None and choice is not None and getattr(choice, "prefix", None) is not None:
            raise PrefixNotUsable("no rule in the answer")
        return await self._general(job, rule, choice or AuxChoice(model, dict(options or {}), "standalone"))

    async def _general(self, job: _Job, data: dict | None, choice: Any) -> dict | None:
        """The rule as the general principle, checked against the user's words (generalise.py): one retry with the
        same model, then the user's own words."""
        from engine.llm.residency.residency import AuxChoice, PrefixNotUsable, side_chat
        from engine.memory.correction_learner.generalise import settle

        async def ask(prompt: str) -> str:
            try:
                reply = await side_chat(self.services.ollama, choice, prompt, {"temperature": 0.1})
            except PrefixNotUsable:                             # the chat's prefix did not take it: standalone
                reply = await side_chat(self.services.ollama, AuxChoice(choice.model, dict(choice.options or {}),
                                                                        "standalone"), prompt, {"temperature": 0.1})
            return (reply or {}).get("content") or ""

        settled = await settle(data, job.own, [job.previous[:1200], job.reply[:1200], job.user_text[:2000]], ask)
        if settled is not None and settled.get("problems"):
            logger.info("Rewritten rule not kept (%s): the user's words instead", "; ".join(settled["problems"]))
        return settled

    def _apply_proposal(self, job: _Job, data: dict | None) -> dict | None:
        """Implicit correction: the model's wording updates (or creates) the proposal; nothing is saved as a rule."""
        from engine.memory.proposals import PENDING, WITHDRAWN, proposal_store

        store = proposal_store(self.services)
        shown = store.get(job.proposal_id) if job.proposal_id else None
        if job.proposal_id and (shown is None or shown.get("status") != PENDING):
            return None                                          # the user already saved / edited / dismissed it
        if data is None:
            return shown                                         # no model answer: the user's words stay
        if not data.get("durable") or not str(data.get("rule") or "").strip():
            if shown is not None:
                store.resolve(shown["id"], WITHDRAWN)            # a one-off request, not a lasting rule
            return None
        rule = " ".join(str(data["rule"]).split())[:MAX_RULE_CHARS]
        scope = "project" if str(data.get("scope") or "").lower() == "project" and job.project is not None else ""
        fields = {"why": str(data.get("why") or "")[:400], "how": str(data.get("how_to_apply") or "")[:400],
                  "scope": scope}
        own = str(data.get("own_words") or "")
        if data.get("generalised") and differs(rule, own):        # the card shows both: general rule, the user's words
            fields["own_words"] = own
        if shown is not None:
            return store.update(shown["id"], text=rule, **fields)
        proposal = self._create_proposal(job, rule, fields["why"], fields["how"], scope)
        self.queue_notice(job.user_id, stream_events.StreamEvent(PROPOSAL_NOTICE, {"proposal_id": proposal["id"]}))
        logger.info("Rule proposed from an implicit correction (%s): %s", job.user_id or "guest", rule)
        return proposal

    async def _apply(self, job: _Job, data: dict | None) -> LearnedRule | None:
        long_term = self.services.long_term_memory
        provisional = long_term.get(job.provisional_id) if job.provisional_id else None
        if job.provisional_id and provisional is None:
            return None                                          # the user pressed Undo: respect it
        if data is None:
            return None                                          # no model answer: the provisional rule stays as it is
        if not data.get("durable") or not str(data.get("rule") or "").strip():
            if job.acknowledged:                                 # the answer told the user it is saved: Undo is theirs
                logger.info("Rule kept as the user worded it (judged not lasting, already confirmed): %s",
                            (provisional or {}).get("description", ""))
            elif provisional is not None:
                await self._drop_provisional(job, provisional)
            return None
        rule = " ".join(str(data["rule"]).split())[:MAX_RULE_CHARS]
        project_scope = str(data.get("scope") or "").lower() == "project" and job.project is not None
        scope = f"project {job.project_label} ({job.project})" if project_scope else ""
        description = f"[project {job.project_label}] {rule}" if project_scope else rule
        own = str(data.get("own_words") or "")
        content = feedback_content(rule, str(data.get("why") or ""), str(data.get("how_to_apply") or ""), scope,
                                   words=own)
        try:
            if provisional is not None:
                other = await find_similar_feedback(long_term, f"{description}. {content}", job.user_id,
                                                    exclude={provisional["id"]})
                if other is None:
                    updated = await long_term.update_and_reembed(provisional["id"], content=content,
                                                                 description=description[:MAX_RULE_CHARS],
                                                                 actor="correction")
                    learned = LearnedRule(updated or provisional, job.provisional_previous is None,
                                          job.provisional_previous)
                    self._offer_general(job, data, learned, rule, project_scope)
                    return learned
                await self._drop_provisional(job, provisional)
            learned = await save_feedback(long_term, rule, content, job.user_id, job.conversation_id, description)
        except Exception as exc:
            logger.warning("Learned rule not saved: %s", exc)
            return None
        if job.provisional_id is None:
            self.queue_notice(job.user_id, learned.notice(job.conversation_id))
        self._offer_general(job, data, learned, rule, project_scope)
        logger.info("Rule learned from a correction (%s): %s", job.user_id or "guest", rule)
        return learned

    def _offer_general(self, job: _Job, data: dict, learned: LearnedRule, rule: str, project_scope: bool) -> None:
        """A general rule that says more than the user's words: kept, and the user chooses (card at the end of the
        next turn and in the memory panel: Keep general / Keep my words / Edit; proposals.py rule_memory_id)."""
        own = str(data.get("own_words") or "")
        if not data.get("generalised") or not differs(rule, own):
            return
        try:
            proposal = self._create_proposal(
                job, rule, str(data.get("why") or "")[:400], str(data.get("how_to_apply") or "")[:400],
                "project" if project_scope else "", own_words=own, rule_memory_id=learned.memory["id"])
            self.queue_notice(job.user_id, stream_events.StreamEvent(PROPOSAL_NOTICE, {"proposal_id": proposal["id"]}))
        except Exception as exc:                                 # a help: the rule is saved in any case
            logger.warning("General rule not offered: %s", exc)

    async def _drop_provisional(self, job: _Job, provisional: dict) -> None:
        """The provisional rule was not a lasting one (or is merged elsewhere): back to how things were."""
        long_term = self.services.long_term_memory
        if job.provisional_previous:                            # it had been merged into an existing rule
            # Re-embedded with its old text (the merge embedded the provisional wording): otherwise the restored
            # memory would be found, and merged into, by what the provisional rule said
            await long_term.update_and_reembed(provisional["id"], content=job.provisional_previous.get("content"),
                                               description=job.provisional_previous.get("description"),
                                               type=job.provisional_previous.get("type"),   # the merge made it "feedback"
                                               actor="correction", action="reverted")
        else:
            long_term.delete(provisional["id"], job.user_id, actor="correction", action="reverted")
            from engine.memory.rule_hooks.store import rule_hook_store
            rule_hook_store(self.services).remove_for_memory(provisional["id"])    # its hook goes with it


async def _similar_rules_text(long_term, job: _Job) -> str:
    try:
        results = await long_term.search(job.user_text, top_k=5, min_similarity=0.5, user_id=job.user_id, mark_used=False)
    except Exception:
        return ""
    return "\n".join(f"- {m['description']}" for m in results if m.get("type") == "feedback")


def _previous_assistant(messages: list[dict]) -> dict | None:
    """The assistant message just before the latest user message."""
    seen_user = False
    for message in reversed(messages):
        if message.get("role") == "user" and not seen_user:
            seen_user = True
            continue
        if seen_user and message.get("role") == "assistant":
            return message
    return None
