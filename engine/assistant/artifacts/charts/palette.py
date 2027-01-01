"""
The chart palettes for light and dark, derived from the artifact theme's tokens (kinds/theme.py), never hand-picked.

  surfaces(mode)              {"bg", "surface", "grid", "border", "ink", "ink-2", "muted"} of the mode
  categorical(mode)           --s1..--s8 in their fixed order (identity: a 9th category folds into "Other")
  sequential(mode, steps)     one hue (--s1's), light to dark on the light theme and dark to light on the dark one, so
                              the smallest value always recedes towards the background (magnitude)
  diverging(mode, steps)      --s1's hue and --s8's as the two arms, a neutral grey (--border) in the middle (polarity)
  ink_on(colour)              the theme's near-black or near-white text that reads best on a coloured fill
The categorical order is the colour-vision safety mechanism (check.py measures it): colours follow the entity, never
its rank, and are assigned in order, never cycled.
"""

from __future__ import annotations

import math
from functools import lru_cache

from engine.assistant.artifacts.charts import colour

MODES = ("light", "dark")
SLOTS = 8
INK_DARK, INK_LIGHT = "#111111", "#f5f5f5"          # the two inks of kinds/assets/contrast_guard.js


@lru_cache(maxsize=2)
def _tokens(mode: str) -> dict[str, str]:
    from engine.assistant.artifacts.kinds.theme import DARK_COLOURS, LIGHT_COLOURS

    if mode not in MODES:
        raise ValueError(f"mode: light or dark, not {mode!r}")
    return dict(DARK_COLOURS if mode == "dark" else LIGHT_COLOURS)


def surfaces(mode: str = "light") -> dict[str, str]:
    tokens = _tokens(mode)
    return {name: tokens[name] for name in ("bg", "surface", "grid", "border", "ink", "ink-2", "muted")}


def categorical(mode: str = "light") -> list[str]:
    tokens = _tokens(mode)
    return [tokens[f"s{slot}"] for slot in range(1, SLOTS + 1)]


def mode_of(background: str) -> str:
    """"dark" for a background darker than mid-grey, else "light"."""
    return "dark" if colour.luminance(colour.rgb(background)) < 0.18 else "light"


# --------------------------------------------------------------------------- #
# Sequential and diverging ramps
# --------------------------------------------------------------------------- #

def _steps(steps: int) -> int:
    return max(3, min(11, int(steps)))


@lru_cache(maxsize=16)
def sequential(mode: str = "light", steps: int = 7) -> tuple[str, ...]:
    """`steps` colours of --s1's hue at even OKLCH lightness, from the smallest value to the largest."""
    steps = _steps(steps)
    _, chroma, hue = colour.oklch(colour.rgb(categorical(mode)[0]))
    low, high = (0.93, 0.36) if mode == "light" else (0.32, 0.88)
    out = []
    for index in range(steps):
        share = index / (steps - 1)
        lightness = low + (high - low) * share
        # chroma peaks in the middle of the ramp: near white or near black a strong chroma leaves the gamut
        out.append(colour.hex_of(colour.from_oklch(lightness, chroma * (0.35 + 0.65 * (1 - abs(2 * share - 1))), hue)))
    return tuple(out)


@lru_cache(maxsize=16)
def diverging(mode: str = "light", steps: int = 7) -> tuple[str, ...]:
    """`steps` (odd) colours: --s1's arm, a neutral grey middle (--border), --s8's arm; equal steps on both arms."""
    steps = _steps(steps) | 1
    middle = colour.oklab(colour.rgb(surfaces(mode)["border"]))
    arm = steps // 2
    palette = categorical(mode)

    def towards(pole: str, share: float) -> str:
        start = colour.oklab(colour.rgb(pole))
        lab = [m + (p - m) * share for m, p in zip(middle, start)]
        _, a, b = lab
        return colour.hex_of(colour.from_oklch(lab[0], math.hypot(a, b), math.degrees(math.atan2(b, a)) % 360))

    cold = [towards(palette[0], (arm - index) / arm) for index in range(arm)]
    warm = [towards(palette[7], (index + 1) / arm) for index in range(arm)]
    return (*cold, colour.hex_of(colour.rgb(surfaces(mode)["border"])), *warm)


def ink_on(fill: str) -> str:
    """The near-black or near-white text that reads best on the fill (the contrast guard's own choice)."""
    back = colour.rgb(fill)
    dark, light = colour.rgb(INK_DARK), colour.rgb(INK_LIGHT)
    return INK_DARK if colour.contrast(dark, back) >= colour.contrast(light, back) else INK_LIGHT
