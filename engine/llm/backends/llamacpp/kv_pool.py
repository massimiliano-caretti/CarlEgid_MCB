"""
The KV cache of CarlEgid's llama-server with several slots (TODO.md 3a, llamacpp.kv_unified, off by default).

Without it (the default, P3-13): every slot has its own cache. llama.cpp divides -c among the slots
(n_ctx_seq = n_ctx / n_seq_max), so CarlEgid passes -c = context x parallel and plans N full caches: a second slot for
a light turn costs one more full context of KV.

With llamacpp.kv_unified: true and llamacpp.parallel >= 2, on a build whose --help lists --kv-unified: ONE pool shared
by the slots. llama.cpp gives every sequence of a unified cache the whole pool (n_ctx_seq = n_ctx), so the pool is
sized by the total CarlEgid needs, not parallel x full context:
    -c = context + (parallel - 1) x reserve
with reserve = the light turn's budget (server.light_lane_slot_ctx, else parallel_slot.DEFAULT_LIGHT_CTX), and, when
the build lists it, --kv-unified-per-slot <context>: no slot (the main turn) may grow past its own context, so the
reserve stays free for the light turn, which itself is capped to the reserve (parallel_slot.turn_cap). The VRAM plan
counts the pool (context + reserve), never N contexts.

Verified 2026-10-29 in ggml-org/llama.cpp master (github.com/ggml-org/llama.cpp, latest commit 0ac1a7f of 2026-10-29):
  - common/arg.cpp: {"-kvu", "--kv-unified"} / {"-no-kvu", "--no-kv-unified"}, "use single unified KV buffer shared
    across all sequences (default: enabled if number of slots is auto)", env LLAMA_ARG_KV_UNIFIED; {"--kv-unified-per-slot"}
    N, "context limit per parallel slot (default: unset, behavior unchanged). when set without -c/--ctx-size, the
    shared KV pool is sized to n_parallel*N", env LLAMA_ARG_KV_UNIFIED_PER_SLOT (server only);
  - src/llama-context.cpp: kv_unified -> cparams.n_ctx_seq = cparams.n_ctx; else n_ctx / n_seq_max (padded to 256);
  - tools/server/server-context.cpp: the per-slot cap is min(n_ctx_seq, kv_unified_per_slot) (n_ctx_slot()), and idle
    slots are purged from the pool only with a unified cache (try_clear_idle_slots).
  The build installed here (~/.local/opt/llama.cpp-b11537, `llama-server --version`: build 11537, commit 8e2d31e0e)
  lists the same three options in --help. CarlEgid passes an explicit --parallel, so llama.cpp's "auto" default never
  turns the pool on by itself; the flags are passed only when --help lists them (ServerFeatures, never assumed).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

UNIFIED_FLAG = "--kv-unified"
PER_SLOT_FLAG = "--kv-unified-per-slot"
_warned: set[str] = set()


@dataclass(frozen=True)
class KvPool:
    slots: int = 1
    unified: bool = False
    reserve: int = 0                 # tokens of each extra slot inside a unified pool (the light turn's budget)

    @property
    def extra(self) -> int:
        """Tokens of the pool beyond the main request's context (unified only)."""
        return (self.slots - 1) * self.reserve if self.unified else 0

    def total(self, context: int) -> int:
        """Tokens of KV the server allocates for a request context of `context` (-c with --parallel)."""
        return int(context) + self.extra if self.unified else int(context) * max(1, self.slots)

    def args(self, context: int, per_slot_supported: bool) -> list[str]:
        if not self.unified:
            return []
        return [UNIFIED_FLAG] + ([PER_SLOT_FLAG, str(int(context))] if per_slot_supported else [])

    def describe(self) -> str:
        if not self.unified:
            return f"{self.slots} slot(s), a full KV cache each"
        return f"{self.slots} slots, one unified KV pool (context + {self.extra} tokens reserved for the light slot)"


def pool_for(settings: Any, features: Any, reserve: int) -> KvPool:
    """The pool of the next server start: unified only when asked, with >= 2 slots, on a build that lists the flag."""
    slots = max(1, int(getattr(settings, "parallel", 1) or 1))
    if not features.has("--parallel"):
        return KvPool(1)
    wanted = bool(getattr(settings, "kv_unified", False)) and slots >= 2
    if wanted and not features.has(UNIFIED_FLAG):
        if UNIFIED_FLAG not in _warned:
            _warned.add(UNIFIED_FLAG)
            logger.warning("llamacpp.kv_unified is on but this llama-server lists no %s: one KV cache per slot",
                           UNIFIED_FLAG)
        wanted = False
    return KvPool(slots, wanted, max(0, int(reserve)) if wanted else 0)


__all__ = ["KvPool", "PER_SLOT_FLAG", "UNIFIED_FLAG", "pool_for"]
