"""
The four-legged animals of the procedural rig as still objects of the library (pure Python): every species of
quadruped_species.py that the older parametric body of lib_animals.py does not draw, at rest (quadruped_body.py, no
armature). The objects kit draws an item with a "rig" on its armature instead (quadruped_rig.py); this still form is
what a kit that cannot rig (a swimming animal, a turntable of parts) and the library's own checks use.
"""

from __future__ import annotations

from .lib_animals import QUADRUPEDS
from .quadruped_body import static_builder
from .quadruped_species import SPECIES_KEYS

BUILDERS = {key: static_builder(key) for key in SPECIES_KEYS if key not in QUADRUPEDS}
