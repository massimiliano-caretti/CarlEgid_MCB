"""
The 16-bit copies of the frozen 4-bit base weights, kept in VRAM the training step leaves idle (kernel
"dequant_cache"), so the fused QLoRA steps (qlora_linear / qlora_mlp / qlora_qkv) stop dequantising them again.

Without it each 4-bit weight is dequantised once in the forward, once more when gradient checkpointing replays the
layer and once in the backward, every step; the copy is the same bits each time (the weight is frozen and the
dequantisation deterministic), so keeping it changes no result, only memory and time.

How much is kept, decided by measurement only (never by an estimate):
  - nothing before the adapter's first optimizer step (one adapter weight's values change; compared once per step
    until then: fused AdamW does not move the version counter): the optimizer's moments are not allocated before
    it, so the step's real memory is not known before it;
  - then, at the start of each step (the first fused call of a forward, outside a replay), the room is
        free VRAM + what PyTorch holds unused - (memory in use - the cache) - the step's swing - a margin
    where the swing is the step's peak above its resident memory, measured over the steps before anything was cached
    on the allocator's peak of RESERVED memory (read, never reset: it holds the fragmentation the step really needs,
    1.5 GB over the allocated peak with 28 layers kept and the offload on), scaled up when a step has more tokens
    than any measured;
    the margin is the larger of MARGIN_MB and MARGIN_SHARE of the card;
  - entries are admitted in call order (the first layers first: they are the ones recomputed, so they save three
    dequantisations a step, where a kept layer saves two) while they fit the room; when the room shrinks (another
    program took VRAM, a longer batch) the newest entries are dropped at once;
  - after an out-of-memory error lora_recompute.retreat drops the cache and turns it off for the run, before it
    gives back any kept layer.
The layers kept without recomputation (training_recompute auto) are planned before and are in the measured swing, so
the cache only takes what they leave. An entry lives on its 4-bit weight (an attribute), so it dies with the model,
and it is dropped if the weight is changed in place (its version counter). CUDA only.
"""

from __future__ import annotations

import weakref

import torch

from carlegid_kernels.nf4 import dequantize

MB = 1 << 20
MARGIN_MB = 1024
MARGIN_SHARE = 0.06
ATTR = "carlegid_dense"


class _Cache:
    def __init__(self):
        self.reset()

    def reset(self):
        self.on = False
        self.dead = False                  # turned off for the run (an out-of-memory error)
        self.first = None                  # the first weight a forward reads: a call on it starts a step
        self.rest = None                   # memory in use at the first step's start
        self.tokens = 0                    # the most tokens of the steps measured
        self.probe = None                  # an adapter weight: the optimizer changes it
        self.before = None                 # its values at the first step
        self.swing = None                  # the step's peak above its resident memory (None: not measured yet)
        self.budget = 0
        self.used = 0
        self.peak_used = 0
        self.announced = False
        self.owners: list = []             # (weak reference to a weight holding an entry, its bytes), oldest first


CACHE = _Cache()


def enable(on: bool = True) -> None:
    CACHE.on = bool(on)


def _in_backward() -> bool:
    return torch._C._current_graph_task_id() != -1


def build(weights, states, dtype: torch.dtype) -> torch.Tensor:
    """The 16-bit weights side by side ([sum of outs x in]); one weight alone is its own dequantisation.
    (A single reusable scratch buffer for the transient copies was tried: no speed, +20-26 MB of peak.)"""
    if len(weights) == 1:
        full = dequantize(weights[0], states[0]) if states[0].dtype == dtype else None
        return full if full is not None else dequantize(weights[0], states[0]).to(dtype)
    sizes = [int(state.shape[0]) for state in states]
    full = torch.empty(sum(sizes), int(states[0].shape[1]), dtype=dtype, device=weights[0].device)
    start = 0
    for weight, state, size in zip(weights, states, sizes):
        part = full[start:start + size]
        if state.dtype == dtype:
            dequantize(weight, state, out=part)
        else:
            part.copy_(dequantize(weight, state))
        start += size
    return full


def dense(weights, states, dtype: torch.dtype, tokens: int = 0, probe: torch.Tensor | None = None) -> torch.Tensor:
    """The 16-bit `weights` side by side: from the cache when held, else made (and kept when the room allows).
    tokens / probe: given by a forward call (the step's token count, one of the call's adapter weights)."""
    cache = CACHE
    if not cache.on or cache.dead or weights[0].device.type != "cuda":
        return build(weights, states, dtype)
    head = weights[0]
    if tokens and not _in_backward():
        if cache.first is None:
            cache.first = weakref.ref(head)
        if cache.first() is head:
            _step_start(tokens, probe, head.device)
    entry = getattr(head, ATTR, None)
    if entry is not None:
        others, kind, version, full = entry
        if kind == dtype and version == head._version and len(others) == len(weights) - 1 and \
                all(ref() is weight for ref, weight in zip(others, weights[1:])):
            return full
    size = sum(int(state.shape[0]) for state in states) * int(states[0].shape[1]) * dtype.itemsize
    keep = entry is None and cache.swing is not None and cache.used + size <= cache.budget
    full = build(weights, states, dtype)
    if keep:
        setattr(head, ATTR, (tuple(weakref.ref(w) for w in weights[1:]), dtype, head._version, full))
        cache.owners.append((weakref.ref(head), full.nbytes))
        cache.used += full.nbytes
        cache.peak_used = max(cache.peak_used, cache.used)
    return full


def _step_start(tokens: int, probe, device) -> None:
    cache = CACHE
    allocated = torch.cuda.memory_allocated(device)
    if cache.rest is None:
        cache.rest, cache.tokens = allocated, tokens
        cache.probe = weakref.ref(probe) if probe is not None else None
        cache.before = probe.detach().clone() if probe is not None else None
        return
    if cache.swing is None:
        adapter = cache.probe() if cache.probe is not None else None
        if adapter is None or torch.equal(adapter, cache.before):      # no optimizer step yet: not measured
            cache.tokens = max(cache.tokens, tokens)
            return
        cache.swing = max(0, torch.cuda.max_memory_reserved(device) - cache.rest)
        cache.before = None
        cache.tokens = max(cache.tokens, tokens)
    free, total = torch.cuda.mem_get_info(device)
    margin = max(MARGIN_MB * MB, MARGIN_SHARE * total)
    room = free + torch.cuda.memory_reserved(device) - (allocated - cache.used) - \
        cache.swing * max(1.0, tokens / max(1, cache.tokens)) - margin
    cache.budget = max(0, int(room))
    if cache.budget and not cache.announced:
        cache.announced = True
        print(f"Dequantised-weight cache: up to {cache.budget // MB} MB of idle VRAM "
              f"(step swing {cache.swing // MB} MB)", flush=True)
    _shrink(cache.budget)


def _shrink(limit: int) -> None:
    cache = CACHE
    while cache.owners and cache.used > limit:
        ref, size = cache.owners.pop()
        head = ref()
        if head is not None and ATTR in head.__dict__:
            delattr(head, ATTR)
        cache.used -= size


def drop(off: bool = True) -> int:
    """Gives every entry back (and with `off` turns the cache off for the run); the bytes freed."""
    freed = CACHE.used
    _shrink(0)
    CACHE.budget = 0
    if off and CACHE.on:
        CACHE.dead = True
    return freed


def stats() -> dict:
    """What the cache holds now and at most (MB), for the run's record."""
    cache = CACHE
    return {"on": cache.on and not cache.dead, "mb": round(cache.used / MB), "peak_mb": round(cache.peak_used / MB),
            "budget_mb": round(cache.budget / MB), "entries": len(cache.owners)}
