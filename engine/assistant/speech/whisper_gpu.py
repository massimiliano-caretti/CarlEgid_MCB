"""
faster-whisper (engine/assistant/speech/speech_to_text.py, in the engine's own process) on the GPU, by the rule of the
GPU helpers (engine/llm/residency/helper_gpu.py): the chat model comes first, it is never pushed off the GPU.

speech.stt_device:
  cpu   the default: nothing here, as before (this module is not even imported).
  auto  the GPU only when CTranslate2 sees a CUDA device, no background GPU job or generation holds it
        (helper_gpu.refused) and the free VRAM covers the chat model's planned footprint + the model's need (need_mb:
        its weights + WORK_MB) + the planner's reserve (helper_gpu.room, asked from the transcription's thread); else
        the CPU. Without a running engine (a script): "auto" as before (CTranslate2 takes CUDA when it is there).
  cuda  asked explicitly: CUDA, as before.
Off the CPU the models are a helper_gpu.GpuResident: each transcription, its load included, is counted and is a shared
GPU use (a generation waits for it, it waits for a generation); the models on the GPU are dropped when a generation, a
chat model's load or a chat turn needs the VRAM (never during a transcription) and after speech.stt_gpu_idle_s unused;
the next transcription loads them again (with the room asked again). Their memory is not capped: CTranslate2 has no
per-process cap (its caching allocator keeps at most 200 MB of freed blocks by default).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

GPU_IDLE_S = 120.0                 # on the GPU the models are dropped after this long unused (speech.stt_gpu_idle_s)
WORK_MB = 700                      # beyond the weights: the CUDA context, the encoder's activations, 5 beams
NEED_BY_NAME_MB = (("large", 3800), ("turbo", 2300), ("medium", 2300), ("distil", 2300), ("small", 1200),
                   ("base", 900), ("tiny", 800))     # estimated (weights in float16 + WORK_MB) when the folder is unknown
DEFAULT_NEED_MB = 3800
MB = 1024 * 1024


def cuda_devices() -> int:
    """The CUDA devices CTranslate2 sees (0 without CUDA or without CTranslate2)."""
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count())
    except Exception:                            # no CUDA build, no driver
        return 0


def need_mb(name: str, folder: str | None) -> float:
    """The VRAM a model takes on the GPU (estimated): its weights on disk + WORK_MB, else by its name."""
    weights = Path(folder) / "model.bin" if folder else None
    if weights is not None and weights.is_file():
        return weights.stat().st_size / MB + WORK_MB
    lowered = str(name).lower()
    return float(next((need for word, need in NEED_BY_NAME_MB if word in lowered), DEFAULT_NEED_MB))


def device_for(setting: str, name: str, folder: str | None, refused: Callable[[str], str] | None = None,
               room: Callable[[float], str | None] | None = None, devices: Callable[[], int] | None = None) -> str:
    """The device a model about to load is given (the module docstring); refused / room: helper_gpu's."""
    wanted = str(setting or "cpu").strip().lower()
    if wanted != "auto":
        return wanted                                        # cpu, or cuda asked explicitly: as configured
    if (devices or cuda_devices)() <= 0:
        return "cpu"
    if refused is None or room is None:
        from engine.llm.residency import helper_gpu

        refused, room = refused or helper_gpu.refused, room or helper_gpu.room
    why = refused("auto")
    if not why:
        why = room(need_mb(name, folder))
        if why is None:
            return "auto"                                    # no running engine: CTranslate2 chooses, as before
    if why:
        logger.info("faster-whisper %s runs on the CPU (the GPU is the chat model's): %s", name, why)
        return "cpu"
    return "cuda"


def placed_on(model: Any, asked: str) -> str:
    """cuda | cpu: where a loaded WhisperModel runs (CTranslate2 says it; else what was asked)."""
    found = str(getattr(getattr(model, "model", None), "device", "") or asked).lower()
    return "cuda" if found.startswith("cuda") or (found == "auto" and cuda_devices() > 0) else "cpu"


class WhisperGpu:
    """The GPU side of one SpeechToText: where its models run, and their helper_gpu.GpuResident."""

    def __init__(self, drop: Callable[[], None], idle_s: float = GPU_IDLE_S):
        from engine.llm.residency.helper_gpu import GpuResident

        self.resident = GpuResident("faster-whisper", drop, idle_s)
        self.devices: dict[str, str] = {}         # quality -> cuda | cpu of its loaded model

    def loaded(self, quality: str, model: Any, asked: str) -> str:
        """A model of this quality was just loaded with device `asked`: the lease follows; where it runs."""
        self.devices[quality] = placed_on(model, asked)
        self.resident.placed("cuda" if "cuda" in self.devices.values() else "cpu")
        return self.devices[quality]

    def on_gpu(self, quality: str) -> bool:
        return self.devices.get(quality) == "cuda"

    def forget_gpu(self) -> list[str]:
        """The qualities whose model was on the GPU (dropped now: their entries go)."""
        dropped = [quality for quality, device in self.devices.items() if device == "cuda"]
        for quality in dropped:
            del self.devices[quality]
        return dropped


__all__ = ["GPU_IDLE_S", "WhisperGpu", "cuda_devices", "device_for", "need_mb", "placed_on"]
