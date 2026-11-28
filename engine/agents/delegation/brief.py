"""
The sub-agent's first message (I183, D52): the task the main agent wrote, then the user's own context.

A small orchestrator rewrites the request lossily when it delegates; the sub-agent then works on the wrong thing.
So the ENGINE adds, after the delegated task, one "Context from the main agent" section built from the turn
(engine/agents/delegation/turn.py): the user's request verbatim, the files attached to the turn with their paths,
the Intent Contract (goal, read-only, constraints, answer format, success criteria, assumptions), the two earlier
user messages and the user's language. The section has a token budget (~1/40 of the sub-agent's context, at most
BRIEF_MAX_TOKENS); when it does not fit, the earlier messages go first, then the contract lines, then the
attachments beyond the first ones, and the request is shortened last (never dropped).

The brief is the FIRST message of the sub-agent's ephemeral transcript: it does not touch the main turn's prompt
cache. agent.delegation_brief: false (or no DelegationTurn) = the delegated task alone, byte-identical to before.
"""

from __future__ import annotations

from typing import Any

from engine.core.i18n import LANGUAGE_NAMES
from engine.llm.context.context_builder import CHARS_PER_TOKEN, estimate_text_tokens

BRIEF_MAX_TOKENS = 600
BRIEF_MIN_TOKENS = 150
CONTEXT_SHARE = 40                    # the brief takes at most 1/40 of the sub-agent's context (like the Intent note)
MESSAGE_CHARS = 400                   # one earlier message at most
ITEM_CHARS = 160
KEPT_ATTACHMENTS = 3                  # attachments that survive a tight budget

# Live 2026-10-23: given these paths, the agent looked for the files in its workspace and reported them as missing
ATTACHED_TITLE = "Files attached by the user (use these exact paths: they are not in your workspace):"
TITLE = "## Context from the main agent (the user's own words and files; the task above comes first)"
LANGUAGES = LANGUAGE_NAMES


def brief_budget(context_tokens: int | None) -> int:
    """Token cap of the context section for a sub-agent with this context window."""
    if not context_tokens or context_tokens <= 0:
        return BRIEF_MAX_TOKENS
    return max(BRIEF_MIN_TOKENS, min(BRIEF_MAX_TOKENS, int(context_tokens) // CONTEXT_SHARE))


def _short(text: Any, limit: int = ITEM_CHARS) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


def _normalized(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def contract_lines(contract: Any) -> list[str]:
    """The Intent Contract lines a sub-agent needs, most important first (no clarification: it cannot ask)."""
    if contract is None:
        return []
    from engine.agents.intent.contract import format_name

    lines = []
    if getattr(contract, "goal", ""):
        lines.append(f"Goal: {_short(contract.goal, 220)}")
    if getattr(contract, "read_only", False):
        lines.append("Read-only request: explain or propose, do not change files")
    if getattr(contract, "constraints", None):
        lines.append("Constraints: " + "; ".join(_short(c) for c in contract.constraints))
    criteria = success_criteria(contract)
    if criteria:
        lines.append("Done when: " + "; ".join(_short(c) for c in criteria))
    fmt = format_name(getattr(contract, "answer_format", None))
    if fmt:
        lines.append(f"Answer format the user asked for: {fmt}")
    if getattr(contract, "answer_language", None):
        lines.append(f"The user asked for answers in {contract.answer_language}")
    if getattr(contract, "unknowns", None):
        lines.append("Not stated by the user (pick a reasonable default and say which): "
                     + "; ".join(_short(u, 100) for u in contract.unknowns))
    if getattr(contract, "assumptions", None):
        lines.append("Assumptions already declared: " + "; ".join(_short(a, 100) for a in contract.assumptions))
    return lines


def success_criteria(contract: Any) -> list[str]:
    """The success criteria of the contract ([] when none)."""
    return [str(c) for c in (getattr(contract, "success_criteria", None) or []) if str(c).strip()]


def _render(request: str, attachments: list[str], intent: list[str], earlier: list[str], language: str,
            readings: list[str] = ()) -> str:
    parts = [TITLE]
    if request:
        parts.append(f'User\'s request (verbatim):\n"""\n{request}\n"""')
    if attachments:
        parts.append(f"{ATTACHED_TITLE}\n" + "\n".join(f"- {line}" for line in attachments))
    if intent:
        parts.append("What the user wants:\n" + "\n".join(f"- {line}" for line in intent))
    if earlier:
        parts.append("Earlier messages of the user (oldest first):\n" + "\n".join(f"- {line}" for line in earlier))
    if readings:
        parts.append("How the user's pictures were already read (keep their labels exactly as written here; do not "
                     "guess what an acronym means):\n" + "\n---\n".join(readings))
    if language:
        parts.append(f"The user writes in {language}: texts and files meant for the user in that language.")
    return "\n\n".join(parts) if len(parts) > 1 else ""


def context_section(task: str, turn: Any, budget_tokens: int = BRIEF_MAX_TOKENS) -> str:
    """The context section for this delegated task ("" when the turn adds nothing the task does not already say)."""
    if turn is None:
        return ""
    request = str(getattr(turn, "request_text", "") or "").strip()
    if request and _normalized(request) in _normalized(task):
        request = ""                                             # the task already quotes it (e.g. best-of-N attempts)
    attachments = [f"{ref.name}: {ref.path}" if ref.path else ref.name for ref in getattr(turn, "attachments", [])]
    intent = contract_lines(turn.contract())
    earlier = [_short(text, MESSAGE_CHARS) for text in getattr(turn, "earlier", [])]
    readings = list(getattr(turn, "readings", None) or [])
    code = str(getattr(turn, "language", "") or "").split("-")[0].lower()
    language = LANGUAGES.get(code, code)

    def fits(text: str) -> bool:
        return estimate_text_tokens(text) <= budget_tokens

    text = _render(request, attachments, intent, earlier, language, readings)
    while not fits(text) and readings:
        readings = readings[1:]                                  # the older reading first
        text = _render(request, attachments, intent, earlier, language, readings)
    while not fits(text) and earlier:
        earlier = earlier[1:]                                    # the oldest message first
        text = _render(request, attachments, intent, earlier, language, readings)
    while not fits(text) and intent:
        intent = intent[:-1]
        text = _render(request, attachments, intent, earlier, language, readings)
    if not fits(text) and len(attachments) > KEPT_ATTACHMENTS:
        attachments = attachments[:KEPT_ATTACHMENTS] + [f"... {len(attachments) - KEPT_ATTACHMENTS} more"]
        text = _render(request, attachments, intent, earlier, language, readings)
    if not fits(text) and request:
        rest = estimate_text_tokens(_render("", attachments, intent, earlier, language, readings))
        keep = max(int((budget_tokens - rest) * CHARS_PER_TOKEN) - 20, 200)
        request = request[:keep].rstrip() + " […]"
        text = _render(request, attachments, intent, earlier, language, readings)
    return text


def build_brief(task: str, turn: Any, settings: Any, context_tokens: int | None = None) -> str:
    """The sub-agent's first message: the task, then the context section (the task alone when off or empty)."""
    from engine.agents.delegation.options import brief_enabled

    if turn is None or not brief_enabled(settings):
        return task
    section = context_section(task, turn, brief_budget(context_tokens))
    return f"{task}\n\n{section}" if section else task
