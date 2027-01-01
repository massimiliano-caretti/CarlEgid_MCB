"""
Example requests of a skill: how a request in any language finds the skill it needs.

A SKILL.md may list requests that should select it, one per line, under its standard `metadata` (text -> text, so other
tools read the file unchanged):

    metadata:
      carlegid-examples: |
        put my downloads folder in order
        metti in ordine la cartella Scaricati

Why: a description says what a skill does, a request says what somebody wants. Measured on 60 Italian requests and 30
skills (2026-12-29, bge-m3): with the description alone 4 requests reached the bar of a built-in skill and none the
inline bar; with four examples each 35 of 60 reached the inline bar with the right skill, and none of 30 ordinary
requests did.

Matching: each example is embedded on its own; a skill's similarity is the best among its description and its examples.
The examples answer to a higher bar than a description (EXAMPLE_MARGIN), since a request is closer to another request
than to a description whatever they are about.

Counter-examples: "wake me at seven" is close to "give me my morning briefing" and needs no skill. The everyday requests
of builtin_skills/ordinary_requests.txt compete with the examples: a request closer to one of them selects no skill.

Loading its text (`clear`): a skill whose score passes one of the CLEAR_BARS (above the minimum, and ahead of the second
skill: the lower the score, the wider the lead) and leads the everyday requests by ORDINARY_LEAD. A long request with
file names and details scores lower than a short one, but its lead stays wide. Measured on 270 requests in two languages
that are not examples, 90 of them long: 221 load the right skill, 1 a wrong one; 6 of 240 everyday requests load one.
The inline bar of the other skills (0.72) loaded 21 of the first 60, and with short examples and one bar only 12 of the
60 long ones did.

The built-in skills are chosen by a classifier when the embedding model is the one it was made for (skill_choice.py,
2026-12-30); this comparison serves the skills of the user, and all of them with another model.

Cost: a turn never waits for these vectors. They are computed once in the background (BATCH texts at a time), kept in
<data>/cache/skill_vectors.npz, and until they are there the skill is found only by its name. The comparison is one
matrix product. A skill without examples is matched exactly as before (engine/memory/agent_skills.py).

Trials: a built-in skill whose metadata says `carlegid-trial: "true"` has not been measured yet; it exists only with
agent.builtin_skills: all (see `offered`).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

import numpy as np

logger = logging.getLogger(__name__)

EXAMPLES_KEY = "carlegid-examples"
TRIAL_KEY = "carlegid-trial"
MAX_EXAMPLES = 12
MAX_EXAMPLE_CHARS = 200
EXAMPLE_MARGIN = 0.10                     # similarity an example needs above the search's minimum (0.55 -> 0.65)
CLEAR_BARS = ((0.11, 0.03), (0.05, 0.05))  # (above the minimum similarity, ahead of the second skill with examples)
ORDINARY_LEAD = 0.04                      # ahead of the closest everyday request
ORDINARY = ""                             # their key among the scores (no skill has an empty name)
ORDINARY_FILE = Path(__file__).resolve().parent / "builtin_skills" / "ordinary_requests.txt"
BATCH = 8                                 # texts per background embedding request: a chat's own waits little
MAX_KEPT = 4000                           # vectors in the file (1,024 numbers each: 16 MB)
RETRY_AFTER_S = 120.0                     # after a failed background run
PROVEN, ALL, OFF = "proven", "all", "off"


def _metadata(frontmatter: dict) -> dict:
    data = frontmatter.get("metadata")
    return data if isinstance(data, dict) else {}


def examples_of(frontmatter: dict) -> tuple[str, ...]:
    """The example requests of a frontmatter, cleaned, without duplicates, at most MAX_EXAMPLES."""
    value = _metadata(frontmatter).get(EXAMPLES_KEY)
    lines = value.splitlines() if isinstance(value, str) else []
    clean = (" ".join(line.split()).lstrip("-• ").strip()[:MAX_EXAMPLE_CHARS] for line in lines)
    return tuple(dict.fromkeys(line for line in clean if line))[:MAX_EXAMPLES]


def trial_of(frontmatter: dict) -> bool:
    return str(_metadata(frontmatter).get(TRIAL_KEY) or "").strip().lower() == "true"


def builtin_mode(settings: Any) -> str:
    """agent.builtin_skills: proven (default) | all (the ones still on trial too) | off."""
    value = getattr(getattr(settings, "agent", None), "builtin_skills", PROVEN)
    if isinstance(value, bool):                      # YAML reads a bare off / on as a boolean
        return PROVEN if value else OFF
    value = str(value or "").strip().lower()
    return value if value in (PROVEN, ALL, OFF) else PROVEN


def offered(skills: Iterable[Any], mode: str) -> list[Any]:
    """The built-in skills this mode lets exist."""
    return [] if mode == OFF else [skill for skill in skills if mode == ALL or not skill.trial]


@lru_cache(maxsize=1)
def ordinary_requests() -> tuple[str, ...]:
    lines = ORDINARY_FILE.read_text(encoding="utf-8").splitlines()
    return tuple(line.strip() for line in lines if line.strip() and not line.startswith("#"))


def clear(scores: dict[str, float], min_similarity: float, ordinary: float = 0.0) -> str:
    """The name of the skill that clearly leads the others and the everyday requests ("" when none does)."""
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    if not ranked or ranked[0][1] < ordinary + ORDINARY_LEAD:
        return ""
    name, score = ranked[0]
    lead = score - ranked[1][1] if len(ranked) > 1 else CLEAR_BARS[0][1]      # no rival: the higher bar decides
    return name if any(score >= min_similarity + above and lead >= ahead for above, ahead in CLEAR_BARS) else ""


class ExampleVectors:
    """The vectors of the skills with examples: computed in the background, kept on disk, compared as one matrix."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self._vectors: dict[str, np.ndarray] | None = None
        self._task: asyncio.Task | None = None
        self._not_before = 0.0
        self._matrix: tuple[tuple, np.ndarray, list[tuple[str, bool]]] | None = None

    @staticmethod
    def _key(model: str, text: str) -> str:
        """One key for one model: Ollama serves the same one as `name` and `name:latest`."""
        model = model.removesuffix(":latest")
        return hashlib.sha256(f"{model}\n{text}".encode("utf-8")).hexdigest()

    @staticmethod
    def _texts(skill: Any) -> list[str]:
        """Description first (as every other skill is matched), then the examples."""
        from engine.memory.skill_library import embedding_text

        return [embedding_text(skill.name, skill.description, skill.trigger), *skill.examples]

    def _loaded(self) -> dict[str, np.ndarray]:
        if self._vectors is None:
            from engine.agents.tool_choice import embedding_cache
            self._vectors = embedding_cache.load(self._path)
        return self._vectors

    def scores(self, client: Any, model: str, query: list[float], skills: list[Any]) -> dict[str, tuple[float, float]]:
        """{skill name: (similarity of its description, best similarity of its examples)} of the skills whose vectors
        are ready, and the closest everyday request under ORDINARY; the others start being computed in the background.
        Until the everyday requests are ready no skill is given: they decide too."""
        known = self._loaded()
        groups = [(ORDINARY, list(ordinary_requests())), *((skill.name, self._texts(skill)) for skill in skills)]
        wanted = {self._key(model, text): text for _, texts in groups for text in texts}
        missing = [text for key, text in wanted.items() if key not in known]
        if missing:
            self._start(client, model, missing, wanted=set(wanted))
        rows, vectors = [], []
        for name, texts in groups:
            keys = [self._key(model, text) for text in texts]
            if all(key in known for key in keys):
                rows += [(name, name == ORDINARY or index > 0) for index in range(len(keys))]
                vectors += keys
            elif name == ORDINARY:
                return {}
        matrix = self._matrix_of(tuple(vectors), known, rows)
        asked = np.asarray(query, dtype=np.float32)
        if matrix is None or matrix.shape[1] != asked.shape[0]:
            return {}
        norm = float(np.linalg.norm(asked))
        found: dict[str, tuple[float, float]] = {}
        for (name, example), score in zip(rows, (matrix @ (asked / norm)).tolist() if norm else [0.0] * len(rows)):
            description, best = found.get(name, (0.0, 0.0))
            found[name] = (description, max(best, score)) if example else (score, best)
        return found

    def _matrix_of(self, keys: tuple, known: dict, rows: list) -> np.ndarray | None:
        if self._matrix is None or self._matrix[0] != keys:
            try:
                stacked = np.stack([known[key] for key in keys]).astype(np.float32)
            except ValueError:                       # vectors of different sizes: another model's under one name
                return None
            norms = np.linalg.norm(stacked, axis=1, keepdims=True)
            self._matrix = (keys, stacked / np.where(norms == 0, 1.0, norms), rows)
        return self._matrix[1]

    # ------------------------------------------------------------------ background
    def _start(self, client: Any, model: str, texts: list[str], wanted: set[str]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:                         # no event loop (a script): nothing to run it on
            return
        if (self._task is not None and not self._task.done()) or loop.time() < self._not_before:
            return
        self._task = loop.create_task(self._compute(client, model, list(texts), wanted))

    async def _compute(self, client: Any, model: str, texts: list[str], wanted: set[str]) -> None:
        known = self._loaded()
        try:
            for start in range(0, len(texts), BATCH):
                part = texts[start:start + BATCH]
                vectors = await client.embed(model, part)
                if len(vectors) != len(part):
                    raise ValueError("the embedding model returned fewer vectors than texts")
                known.update({self._key(model, text): np.asarray(vector, dtype=np.float32)
                              for text, vector in zip(part, vectors)})
        except Exception as exc:
            self._not_before = asyncio.get_running_loop().time() + RETRY_AFTER_S
            logger.info("Examples of the skills not embedded yet, tried again later: %s", exc)
        from engine.agents.tool_choice import embedding_cache
        # Another project's skills stay in the file; past MAX_KEPT only what this search needed is written again
        kept = {key: known[key] for key in wanted if key in known} if len(known) > MAX_KEPT else dict(known)
        await asyncio.to_thread(embedding_cache.save, self._path, kept)

    async def ready(self) -> None:
        """Waits for the background work (tests and measuring scripts; a turn never does)."""
        if self._task is not None:
            await self._task
