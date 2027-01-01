"""The call: the OpenAI-compatible transport, the health-data rule and the ExpertSession of a turn (triggers, approval,
plan, review, log).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from engine.core import service_views, stream_events
from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.security.privacy.sensitive import HEALTH, mask_identifiers, off_machine_warning, sensitive_categories

from engine.agents.strategy.expert_call.config import (
    ADVICE_NOTE, APPROVAL_AUTO, ESCALATION, FAILED_VERIFICATION_ROUNDS, FAILURE, LOG_FILE, MAX_ADVICE_CHARS,
    MAX_PLAN_CHARS, MAX_REVIEW_PROBLEMS, PERMISSION_TOOL, PLAN, PLANNER, PLANNER_SYSTEM, PLAN_NOTE, REVIEW,
    REVIEWER, REVIEWER_SYSTEM, STUCK, STUCK_STEPS, SYSTEM_PROMPT, api_key, approval_mode, logger, role_model,
    role_models, trigger_allowed,
)
from engine.agents.strategy.expert_call.payload import Scrubber, plan_payload, turn_payload, _cut


# --------------------------------------------------------------------------- #
# The call
# --------------------------------------------------------------------------- #

async def post_chat(endpoint: str, model: str, key: str, messages: list[dict], timeout_s: float) -> str:
    """One OpenAI-compatible chat completion; returns the reply text (raises on failure)."""
    import httpx

    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    async with httpx.AsyncClient(timeout=timeout_s, follow_redirects=False) as client:
        response = await client.post(endpoint.rstrip("/") + "/chat/completions", headers=headers,
                                     json={"model": model, "messages": messages, "temperature": 0.2, "max_tokens": 1200})
        response.raise_for_status()
        data = response.json()
    return str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()


HEALTH_REFUSE = "refuse"


def _health_rule(settings: Any, conversation_id: str, payload: str) -> str | None:
    """None = no health data; "ask" = always the dialog with the warning; "refuse" = never sent. Errors refuse."""
    try:
        from engine.formats.medical_imaging.health import expert_call_rule

        return expert_call_rule(settings, conversation_id, payload)
    except Exception as exc:                               # the rule cannot be read: the safe answer
        logger.warning("Health-data rule not read, the expert call is refused: %s", exc)
        return HEALTH_REFUSE


class ExpertSession:
    """The expert calls of one turn: budget, triggers already used, the card of every call."""

    def __init__(self, services: service_views.PermissionsSandbox, conversation_id: str, request_text: str, emit):
        agent = services.settings.agent
        self.services = services
        self.conversation_id = conversation_id
        self.request_text = request_text or ""
        self.emit = emit
        self.endpoint = str(agent.expert_endpoint).strip()
        self.model = role_model(services.settings, ESCALATION)      # "" = escalation not mapped: no trigger calls
        self.roles = role_models(services.settings)
        self.budget = max(0, int(getattr(agent, "expert_max_calls", 3) or 0))
        self.timeout_s = float(getattr(agent, "expert_timeout_s", 120) or 120)
        self.calls: list[dict] = []
        self.denied = 0                    # calls the user did not approve (not sent, not counted in the budget)
        self._seen_rounds = 0
        self._seen_resets = 0
        self._stuck_fired = False
        self._failing_fired: set[str] = set()
        # Tests and the post_chat replacement point (read on the package: tests replace it there)
        from engine.agents.strategy import expert_call

        self.transport = expert_call.post_chat

    @property
    def remaining(self) -> int:
        return max(0, self.budget - len(self.calls))

    # ------------------------------------------------------------------ triggers in the loop
    def _trigger(self, loop: Any) -> tuple[str, str] | None:
        settings = self.services.settings
        verification = getattr(loop, "verification", None)
        rounds = int(getattr(verification, "fix_rounds", 0) or 0) if verification is not None else 0
        if rounds >= FAILED_VERIFICATION_ROUNDS and rounds > self._seen_rounds and trigger_allowed(settings, FAILURE):
            self._seen_rounds = rounds
            return FAILURE, f"verification failed {rounds} times"
        from engine.agents.loop.common import REPEATED_FAILURE_THRESHOLD

        failures = getattr(loop, "_consecutive_failures", None) or {}
        for tool, count in failures.items():
            if count >= REPEATED_FAILURE_THRESHOLD and tool not in self._failing_fired and trigger_allowed(settings, FAILURE):
                self._failing_fired.add(tool)
                return FAILURE, f"{tool} failed {count} times in a row"
        for tool in list(self._failing_fired):
            if failures.get(tool, 0) == 0:
                self._failing_fired.discard(tool)            # it worked again: a new streak may ask again
        attempts = getattr(loop, "attempts", None)
        resets = int(getattr(attempts, "resets", 0) or 0) if attempts is not None else 0
        if resets > self._seen_resets and trigger_allowed(settings, STUCK):
            self._seen_resets = resets
            return STUCK, "the strategy was reset"
        stalled = int(getattr(loop, "_steps_without_progress", 0) or 0)
        if stalled == 0:
            self._stuck_fired = False
        elif stalled >= STUCK_STEPS and not self._stuck_fired and trigger_allowed(settings, STUCK):
            self._stuck_fired = True
            return STUCK, f"{stalled} steps without progress"
        return None

    async def after_step(self, loop: Any) -> None:
        """Step boundary of the agent loop: one call when a trigger fires and the budget allows. Never raises."""
        try:
            if not self.remaining or not self.model:
                return
            found = self._trigger(loop)
            if found is None:
                return
            trigger, detail = found
            advice = await self.ask(trigger, detail, turn_payload(loop, self.request_text, trigger, detail),
                                    recorder=getattr(loop, "task_recorder", None), trace=getattr(loop, "_trace", None))
            if advice:
                loop.add_note(ADVICE_NOTE.format(model=self.model, advice=advice[:MAX_ADVICE_CHARS]))
        except Exception as exc:
            logger.warning("Expert call skipped: %s", exc)

    # ------------------------------------------------------------------ one call
    async def ask(self, trigger: str, detail: str, payload: str, *, recorder: Any = None, trace: Any = None,
                  system: str = SYSTEM_PROMPT, model: str | None = None, role: str = ESCALATION) -> str:
        """
        Scrubs, shows, sends, shows the reply, logs. Returns the reply ("" on failure or without budget).
        model: the remote model of the role (default: the escalation model).
        """
        model = model or self.model
        if not self.remaining or not model:
            return ""
        if await self._never_leaves(trigger, detail, model, role, recorder):
            return ""
        scrubber = Scrubber(extra_secrets=(api_key(self.services.settings),))
        # A confidential chat (engine/security/privacy/sensitive.py): identifiers masked too, and always the dialog
        categories = sensitive_categories(self)
        # Medical images on top of the generic gate (engine/formats/medical_imaging/health.py): a payload carrying the medical notice
        # is health data even in an unmarked chat; medimaging.remote_calls: refuse = never sent
        health = _health_rule(self.services.settings, self.conversation_id, payload)
        if health == HEALTH_REFUSE:
            await self._refuse_health(trigger, detail, model, role, scrubber.hits, recorder)
            return ""
        if health is not None and HEALTH not in categories:
            categories = (*categories, HEALTH)
        messages = [{"role": "system", "content": scrubber.text(system)},
                    {"role": "user", "content": self._masked(scrubber.text(payload), categories, scrubber)}]
        chars = sum(len(m["content"]) for m in messages)
        if not await self._approved(trigger, detail, messages, chars, scrubber.hits, recorder, model=model, role=role,
                                    categories=categories):
            return ""
        call = {"id": f"expert-{new_id()}", "kind": "expert_call", "trigger": trigger, "detail": detail,
                "endpoint": self.endpoint, "model": model, "messages": messages, "chars_sent": chars,
                "secrets_masked": scrubber.hits, "at": utc_now_iso(), "reply": "", "error": ""}
        if role != ESCALATION:
            call["role"] = role
        self.calls.append(call)
        call["calls_used"], call["budget"] = len(self.calls), self.budget
        await self._status(msg("Asking the external expert {model} ({endpoint}): {chars} characters, secrets masked "
                               "({masked}). The payload is shown on a card.", model=model, endpoint=self.endpoint,
                               chars=chars, masked=scrubber.hits))
        try:
            reply = await self.transport(self.endpoint, model, api_key(self.services.settings), messages,
                                         self.timeout_s)
            call["reply"] = reply
        except Exception as exc:
            call["error"] = f"{type(exc).__name__}: {exc}"[:500]
            logger.warning("Expert call failed: %s", call["error"])
        self._log(call)
        if recorder is not None:
            try:
                recorder.decision("expert_call", f"expert {model}: {trigger}", trigger=trigger, detail=detail,
                                  chars_sent=chars, secrets_masked=scrubber.hits, ok=not call["error"],
                                  reply_chars=len(call["reply"]))
            except Exception as exc:
                logger.debug("Expert call not recorded in the run: %s", exc)
        if trace is not None:
            try:
                trace.event("expert_call", f"{trigger}: {chars} characters sent to {model}", problem=False)
            except Exception:
                pass
        try:
            await self.emit(stream_events.attachment(dict(call)))
        except Exception as exc:
            logger.debug("Expert card not shown: %s", exc)
        return call["reply"]

    async def _approved(self, trigger: str, detail: str, messages: list[dict], chars: int, masked: int,
                        recorder: Any, *, model: str | None = None, role: str = ESCALATION,
                        categories: tuple[str, ...] = ()) -> bool:
        """
        agent.expert_calls_approval "ask": the permission dialog with what would be sent; True only for an explicit
        approval. A denial (or no answer) is logged without any payload sent. "auto": True at once - except in a chat
        marked confidential (categories): there the dialog always appears, with the warning naming the category.
        """
        # One gate for every confidential category (engine/security/privacy/sensitive.py); health keeps its own summary
        health = HEALTH in categories
        if approval_mode(self.services.settings) == APPROVAL_AUTO and not categories:
            return True
        model = model or self.model
        permissions = getattr(self.services, "permissions", None)
        # The dialog shows the summary only: the exact messages that would be sent are part of it
        sent = "\n\n".join(f"[{m['role']}]\n{m['content']}" for m in messages)
        if health:
            summary = msg("HEALTH DATA WARNING: this chat read medical files (patient data). What follows may contain "
                          "data derived from them and would leave this computer. Send to the external expert {model} "
                          "({endpoint}): {chars} characters, secrets masked ({masked}). Nothing is sent unless you "
                          "approve; denied, the turn goes on without it.\n\n{payload}", model=model,
                          endpoint=self.endpoint, chars=chars, masked=masked, payload=sent)
        else:
            summary = msg("Send to the external expert {model} ({endpoint}): {chars} characters, secrets masked "
                          "({masked}). Nothing is sent unless you approve; denied, the turn goes on without it.\n\n"
                          "{payload}", model=model, endpoint=self.endpoint, chars=chars, masked=masked, payload=sent)
        arguments = {"endpoint": self.endpoint, "model": model, "trigger": trigger, "detail": detail,
                     "messages": messages}
        if health:
            arguments["health_data"] = True
        if role != ESCALATION:
            arguments["role"] = role
        # the health warning is already the start of the summary: the warning names the other categories only
        warning = off_machine_warning(tuple(c for c in categories if c != HEALTH), f"{model}, {self.endpoint}")
        if categories:
            arguments["sensitive"] = list(categories)
        try:
            allowed = bool(permissions is not None and await permissions.request(
                self.conversation_id, PERMISSION_TOOL, arguments, summary, self.emit, always_ask=True,
                warning=warning))
        except Exception as exc:                           # no dialog possible: nothing is sent
            logger.warning("Expert call approval not asked: %s", exc)
            allowed = False
        if allowed:
            return True
        self.denied += 1
        await self._status(msg("Expert call not sent: not approved. The turn goes on without it."))
        self._log({"id": f"expert-{new_id()}", "kind": "expert_call", "trigger": trigger, "detail": detail,
                   "endpoint": self.endpoint, "model": model, "chars_sent": 0, "secrets_masked": masked,
                   "at": utc_now_iso(), "reply": "", "error": "", "approved": False, "role": role,
                   **({"sensitive": list(categories)} if categories else {})})
        if recorder is not None:
            try:
                recorder.decision("expert_call", f"expert {model}: {trigger} not approved", trigger=trigger,
                                  detail=detail, chars_sent=0, ok=False, approved=False)
            except Exception as exc:
                logger.debug("Expert denial not recorded in the run: %s", exc)
        return False

    async def _never_leaves(self, trigger: str, detail: str, model: str, role: str, recorder: Any) -> bool:
        """The chat never leaves this computer (engine/security/privacy/never_leaves.py): True = not sent, said once
        per turn and logged (without any payload)."""
        from engine.security.privacy.never_leaves import flag_of_context

        flag = flag_of_context(self)
        if not flag.flagged:
            return False
        self.denied += 1
        if not getattr(self, "_local_said", False):
            self._local_said = True
            await self._status(msg("Expert call not sent: this chat never leaves this computer (set by {where}).",
                                   where=flag.where))
        self._log({"id": f"expert-{new_id()}", "kind": "expert_call", "trigger": trigger, "detail": detail,
                   "endpoint": self.endpoint, "model": model, "chars_sent": 0, "secrets_masked": 0,
                   "at": utc_now_iso(), "reply": "", "error": "", "approved": False, "role": role,
                   "refused": "never_leaves", "where": flag.where})
        if recorder is not None:
            try:
                recorder.decision("expert_call", f"expert {model}: {trigger} refused (never leaves this computer)",
                                  trigger=trigger, detail=detail, chars_sent=0, ok=False, approved=False)
            except Exception as exc:
                logger.debug("Expert refusal not recorded in the run: %s", exc)
        return True

    async def _refuse_health(self, trigger: str, detail: str, model: str, role: str, masked: int, recorder: Any) -> None:
        """medimaging.remote_calls "refuse": nothing sent, said and logged (without the payload)."""
        self.denied += 1
        await self._status(msg("Expert call not sent: this chat holds health data (medical images), which stays on "
                               "this computer (medimaging.remote_calls: refuse)."))
        self._log({"id": f"expert-{new_id()}", "kind": "expert_call", "trigger": trigger, "detail": detail,
                   "endpoint": self.endpoint, "model": model, "chars_sent": 0, "secrets_masked": masked,
                   "at": utc_now_iso(), "reply": "", "error": "", "approved": False, "role": role,
                   "refused": "health_data"})
        if recorder is not None:
            try:
                recorder.decision("expert_call", f"expert {model}: {trigger} refused (health data)", trigger=trigger,
                                  detail=detail, chars_sent=0, ok=False, approved=False)
            except Exception as exc:
                logger.debug("Expert refusal not recorded in the run: %s", exc)

    # ------------------------------------------------------------------ roles (agent.expert_roles)
    async def plan(self, loop: Any, project_root: Any = None) -> bool:
        """Planner role: a remote plan as a step note before the first step. True when a plan was added. Never raises."""
        model = self.roles.get(PLANNER, "")
        if not model or not self.remaining:
            return False
        try:
            reply = await self.ask(PLAN, "before the first step", plan_payload(loop, self.request_text, project_root),
                                   recorder=getattr(loop, "task_recorder", None), trace=getattr(loop, "_trace", None),
                                   system=PLANNER_SYSTEM, model=model, role=PLANNER)
            if not reply.strip():
                return False
            loop.add_note(PLAN_NOTE.format(model=model, plan=reply.strip()[:MAX_PLAN_CHARS]))
            return True
        except Exception as exc:
            logger.warning("Remote planner skipped: %s", exc)
            return False

    async def review(self, loop: Any, tool_context: Any, final_text: str) -> list[str]:
        """Reviewer role: the remote model reviews the diff of the turn. The real problems found ([] = none / no call)."""
        model = self.roles.get(REVIEWER, "")
        if not model or not self.remaining:
            return []
        from engine.agents.review.evidence_port import record_unverified
        from engine.agents.review.verdict import could_not_verify, exception_reason, parse_model_verdict
        from engine.coding.strategies.code_verifier import REVIEW_PROMPT, turn_diff
        try:
            diff = turn_diff(tool_context)
            if not diff.strip():
                return []
            prompt = REVIEW_PROMPT.format(request=_cut(self.request_text, 2500), diff=diff,
                                          answer=_cut(final_text, 2000))
            changed = len(getattr(loop, "modified_files", None) or [])
            reply = await self.ask(REVIEW, f"{changed} files changed", prompt,
                                   recorder=getattr(loop, "task_recorder", None), trace=getattr(loop, "_trace", None),
                                   system=REVIEWER_SYSTEM, model=model, role=REVIEWER)
            verdict = (parse_model_verdict(reply) if reply.strip() else
                       could_not_verify("no reply (no budget left, not approved, or the call failed)"))
        except Exception as exc:
            logger.warning("Remote review skipped: %s", exc)
            verdict = could_not_verify(exception_reason(exc))
        if not verdict.verified:                              # no verdict: "not verified" on the card, never clean
            record_unverified(loop, f"review by {model}", verdict.reason)
        return list(verdict.problems)[:MAX_REVIEW_PROBLEMS]

    @staticmethod
    def _masked(text: str, categories: tuple[str, ...], scrubber: Scrubber) -> str:
        """The personal identifiers masked in the payload of a confidential chat (counted with the secrets)."""
        if not categories:
            return text
        masked = mask_identifiers(text)
        scrubber.hits += masked.total
        return masked.text

    async def _status(self, text) -> None:
        try:
            await self.emit(stream_events.status(text))
        except Exception as exc:
            logger.debug("Expert status not shown: %s", exc)

    def _log(self, call: dict) -> None:
        """data/expert_calls.jsonl (owner-only file): what was sent (already scrubbed) and what came back."""
        try:
            path = Path(self.services.settings.paths.data_dir) / LOG_FILE
            path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
                handle.write(json.dumps({**call, "conversation_id": self.conversation_id}, ensure_ascii=False) + "\n")
        except OSError as exc:
            logger.warning("Expert call not logged: %s", exc)
