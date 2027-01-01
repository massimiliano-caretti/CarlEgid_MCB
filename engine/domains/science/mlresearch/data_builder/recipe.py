"""
A recipe as data: read from YAML or JSON (YAML's safe loader: no object of any Python type), its defaults filled in,
its canonical form (the JSON the cache keys and the run's snapshot are made from) and its YAML text.

  name: correction-casebook        the file's name: letters, digits, "-", "_", "."
  seed: 42                         every sampler and model call of row i is seeded from it, the block and i
  rows: 0                          rows to make (0: one per row of the seed block)
  model: ""                        the model blocks' default model ("" = the batch-jobs model, else the chat default)
  budget: {tokens: 0, minutes: 0}  a full run stops at these (0 = no cap)
  blocks: [...]                    blocks.py KINDS, each {id, kind, ...its fields}
  output: {format, ...}            OUTPUT_FIELDS: how a row becomes a training example (output.py)
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from typing import Any

from engine.domains.science.mlresearch.data_builder.blocks import COMMON, KINDS

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
TOP_LEVEL = {"name": "", "summary": "", "seed": 42, "rows": 0, "model": "", "allow_remote": False,
             "budget": {"tokens": 0, "minutes": 0}, "blocks": [], "output": {}}
FORMATS = ("messages", "alpaca", "prompt_response", "text")
OUTPUT_FIELDS = {"messages": ("system", "user", "assistant", "messages"),
                 "alpaca": ("system", "instruction", "input", "output"),
                 "prompt_response": ("system", "prompt", "response"),
                 "text": ("text",)}
OUTPUT_OPTIONS = {"format": "messages", "validation_ratio": 0.1, "dedupe": "near", "near_threshold": 0.8,
                  "sample_size": 20, "max_seq": 2048, "name": ""}
MAX_TEXT = 1_000_000                    # characters of a recipe file


class RecipeError(ValueError):
    """The text is not a recipe at all (not YAML / JSON, not a mapping): the message says why."""


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def parse(text: str) -> dict:
    """A recipe from its YAML or JSON text (JSON is YAML too)."""
    import yaml

    if len(text) > MAX_TEXT:
        raise RecipeError(f"the recipe is over {MAX_TEXT} characters")
    try:
        data = yaml.safe_load(text) if text.strip() else {}
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        raise RecipeError(f"not valid YAML / JSON{where}: {getattr(exc, 'problem', None) or exc}") from None
    if not isinstance(data, dict):
        raise RecipeError("a recipe is a mapping (name, blocks, output, ...)")
    return data


def normalised(data: dict) -> dict:
    """A copy with every default filled in (unknown keys are kept for validate.py to report)."""
    recipe = copy.deepcopy(data)
    for key, default in TOP_LEVEL.items():
        recipe.setdefault(key, copy.deepcopy(default))
    if isinstance(recipe["budget"], dict):
        recipe["budget"] = {**TOP_LEVEL["budget"], **recipe["budget"]}
    if isinstance(recipe["output"], dict):
        recipe["output"] = {**OUTPUT_OPTIONS, **recipe["output"]}
    if isinstance(recipe["blocks"], list):
        recipe["blocks"] = [_block_defaults(block) for block in recipe["blocks"]]
    return recipe


def _block_defaults(block: Any) -> Any:
    if not isinstance(block, dict) or block.get("kind") not in KINDS:
        return block
    filled = dict(block)
    for name, spec in KINDS[block["kind"]].fields.items():
        if name not in filled and spec.default is not None:
            filled[name] = copy.deepcopy(spec.default)
    filled.setdefault("cache", True)
    return filled


def unknown_keys(block: dict) -> list[str]:
    kind = KINDS.get(block.get("kind"))
    known = set(COMMON) | (set(kind.fields) if kind else set())
    return sorted(set(block) - known)


# --------------------------------------------------------------------------- #
# Canonical form and text
# --------------------------------------------------------------------------- #

def canonical(value: Any) -> str:
    """The JSON every hash is made from: sorted keys, no spaces, the same text for the same value."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def fingerprint(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def dump(recipe: dict) -> str:
    """The YAML text of a recipe (the order of its keys kept: name first, blocks in their order)."""
    import yaml

    return yaml.safe_dump(recipe, sort_keys=False, allow_unicode=True, width=120)


def valid_name(name: str) -> bool:
    return bool(NAME.match(name or "")) and ".." not in name
