"""
Side question while a turn runs (like Claude's /btw): "/btw <question>" in the message box.

The question is answered APART from the chat: one model call with no tools, made of a short instruction, a read-only
excerpt of the chat (the last user / assistant messages, text only) and the question. Nothing is saved: the running
turn is neither interrupted nor steered, its context never sees the question or the answer, and the chat's history
stays as it is. It works the same when no turn is running.

Model (the queue permitting, without loading another one): the model of the turn running in this chat, else the
model Ollama already has loaded (residency: no reload), else the chat's model, else the default one. The context
the model is loaded with is reused (a different num_ctx would make Ollama reload it). With one request at a time per
model (OLLAMA_NUM_PARALLEL=1) Ollama answers it between two steps of the running turn.

Setting: server.side_questions (on: it only adds the command, the turn's prompts stay as they are).
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import ModelAccess, SideQuestion

logger = logging.getLogger(__name__)

MAX_QUESTION_CHARS = 2000
EXCERPT_CHARS = 6000               # tail of the chat given as context (the most recent messages)
MESSAGE_CHARS = 1500               # each message at most this long in the excerpt
MAX_ANSWER_TOKENS = 700
AUTO_MODEL = "auto"
# Model-facing instruction: plain English, not translated
SIDE_PROMPT = ("You answer a quick side question the user asks while working in a chat. Below is a read-only excerpt "
               "of that chat for context. Answer the question briefly and directly, in the user's language. You "
               "cannot use tools or act on anything; this exchange is not added to the chat.")


class SideQuestionError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def enabled(settings: Any) -> bool:
    return bool(getattr(settings.server, "side_questions", True))


def chat_excerpt(messages: list[dict], limit: int = EXCERPT_CHARS) -> str:
    """The last user / assistant messages as text (no tools, no thinking), newest kept when the excerpt is cut."""
    lines: list[str] = []
    used = 0
    for message in reversed(messages):
        if message.get("role") not in ("user", "assistant") or not (message.get("content") or "").strip():
            continue
        text = message["content"].strip()
        if len(text) > MESSAGE_CHARS:
            text = text[:MESSAGE_CHARS] + " [...]"
        line = f"{'User' if message['role'] == 'user' else 'Assistant'}: {text}"
        if used + len(line) > limit and lines:
            break
        lines.append(line)
        used += len(line)
    return "\n\n".join(reversed(lines))


async def _choose_model(services: ModelAccess, runner: Any, conversation: dict) -> tuple[str, dict]:
    """(model, options): the running turn's model, the loaded one, the chat's, the default (see the module doc)."""
    residency = getattr(services, "residency", None)
    candidates = [getattr(runner, "_turn_models", {}).get(conversation["id"])]
    if residency is not None:
        try:
            resident = await residency.resident_model()
            candidates.append(resident.name if resident else None)
        except Exception as exc:                          # Ollama unreachable: the chat's or the default model
            logger.debug("Resident model not known: %s", exc)
    candidates.append(conversation.get("model"))
    candidates.append(services.settings.ollama.default_model)
    router = getattr(services, "router", None)
    candidates.append(getattr(router, "fast_model", None) or services.settings.router.fast_model)
    for name in candidates:
        if not name or name == AUTO_MODEL:
            continue
        info = await services.models.get(name)
        if info is not None:
            options = await residency.resident_options(name) if residency is not None else {}
            return name, options
    raise SideQuestionError(msg("No chat model is available to answer"), status_code=503)


async def answer(services: SideQuestion, runner: Any, conversation: dict, question: str) -> dict:
    """Answers the side question about `conversation` (the caller checked that it belongs to the user)."""
    if not enabled(services.settings):
        raise SideQuestionError(msg("Side questions are turned off (server.side_questions)"), status_code=404)
    question = (question or "").strip()
    if not question:
        raise SideQuestionError(msg("Empty message"))
    question = question[:MAX_QUESTION_CHARS]
    model, options = await _choose_model(services, runner, conversation)
    excerpt = chat_excerpt(services.conversations.list_messages(conversation["id"]))
    content = (f"[Excerpt of the chat]\n{excerpt}\n[End of the excerpt]\n\n" if excerpt else "") + f"Side question: {question}"
    from engine.core.awareness.time_awareness import brief_orientation

    location = services.location.current() if getattr(services, "location", None) is not None else None
    place = (await location).short() if location is not None else None
    # oriented in time and place as every chat turn is (it had neither)
    system = f"{SIDE_PROMPT}\n\n## Time and space orientation\n{brief_orientation(place)}"
    messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]
    try:
        reply = await services.ollama.chat(model, messages, think=False,
                                           options={**options, "num_predict": MAX_ANSWER_TOKENS})
    except Exception as exc:
        logger.warning("Side question not answered: %s", exc)
        raise SideQuestionError(msg("The side question could not be answered: {error}", error=str(exc)[:200]),
                                status_code=502) from exc
    return {"answer": (reply.get("content") or "").strip(), "model": model}
