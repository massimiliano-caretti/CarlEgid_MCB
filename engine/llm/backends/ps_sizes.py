"""
A loaded model's real size when Ollama's /api/ps under-reports it (the weights left on the CPU are not counted).

Live 2026-10-25 05:00-05:38 (Ollama 0.40.8, lfm2.5:24b, an 8 GB GPU): /api/ps said size 6039 MB, size_vram 5786 MB
("96% in GPU memory") for a 13853 MB model whose llama-server held 15 GB of RAM at 900% CPU. Every decision built on
that share (is_split, the slow-first-token line, chat_priority's "reload whole", the planner's calibration) believed
the model was almost all on the GPU; the chat waited 3-20 minutes a turn.

whole_sizes(client, models) -> the same /api/ps entries, an entry's "size" raised to its model FILE size (/api/tags,
by digest, read once per new digest) when the reported size is below UNDERCOUNT of it. The gap is the weights, never
a context: a file bigger than the reported memory cannot be loaded whole. Above that ratio (qwen3.5:4b: 3091 of a
3240 MB file, its unused parts) nothing changes. A failed /api/tags changes nothing and is retried after RETRY_AFTER_S.
"""

from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

UNDERCOUNT = 0.75
RETRY_AFTER_S = 60.0                                  # a failed /api/tags is asked again after this


async def whole_sizes(client: Any, models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    files: dict[str, int] = client.__dict__.setdefault("_file_sizes", {})
    unknown = [m for m in models if m.get("digest") and m.get("digest") not in files]
    if unknown and time.monotonic() >= client.__dict__.get("_file_sizes_retry_at", 0.0):
        try:
            response = await client._client().get(f"{client._base_url}/api/tags", timeout=10)
            response.raise_for_status()
            for entry in response.json().get("models", []) or []:
                if entry.get("digest"):
                    files[entry["digest"]] = int(entry.get("size") or 0)
            for model in unknown:
                files.setdefault(model["digest"], 0)  # asked once per digest
        except Exception as exc:                      # the sizes as reported: the old behaviour
            # Not marked as asked: one failed call (Ollama busy, a timeout) must not disable the fix for good, it is
            # retried after RETRY_AFTER_S (review 2026-10-29)
            client.__dict__["_file_sizes_retry_at"] = time.monotonic() + RETRY_AFTER_S
            logger.debug("Model file sizes not read: %s", exc)
    fixed = []
    for model in models:
        size, file_size = int(model.get("size") or 0), files.get(str(model.get("digest") or ""), 0)
        if file_size and size < UNDERCOUNT * file_size:
            model = {**model, "size": file_size, "size_reported": size}
        fixed.append(model)
    return fixed


__all__ = ["RETRY_AFTER_S", "UNDERCOUNT", "whole_sizes"]
