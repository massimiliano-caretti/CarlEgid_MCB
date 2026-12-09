"""
One llama-server over several GPUs (STR-2, 2026-12-09): the model's layers spread over every card, each card's share
proportional to its free memory, the card with the most free memory as the main one.

  split_plan(cards)          the cards CarlEgid splits over and each one's share, None with fewer than two such cards
  split_args(plan, features) --split-mode layer, --tensor-split a,b,... (each card's free MB, in nvidia-smi's order),
                             --main-gpu i, each only when this build lists it in --help; [] without a plan, so one card
                             keeps the command line of before, byte for byte
  SPLIT_ENV                  CUDA_DEVICE_ORDER=PCI_BUS_ID for that server: CUDA's own order puts the fastest card
                             first, nvidia-smi's is the PCI bus order; with it the shares land on the cards they were
                             read on (the training processes set the same, engine/domains/science/mlresearch/training)
  split_reserve_mb(count)    VRAM kept free on each card after the first (its own CUDA context and compute buffers),
                             added to the plan's reserve; 0 with one card

Only NVIDIA cards with a dedicated memory nvidia-smi reports are split by CarlEgid (the CUDA build): with other vendors
llama.cpp's own default stays (it also spreads the layers by free memory). Untested on a computer with several cards:
the tests use fake nvidia-smi answers and fake --help texts (tests/unit/llm/backends/test_gpu_split.py).
"""

from __future__ import annotations

from typing import Any

SPLIT_CARD_MB = 768                               # per extra card: CUDA context (~300 MB) and its compute buffers
SPLIT_ENV = {"CUDA_DEVICE_ORDER": "PCI_BUS_ID"}


def split_plan(cards: list[Any]) -> dict[str, Any] | None:
    """{cards: [{index, name, free_mb, share}], main: position of the main card}; None with fewer than two cards."""
    usable = sorted((card for card in cards if card.vendor == "nvidia" and card.known and not card.unified
                     and card.free_mb > 0), key=lambda card: card.index)
    if len(usable) < 2:
        return None
    total = sum(card.free_mb for card in usable)
    main = max(range(len(usable)), key=lambda position: (usable[position].free_mb, -position))
    return {"cards": [{"index": card.index, "name": card.name, "free_mb": card.free_mb,
                       "share": round(card.free_mb / total, 3)} for card in usable], "main": main}


def split_args(plan: dict[str, Any] | None, features) -> list[str]:
    if not plan:
        return []
    args: list[str] = []
    if features.has("--split-mode"):
        args += ["--split-mode", "layer"]
    if features.has("--tensor-split"):
        args += ["--tensor-split", ",".join(str(int(card["free_mb"])) for card in plan["cards"])]
    if features.has("--main-gpu"):
        args += ["--main-gpu", str(int(plan["main"]))]
    return args


def split_reserve_mb(count: int) -> int:
    return SPLIT_CARD_MB * max(0, int(count or 0) - 1)


__all__ = ["SPLIT_CARD_MB", "SPLIT_ENV", "split_args", "split_plan", "split_reserve_mb"]
