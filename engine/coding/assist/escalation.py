"""
Cascade to a bigger installed model when a small one is stuck (item 11).

A small model that hit a strategy reset, or failed the verification twice, rarely recovers by itself: the same
blind spot produces the same wrong fix. If a bigger language model is installed and can run on this machine, the
rest of the turn is handed to it once, with a note of what the small one tried and why it failed.

Choice (pick_escalation_model):
  - agent.escalation: auto | off; agent.escalation_models: [names] - an explicit ordered list replaces the
    automatic choice (the first installed one that can run, whatever its size: the user knows best);
  - automatic: installed Ollama language models with tool support, not embedding-only, with a capability score
    at least MIN_GAIN times the current one. The score is the dense-equivalent size of model_profile
    (total^0.7 * active^0.3): knowledge grows with the total parameters, per-token reasoning with the active ones,
    so a 30B MoE with 3B active (~15.7) ranks just above a dense 14B (14) and well below a dense 32B.
    Coder-tuned names get a CODER_BONUS, the same family a FAMILY_BONUS; the candidates are tried best first and
    the first one `can_run` accepts wins (can_run comes from the caller: memory planner / residency fit, with
    CPU offload when agent.escalation_allow_offload allows it - slow but allowed).

When (EscalationState.should_escalate): after the first strategy reset, or ESCALATE_AFTER_VERIFICATION failed
verification rounds, or STUCK_STEPS steps without progress; at most once per turn; never from a large model.

Carried over (agent.escalation_carry_over): a chat whose coding turn was handed to a bigger model starts its next
coding turns on that model, before the first step, for CARRY_OVER_S after the last such turn (live 2026-11-20,
FACE_TAG: qwen3.5:9b was stuck, the turn went to qwen3-coder:30b, and every "continua" started again on the 9b that
had failed on the same work, which then looped for 35 minutes). Kept in memory: a restart forgets it.
"""

from __future__ import annotations

import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Iterable

from engine.coding.assist.model_profile import LARGE, ModelProfile, profile_of, setting, wants

logger = logging.getLogger(__name__)

MIN_GAIN = 1.25
CODER_BONUS = 1.3
FAMILY_BONUS = 1.1
ESCALATE_AFTER_RESETS = 1
ESCALATE_AFTER_VERIFICATION = 2
STUCK_STEPS = 4
EMBEDDING_HINTS = ("embed", "bge-", "bge:", "minilm", "e5-", "rerank")
FAMILY_ROOT = re.compile(r"^[a-z]+\d*", re.IGNORECASE)          # qwen3moe -> qwen3, qwen2.5-coder -> qwen2
MAX_ATTEMPTS_CHARS = 1500
CARRY_OVER_S = 3 * 3600
MAX_CARRIED_CHATS = 256
CARRIED_REASON = "this chat's work was already handed to {model} in an earlier turn: the same work goes on"
_carried: "OrderedDict[str, tuple[str, str, float]]" = OrderedDict()   # chat -> (from model, to model, when)


def carry_over_on(settings: Any) -> bool:
    return bool(setting(settings, "escalation_carry_over", True))


def remember_escalation(conversation_id: str, from_model: str, to_model: str, now: float | None = None) -> None:
    """The chat's coding turn went from `from_model` to `to_model`: its next coding turns start on `to_model`."""
    if not conversation_id:
        return
    _carried[conversation_id] = (from_model, to_model, time.time() if now is None else now)
    _carried.move_to_end(conversation_id)
    while len(_carried) > MAX_CARRIED_CHATS:
        _carried.popitem(last=False)


def carried_model(conversation_id: str, current_model: str, now: float | None = None) -> str:
    """The model this chat's turn should start on ("" = none: no escalation, another model chosen, or too old)."""
    entry = _carried.get(conversation_id or "")
    if entry is None:
        return ""
    from_model, to_model, when = entry
    if (time.time() if now is None else now) - when > CARRY_OVER_S:
        _carried.pop(conversation_id, None)
        return ""
    return to_model if from_model == current_model else ""


def forget_escalation(conversation_id: str) -> None:
    _carried.pop(conversation_id or "", None)

HANDOFF_NOTE = (
    "[Handoff: you are taking over this task from {previous}, a smaller model that could not finish it. "
    "Its edits are already applied to the files: re-read the code before trusting them.]\n"
    "{requirements}"
    "What it tried and how it ended:\n{attempts}\n"
    "Do not repeat these approaches. Re-read the relevant code, find the real cause, then fix and verify it."
    "{language}"
)
# Live 2026-11-06 (chat 00000000): the Italian chat went on in English after the handoff to qwen3-coder:30b
LANGUAGE_LINE = "\nWrite to the user in the language of the chat ({language}), as the previous model did."
LANGUAGE_NAMES = {"it": "Italian", "en": "English", "fr": "French", "es": "Spanish", "de": "German", "pt": "Portuguese"}


def is_language_model(model: Any) -> bool:
    """An installed Ollama model that can generate text and call tools (no embedding-only or importable model)."""
    name = str(getattr(model, "name", "") or "").lower()
    capabilities = set(getattr(model, "capabilities", None) or [])
    if getattr(model, "source", "ollama") != "ollama" or "tools" not in capabilities:
        return False
    if "completion" not in capabilities and capabilities & {"embedding", "vision"}:
        return False                                              # embedding-only or vision-only
    return not any(hint in name for hint in EMBEDDING_HINTS)


def family_root(model: Any) -> str:
    family = str(getattr(model, "family", "") or "") or str(getattr(model, "name", "") or "").split(":")[0]
    match = FAMILY_ROOT.match(family.replace(".", ""))
    return match.group().lower() if match else ""


def capability_score(profile: ModelProfile) -> float:
    return profile.effective_b or 0.0


def rank_score(candidate: Any, profile: ModelProfile, current: Any) -> float:
    """Capability score with the coder and same-family bonuses (ranking only, never the "bigger" test)."""
    score = capability_score(profile)
    if profile.coder:
        score *= CODER_BONUS
    if family_root(candidate) and family_root(candidate) == family_root(current):
        score *= FAMILY_BONUS
    return score


def _safe_can_run(can_run: Callable[[Any], bool], model: Any) -> bool:
    try:
        return bool(can_run(model))
    except Exception as exc:                                       # unsure: do not pick it
        logger.warning("Escalation fit check failed for %s: %s", getattr(model, "name", "?"), exc)
        return False


def _explicit_list(settings: Any) -> list[str]:
    names = setting(settings, "escalation_models", []) or []
    if isinstance(names, str):
        names = [part.strip() for part in names.split(",")]
    return [str(name) for name in names if str(name).strip()]


OFF_VALUES = {"off", "false", "no", "none", "never", "disabled", "0"}


def escalation_off(settings: Any) -> bool:
    """agent.escalation is off: "off", or an unquoted YAML `off` / `no` / `false`, which YAML reads as False."""
    value = setting(settings, "escalation", "auto")
    if isinstance(value, bool):
        return not value
    return str(value).strip().lower() in OFF_VALUES


def auto_candidates(current: Any, installed: Iterable[Any], settings: Any = None) -> list[Any]:
    """Installed models clearly more capable than `current`, best first (no fit check)."""
    current_profile = profile_of(current, settings)
    floor = capability_score(current_profile) * MIN_GAIN
    current_name = getattr(current, "name", None)
    scored = []
    for model in installed:
        if getattr(model, "name", None) == current_name or not is_language_model(model):
            continue
        profile = profile_of(model, settings)
        if profile.effective_b is None or capability_score(profile) < floor:
            continue
        scored.append((rank_score(model, profile, current), model))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [model for _, model in scored]


def escalation_candidates(current: Any, installed: list[Any], settings: Any = None) -> list[Any]:
    """Candidates in the order they are tried (explicit list or automatic ranking); [] when escalation is off."""
    try:
        if escalation_off(settings):
            return []
        explicit = _explicit_list(settings)
        if not explicit:
            return auto_candidates(current, installed, settings)
        by_name = {getattr(model, "name", None): model for model in installed}
        return [by_name[name] for name in explicit
                if name in by_name and name != getattr(current, "name", None) and is_language_model(by_name[name])]
    except Exception as exc:                                       # a help: never a reason to fail the turn
        logger.warning("Escalation candidates not computed: %s", exc)
        return []


def pick_escalation_model(current: Any, installed: list[Any], can_run: Callable[[Any], bool],
                          settings: Any = None) -> Any | None:
    """The model to hand the turn to, or None (escalation off, nothing better installed or nothing fits)."""
    for model in escalation_candidates(current, installed, settings):
        if _safe_can_run(can_run, model):
            return model
    return None


async def pick_escalation_model_async(current: Any, installed: list[Any],
                                      can_run: Callable[[Any], Awaitable[bool]], settings: Any = None) -> Any | None:
    """pick_escalation_model with an async fit check (memory_planner.fit_estimate, residency are async)."""
    for model in escalation_candidates(current, installed, settings):
        try:
            if await can_run(model):
                return model
        except Exception as exc:                                   # unsure: do not pick it
            logger.warning("Escalation fit check failed for %s: %s", getattr(model, "name", "?"), exc)
    return None


@dataclass
class EscalationState:
    """Per turn: whether to escalate, and the record of the escalation done."""
    profile: ModelProfile
    enabled: bool = True
    escalated_to: str = ""
    reason: str = ""
    declined: list[str] = field(default_factory=list)      # reasons it was due but no model was available

    @classmethod
    def for_model(cls, model: Any, settings: Any = None) -> "EscalationState":
        profile = profile_of(model, settings)
        enabled = not escalation_off(settings) and wants("escalation", profile, settings)
        return cls(profile=profile, enabled=enabled)

    @property
    def escalated(self) -> bool:
        return bool(self.escalated_to)

    def should_escalate(self, attempts_resets: int, verification_failures: int, steps_without_progress: int) -> bool:
        """True once per turn when the small model is stuck (sets `reason`)."""
        if not self.enabled or self.escalated or self.declined or self.profile.size_class == LARGE:
            return False
        if attempts_resets >= ESCALATE_AFTER_RESETS:
            self.reason = "a strategy reset did not solve the problem"
        elif verification_failures >= ESCALATE_AFTER_VERIFICATION:
            self.reason = f"the verification failed {verification_failures} times"
        elif steps_without_progress >= STUCK_STEPS:
            self.reason = f"{steps_without_progress} steps without progress"
        else:
            return False
        return True

    def mark_escalated(self, model_name: str) -> None:
        self.escalated_to = model_name

    def mark_unavailable(self) -> None:
        """Due, but no bigger model can run: do not look again in this turn."""
        self.declined.append(self.reason or "no model")


def handoff_note(previous_model: str, attempts_text: str, requirements: str = "", language: str = "") -> str:
    """Step note for the bigger model: what the small one tried and why it failed."""
    attempts = (attempts_text or "").strip() or "- nothing recorded"
    if len(attempts) > MAX_ATTEMPTS_CHARS:
        attempts = "- ...\n" + attempts[-MAX_ATTEMPTS_CHARS:].split("\n", 1)[-1]
    section = f"Requirements of the request:\n{requirements.strip()}\n" if (requirements or "").strip() else ""
    return HANDOFF_NOTE.format(previous=previous_model or "the previous model", requirements=section,
                               attempts=attempts,
                               language=LANGUAGE_LINE.format(language=LANGUAGE_NAMES.get(language.lower(), language))
                               if language else "")
