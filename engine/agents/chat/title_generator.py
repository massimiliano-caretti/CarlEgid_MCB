"""
Automatic generation of a chat title (like ChatGPT).

After the first answer a lightweight model proposes a title of a few words,
so the chat appears in the history with a meaningful name.

The title never delays the answer: the chat runner saves a provisional title
(the first words of the request) before the end of the turn and asks for the
model title in the background. With a residency policy (engine/llm/residency/residency.py)
the title model is used only if it does not evict the loaded model; otherwise the
title waits until CarlEgid is idle and is written by the resident model.
"""

from __future__ import annotations

import logging
import re

from engine.llm.backends.ollama_client import OllamaClient
from engine.storage.conversation_store import DEFAULT_TITLE

logger = logging.getLogger(__name__)

TITLE_PROMPT = """Create a very short title (at most 6 words, no quotes, no final period) that summarises
the TOPIC of this conversation (e.g. "Asking for date and time", "Script to remove image backgrounds").
Do not include dates, times or numbers found in the answer. Write the title in the user's language. Reply ONLY with the title.

USER: {user}
ASSISTANT: {assistant}"""

MAX_TITLE_CHARS = 60


def clean_title(raw: str) -> str:
    title = raw.strip().splitlines()[0] if raw.strip() else ""
    # label the model may put before the title (it writes in the user's language: multilingual data)
    title = re.sub(r"^(titolo|title)\s*:\s*", "", title, flags=re.IGNORECASE)
    title = title.strip(" \"'`*#.")
    return title[:MAX_TITLE_CHARS]


def fallback_title(user_text: str) -> str:
    words = user_text.split()
    return (" ".join(words[:6]) + ("..." if len(words) > 6 else "")) or DEFAULT_TITLE


class TitleGenerator:
    def __init__(self, client: OllamaClient, model: str):
        self._client = client
        self._model = model
        self.residency = None          # ResidencyPolicy (set by the services); None = always the title model

    async def generate(self, user_text: str, assistant_text: str, model: str | None = None,
                       extra_options: dict | None = None, choice=None) -> str:
        from engine.llm.residency.residency import AuxChoice, PrefixNotUsable, side_chat

        try:
            reply = await side_chat(
                self._client, choice or AuxChoice(model or self._model, dict(extra_options or {}), "standalone"),
                TITLE_PROMPT.format(user=user_text[:1500], assistant=assistant_text[:1500]),
                {"temperature": 0.3, "num_predict": 30})
            return clean_title(reply.get("content") or "") or fallback_title(user_text)
        except PrefixNotUsable:
            raise                                   # run_aux defers it to a standalone prompt
        except Exception as exc:
            logger.warning("Automatic title not generated: %s", exc)
            return fallback_title(user_text)

    async def generate_when_possible(self, user_text: str, assistant_text: str, main_model: str | None = None) -> str | None:
        """
        Title written without evicting the loaded model: at once with the title model when it fits,
        otherwise when CarlEgid is idle (with the resident model). None if it could not be written.
        """
        if self.residency is None:
            return await self.generate(user_text, assistant_text)

        async def run(choice) -> str:
            return await self.generate(user_text, assistant_text, model=choice.model, extra_options=choice.options,
                                       choice=choice)

        # On the chat's model: a continuation of the chat (D86 (a)) or deferred until the chat is quiet (the
        # provisional title, the first words of the request, stays until then)
        return await self.residency.run_aux(self._model, run, main_model=main_model, extendable=True, yields=True)
