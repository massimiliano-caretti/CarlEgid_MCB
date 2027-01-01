"""
Solution equilibria and titrations, computed by the exact balances (no "x is small" approximations unless asked).

pH of a solution: any mixture of acid-base SYSTEMS (a weak acid / base with its pKa values: acetic, phosphoric,
ammonium, EDTA... from the built-in table at 25 °C or the user's own values) and STRONG ions (Na+ of NaOH or of a
salt, Cl- of HCl...). Each system is described by the charge z0 of its most protonated form, so the form added does
not matter: only the counter-ions do (NH3 = the ammonium system alone; NH4Cl = the ammonium system + Cl-). The charge
balance

    [H+] + Σ cations·z - Kw/[H+] - Σ anions·|z| + Σ_i C_i Σ_j α_ij([H+]) (z0_i - j) = 0

is increasing in [H+] and is solved twice, by bisection on log[H+] and by a damped Newton iteration from a different
start: the two must agree ("check"). Activities (optional): Davies equation with the ionic strength iterated to
convergence; the constants become concentration constants and pH = -log10(γ[H+]). Kw follows the temperature
(interpolated from the IAPWS / Harris table); the pKa values must be those of the stated temperature (the built-in
ones are at 25 °C and I = 0, Harris "Quantitative Chemical Analysis").

Also: speciation fractions over a pH range, solubility from Ksp (with a common ion, checked by putting the solution
back), buffer recipes (the strong base / acid that gives the target pH, exact, compared with Henderson-Hasselbalch)
and buffer capacity. Titrations, simulated point by point with the dilution: acid-base (any analyte, strong titrant;
stoichiometric equivalence volumes compared with the inflections of the simulated curve), redox (two couples,
electron balance solved for E; the equivalence potential checked against (n1 E1 + n2 E2) / (n1 + n2)), precipitation
(1:1 salt, exact quadratic; pX at equivalence checked against pKsp / 2) and complexometric (conditional constant,
EDTA's α(Y4-) from its pKa values at the stated pH). End points of MEASURED curves: maximum of the first derivative
(parabolic refinement), zero of the second derivative, and the Gran plot when it applies; their agreement is reported.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: solutions, titrations. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from engine.domains.science.chemistry.equilibria.solutions import (
    ALIASES, alpha_at, buffer_recipe, davies, EquilibriumError, FARADAY, GAS_CONSTANT, LIBRARY, LN10, nernst_slope,
    PKA_SOURCE, pkw, PKW_TABLE, solubility, solve_ph, speciation, System, system, ZERO_CELSIUS, _bisection,
    _fractions, _newton, _residual,
)
from engine.domains.science.chemistry.equilibria.titrations import (
    end_point, titration_acid_base, titration_complexometric, titration_precipitation, titration_redox, titre,
    _inflections, _volumes,
)
