"""
The procedural four-legged animals, engine side (pure Python): which objects of a scene walk on the rig
(blender_side/kits/quadruped_rig.py) and what the plan tells it. Every species of quadruped_species.py is an item
of the library (library._rig_items); any four-legged animal named without a model of its own walks on it, alive:
gait matched to its speed with planted feet, breathing, blinking, the jaw, the ears and the tail. An installed
animated model (the Quaternius horse, dog, cow...) stays preferred where there is one, unless the name asks for the
procedural animal; a model that cannot move (a statue, a figurine, a toy, or any model with no animation) never
stands in for a living animal, unless the name asks for a statue.

    rigged(key) -> bool                       the item walks on the rig
    wants_procedural(name) / wants_statue(name) -> bool
    rig_entry(found) -> dict                  the plan's {"species", "color_asked"}
    fur_colour(rgb) -> rgb                    a colour asked as a natural coat ("gatto rosso" is ginger, not red)
"""

from __future__ import annotations

import re
from functools import lru_cache

from engine.formats.scene3d.blender_side.kits.quadruped_species import SPECIES_KEYS
from engine.formats.scene3d.library_words import COLOR_WORDS, PROCEDURAL_WORDS, STATUE_WORDS

RIGGED = frozenset(SPECIES_KEYS)
# the coat a colour word means on an animal (linear RGB): red and orange are ginger, yellow golden; the others as
# they are, a little softened (no fur is paint-white or pure black)
FUR_TONES = {"red": (0.50, 0.17, 0.045), "orange": (0.55, 0.22, 0.06), "yellow": (0.60, 0.42, 0.16),
             "gold": (0.58, 0.38, 0.12), "brown": (0.16, 0.08, 0.035), "black": (0.02, 0.018, 0.016),
             "white": (0.78, 0.77, 0.74), "grey": (0.20, 0.19, 0.185), "silver": (0.45, 0.45, 0.46),
             "beige": (0.62, 0.52, 0.38)}


@lru_cache(maxsize=4)
def _pattern(words: str):
    return re.compile(rf"(?<![a-z0-9])(?:{words})(?![a-z0-9])")


def rigged(key: str) -> bool:
    return key in RIGGED


def wants_procedural(name: str) -> bool:
    from engine.formats.scene3d.library import normalise

    return bool(_pattern(PROCEDURAL_WORDS).search(normalise(name)))


def wants_statue(name: str) -> bool:
    from engine.formats.scene3d.library import normalise

    return bool(_pattern(STATUE_WORDS).search(normalise(name)))


def fur_colour(rgb) -> tuple:
    """A named colour as a natural coat; any other colour (a blue cat) as asked."""
    rgb = tuple(round(float(c), 4) for c in tuple(rgb)[:3])
    for name, (_words, named) in COLOR_WORDS.items():
        if tuple(round(c, 4) for c in named) == rgb and name in FUR_TONES:
            return FUR_TONES[name]
    return rgb


def rig_entry(found) -> dict:
    """What the objects kit needs to build the animal on its rig: the species and whether its colour was asked."""
    return {"species": found.key, "color_asked": bool(found.color_asked)}
