"""
Geotechnics (NTC 2018 ch. 6 and §7.11, Eurocode 7 Annex D):

  bearing_capacity   shallow foundations: drained (Nq, Nc, Nγ with shape, inclination and optional Hansen depth
                     factors, effective width for eccentric loads, water table) and undrained ((π + 2)·cu); NTC
                     Approach 2 (A1 + M1 + R3, γR = 2.3) and sliding (γR = 1.1)
  settlement         settlement under the centre of a rectangular footing: Boussinesq stresses (corner formula,
                     superposition) on sub-layers, oedometric modulus or Cc / Cr / σ'p compression indices
  earth_pressure     K0, Rankine, Coulomb active / passive, Mononobe-Okabe seismic coefficient
  retaining_wall     cantilever RC wall: weights, thrusts on the vertical through the heel, overturning (EQU + M2),
                     sliding and bearing (A1 + M1 + R3), seismic pseudo-static case (§7.11.6), base pressures
  slope_stability    circular slip surfaces (Bishop simplified, Fellenius on the same circle), grid search, pore
                     pressure ratio ru, pseudo-static kh / kv, the M2 factored check against γR = 1.1 (§6.8.2)
  pile_capacity      single pile in layered soil: shaft (α in clays, β = K·tanδ in sands) and base (9·cu, Nq·σ'v),
                     NTC correlation factors ξ3 / ξ4 and the R3 partial factors by pile type (§6.4.3)

Angles in degrees unless a unit is written; unit weights in kN/m³ unless written; stresses as "100 kPa".
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: foundations, walls, slopes_piles. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import math
from typing import Any, Sequence

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.architecture import PROFESSIONAL_NOTE, ArchitectureError
from engine.domains.engineering.architecture.inputs import deg, fraction, unit_weight
from engine.domains.engineering.mechanics.units import q

from engine.domains.engineering.architecture.geotech.foundations import (
    GAMMA_W, _corner, _n_factors, bearing_capacity, settlement,
)
from engine.domains.engineering.architecture.geotech.walls import (
    _coulomb_active, _coulomb_passive, earth_pressure, mononobe_okabe, retaining_wall,
)
from engine.domains.engineering.architecture.geotech.slopes_piles import (
    PILE_R3, XI, _circle_fs, _ground, pile_capacity, slope_stability,
)
