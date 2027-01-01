"""
The synthetic data builder's micro-benchmark cases (UNS-5): the cost of a recipe's rows OUTSIDE the model, with an
instant fake model (no server, no GPU). The recipe has every cheap kind and three model blocks per row (text, JSON,
judge), a filter, a near-duplicate dedupe and a JSON-schema check.

  data_builder_rows_200          200 rows, an empty block cache: templates, samplers, the model blocks' parsing and
                                 schema checks, the cache keys and writes, the dedupe, the ordered writer
  data_builder_cached_rerun_200  the same 200 rows again: every model result read from the block cache
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from typing import Callable

ROWS = 200
BLOCKS = [
    {"id": "topic", "kind": "category", "values": {"rain": 3, "sun": 2, "snow": 1, "wind": 1}},
    {"id": "size", "kind": "number", "min": 5, "max": 25},
    {"id": "voice", "kind": "pick", "values": ["a student", "a teacher", "a traveller"]},
    {"id": "brief", "kind": "template", "text": "{{ voice }} asks about {{ topic }} in {{ size }} words"},
    {"id": "q", "kind": "llm_text", "prompt": "Write a question: {{ brief }}"},
    {"id": "unique", "kind": "dedupe", "of": "q"},
    {"id": "a", "kind": "llm_json", "prompt": "Answer {{ q }}",
     "schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"id": "grade", "kind": "llm_judge", "prompt": "{{ q }} / {{ a.text }}", "rubric": "5: right and short"},
    {"id": "good", "kind": "filter", "when": "grade.score >= 3"},
    {"id": "shape", "kind": "check_schema", "of": "a", "schema": {"type": "object", "required": ["text"]}},
]
OUTPUT = {"format": "messages", "system": "You answer weather questions.", "user": "{{ q }}",
          "assistant": "{{ a.text }}"}


class _InstantModels:
    """A model port that answers at once (what the cases measure is everything else)."""
    waiting = False

    def resolve(self, name: str, allow_remote: bool) -> str:
        return name or "bench-model"

    def concurrency(self, model: str) -> int:
        return 1

    async def chat(self, model, messages, options, schema=None):
        from engine.domains.science.mlresearch.data_builder.model_port import ModelReply

        seed = int(options.get("seed") or 0)
        if schema is None:
            text = f"Question {seed % 999_983} about {messages[-1]['content'][-40:]} and its {seed % 7} parts?"
        elif "score" in (schema.get("properties") or {}):
            text = json.dumps({"score": 4, "reason": "clear"})
        else:
            text = json.dumps({"text": f"Answer {seed % 1_000_003}: it depends on the season."})
        return ModelReply(text, 40, 20, 0.0)


def _run(cache_folder: Path) -> dict:
    from engine.domains.science.mlresearch.data_builder import validate
    from engine.domains.science.mlresearch.data_builder.cache import BlockCache
    from engine.domains.science.mlresearch.data_builder.executor import Ports, Runtime
    from engine.domains.science.mlresearch.data_builder.pipeline import Pipeline, Progress

    checked = validate.check({"name": "bench", "rows": ROWS, "seed": 3, "blocks": BLOCKS, "output": OUTPUT})
    cache = BlockCache(cache_folder)
    runtime = Runtime(checked, Ports(models=_InstantModels(), cache=cache), {}, run_id="bench")
    progress = Progress(ROWS)
    rows: list = []
    asyncio.run(Pipeline(runtime, rows.append, progress).run(0, ROWS))
    cache.close()
    return progress.to_dict()


def data_builder_rows_200() -> Callable[[], object]:
    def timed() -> object:
        with tempfile.TemporaryDirectory() as folder:
            return _run(Path(folder))
    return timed


def data_builder_cached_rerun_200() -> Callable[[], object]:
    kept = tempfile.TemporaryDirectory(prefix="carlegid_bench_cache_")    # removed with the case's callable
    folder = Path(kept.name)
    _run(folder)                                         # the cache filled once, outside the timing

    def timed() -> object:
        return kept and _run(folder)
    return timed


CASES = {"data_builder_rows_200": data_builder_rows_200, "data_builder_cached_rerun_200": data_builder_cached_rerun_200}
