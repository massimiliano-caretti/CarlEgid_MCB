"""
Closed-form physics of the Physics agent, computed in CarlEgid's process with the standard library and numpy: every
function takes SI-ish inputs named with their unit (wavelength_nm, mass_MeV...), returns the inputs, the results with
their units, the constants used (CODATA 2022, engine/domains/science/physics/constants.py) and, where a second independent route
exists, a "check" that must agree (energy conservation, E^2 = p^2 + m^2, a round trip, a numerical integral...).

Areas: special relativity and particle kinematics, nuclear decays and binding energies, photons, optics (lenses,
mirrors, refraction and Fresnel, Gaussian beams, interference / diffraction, Malus), quantum mechanics (wells,
oscillator, hydrogen-like atoms, de Broglie, tunnelling, spin precession), thermodynamics (ideal-gas processes,
Carnot, black body), electromagnetism (point charges, RC / RL / RLC, fields of wires, solenoids and capacitors,
cyclotron motion), waves and acoustics (strings, pipes, sound speed, Doppler, beats, decibels), plasma, biophysics
(Stokes-Einstein diffusion), condensed matter (Bragg), fluids (Reynolds, Stokes settling), gravitation and
astrophysics (Kepler orbits, escape speed, Schwarzschild radius, magnitudes, parallax) and flat Lambda-CDM cosmology.
Rigid-body mechanics, structures, machine design and engineering thermodynamics belong to the Mechanics agent.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, astro, electromagnetism, optics, quantum, relativity, thermal, waves_matter.
# Every name of the old module stays importable from here: its imports, then its definitions (re-exports).
import math
from typing import Sequence

import numpy as np

from engine.domains.science.physics.constants import SOURCE, value

from engine.domains.science.physics.theory.common import (
    AU,
    B_WIEN,
    C,
    EPS0,
    G,
    GM_SUN,
    H,
    HBAR,
    HC_EV_NM,
    KB,
    ME,
    MEV,
    MU0,
    M_H1_U,
    M_N_U,
    M_SUN,
    NA,
    PC,
    PLANCK18,
    PhysicsError,
    QE,
    RY_EV,
    SIGMA_SB,
    U_MEV,
    _agree,
    _need,
    _out,
)
from engine.domains.science.physics.theory.astro import (
    PLANET_NAMES_IT,
    PLANET_ORBITS,
    _cosmology_integrals,
    cosmology,
    kepler_orbit,
    magnitudes,
)
from engine.domains.science.physics.theory.electromagnetism import (
    capacitor,
    circuit,
    cyclotron,
    magnetic_field,
    point_charges,
)
from engine.domains.science.physics.theory.optics import (
    gaussian_beam,
    interference,
    lensmaker,
    malus,
    refraction,
    thin_lens,
)
from engine.domains.science.physics.theory.quantum import (
    binding_energy,
    compton,
    de_broglie,
    decay,
    harmonic_oscillator,
    hydrogen_like,
    infinite_well,
    photon,
    spin_precession,
    tunnelling,
)
from engine.domains.science.physics.theory.relativity import (
    doppler_relativistic,
    invariant_mass,
    lorentz,
    relativistic_particle,
    schwarzschild,
    two_body_decay,
)
from engine.domains.science.physics.theory.thermal import (
    blackbody,
    carnot,
    ideal_gas_process,
)
from engine.domains.science.physics.theory.waves_matter import (
    beats,
    bragg,
    decibels,
    doppler_sound,
    plasma,
    reynolds,
    sound_speed,
    standing_waves,
    stokes_einstein,
    stokes_settling,
)
