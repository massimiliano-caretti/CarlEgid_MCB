"""
The cloud step of one coding turn: when it is due, its checks in order, the approval, the hand-over to the remote
model, its end (see the package docstring). One CloudStep per agent loop (loop.cloud_step), created at the first step
boundary of a main coding turn with agent.escalation_cloud on and a remote model at the end of the chain.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from engine.core.i18n import localized, mark, msg
from engine.core.ids import new_id, utc_now_iso

from engine.agents.strategy.cloud_step import config, ledger

logger = logging.getLogger(__name__)

STEP_ATTRIBUTE = "_cloud_step"          # on the turn's ToolContext: the backend's watch finds the step there
PERMISSION_TOOL = "cloud_step"          # the name the permission dialog shows (not a model tool)
TURN_PART = "cloud"                     # the answer's turn statistics (the badge of the answer)
IDLE, ACTIVE, SKIPPED, ENDED = "idle", "active", "skipped", "ended"
NEVER_LEAVES, NOT_SET_UP, NO_PRICE, NO_BUDGET, BUDGET = "never_leaves", "not_set_up", "no_price", "no_budget", "budget"
NOT_APPROVED, NOT_OWNER, HEALTH_DATA, MAX_STEPS = "not_approved", "not_owner", "health", "max_steps"
MAX_DIALOG_CHARS = 30000
NEXT_CALL_GROWTH = 1.2                  # a step's next request holds the previous one and more
CLOUD_NOTE = ("[You run in the cloud for the rest of this turn: the user's secrets and home folder are masked in what "
              "you see. Paths written ~/... are in the user's home folder; in shell commands write \"$HOME/...\" "
              "(a quoted ~ is not expanded).]")
# Why it escalated, in the person's language (the same strings as the badge: interface/js/components/cloud_badge.js)
WHY_TEXTS = {"reset": mark("a strategy reset did not solve the problem"),
             "verification": mark("the verification failed {count} times"),
             "stalled": mark("{count} steps without progress")}
AFTER_TEXT = mark("after the local model {model}")
BACK_NOTE = ("[The cloud model {model} stopped here ({why}). You continue the task from where it is: re-read the "
             "files it changed before relying on them, then finish and verify the work.]")


class CloudStep:
    """See the module docstring."""

    def __init__(self, loop: Any, model: str):
        from engine.agents.strategy.cloud_step.outbound import CloudCalls

        self.loop = loop
        self.services = loop._services
        self.settings = self.services.settings
        self.context = loop._ctx
        self.conversation_id = str(getattr(self.context, "conversation_id", "") or "")
        self.data_dir = self.settings.paths.data_dir
        self.model = model
        self.state = IDLE
        self.reason = ""                              # why the turn escalated to the cloud (for the model, the log)
        self.why: dict[str, Any] = {}                 # the same as a code and numbers (the badge translates it)
        self.outcome = ""                             # why it was skipped or ended (a code above)
        self.where = ""                               # never_leaves: where the flag was set
        self.previous: Any = None                     # the local model it took over from
        self.baseline: tuple[int, int] | None = None  # (resets, fix rounds) when the last local model took over
        self.price = config.price(self.settings, model)
        self.currency = config.currency(self.settings)
        self.budget = config.budget(self.settings)
        self.categories: tuple[str, ...] = ()
        self.destination = model
        self.calls = CloudCalls(self)

    # ------------------------------------------------------------------ facts
    def owns(self, model: str) -> bool:
        return self.state == ACTIVE and model == self.model

    def secrets(self) -> tuple[str, ...]:
        """Keys this engine holds that must never appear in a payload (the expert endpoint's key)."""
        from engine.agents.strategy.expert_call.config import api_key

        return (api_key(self.settings),)

    def shown_reason(self) -> str:
        """Why it escalated, for the status line and the dialog, in the turn's interface language."""
        language = str(getattr(self.context, "language", "") or "")
        code = self.why.get("code")
        if code not in WHY_TEXTS:
            return self.reason
        text = localized(msg(WHY_TEXTS[code], count=int(self.why.get("count") or 0)), language)
        after = self.why.get("after")
        return f"{text} · {localized(msg(AFTER_TEXT, model=after), language)}" if after else text

    def _counters(self) -> tuple[int, int, int]:
        loop = self.loop
        resets = int(getattr(loop.attempts, "resets", 0) or 0) if loop.attempts is not None else 0
        rounds = int(getattr(loop.verification, "fix_rounds", 0) or 0) if loop.verification is not None else 0
        return resets, rounds, int(getattr(loop, "_steps_without_progress", 0) or 0)

    def due(self, assist: Any) -> bool:
        """The local chain is done (handed over, no bigger local model, or none for this model) and the local model
        of now is stuck as well. Never before the local steps: the cloud is the last step, never the first."""
        from engine.coding.assist.escalation import ESCALATE_AFTER_RESETS, ESCALATE_AFTER_VERIFICATION, STUCK_STEPS
        from engine.coding.assist.escalation import escalation_off
        from engine.coding.assist.model_profile import LARGE

        if escalation_off(assist.settings):
            return False
        resets, rounds, stalled = self._counters()
        state = assist.escalation
        if state.escalated:
            if self.baseline is None:                 # the local hand-over just happened: measured from here
                self.baseline = (resets, rounds)
                return False
            base_resets, base_rounds = self.baseline
        elif state.declined or not state.enabled or state.profile.size_class == LARGE:
            base_resets, base_rounds = 0, 0           # no bigger local model for this one
        else:
            return False                              # a local step is still ahead
        if resets - base_resets >= ESCALATE_AFTER_RESETS:
            self.reason, self.why = "a strategy reset did not solve the problem", {"code": "reset"}
        elif rounds - base_rounds >= ESCALATE_AFTER_VERIFICATION:
            failed = rounds - base_rounds
            self.reason, self.why = f"the verification failed {failed} times", {"code": "verification", "count": failed}
        elif stalled >= STUCK_STEPS:
            self.reason, self.why = f"{stalled} steps without progress", {"code": "stalled", "count": stalled}
        else:
            return False
        if state.escalated:
            self.reason, self.why["after"] = f"{self.reason} (after {state.escalated_to})", state.escalated_to
        return True

    # ------------------------------------------------------------------ the step boundary
    async def boundary(self, assist: Any) -> None:
        if self.state == ACTIVE:
            await self._while_active(assist)
        elif self.state == IDLE and self.due(assist):
            await self._go(assist)

    async def _go(self, assist: Any) -> None:
        refused = await self._refusal()
        if refused is not None:
            await self._skip(*refused)
            return
        if not await self._approved():
            return
        await self._hand_over(assist)

    async def _refusal(self) -> tuple[str, Any] | None:
        """(code, the status line) of the first check that fails, None when the cloud step may run."""
        from engine.agents.loop.remote_gate import is_owner
        from engine.security.privacy.never_leaves import flag_of_context
        from engine.security.privacy.sensitive import HEALTH, sensitive_categories

        if not is_owner(self.context):
            return NOT_OWNER, ""
        flag = flag_of_context(self.context, self.settings)
        if flag.flagged:
            self.where = flag.where
            return NEVER_LEAVES, msg("Cloud step skipped: this chat never leaves this computer (set by {where}).",
                                     where=flag.where)
        backend = getattr(self.services, "remote_models", None)
        if backend is None or not backend.handles(self.model) or backend.stays_local(self.model):
            return NOT_SET_UP, msg("Cloud step skipped: {model} is not set up (its provider switched on, with its "
                                   "key, in Settings > Models).", model=self.model)
        self.destination = backend.destination(self.model)
        self.categories = tuple(sensitive_categories(self.context))
        if HEALTH in self.categories and _health_refused(self.settings):
            return HEALTH_DATA, msg("Not sent to the remote model {model}: this chat holds health data, which never leaves "
                                    "this computer. Choose a local model to go on.", model=self.model)
        if self.price is None:
            return NO_PRICE, msg("Cloud step skipped: no price is declared for {model} (agent.cloud_prices), so its "
                                 "cost could not be counted.", model=self.model)
        if self.budget <= 0:
            return NO_BUDGET, msg("Cloud step skipped: no daily cloud budget is set (agent.cloud_daily_budget).")
        spent, left = await self._today()
        self.calls.spent_today = spent
        if left <= 0:
            return BUDGET, self._budget_text(spent)
        if left < self._first_call_bound():
            return BUDGET, msg("Cloud step skipped: what is left of today's cloud budget ({left} {currency}) could not "
                               "pay for one call.", left=_money(left), currency=self.currency)
        return None

    def _first_call_bound(self) -> float:
        """The most the first cloud call could cost: the last request (without its tools) and the whole answer."""
        from engine.llm.context.call_context import estimated_prompt_tokens

        messages, options = getattr(self.loop, "_last_request", None) or ([], {})
        limit = int((options or {}).get("num_predict") or 0) or config.OUTPUT_ALLOWANCE
        return config.cost(self.price, estimated_prompt_tokens(list(messages or [])), limit)

    async def _today(self) -> tuple[float, float]:
        """(spent today, budget left); a day counted in another currency reads as used up."""
        day = await asyncio.to_thread(ledger.day, self.data_dir, None, self.currency)
        spent = float(day.get("spent") or 0)
        if day.get("currency") != self.currency or day.get("mixed_currency"):
            return spent, 0.0
        return spent, round(self.budget - spent, 6)

    def _budget_text(self, spent: float) -> Any:
        return msg("Cloud step skipped: today's cloud budget is used up ({spent} of {budget} {currency}).",
                   spent=_money(spent), budget=_money(self.budget), currency=self.currency)

    async def check_budget(self, next_cost: float) -> None:
        """Before each cloud call: refused (nothing sent) when it could go over today's budget."""
        spent, left = await self._today()
        if next_cost > left:
            from engine.agents.loop.remote_gate import RemoteModelRefused

            raise RemoteModelRefused(msg("Not sent to the cloud model {model}: the call could go over today's budget "
                                         "({spent} of {budget} {currency} used).", model=self.model,
                                         spent=_money(spent), budget=_money(self.budget), currency=self.currency))

    # ------------------------------------------------------------------ approval
    async def _approved(self) -> bool:
        """agent.cloud_approval ask (default): the dialog with what would be sent now; a confidential chat always
        asks, with the warning. True only for an explicit approval."""
        from engine.security.privacy.sensitive import off_machine_warning

        if config.approval(self.settings) == config.APPROVAL_AUTO and not self.categories:
            return True
        last = getattr(self.loop, "_last_request", None) or ([], {})
        masked, hits = self.calls.mask(list(last[0] or []))
        payload = "\n\n".join(f"[{m.get('role')}]\n{m.get('content') or ''}" for m in masked)
        chars = len(payload)
        if chars > MAX_DIALOG_CHARS:
            payload = payload[:MAX_DIALOG_CHARS] + f"\n\n[... {chars - MAX_DIALOG_CHARS} more characters]"
        spent, _ = await self._today()
        summary = msg("Hand the rest of this turn to the cloud model {model} ({destination})? Why: {reason}. It gets "
                      "about {chars} characters now (secrets masked: {masked}), then each further step, every one "
                      "shown on a card. Price: {input_price} / {output_price} {currency} per million input / output "
                      "tokens; today {spent} of {budget} {currency} spent. Nothing is sent unless you approve; "
                      "denied, the turn goes on locally.\n\n{payload}", model=self.model,
                      destination=self.destination, reason=self.shown_reason(), chars=chars, masked=hits,
                      input_price=self.price[0], output_price=self.price[1], currency=self.currency,
                      spent=_money(spent), budget=_money(self.budget), payload=payload)
        arguments = {"model": self.model, "destination": self.destination, "reason": self.reason, "chars": chars,
                     "budget": self.budget, "spent_today": spent, "currency": self.currency}
        if self.categories:
            arguments["sensitive"] = list(self.categories)
        permissions = getattr(self.services, "permissions", None)
        try:
            allowed = bool(permissions is not None and await permissions.request(
                self.conversation_id, PERMISSION_TOOL, arguments, summary, self.context.emit, always_ask=True,
                warning=off_machine_warning(self.categories, self.destination)))
        except Exception as exc:                       # no dialog possible: nothing is sent
            logger.warning("Cloud step approval not asked: %s", exc)
            allowed = False
        if not allowed:
            await self._skip(NOT_APPROVED, msg("Cloud step not approved: the turn goes on with the local model."))
            return False
        if self.categories:
            from engine.agents.loop.remote_gate import approve_for_turn

            approve_for_turn(self.context, self.model, self.categories)
        return True

    # ------------------------------------------------------------------ hand-over and end
    async def _hand_over(self, assist: Any) -> None:
        loop = self.loop
        target = await self._model_info()
        self.previous = loop._config.model
        self.state = ACTIVE
        setattr(self.context, STEP_ATTRIBUTE, self)
        await loop.switch_model(target, self.reason)   # the hand-over note, the trace, the run record
        loop.add_note(CLOUD_NOTE)
        assist.use_model(target)
        self.badge()
        self._record("cloud_step", f"{self.previous.name} -> {self.model}: {self.reason}")
        await self._status(msg("This turn now uses the cloud model {model}: {reason}. Every request is shown on a "
                               "card, masked and logged.", model=self.model, reason=self.shown_reason()))

    async def _model_info(self) -> Any:
        try:
            for model in await self.services.models.list_models():
                if getattr(model, "name", None) == self.model:
                    return model
        except Exception as exc:                       # the list is a help: the name is enough for the backend
            logger.debug("Model list not read for the cloud step: %s", exc)
        from engine.llm.catalogue.model_registry import ModelInfo

        return ModelInfo(name=self.model, source="remote", provider="openai_compatible", capabilities=["tools"])

    async def _while_active(self, assist: Any) -> None:
        """Each step on the cloud model: back to the local model after cloud_max_steps, or when today's budget
        could not pay for one more call."""
        if self.calls.main_steps >= config.max_steps(self.settings):
            await self.end(assist, MAX_STEPS, msg("The cloud step used its {steps} steps: the local model {model} "
                                                  "goes on.", steps=self.calls.main_steps, model=self.previous.name))
            return
        spent, left = await self._today()
        if left <= self.calls.last_bound * NEXT_CALL_GROWTH:
            await self.end(assist, BUDGET, msg("Today's cloud budget is used up ({spent} of {budget} {currency}): the "
                                               "local model {model} goes on.", spent=_money(spent),
                                               budget=_money(self.budget), currency=self.currency,
                                               model=self.previous.name))

    async def end(self, assist: Any, code: str, text: Any) -> None:
        """The cloud step stops; the rest of the turn runs on the local model it took over from."""
        loop = self.loop
        self.state, self.outcome = ENDED, code
        loop._adopt_model(self.previous)
        loop.add_note(BACK_NOTE.format(model=self.model, why=str(text)))
        assist.use_model(self.previous)
        self.badge()
        self._record("cloud_step_end", f"{self.model} -> {self.previous.name}: {code}")
        await self._status(text)

    async def _skip(self, code: str, text: Any) -> None:
        self.state, self.outcome = SKIPPED, code
        logger.info("Cloud step skipped (%s): %s", code, text or code)
        self._record("cloud_step_skipped", f"{self.model}: {code}")
        if code == NOT_OWNER:
            return                                     # a network user's turn: nothing to tell or to show
        self.calls.log({"id": f"cloud-{new_id()}", "kind": "expert_call", "role": "cloud_step", "trigger": "cloud",
                        "detail": self.reason, "model": self.model, "chars_sent": 0, "at": utc_now_iso(),
                        "approved": False, "refused": code, **({"where": self.where} if self.where else {})})
        self.badge()
        await self._status(text)

    # ------------------------------------------------------------------ what the turn shows
    def badge(self) -> None:
        """The answer's badge (stored with the turn statistics, engine/agents/runs/activity): never sent to a model."""
        from engine.agents.runs import activity

        tracker = activity.current()
        if tracker is None or not isinstance(getattr(tracker, "turn_extra", None), dict):
            return
        calls = self.calls
        tracker.turn_extra[TURN_PART] = {
            "state": self.state, "model": self.model, "reason": self.reason, "why": dict(self.why),
            "outcome": self.outcome, "where": self.where, "calls": calls.count, "steps": calls.main_steps,
            "input_tokens": calls.input_tokens, "output_tokens": calls.output_tokens, "cost": round(calls.cost, 6),
            "currency": self.currency, "estimated": calls.estimated, "budget": self.budget,
            "spent_today": calls.spent_today, "local_model": getattr(self.previous, "name", "") or ""}

    def _record(self, kind: str, text: str) -> None:
        loop = self.loop
        try:
            loop._trace.event(kind, text, problem=False)
            if loop.task_recorder is not None:
                loop.task_recorder.decision(kind, text, model=self.model, reason=self.reason, outcome=self.outcome,
                                            calls=self.calls.count, cost=round(self.calls.cost, 6),
                                            currency=self.currency)
        except Exception as exc:
            logger.debug("Cloud step not recorded in the run: %s", exc)

    async def _status(self, text: Any) -> None:
        try:
            await self.context.status(text)
        except Exception as exc:
            logger.debug("Cloud step status not shown: %s", exc)


def _health_refused(settings: Any) -> bool:
    from engine.formats.medical_imaging.health import REFUSE, remote_rule
    try:
        return remote_rule(settings) == REFUSE
    except Exception:                                  # unreadable setting: the safe reading
        return True


def _money(value: float) -> str:
    return f"{float(value or 0):.2f}"


async def after_step(loop: Any, assist: Any) -> None:
    """
    The step boundary of a coding turn (engine/coding/assist/loop_hooks.after_step, after the local escalation): the
    turn's CloudStep is made the first time it may apply, then decides. Nothing at all while agent.escalation_cloud is
    off, in a sub-agent's loop, or without a remote model at the end of agent.escalation_models.
    """
    step = getattr(loop, "cloud_step", None)
    if step is None:
        settings = loop._services.settings
        if not config.switched_on(settings) or not getattr(loop._config, "stream_to_user", False):
            return
        model = config.cloud_model(settings)
        if not model:
            return
        step = CloudStep(loop, model)
        loop.cloud_step = step
    await step.boundary(assist)


__all__ = ["ACTIVE", "CloudStep", "ENDED", "IDLE", "PERMISSION_TOOL", "SKIPPED", "STEP_ATTRIBUTE", "TURN_PART",
           "after_step"]
