"""
Which built-in skill a request asks for, or none: a linear classifier on the request's own vector.

Why: comparing a request with a handful of examples (engine/memory/skill_examples.py) recognises the requests that look
like an example. On coding requests written by somebody who had not read the skills it loaded the right one for 41 of 90,
and more examples only helped the requests they resembled (2026-12-30). A classifier learns from many varied requests,
also from many that need no skill, what sets the skills apart: on 72 requests never seen before it loads the right skill
for 53, where the examples find 31, none wrong; 2 of 60 everyday requests load one. scripts/bench/skill_selection.py
measures it.

Cost: the turn has the request's vector already (tools and memories use it), so a choice is one product of a vector by
a matrix of 1,024 x 42 numbers, about 20 microseconds, and nothing is embedded in the background.

The file, builtin_skills/choice.npz, is made by scripts/dev/train_skill_choice.py for ONE embedding model: with another
one, without the file or with a skill the file does not know, the examples decide as before. It holds numbers and the
skills' names, no request. A skill of a project or of the home folder is never judged here.
"""

from __future__ import annotations

import logging
import zipfile
import zlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import numpy as np

from engine.memory import skill_examples

logger = logging.getLogger(__name__)

FILE = Path(__file__).resolve().parent / "builtin_skills" / "choice.npz"
NO_SKILL = ""                             # the class of the requests that need none
BUILTIN = "builtin"                       # agent_skills.SOURCE_BUILTIN (that module imports this one)
SHOWN = (0.72, 0.92)                      # a chosen skill on the scale of the similarities: at the inline bar or above
LISTED = 0.71                             # not clear, or beside a skill of the user's own that is: its text not loaded
NEAR = 0.6                                # share of the needed score from which a skill is listed


@dataclass(frozen=True)
class Choice:
    model: str                            # the embedding model it was made for, without ":latest"
    names: tuple[str, ...]                # the classes, NO_SKILL among them
    weights: np.ndarray                   # vector size x classes
    bias: np.ndarray
    least: float                          # score a skill needs
    lead: float                           # and its distance from the second class

    def knows(self, name: str) -> bool:
        return name in self.names

    def of(self, vector: list[float]) -> tuple[str, float, bool]:
        """(the skill the request is about or NO_SKILL, its score, whether it clearly asks for it)."""
        asked = np.asarray(vector, dtype=np.float32)
        norm = float(np.linalg.norm(asked)) if asked.ndim == 1 else 0.0
        if not norm or asked.shape[0] != self.weights.shape[0]:
            return NO_SKILL, 0.0, False
        scores = asked / norm @ self.weights + self.bias
        second, first = np.argsort(scores)[-2:]
        best = float(scores[first])
        clear = best >= self.least and best - float(scores[second]) >= self.lead
        return (self.names[int(first)] if best >= NEAR * self.least else NO_SKILL), best, clear


def base_name(model: str) -> str:
    """Ollama serves the same model as `name` and `name:latest`."""
    return str(model or "").strip().lower().removesuffix(":latest")


def read(file: Path) -> Choice | None:
    try:
        with np.load(file, allow_pickle=False) as data:
            choice = Choice(str(data["model"]), tuple(str(name) for name in data["names"]),
                            data["weights"].astype(np.float32), data["bias"].astype(np.float32),
                            float(data["least"]), float(data["lead"]))
    except (OSError, EOFError, ValueError, KeyError, zipfile.BadZipFile, zlib.error) as exc:   # missing, cut, damaged
        logger.info("Choice of the built-in skills not read, their examples decide: %s", exc)
        return None
    right = choice.weights.ndim == 2 and choice.weights.shape[1] == len(choice.names) == len(choice.bias) >= 2
    return choice if right else None


@lru_cache(maxsize=1)
def _shipped() -> Choice | None:
    return read(FILE)


def for_model(model: str) -> Choice | None:
    """The classifier made for this embedding model (None: the examples decide)."""
    choice = _shipped()
    return choice if choice is not None and choice.model == base_name(model) else None


def taught(examples: skill_examples.ExampleVectors, client: Any, model: str, vector: list[float], skills: list[Any],
           scores: dict[str, float], min_similarity: float, bar: Callable[[Any, float], float]) -> tuple[set[str], str]:
    """
    (names of the skills with example requests that this request is about, the one whose text it loads or ""); their
    scores are written in `scores`. The classifier judges the built-in ones it knows, the examples all the others.
    """
    from engine.memory.skill_library import INLINE_SKILL_SIMILARITY

    choice = for_model(model)
    judged = {skill.name for skill in skills
              if choice is not None and skill.examples and skill.source == BUILTIN and choice.knows(skill.name)}
    others = [skill for skill in skills if skill.examples and skill.name not in judged]
    relevant, leading = _by_example(examples, client, model, vector, others, scores, min_similarity, bar) if others \
        else (set(), "")
    if not judged:
        return relevant, leading
    name, score, clear = choice.of(vector)
    if name not in judged:                    # none, or one that is not offered (on trial, or replaced by the user's)
        return relevant, leading
    own = leading or any(scores[skill.name] >= INLINE_SKILL_SIMILARITY for skill in skills if skill.source != BUILTIN)
    low, high = SHOWN
    if own or not clear:
        scores[name] = LISTED
        return relevant | {name}, leading
    scores[name] = low + (high - low) * min(1.0, (score - choice.least) / (1 - choice.least))
    return relevant | {name}, name


def _by_example(examples: skill_examples.ExampleVectors, client: Any, model: str, vector: list[float],
                skills: list[Any], scores: dict[str, float], min_similarity: float,
                bar: Callable[[Any, float], float]) -> tuple[set[str], str]:
    """The same for the skills that only their examples describe (skill_examples.py)."""
    relevant: set[str] = set()
    found = examples.scores(client, model, vector, skills)
    ordinary = found.get(skill_examples.ORDINARY, (0.0, 0.0))[1]                 # the closest everyday request
    for skill in skills:
        described, example = found.get(skill.name, (0.0, 0.0))
        scores[skill.name] = max(described, example)
        if scores[skill.name] > ordinary and (described >= bar(skill, min_similarity)
                                              or example >= min_similarity + skill_examples.EXAMPLE_MARGIN):
            relevant.add(skill.name)
    leading = skill_examples.clear({skill.name: scores[skill.name] for skill in skills}, min_similarity, ordinary)
    return relevant | ({leading} - {""}), leading                       # ahead by a wide margin: below the bar too
