"""
What one llama-server run printed about GPU memory (its own part of data/llamacpp-server.log): an out-of-memory
failure and the allocation that failed, llama.cpp's --fit giving up, the layers it offloaded, and its own measured
compute buffers (the memory breakdown table of --fit, or the buffer-size lines; both printed from log verbosity 4).
The breakdown's compute column barely moves between the layer counts --fit tries; its model and context columns do
(the last table may be a count it rejected), so only the compute is read. Pure parsing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MIB = 1024 * 1024

# Out of GPU memory, whatever the backend (CUDA / HIP cudaMalloc, the CUDA VMM pool, Vulkan, a buffer or graph alloc)
# (not "CUDA pool: alloc of N MiB failed, flushing ... and retrying": llama.cpp recovers from that one)
OOM = re.compile(r"out of memory|OutOfDeviceMemory|failed to allocate \S+ buffer|unable to allocate \S+ buffer"
                 r"|failed to allocate compute", re.IGNORECASE)
FAILED_MIB = re.compile(r"allocating ([\d.]+) MiB on device \d+: \w+ failed|alloc of ([\d.]+) MiB failed")
FAILED_BYTES = re.compile(r"failed to allocate \S+ buffer of size (\d+)")
FIT_FAILED = re.compile(r"failed to fit params to free device memory")
OFFLOADED = re.compile(r"offloaded (\d+)/(\d+) layers to GPU")
GPU_DEVICE = r"(?:CUDA|ROCm|HIP|Vulkan|SYCL|Metal|MUSA|CANN)\d*"
# | - CUDA0 (RTX 3070 Laptop GPU) |  7840 = 1278 + (1045 =   825 +      40 +     179) +        5516 |
BREAKDOWN = re.compile(rf"\|\s*-\s*({GPU_DEVICE})[^|]*\|\s*(\d+)\s*=\s*(\d+)\s*\+\s*\(\s*(\d+)\s*=\s*(\d+)\s*\+\s*(\d+)"
                       r"\s*\+\s*(\d+)\s*\)")
COMPUTE_LINE = re.compile(rf"\b({GPU_DEVICE}) compute buffer size\s*=\s*([\d.]+) MiB")


@dataclass
class ServerMemory:
    oom: bool = False
    failed_mb: int = 0               # the largest allocation that failed (0 = none printed)
    fit_failed: bool = False         # llama.cpp's --fit said the parameters do not fit the free memory
    layers: int | None = None        # layers of the main model offloaded to the GPU (None = not printed)
    total_layers: int | None = None  # ... of how many, the output head and an MTP head included (None = not printed)
    compute_mb: int = 0              # GPU compute buffers llama.cpp measured (0 = not printed)


def parse(text: str) -> ServerMemory:
    """The memory facts of one run's output (see the module docstring)."""
    found = ServerMemory(oom=bool(OOM.search(text)), fit_failed=bool(FIT_FAILED.search(text)))
    failed = [float(a or b) for a, b in FAILED_MIB.findall(text)]
    failed += [int(size) / MIB for size in FAILED_BYTES.findall(text)]
    found.failed_mb = int(max(failed)) + 1 if failed else 0
    offloaded = OFFLOADED.search(text)                      # the main model loads first, its draft after
    found.layers = int(offloaded.group(1)) if offloaded else None
    found.total_layers = int(offloaded.group(2)) if offloaded else None
    last: dict[str, int] = {}
    for device, *values in BREAKDOWN.findall(text):         # the last table of each device
        last[device] = int(values[-1])
    if last:
        found.compute_mb = sum(last.values())
    elif compute := COMPUTE_LINE.findall(text):
        found.compute_mb = int(sum(float(size) for _, size in compute))
    return found
