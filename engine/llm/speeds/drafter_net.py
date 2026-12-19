"""
RT-9 (engines.drafter_per_task, off by default; with llamacpp.draft_rule on): the drafter rule by NET gain per kind of
turn, with the drafter's VRAM measured beside it.

The draft rule (drafter_gain.py) keeps a drafter for a kind where its generation speed is at least
llamacpp.draft_min_gain higher. That leaves out what the drafter costs before the first token (its own prompt pass)
and says nothing of the VRAM it holds. With the switch, the drafter calibration (calibration_drafters.py) also stores
the VRAM each of its two starts took (vram: {on_mb, off_mb, extra_mb}: the start with the drafter minus the start
without it, both planned as usual, so a MoE shows its drafter as experts moved to RAM and a slower "on" speed, a
dense model fully on the GPU as extra_mb), and the rule reads, per kind, the time a whole answer of that kind took:

    time = seconds to the first token + tokens / generation tokens per second      (the same tokens both ways:
    net gain = time without the drafter / time with it - 1                          temperature 0)

A drafter is kept for a kind only where its net gain is above 0; one with no gain on any kind measured is not loaded
(its VRAM goes back to the model); a start whose kind is not known keeps it when the mean of the kinds measured gains.
Not measured this way (no VRAM stored, a kind without times): the draft rule exactly as before.
"""

from __future__ import annotations

from statistics import mean


def vram(on_mb: int, off_mb: int, answers: int = 1) -> dict[str, int] | None:
    """The VRAM of the drafter's two starts and the answers each kind's cell sums (None when either start was not
    measured: 0 = unknown, never "free")."""
    on, off = int(on_mb or 0), int(off_mb or 0)
    if on <= 0 or off <= 0:
        return None
    return {"on_mb": on, "off_mb": off, "extra_mb": max(0, on - off), "answers": max(1, int(answers or 1))}


def net_gain(cell: dict | None, answers: int = 1) -> float | None:
    """A kind's whole-answer time without the drafter over with it, - 1 (None: not measured both ways). The cell
    sums the tokens of `answers` answers; its seconds to the first token are their mean."""
    cell = cell or {}
    tokens = cell.get("tokens")
    values = [cell.get(name) for name in ("on_tps", "off_tps", "on_ttft_s", "off_ttft_s")]
    if not isinstance(tokens, (int, float)) or tokens <= 0 or not all(isinstance(v, (int, float)) for v in values):
        return None
    on_tps, off_tps, on_ttft, off_ttft = (float(v) for v in values)
    if on_tps <= 0 or off_tps <= 0 or on_ttft < 0 or off_ttft < 0:
        return None
    each = float(tokens) / max(1, int(answers or 1))
    return (off_ttft + each / off_tps) / (on_ttft + each / on_tps) - 1


def net_gains(entry: dict | None) -> dict[str, float]:
    measured = (entry or {}).get("vram")
    if not measured:
        return {}
    answers = int(measured.get("answers") or 1)
    found = {kind: net_gain(cell, answers) for kind, cell in ((entry or {}).get("kinds") or {}).items()}
    return {kind: value for kind, value in found.items() if value is not None}


def choose(entry: dict | None, kind: str | None) -> tuple[bool | None, str]:
    """(on, why) for a start of `kind`; None = not measured this way (the draft rule decides, as before)."""
    found = net_gains(entry)
    if not found:
        return None, ""
    extra = int(((entry or {}).get("vram") or {}).get("extra_mb") or 0)
    held = f", {extra} MB of VRAM" if extra else ""
    if all(value <= 0 for value in found.values()):
        return False, f"no net gain on any kind measured{held}: not loaded"
    if kind in found:
        return found[kind] > 0, f"{kind} net {found[kind]:+.0%}{held}"
    if kind is None:
        mix = mean(found.values())
        return mix > 0, f"kind not known: the mix of the kinds measured net {mix:+.0%}{held}"
    return None, ""


__all__ = ["choose", "net_gain", "net_gains", "vram"]
