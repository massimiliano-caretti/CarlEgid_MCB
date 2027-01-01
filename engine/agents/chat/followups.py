"""
Suggestions to continue the conversation (like the suggested questions of ChatGPT).

Generated on request of the interface AFTER the end of the answer (so they do not
slow it down), with the fast model. They are saved as a "suggestions" attachment
of the last answer: when the chat is reloaded they stay where they are.
They are not proposed after the long jobs of the agent (code, multi-step tasks)
nor when CarlEgid has already asked a question with its own options, nor when
the suggestion model would evict the loaded model (engine/llm/residency/residency.py).
"""

from __future__ import annotations

import json
import logging
import re

from engine.core.ids import new_id
from engine.core.service_views import ChatModels
from engine.storage.conversation_store.turn_snapshot import chat_messages


logger = logging.getLogger(__name__)

MIN_ANSWER_CHARS = 120
MAX_TOOL_CALLS_IN_TURN = 4
PROMPT = """This is the last part of a conversation between a user and an assistant.

USER: {question}

ASSISTANT: {answer}

Propose 3 short messages (at most 9 words each) that the USER could write now to continue: a
deeper look, a practical action, an alternative. Write them in the same language as the user and from the user's point
of view (e.g. "Show me a practical example"). Reply ONLY with a JSON array of 3 strings."""


def _last_turn(messages: list[dict]) -> tuple[dict | None, dict | None, list[dict]]:
    """(last user message, last answer with text, all the messages of the turn)."""
    user_index = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=None)
    if user_index is None:
        return None, None, []
    turn = messages[user_index + 1:]
    answer = next((m for m in reversed(turn) if m["role"] == "assistant" and (m.get("content") or "").strip()), None)
    return messages[user_index], answer, turn


def parse_options(text: str) -> list:
    """
    The first JSON list of strings in the reply. Models often add text (or a second list) after it:
    decode from the first "[" and ignore whatever follows, instead of a greedy "[...]" match.
    """
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\[", text or ""):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return value
    return []


async def suggest_followups(services: ChatModels, conversation_id: str) -> list[str]:
    """Suggestions for the last answer of the chat (empty list when it is not appropriate to propose any)."""
    if not services.settings.interface.follow_up_suggestions:
        return []
    question, answer, turn = _last_turn(chat_messages(services, conversation_id))
    if not question or not answer or len(answer["content"]) < MIN_ANSWER_CHARS:
        return []
    attachments = [a for m in turn for a in (m.get("attachments") or [])]
    existing = next((a for a in attachments if a.get("kind") == "suggestions"), None)
    if existing:
        return existing.get("options") or []
    tool_calls = sum(len(m.get("tool_calls") or []) for m in turn)
    agent_model = services.settings.router.agent_model if services.router else None
    if any(a.get("kind") == "choices" for a in attachments) or tool_calls > MAX_TOOL_CALLS_IN_TURN or answer.get("model") == agent_model:
        return []
    prompt = PROMPT.format(question=question["content"][:1200], answer=answer["content"][:2500])
    from engine.llm.residency.residency import SKIP, AuxChoice, side_chat

    model, extra_options = services.settings.ollama.title_model, {}
    choice = None
    residency = getattr(services, "residency", None)
    if residency is not None:
        choice = await residency.choose(model, SKIP)
        if not choice.runnable:
            return []                    # optional: never worth evicting the model the user is working with
        keep_cache = getattr(getattr(services.settings, "residency", None), "suggestions_keep_cache", True)
        holds = getattr(residency, "holds_chat_cache", None)
        if keep_cache and holds is not None and await residency.cache_at_stake(choice.model):
            # D86: nor worth wiping the cached prompt of the chat the user is in; a continuation of it is fine (a)
            prefix = await residency.chat_prefix(choice.model, conversation_id)
            if prefix is None:
                return []
            choice = AuxChoice(choice.model, dict(prefix.get("options") or {}), "chat prefix", prefix)
        model, extra_options = choice.model, choice.options
    try:
        reply = await side_chat(services.ollama, choice or AuxChoice(model, extra_options, "standalone"), prompt,
                                {"temperature": 0.6, "num_predict": 160})
        options = [str(o).strip()[:90] for o in parse_options(reply.get("content", "")) if str(o).strip()][:3]
    except Exception as exc:
        logger.info("Follow-up suggestions not generated: %s", exc)
        return []
    if options:
        services.conversations.append_attachment(answer["id"], {"id": new_id(), "kind": "suggestions", "name": "suggestions",
                                                                "options": options})
    return options
