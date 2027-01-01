"""
A fake of the small model and of the local embedding model for the self's creativity and dreams (no network, no real
model): chat() answers the GENERATE, EXPLORE and DREAM prompts by recognising them; embed() returns deterministic
bag-of-words vectors (texts that share words are close), or the vectors a test sets for given texts.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re

IDEAS = [{"idea": "Stars and volcanoes both release heat from deep inside: a map of volcanoes as the stars of the "
                  "earth", "blend": "inner heat"},
         {"idea": "A volcano observatory that reads eruptions the way astronomers read stars", "blend": "reading fire"}]
RATINGS = [{"n": 1, "useful": 4, "coherent": 5, "resolves": False, "use": "draw a map of volcanoes and stars"},
           {"n": 2, "useful": 3, "coherent": 4, "resolves": False, "use": "compare stars and volcanoes"}]
DREAM = {"dream": "I walk on a warm volcano that glows like a star, and the stars answer with heat.",
         "feeling": "curious", "coping": "I cool the room by opening a window"}


def vector(text: str, dims: int = 64) -> list[float]:
    """A deterministic bag-of-words embedding (normalised)."""
    found = [0.0] * dims
    for word in re.findall(r"[^\W_]+", str(text).lower()):
        if len(word) >= 3:
            found[int(hashlib.sha1(word.encode()).hexdigest(), 16) % dims] += 1.0
    norm = math.sqrt(sum(value * value for value in found)) or 1.0
    return [value / norm for value in found]


class FakeModel:
    def __init__(self):
        self.delay, self.prompts, self.embedded, self.unloaded = 0.0, [], [], []
        self.ideas, self.ratings, self.dream = [dict(item) for item in IDEAS], [dict(item) for item in RATINGS], \
            dict(DREAM)
        self.vectors: dict[str, list[float]] = {}

    async def chat(self, model, messages, tools=None, think=None, options=None, *, format=None):
        prompt = messages[0]["content"]
        self.prompts.append(prompt)
        if self.delay:
            await asyncio.sleep(self.delay)
        if "You are dreaming" in prompt:
            return {"content": json.dumps(self.dream)}
        if "candidate ideas" in prompt:
            return {"content": json.dumps({"ratings": self.ratings})}
        return {"content": json.dumps({"ideas": self.ideas})}

    async def embed(self, model, texts):
        self.embedded.append((model, list(texts)))
        return [self.vectors.get(text) or vector(text) for text in texts]

    async def loaded_models(self, max_age=0):
        return []

    async def unload_model(self, model):
        self.unloaded.append(model)
