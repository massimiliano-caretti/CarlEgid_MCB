"""
The owner's question to the Model Arena and its options, the same for both models: the prompt, an optional system
prompt, temperature, the most tokens an answer may write, the model's reasoning (only for models that have it) and
blind mode (the names and the measurements stay hidden until the vote; the server draws which model is A).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, replace
from typing import Any

from engine.core.i18n import msg

PROMPT_CHARS = 20_000
SYSTEM_CHARS = 8_000
MAX_TOKENS_DEFAULT, MAX_TOKENS_LIMIT = 512, 8192
TEMPERATURE_DEFAULT, TEMPERATURE_LIMIT = 0.7, 2.0
CONTEXT_FLOOR, CONTEXT_STEP, CONTEXT_MARGIN = 4096, 2048, 256
CHARS_PER_TOKEN = 3                              # the engine's rough estimate (call_context: chars / 3)


class Refused(Exception):
    """A run that cannot start (or a vote that cannot be counted): the HTTP status and the owner's text."""

    def __init__(self, status: int, text):
        super().__init__(str(text))
        self.status, self.text = status, text


@dataclass(frozen=True)
class ArenaRequest:
    prompt: str
    model_a: str
    model_b: str
    system: str = ""
    temperature: float = TEMPERATURE_DEFAULT
    max_tokens: int = MAX_TOKENS_DEFAULT
    think: bool = False
    blind: bool = False

    def drawn(self, chooser: random.Random | None = None) -> "ArenaRequest":
        """Blind mode: A and B swapped half of the time, so the order the owner picked them in tells nothing."""
        if not self.blind or not (chooser or random.SystemRandom()).getrandbits(1):
            return self
        return replace(self, model_a=self.model_b, model_b=self.model_a)

    def messages(self) -> list[dict]:
        system = [{"role": "system", "content": self.system}] if self.system.strip() else []
        return [*system, {"role": "user", "content": self.prompt}]

    def context_tokens(self) -> int:
        """One context for both models, enough for the prompt and the longest answer (a fair comparison; a model
        already loaded with a larger one keeps its own: a different context would reload it)."""
        need = (len(self.prompt) + len(self.system)) // CHARS_PER_TOKEN + self.max_tokens + CONTEXT_MARGIN
        steps = -(-need // CONTEXT_STEP)
        return max(CONTEXT_FLOOR, steps * CONTEXT_STEP)

    def options(self, num_ctx: int) -> dict:
        return {"temperature": float(self.temperature), "num_predict": int(self.max_tokens), "num_ctx": int(num_ctx)}


def from_fields(fields: dict[str, Any]) -> ArenaRequest:
    """The request from the page's fields (None = the arena's default), or Refused(400) naming the wrong one."""
    prompt, system = str(fields.get("prompt") or ""), str(fields.get("system") or "")
    if not prompt.strip():
        raise Refused(400, msg("Write the prompt both models will answer"))
    if len(prompt) > PROMPT_CHARS or len(system) > SYSTEM_CHARS:
        raise Refused(400, msg("The prompt is too long for the Model Arena (at most {prompt} characters, the system "
                               "prompt {system})", prompt=PROMPT_CHARS, system=SYSTEM_CHARS))
    temperature = TEMPERATURE_DEFAULT if fields.get("temperature") is None else float(fields["temperature"])
    max_tokens = MAX_TOKENS_DEFAULT if fields.get("max_tokens") is None else int(fields["max_tokens"])
    if not 0 <= temperature <= TEMPERATURE_LIMIT:
        raise Refused(400, msg("Temperature between 0 and {limit}", limit=TEMPERATURE_LIMIT))
    if not 1 <= max_tokens <= MAX_TOKENS_LIMIT:
        raise Refused(400, msg("Max tokens between 1 and {limit}", limit=MAX_TOKENS_LIMIT))
    return ArenaRequest(prompt=prompt, model_a=str(fields.get("model_a") or ""), model_b=str(fields.get("model_b") or ""),
                        system=system, temperature=temperature, max_tokens=max_tokens,
                        think=bool(fields.get("think")), blind=bool(fields.get("blind")))


def defaults() -> dict:
    """What the page shows before the owner changes anything, and the limits it checks against."""
    return {"temperature": TEMPERATURE_DEFAULT, "max_tokens": MAX_TOKENS_DEFAULT, "temperature_limit": TEMPERATURE_LIMIT,
            "max_tokens_limit": MAX_TOKENS_LIMIT, "prompt_chars": PROMPT_CHARS, "system_chars": SYSTEM_CHARS}


def pair_key(first: str, second: str) -> tuple[str, str]:
    """The pair of two models whatever their order (the win table counts x-y and y-x together)."""
    return (first, second) if first <= second else (second, first)
