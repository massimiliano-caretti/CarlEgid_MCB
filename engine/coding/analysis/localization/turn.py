"""Localization in a coding turn: when it runs, what is remembered per chat."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from pathlib import Path


from engine.coding.analysis.localization.model import REGISTRY_ATTRIBUTE, _setting, logger
from engine.coding.analysis.localization import model as _model_module   # patched names: read at call time
from engine.coding.analysis.localization.picks import localize, spectrum_runner
from typing import TYPE_CHECKING

from engine.core.service_views import SettingsView

if TYPE_CHECKING:
    from engine.coding.analysis.localization.model import Localization


# --------------------------------------------------------------------------- #
# Turn glue
# --------------------------------------------------------------------------- #

def _registry(services: SettingsView) -> "OrderedDict[str, Localization]":
    registry = getattr(services, REGISTRY_ATTRIBUTE, None)
    if registry is None:
        registry = OrderedDict()
        try:
            setattr(services, REGISTRY_ATTRIBUTE, registry)
        except AttributeError:
            pass
    return registry


def latest_for(context) -> Localization | None:
    services = getattr(context, "services", None)
    return _registry(services).get(getattr(context, "conversation_id", "")) if services is not None else None


def remember(services: SettingsView, conversation_id: str, result: Localization) -> None:
    registry = _registry(services)
    registry[conversation_id] = result
    if isinstance(registry, OrderedDict):
        registry.move_to_end(conversation_id)
        while len(registry) > _model_module.MAX_REMEMBERED_CHATS:
            registry.popitem(last=False)


def bug_or_feature(request_text: str) -> bool:
    """The request is a bug fix or a feature (the turn's own test, also used by the localization bench)."""
    from engine.agents.modes.debug_mode import is_bug_task
    from engine.coding.verification.loop_hooks import BUG_REQUEST, FEATURE_REQUEST
    text = request_text or ""
    return is_bug_task(text) or bool(BUG_REQUEST.search(text) or FEATURE_REQUEST.search(text))


def refactor_only(request_text: str) -> bool:
    """A refactor request (rename, split, move, migrate, speed up) that is neither a bug nor a feature (CA-10)."""
    from engine.coding.verification.loop_hooks import REFACTOR_REQUEST
    return not bug_or_feature(request_text) and bool(REFACTOR_REQUEST.search(request_text or ""))


def _refactor_turn(loop, request_text: str) -> bool:
    """agent.localization_refactor (off) and a refactor-only request: the deterministic localization alone."""
    return _setting(loop._services, "localization_refactor", False) is True and refactor_only(request_text)


def wanted(loop, request_text: str) -> bool:
    """
    Bug / feature coding turn of the main agent on an open project (the caller already skips trivial requests); with
    agent.localization_refactor, a refactor-only one too.
    """
    config, context = loop._config, loop._ctx
    if not (config.coding and config.stream_to_user) or getattr(context, "plan_mode", False):
        return False
    if not getattr(context, "project_root", None) or getattr(context, "effort", "normal") == "fast":
        return False
    return bug_or_feature(request_text) or _refactor_turn(loop, request_text)


def _recent_texts(loop, limit: int = 8, max_chars: int = 6000) -> list[str]:
    """Recent messages of the chat before this request (tracebacks pasted earlier, tool outputs of the last turn)."""
    try:
        messages = loop._services.conversations.list_messages(loop._ctx.conversation_id)
    except Exception:
        return []
    texts = [str(m.get("content") or "")[-max_chars:] for m in messages[-(limit + 1):-1] if m.get("content")]
    return texts


async def _archive_texts(loop, request_text: str) -> list[str]:
    """Chunks of the session archive (virtual context, BM25) related to the request: older tracebacks, outputs."""
    vc = loop._virtual_context() if hasattr(loop, "_virtual_context") else None
    if vc is None:
        return []
    try:
        hits = await asyncio.wait_for(vc.search(loop._ctx.conversation_id, request_text[:1500], top_k=4, min_words=2), 5.0)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.debug("Session archive not searched for localization: %s", exc)
        return []
    return [hit.text for hit in hits if getattr(hit, "text", "")]


async def _reproducer_first(loop, request_text: str, result) -> None:
    """PC-8.6, agent.bug_reproducer_first: the Bug Reproducer role before the fix (verification/bug_reproduction.py)."""
    from engine.coding.verification import bug_reproduction
    await bug_reproduction.before_fix(loop, request_text, result)


async def prepare_turn(loop, request_text: str, *, model_picks: bool | None = None, spec: bool = True,
                       extra_texts: list[str] | None = None) -> Localization | None:
    """
    The localization phase of a bug / feature coding turn: note (appended as a step note) + live card; for bugs also
    the reproduction-test-first note (engine/coding/analysis/reproduction.py). Never raises.
    model_picks: None = agent.localization_model_picks, False = deterministic only (lean harness); spec: the spec
    inference side question after it; extra_texts: more texts with stack frames (the failing-test pre-fetch output).
    A refactor-only turn (agent.localization_refactor) is deterministic only: no model picks, no spec inference; so is
    a turn with agent.coding_direct_start on for its model (no model call before step 1).
    """
    if getattr(loop, "localization", None) is not None:
        return loop.localization
    try:
        if not wanted(loop, request_text):
            return None
        if not bug_or_feature(request_text):           # wanted as a refactor turn (CA-10): ask=None, no side question
            model_picks, spec = False, False
        from engine.coding.verification.small_turn import direct_start
        if model_picks is None and direct_start(loop):   # agent.coding_direct_start: no model call before step 1
            model_picks, spec = False, False
        from engine.coding.analysis import reproduction
        if not _setting(loop._services, "localization", True):
            reproduction.request_first(loop, request_text, None)     # localization off: the reproduction note only
            await _reproducer_first(loop, request_text, None)
            return None
        from engine.core.i18n import msg
        from engine.core import stream_events

        services, context = loop._services, loop._ctx
        await context.status(msg("Locating the code involved"))
        ask = None
        picks = _setting(services, "localization_model_picks", True) if model_picks is None else model_picks
        from engine.agents.strategy import pre_step_budget, side_steps
        if (picks and loop._config.model.has_tools and pre_step_budget.allows_model(loop, "localization picks")
                and side_steps.should_run(loop, side_steps.LOCALIZATION)):
            ask = loop._early_query
        learned = None
        if getattr(getattr(services.settings, "lab", None), "learned_localization", False) is True:
            from engine.coding.analysis.localization import learned as learned_ranking   # LAB-4: the project's own fixes
            learned = await asyncio.to_thread(learned_ranking.for_turn, services, getattr(context, "user_id", None),
                                              Path(context.project_root))
        result = await localize(Path(context.project_root), request_text, ask=ask, learned=learned,
                                context_texts=[*(extra_texts or []), *_recent_texts(loop)],
                                archive_texts=await _archive_texts(loop, request_text),
                                max_s=pre_step_budget.limited(
                                    loop, float(_setting(services, "localization_max_s", 45.0) or 45.0)),
                                spectrum_runner=spectrum_runner(services, context))
        loop.localization = result
        if ask is not None:                              # agent.side_step_learning: did the model step help?
            side_steps.record(loop, side_steps.LOCALIZATION, "model" in result.sources)
        remember(services, context.conversation_id, result)
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("localization", f"{len(result.files)} files, {len(result.ranges)} ranges in "
                        f"{result.elapsed_s:.1f} s ({', '.join(result.sources)})", problem=False)
        recorder = getattr(loop, "task_recorder", None)
        if recorder is not None:
            recorder.set_part("localization", result.to_dict())
        note = result.note()
        if note:
            loop.add_note(note)
            await context.emit(stream_events.attachment(result.card()))
            loop._localization_card_due = True
            from engine.coding.analysis.localization import shown_code
            shown_code.add(loop, Path(context.project_root), result)       # agent.localized_code (off: nothing)
        reproduction.request_first(loop, request_text, result)
        await _reproducer_first(loop, request_text, result)
        if note and spec:
            from engine.coding.analysis.spec_inference import prepare as infer_spec
            await infer_spec(loop, request_text, result)    # bug fix: intended behaviour first (note + reviewer)
        return result
    except asyncio.CancelledError:
        raise
    except Exception as exc:                              # a help: never a reason to fail the turn
        logger.warning("Localization skipped: %s", exc, exc_info=True)
        return None


def observe(loop, call: dict, result) -> None:
    """The localization card goes with the first tool result of the turn (so it is saved in the chat)."""
    try:
        if getattr(loop, "_localization_card_due", False) and getattr(loop, "localization", None) is not None:
            loop._localization_card_due = False
            result.cards = list(result.cards or []) + [loop.localization.card()]
    except Exception as exc:
        logger.debug("Localization card not attached: %s", exc)
