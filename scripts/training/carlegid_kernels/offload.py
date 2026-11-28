"""
The activations a gradient-checkpointed step keeps (each decoder layer's input, the head's gradient) moved to
pinned CPU memory during the forward and brought back when the backward needs them, so they take no VRAM between
the two passes. The bytes are the same, so the numerics are unchanged.

The copies run on a side stream: the forward never waits for one (the GPU tensor is held for the side stream with
record_stream until its copy is done). In the backward each tensor comes back on the compute stream and, while it
is used, the one the backward will need next (the previous layer's input) is already being copied on the side
stream. Only CUDA / ROCm tensors of at least MIN_BYTES are moved (small and repeated tensors such as the rotary
tables stay); a tensor saved twice is moved once. Without a GPU this is a no-op context.
"""

from __future__ import annotations

import weakref

import torch

MIN_BYTES = 2 << 20


class _Moved:
    __slots__ = ("host", "device", "copied", "back", "ready", "uses")

    def __init__(self, host, device, copied):
        self.host, self.device, self.copied, self.back, self.ready, self.uses = host, device, copied, None, None, 1


class offloaded(torch.autograd.graph.saved_tensors_hooks):
    """Context of one forward whose large saved tensors live in pinned CPU memory until the backward."""

    def __init__(self, min_bytes: int | None = None):
        self.min_bytes, self.order, self.seen = MIN_BYTES if min_bytes is None else min_bytes, [], {}
        self.stream = torch.cuda.Stream() if torch.cuda.is_available() else None
        super().__init__(self._pack, self._unpack)

    def _pack(self, tensor):
        if self.stream is None or not tensor.is_cuda or isinstance(tensor, torch.nn.Parameter) or \
                tensor.numel() * tensor.element_size() < self.min_bytes:
            return tensor
        key = (tensor.data_ptr(), tensor._version, tuple(tensor.shape), tensor.dtype)
        known = self.seen.get(key)
        if known is not None and known[1]() is tensor:         # the same live tensor (a freed one's address is reused)
            self.order[known[0][0]].uses += 1
            return known[0]
        host = torch.empty(tensor.shape, dtype=tensor.dtype, pin_memory=True)
        current = torch.cuda.current_stream(tensor.device)
        self.stream.wait_stream(current)
        with torch.cuda.stream(self.stream):
            host.copy_(tensor, non_blocking=True)
            copied = torch.cuda.Event()
            copied.record(self.stream)
        tensor.record_stream(self.stream)                      # its memory is not reused before the copy ends
        moved = _Moved(host, tensor.device, copied)
        moved_index = len(self.order)
        self.order.append(moved)
        self.seen[key] = ((moved_index,), weakref.ref(tensor))
        return (moved_index,)

    def _fetch(self, index: int):
        moved = self.order[index]
        if moved.back is None and moved.uses > 0:
            # allocated on the compute stream (the side stream's own memory pool would grow the reserved VRAM),
            # filled on the side stream
            moved.back = torch.empty(moved.host.shape, dtype=moved.host.dtype, device=moved.device)
            self.stream.wait_stream(torch.cuda.current_stream(moved.device))
            self.stream.wait_event(moved.copied)
            with torch.cuda.stream(self.stream):
                moved.back.copy_(moved.host, non_blocking=True)
                moved.ready = torch.cuda.Event()
                moved.ready.record(self.stream)
            moved.back.record_stream(self.stream)
        return moved

    def _unpack(self, packed):
        if not isinstance(packed, tuple):
            return packed
        index = packed[0]
        moved = self._fetch(index)
        if index > 0:
            self._fetch(index - 1)                             # the backward goes from the last layer back
        current = torch.cuda.current_stream(moved.device)
        current.wait_event(moved.ready)
        tensor = moved.back
        moved.uses -= 1
        if moved.uses <= 0:                                    # the last unpack: nothing of it is kept here
            moved.back = moved.host = None
        return tensor
