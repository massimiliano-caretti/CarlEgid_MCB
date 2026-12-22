"""
Quantum statistics through phys_compute blackbody (engine/domains/science/physics/theory/quantum_statistics.py; I181,
the physics row of docs/AGENT_REVIEW_2026-10-10.md), against textbook values worked out by hand:

  - occupations: Fermi-Dirac 1/2 at the chemical potential, the three statistics agreeing in the classical limit,
    Bose-Einstein ~ kT / (E - mu) near mu and absent above it; each with its second formula;
  - the free-electron gas of copper (8.47e28 m^-3): E_F 7.03 eV, T_F 8.16e4 K, v_F 1.57e6 m/s; mu(T) by Sommerfeld
    agreeing with the numerical particle-number integral; a hot dilute gas gives the classical kT ln(n lambda^3 / 2);
  - the Bose gas: T_c of 1e20 m^-3 Rb-87 near 0.40 uK, n lambda^3 = zeta(3/2) at T_c, condensate fraction;
  - the photon results are unchanged without these arguments; the tool's call path and catalogue name them.
"""

from __future__ import annotations

import asyncio
import math
from types import SimpleNamespace

import pytest

from engine.domains.science.physics import theory

KT_300 = 1.380649e-23 * 300 / 1.602176634e-19                 # eV


def test_occupations_and_their_checks():
    at_mu = theory.blackbody(300, energy_eV=0.2, mu_eV=0.2)["occupation"]
    assert at_mu["fermi_dirac"] == 0.5 and at_mu["bose_einstein"] is None and "below the level" in at_mu["note"]
    classical = theory.blackbody(300, energy_eV=0.3)["occupation"]
    x = 0.3 / KT_300
    assert classical["x_(E-mu)/kT"] == pytest.approx(x)
    assert classical["fermi_dirac"] == pytest.approx(math.exp(-x), rel=1e-5)
    assert classical["bose_einstein"] == pytest.approx(math.exp(-x), rel=1e-5) and classical["check"]["agrees"]
    near = theory.blackbody(300, energy_eV=1e-9)["occupation"]                 # x ~ 4e-8: the Laurent branch
    assert near["bose_einstein"] == pytest.approx(KT_300 / 1e-9 - 0.5, rel=1e-9) and near["check"]["agrees"]
    middle = theory.blackbody(300, energy_eV=1e-4)["occupation"]               # x ~ 4e-3: the series branch
    assert middle["check"]["agrees"] and middle["bose_einstein"] == pytest.approx(1 / math.expm1(1e-4 / KT_300))
    deep = theory.blackbody(300, energy_eV=-30)["occupation"]                  # far below mu: no overflow
    assert deep["fermi_dirac"] == 1.0 and deep["maxwell_boltzmann"] is None


def test_free_electron_gas_of_copper():
    cold = theory.blackbody(300, electron_density_m3=8.47e28)["electron_gas"]
    assert cold["fermi_energy_eV"] == pytest.approx(7.03, abs=0.01)
    assert cold["fermi_temperature_K"] == pytest.approx(8.16e4, rel=2e-3)
    assert cold["fermi_speed_m_s"] == pytest.approx(1.57e6, rel=3e-3)
    shift = cold["fermi_energy_eV"] - cold["chemical_potential_eV"]           # pi^2/12 kT^2 / E_F
    assert shift == pytest.approx(math.pi ** 2 / 12 * KT_300 ** 2 / cold["fermi_energy_eV"], rel=1e-3)
    assert cold["check"]["agrees"]
    warm = theory.blackbody(5000, electron_density_m3=8.47e28)["electron_gas"]
    assert warm["check"]["agrees"] and warm["check"]["numerical_mu_eV"] < warm["fermi_energy_eV"]
    room = theory.blackbody(1, electron_density_m3=8.47e28)["electron_gas"]  # kT << E_F: nothing to integrate
    assert "better than 1e-8" in room["check"]["note"]


def test_hot_dilute_electrons_are_classical():
    hot = theory.blackbody(1e5, electron_density_m3=1e26)["electron_gas"]
    kt = 1.380649e-23 * 1e5 / 1.602176634e-19
    wavelength = 6.62607015e-34 / math.sqrt(2 * math.pi * 9.1093837139e-31 * 1.380649e-23 * 1e5)
    assert hot["chemical_potential_eV"] == pytest.approx(kt * math.log(1e26 * wavelength ** 3 / 2), rel=2e-3)
    assert "does not hold" in hot["check"]["note"] and hot["check"]["agrees"]


def test_bose_condensation():
    gas = theory.blackbody(1e-7, boson_density_m3=1e20, mass_u=86.909)["bose_gas"]
    assert gas["condensation_temperature_K"] == pytest.approx(3.98e-7, rel=3e-3) and gas["check"]["agrees"]
    assert gas["condensate_fraction"] == pytest.approx(1 - (1e-7 / gas["condensation_temperature_K"]) ** 1.5)
    assert theory.blackbody(1e-6, boson_density_m3=1e20, mass_u=86.909)["bose_gas"]["condensate_fraction"] == 0
    with pytest.raises(theory.PhysicsError, match="mass_u"):
        theory.blackbody(1e-7, boson_density_m3=1e20)


def test_photon_results_unchanged_and_the_tool_path():
    from engine.domains.science.physics.tools import CATALOGUE_OF, PhysComputeTool

    sun = theory.blackbody(5772)
    assert "occupation" not in sun and sun["peak_wavelength_nm"] == pytest.approx(502.0, abs=0.1)
    with pytest.raises(theory.PhysicsError, match="positive"):
        theory.blackbody(0, energy_eV=1)
    context = SimpleNamespace(status=lambda *_a, **_k: asyncio.sleep(0))
    result = asyncio.run(PhysComputeTool().run({"operation": "blackbody", "args": {
        "temperature_K": 300, "electron_density_m3": 8.47e28}}, context))
    assert result.ok and "fermi_energy_eV" in result.output
    hint = CATALOGUE_OF.lookup({"operation": "blackbody"})
    assert "Fermi-Dirac" in hint and "boson_density_m3" in hint
