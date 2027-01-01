"""
The computations of the Physics agent (engine/domains/science/physics), against values computed independently (textbook closed
forms, exact results, CODATA) — also the test set of problems with known answers:

  - CODATA constants and lookup; units, conversions (affine temperatures), dimensional analysis of expressions;
  - closed-form theory with its checks (relativity, decays, photons, optics, quantum, thermodynamics, EM, waves,
    astrophysics, cosmology vs published Planck 2018 numbers);
  - weighted fits (known parameters, chi^2 p-values vs tabulated values), compatibility, weighted mean, design;
  - numerical models (oscillator levels, Onsager, qubits, ray matrices, tight binding, diffraction);
  - recordings and pictures (a WAV with beats, a fringe picture, a digitized plot, a Tracker project).
"""

from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np
import pytest

from engine.domains.science.physics import constants, experiment, signals, simulate, theory, units


# --------------------------------------------------------------------------- #
# Constants and units
# --------------------------------------------------------------------------- #

def test_codata_values_and_lookup():
    assert constants.lookup("h").value == 6.62607015e-34 and constants.lookup("h").uncertainty == 0
    assert constants.lookup("Planck constant").key == "h"
    assert constants.lookup("gravitational constant").value == 6.6743e-11
    assert constants.lookup("electron mass").value == pytest.approx(9.1093837139e-31, rel=1e-12)
    assert constants.lookup("k").name == "Boltzmann constant"
    # derived exact constants agree with their definitions
    h, c, e, k = (constants.value(x) for x in ("h", "c", "e", "k_B"))
    assert constants.value("hbar") == pytest.approx(h / (2 * math.pi), rel=1e-15)
    assert constants.value("sigma") == pytest.approx(2 * math.pi ** 5 * k ** 4 / (15 * h ** 3 * c ** 2), rel=1e-14)
    assert constants.value("R") == pytest.approx(constants.value("N_A") * k, rel=1e-15)
    assert constants.value("F") == pytest.approx(constants.value("N_A") * e, rel=1e-15)
    with pytest.raises(ValueError, match="unknown constant"):
        constants.lookup("flux capacitor")
    table = constants.constants(["G", "nonsense"])
    assert table["constants"][0]["relative_uncertainty"] == pytest.approx(1.5e-15 / 6.6743e-11)
    assert "error" in table["constants"][1] and "CODATA 2022" in table["source"]


@pytest.mark.parametrize("value, source, target, expected", [
    (100, "km/h", "m/s", 100 / 3.6), (1, "kWh", "MJ", 3.6), (1, "eV", "J", 1.602176634e-19), (1, "atm", "Pa", 101325),
    (1, "Mpc", "km", 3.0856775814913673e19), (1, "mi", "km", 1.609344), (2.5, "µF", "F", 2.5e-6),
    (1, "kg m s^-2", "N", 1), (1, "J/(mol K)", "J mol^-1 K^-1", 1), (10, "m s-1", "km/h", 36), (1, "ly", "m",
                                                                                                 9460730472580800),
    (90, "deg", "rad", math.pi / 2), (1, "Torr", "Pa", 101325 / 760),
])
def test_conversions(value, source, target, expected):
    assert units.convert(value, source, target)["result"] == pytest.approx(expected, rel=1e-12)


def test_temperatures_dimensions_and_errors():
    assert units.convert(25, "°C", "K")["result"] == pytest.approx(298.15)
    assert units.convert(212, "°F", "°C")["result"] == pytest.approx(100)
    assert units.convert(0, "K", "°F")["result"] == pytest.approx(-459.67)
    assert units.dimensions("kg m^2 s^-2")["named_si_unit"] == "J"
    assert units.dimensions("V/A")["named_si_unit"] == "ohm"
    with pytest.raises(units.UnitError, match="different dimensions"):
        units.convert(1, "m", "s")
    with pytest.raises(units.UnitError, match="unknown unit"):
        units.parse_unit("furlongz")


def test_dimensional_analysis_of_expressions():
    ok = units.check_expression("h*c/lam", {"lam": "nm"}, "J")
    assert ok["consistent"] and ok["constants_used"] == {"h": "J Hz^-1", "c": "m s^-1"}
    energy = units.check_expression("E = m*v**2/2 + m*g*z", {"E": "J", "m": "kg", "v": "m/s", "g": "m/s^2", "z": "m"})
    assert energy["consistent"]
    wrong = units.check_expression("m*v + m*g*z", {"m": "kg", "v": "m/s", "g": "m/s^2", "z": "m"})
    assert not wrong["consistent"] and "different dimensions" in wrong["problems"][0]
    exp_arg = units.check_expression("exp(t)", {"t": "s"})
    assert not exp_arg["consistent"] and "dimensionless" in exp_arg["problems"][0]
    period = units.check_expression("2*pi*sqrt(L/g)", {"L": "m", "g": "m/s^2"}, "s")
    assert period["consistent"] and period["si_base"] == "s"
    assert not units.check_expression("sqrt(L*g)", {"L": "m", "g": "m/s^2"}, "s")["consistent"]


# --------------------------------------------------------------------------- #
# Theory: problems with known answers
# --------------------------------------------------------------------------- #

def test_relativity_and_particles():
    assert theory.lorentz(beta=0.6)["gamma"] == pytest.approx(1.25)
    assert theory.lorentz(beta=0.6)["check"]["agrees"]
    electron = theory.relativistic_particle(0.51099895069, kinetic_MeV=1.0)
    assert electron["total_energy_MeV"] == pytest.approx(1.51099895069)
    assert electron["momentum_MeV_c"] == pytest.approx(math.sqrt(1.51099895069 ** 2 - 0.51099895069 ** 2))
    assert electron["check"]["agrees"]
    # pi+ -> mu+ nu at rest: p* = 29.79 MeV/c (PDG kinematics)
    decay = theory.two_body_decay(139.57039, 105.6583755, 0.0)
    assert decay["momentum_MeV_c"] == pytest.approx(29.792, abs=1e-3) and decay["check"]["agrees"]
    assert theory.invariant_mass([{"E": 10, "pz": 10}, {"E": 10, "pz": -10}])["invariant_mass_MeV"] == pytest.approx(20)
    with pytest.raises(theory.PhysicsError, match="forbidden"):
        theory.two_body_decay(100, 60, 50)
    # the Sun: Schwarzschild radius ~ 2.95 km
    assert theory.schwarzschild(mass_solar=1)["schwarzschild_radius_m"] == pytest.approx(2953.25, rel=1e-4)


def test_photons_nuclear_and_decay():
    green = theory.photon(wavelength_nm=500)
    assert green["energy_eV"] == pytest.approx(1239.8419843320026 / 500) and green["check"]["agrees"]
    # Compton at 90 degrees: shift = lambda_C
    assert theory.compton(90, wavelength_pm=10)["shift_pm"] == pytest.approx(2.42631023538, rel=1e-9)
    assert theory.compton(60, energy_keV=661.657)["check"]["agrees"]
    # Co-60 (5.2714 y): after 10 y the remaining fraction is 2^(-10 / 5.2714)
    cobalt = theory.decay(10, half_life=5.2714, n0=1e20, time_unit="yr")
    assert cobalt["remaining_fraction"] == pytest.approx(2 ** (-10 / 5.2714)) and cobalt["check"]["agrees"]
    # 1 g of Ra-226 ~ 1 Ci (the old definition): 3.66e10 Bq
    radium = theory.decay(0, half_life=1600, mass_g=1, molar_mass_g_mol=226.025, time_unit="yr")
    assert radium["activity_Bq"] == pytest.approx(3.66e10, rel=5e-3)
    # Fe-56: 8.790 MeV per nucleon (AME2020: 55.93493633 u)
    iron = theory.binding_energy(26, 56, 55.93493633)
    assert iron["per_nucleon_MeV"] == pytest.approx(8.7903, abs=2e-3)
    assert abs(iron["check"]["difference_percent"]) < 2


def test_decay_dose_of_a_point_source():
    """Dose rate and dose of a decaying point source (agent review I181), worked out by hand."""
    # long-lived source, 100 MBq at 2 m, constant 0.1 uSv m2 / (MBq h): 2.5 uSv/h, 8 h -> 20 uSv (decay negligible)
    steady = theory.decay(8, half_life=30.17 * 8766, activity0_Bq=100e6, time_unit="h",
                          gamma_constant_uSv_m2_MBq_h=0.1, distance_m=2)["dose"]
    assert steady["rate_start_uSv_h"] == pytest.approx(2.5) and steady["dose_uSv"] == pytest.approx(20, rel=1e-4)
    # a 400 MBq F-18 source (109.77 min) at 1 m decayed away: dose = rate x mean life (2.6395 h) = 150.98 uSv;
    # two half-value layers let a quarter through
    whole = theory.decay(48 * 60, half_life=109.77, activity0_Bq=400e6, time_unit="min",
                         gamma_constant_uSv_m2_MBq_h=0.143, distance_m=1)["dose"]
    assert whole["dose_uSv"] == pytest.approx(0.143 * 400 * 109.77 / 60 / math.log(2), rel=1e-3)
    assert whole["check"]["agrees"] and whole["rate_end_uSv_h"] < whole["rate_start_uSv_h"]
    shielded = theory.decay(8, half_life=30.17 * 8766, activity0_Bq=100e6, time_unit="h",
                            gamma_constant_uSv_m2_MBq_h=0.1, distance_m=2, shield_mm=13, hvl_mm=6.5)["dose"]
    assert shielded["transmission"] == pytest.approx(0.25) and shielded["dose_uSv"] == pytest.approx(5, rel=1e-4)
    for missing, words in (({"distance_m": 1}, "needs the activity"), ({"activity0_Bq": 1e6}, "distance_m"),
                           ({"activity0_Bq": 1e6, "distance_m": 1, "shield_mm": 5}, "half-value layer")):
        with pytest.raises(theory.PhysicsError, match=words):
            theory.decay(1, half_life=2, gamma_constant_uSv_m2_MBq_h=0.1, **missing)
    assert "dose" not in theory.decay(1, half_life=2, activity0_Bq=1e6)          # unchanged without the constant


def test_optics():
    lens = theory.thin_lens(10, object_distance=30)
    assert lens["image_distance"] == pytest.approx(15) and lens["magnification"] == pytest.approx(-0.5)
    assert lens["check"]["agrees"]
    glass = theory.refraction(1.0, 1.5, 30)
    assert glass["refraction_angle_deg"] == pytest.approx(math.degrees(math.asin(0.5 / 1.5)))
    assert glass["brewster_angle_deg"] == pytest.approx(math.degrees(math.atan(1.5))) and glass["check"]["agrees"]
    assert theory.refraction(1.0, 1.5, 0)["R_s"] == pytest.approx(0.04)          # ((n1-n2)/(n1+n2))^2
    assert theory.refraction(1.5, 1.0, 60)["total_internal_reflection"]
    beam = theory.gaussian_beam(633, 0.5, 1000)
    zr = math.pi * 0.5 ** 2 / 633e-6
    assert beam["rayleigh_range_mm"] == pytest.approx(zr) and beam["check"]["agrees"]
    slits = theory.interference("double_slit", 633, screen_m=1.0, slit_spacing_mm=0.25)
    assert slits["fringe_spacing_small_angle_mm"] == pytest.approx(633e-9 / 0.25e-3 * 1e3)
    assert theory.lensmaker(1.5, 100, -100)["focal_length"] == pytest.approx(100)


def test_quantum():
    # infinite well, electron, L = 1 nm: E1 = h^2 / (8 m L^2) = 0.376 eV
    assert theory.infinite_well(1.0)["ground_state_eV"] == pytest.approx(0.37603, rel=1e-4)
    balmer = theory.hydrogen_like(1, 3, 2)
    assert balmer["wavelength_vacuum_nm"] == pytest.approx(656.47, abs=0.02) and balmer["check"]["agrees"]
    assert theory.hydrogen_like(1, 2, 1, reduced_mass=False)["photon_energy_eV"] == pytest.approx(13.6056931 * 0.75)
    electron = theory.de_broglie(kinetic_eV=100)
    assert electron["wavelength_nm"] == pytest.approx(0.12264, rel=1e-3)
    thick = theory.tunnelling(1.0, 2.0, 1.0)
    assert 0 < thick["transmission"] < 1e-3 and thick["thick_barrier_estimate"] == pytest.approx(
        thick["transmission"], rel=0.05)
    assert theory.spin_precession(1.0)["larmor_frequency_Hz"] == pytest.approx(28.025e9, rel=1e-3)


def test_thermodynamics_em_waves():
    iso = theory.ideal_gas_process("isothermal", 1, 300, 1, 2)
    assert iso["work_by_gas_J"] == pytest.approx(8.31446261815324 * 300 * math.log(2)) and iso["check"]["agrees"]
    adiabatic = theory.ideal_gas_process("adiabatic", 1, 300, 1, 2, gamma=1.4)
    assert adiabatic["T2_K"] == pytest.approx(300 * 0.5 ** 0.4) and adiabatic["delta_S_J_K"] == pytest.approx(0,
                                                                                                             abs=1e-9)
    assert theory.carnot(500, 300)["efficiency"] == pytest.approx(0.4)
    sun = theory.blackbody(5772)
    assert sun["peak_wavelength_nm"] == pytest.approx(502.0, abs=0.1) and sun["check"]["agrees"]
    rlc = theory.circuit("rlc", R_ohm=10, L_H=1e-3, C_F=1e-6, frequency_Hz=5000)
    assert rlc["resonance_Hz"] == pytest.approx(1 / (2 * math.pi * math.sqrt(1e-9))) and rlc["check"]["agrees"]
    assert theory.circuit("rc", R_ohm=1000, C_F=1e-6)["tau_s"] == pytest.approx(1e-3)
    charge = theory.point_charges([{"q": 1e-9}], [1, 0, 0])
    assert charge["field_V_m"][0] == pytest.approx(8.9875517862, rel=1e-9) and charge["check"]["agrees"]
    assert theory.magnetic_field("wire", 1, distance_m=1)["field_T"] == pytest.approx(2e-7, rel=1e-9)
    assert theory.sound_speed(20)["speed_m_s"] == pytest.approx(343.2, abs=0.3)
    assert theory.standing_waves("closed_pipe", 1.0, speed_m_s=340, harmonics=2)["frequencies_Hz"] == [85, 255]
    assert theory.beats(440, 444)["beat_frequency_Hz"] == 4
    assert theory.decibels(level_dB=60)["intensity_W_m2"] == pytest.approx(1e-6)


def test_astrophysics_and_cosmology():
    earth = theory.kepler_orbit(central_mass_solar=1, semi_major_axis_m=149597870700.0)
    assert earth["period_days"] == pytest.approx(365.2569, abs=0.01) and earth["check"]["agrees"]
    assert earth["escape_speed_m_s"] == pytest.approx(42122, rel=1e-3)
    assert theory.magnitudes(apparent=10, distance_pc=100)["absolute_magnitude"] == pytest.approx(5)
    assert theory.magnitudes(parallax_mas=100)["distance_from_parallax_pc"] == pytest.approx(10)
    planck = theory.cosmology(1.0)
    # astropy LambdaCDM(67.66, 0.30966, 0.69034, Tcmb0=0): 3398.718 Mpc, 7.94194 Gyr (computed independently)
    assert planck["comoving_distance_Mpc"] == pytest.approx(3398.718, rel=1e-6)
    assert planck["lookback_time_Gyr"] == pytest.approx(7.94194, rel=1e-5) and planck["check"]["agrees"]
    assert planck["age_now_Gyr"] == pytest.approx(13.8095, rel=1e-4)
    open_universe = theory.cosmology(0.5, H0=70, Om0=0.3, Ode0=0.0)
    assert open_universe["parameters"]["Ok0"] == pytest.approx(0.7) and open_universe["check"]["agrees"]


# --------------------------------------------------------------------------- #
# Experimental data
# --------------------------------------------------------------------------- #

def test_chi2_survival_matches_tables():
    assert experiment.chi2_sf(10, 10) == pytest.approx(0.44049, abs=1e-5)
    assert experiment.chi2_sf(3.841458820694124, 1) == pytest.approx(0.05, abs=1e-9)
    assert experiment.chi2_sf(18.307038053275146, 10) == pytest.approx(0.05, abs=1e-9)


def test_linear_fit_known_answer_and_check():
    x = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    y = np.array([2.1, 3.9, 6.2, 7.8, 10.1])
    fit = experiment.fit(x, y, 0.2)
    b, a = fit["parameters"][1]["value"], fit["parameters"][0]["value"]
    slope, intercept = np.polyfit(x, y, 1)
    assert b == pytest.approx(slope) and a == pytest.approx(intercept) and fit["check"]["agrees"]
    # sigma_b = sigma / sqrt(sum (x - mean)^2) = 0.2 / sqrt(10)
    assert fit["parameters"][1]["uncertainty"] == pytest.approx(0.2 / math.sqrt(10))
    assert fit["dof"] == 3 and 0 < fit["p_value"] < 1 and "verdict" in fit
    unweighted = experiment.fit(x, y)
    assert unweighted["p_value"] is None and "no sigma_y" in unweighted["notes"][0]


def test_nonlinear_fits_recover_parameters():
    rng = np.random.default_rng(3)
    t = np.linspace(0, 10, 60)
    y = 5 * np.exp(-t / 2.5) + 1 + rng.normal(0, 0.03, t.size)
    fit = experiment.fit(t, y, 0.03, model="exponential")
    values = {p["name"]: p for p in fit["parameters"]}
    assert abs(values["tau"]["value"] - 2.5) < 4 * values["tau"]["uncertainty"]
    assert fit["check"]["agrees"] and fit["converged"]
    custom = experiment.fit(t, 3 * t ** 2 + 1, 0.1, model="expression", expression="k*x**2 + c",
                            parameters=["k", "c"], p0=[1, 0])
    assert custom["parameters"][0]["value"] == pytest.approx(3, rel=1e-6)
    with pytest.raises(experiment.FitError, match="cannot determine"):
        experiment.fit([1, 2], [1, 2], model="polynomial", degree=3)
    assert not [note for note in fit["notes"] if "not determined" in note or "use the model" in note]


def test_a_decay_model_on_growing_data_says_so():
    """A decay fit on growing data used to 'converge' to A ~ -1e6, tau ~ 1e5 with no warning."""
    t = np.linspace(0, 5, 20)
    fit = experiment.fit(t, 3 * np.exp(t / 1.5), model="exponential")
    notes = " ".join(fit["notes"])
    assert "not determined by these data" in notes
    assert "use the model exponential_growth" in notes
    right = experiment.fit(t, 3 * np.exp(t / 1.5), model="exponential_growth")
    assert right["parameters"][1]["value"] == pytest.approx(1.5, rel=1e-6)
    assert not [note for note in right["notes"] if "not determined" in note or "use the model" in note]


def test_comparisons_and_design():
    g = experiment.compatibility(9.70, 0.03, 9.80665)
    assert g["sigmas"] == pytest.approx(3.555, abs=1e-3) and g["verdict"].startswith("INCOMPATIBLE")
    mean = experiment.weighted_mean([10.0, 12.0], [1.0, 1.0])
    assert mean["mean"] == pytest.approx(11) and mean["uncertainty"] == pytest.approx(1 / math.sqrt(2))
    suspects = experiment.chauvenet([10.1, 10.0, 9.9, 10.2, 9.8, 10.0, 13.0])["suspects"]
    assert suspects == [13.0]
    design = experiment.design("slope", sigma_y=0.1, x_min=0, x_max=10, points=10, target_uncertainty=0.005)
    assert design["check"]["agrees"] and design["points_needed_for_target"] > 10
    assert experiment.design("mean", sd=0.5, target_uncertainty=0.1)["repetitions_needed"] == 25


# --------------------------------------------------------------------------- #
# Numerical models
# --------------------------------------------------------------------------- #

def test_schroedinger_harmonic_and_box():
    result = simulate.schroedinger_1d("0.5*x**2", -10, 10, states=3)
    k = 1.0 * 1.602176634e-19 / 1e-18                          # 1 eV/nm^2 in N/m
    hw = 1.0545718176461565e-34 * math.sqrt(k / 9.1093837139e-31) / 1.602176634e-19
    assert result["levels_eV"] == pytest.approx([hw / 2, 1.5 * hw, 2.5 * hw], rel=1e-3)
    assert result["check"]["agrees"]
    box = simulate.schroedinger_1d("0*x", 0, 1, states=2, points=3000)
    assert box["levels_eV"][0] == pytest.approx(theory.infinite_well(1.0)["ground_state_eV"], rel=1e-4)
    well = simulate.schroedinger_1d("-1*step(0.5-abs(x))", -5, 5, states=2)
    assert -1 < well["levels_eV"][0] < 0


def test_ising_ordered_phase_matches_onsager():
    cold = simulate.ising_2d(24, 1.5, sweeps=600, equilibration=200)
    assert cold["abs_magnetisation_per_spin"] == pytest.approx(cold["check"]["onsager_spontaneous_magnetisation"],
                                                               abs=0.01)
    hot = simulate.ising_2d(16, 4.0, sweeps=300, equilibration=100)
    assert hot["abs_magnetisation_per_spin"] < 0.3
    assert cold["check"]["onsager_Tc"] == pytest.approx(2.269185, abs=1e-6)


def test_qubits_rays_bands_diffraction():
    bell = simulate.qubits(2, [{"gate": "H", "target": 0}, {"gate": "CNOT", "control": 0, "target": 1}])
    assert bell["probabilities"] == pytest.approx({"00": 0.5, "11": 0.5}) and bell["check"]["agrees"]
    flipped = simulate.qubits(3, [{"gate": "X", "target": 2}])
    assert flipped["probabilities"] == {"001": 1.0}
    rays = simulate.ray_matrices([{"type": "lens", "f": 10}], object_distance=30)
    assert rays["image_distance_after_last"] == pytest.approx(15) and rays["check"]["agrees"]
    pair = simulate.ray_matrices([{"type": "lens", "f": 10}, {"type": "space", "d": 5}, {"type": "lens", "f": 10}])
    assert pair["effective_focal_length"] == pytest.approx(1 / (0.1 + 0.1 - 5 / 100))
    assert simulate.tight_binding(1.0)["check"]["agrees"]
    pattern = simulate.diffraction(633, 50, slits=2, spacing_um=250)
    assert pattern["check"]["agrees"] and pattern["envelope_minima_mm"][0] == pytest.approx(
        1e3 * math.tan(math.asin(633e-9 / 50e-6)))


# --------------------------------------------------------------------------- #
# Recordings and pictures
# --------------------------------------------------------------------------- #

def _wav(path: Path, samples: np.ndarray, rate: int) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes((samples * 32767).astype("<i2").tobytes())
    return path


def test_audio_frequencies_and_beats(tmp_path):
    rate = 22050
    t = np.arange(0, 2, 1 / rate)
    path = _wav(tmp_path / "tuning.wav", 0.4 * np.sin(2 * np.pi * 440 * t) + 0.4 * np.sin(2 * np.pi * 444 * t), rate)
    result = signals.audio(path)
    found = sorted(p["frequency_Hz"] for p in result["peaks"][:2])
    assert found == pytest.approx([440, 444], abs=0.05)
    assert result["envelope_modulation_Hz"] == pytest.approx(4, abs=0.3)
    assert result["check"]["agrees"]
    with pytest.raises(signals.SignalError, match="not a PCM WAV"):
        (tmp_path / "bad.wav").write_bytes(b"nope")
        signals.audio(tmp_path / "bad.wav")



@pytest.mark.parametrize("suffix", [".m4a", ".mp3", ".ogg", ".mp4"])
def test_audio_other_formats_are_decoded_by_ffmpeg(tmp_path, suffix):
    import shutil
    import subprocess

    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is not installed")
    rate = 22050
    t = np.arange(0, 2, 1 / rate)
    source = _wav(tmp_path / "tone.wav", 0.5 * np.sin(2 * np.pi * 440 * t), rate)
    target = tmp_path / f"tone{suffix}"
    extra = ["-f", "lavfi", "-i", "color=c=black:s=64x64:d=2", "-shortest"] if suffix == ".mp4" else []
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(source), *extra, str(target)],
                   check=True, timeout=60)
    result = signals.audio(target, start_s=0.2, duration_s=1.5)
    assert result["peaks"][0]["frequency_Hz"] == pytest.approx(440, abs=1.0)


def test_audio_without_ffmpeg_says_how_to_convert(tmp_path, monkeypatch):
    from engine.core.platform import os_support

    monkeypatch.setattr(os_support, "find_program", lambda name: None)
    (tmp_path / "talk.m4a").write_bytes(b"not audio")
    with pytest.raises(signals.SignalError, match="FFmpeg .* is not installed; convert it first"):
        signals.audio(tmp_path / "talk.m4a")

def test_fringes_measure_and_digitize(tmp_path):
    from PIL import Image

    x = np.arange(900)
    image = (127 + 120 * np.cos(2 * np.pi * x / 30.0))[None, :].repeat(200, 0).astype("uint8")
    path = tmp_path / "fringes.png"
    Image.fromarray(image).save(path)
    result = signals.fringes(path, metres_per_pixel=1e-4, wavelength_nm=633, screen_m=2)
    assert result["period_px"] == pytest.approx(30, rel=0.01) and result["check"]["agrees"]
    assert result["slit_spacing_m"] == pytest.approx(633e-9 * 2 / 3e-3, rel=0.01)
    distances = signals.measure([[0, 0], [300, 400]], [[0, 0], [100, 0]], 0.1)
    assert distances["total"] == pytest.approx(0.5)
    plot = Image.new("RGB", (400, 300), "white")
    pixels = plot.load()
    for column in range(50, 351):                               # y = 2x drawn in red: x 0..10 over px 50..350
        row = int(round(250 - (2 * (column - 50) / 30) * 10))
        pixels[column, row] = (255, 0, 0)
    plot.save(tmp_path / "plot.png")
    read = signals.digitize(tmp_path / "plot.png", [[50, 0], [350, 10]], [[250, 0], [50, 20]], colour=[255, 0, 0],
                            tolerance=10, samples=20)
    slope = np.polyfit(read["x"], read["y"], 1)[0]
    assert slope == pytest.approx(2, rel=0.02) and "SHOW" in read["must_confirm"]


TRK = """<?xml version="1.0" encoding="UTF-8"?>
<object class="org.opensourcephysics.cabrillo.tracker.TrackerPanel">
  <property name="tracks" type="collection" class="java.util.ArrayList">
    <property name="item" type="object">
      <object class="org.opensourcephysics.cabrillo.tracker.PointMass">
        <property name="name" type="string">ball</property>
        <property name="mass" type="double">0.05</property>
        <property name="framedata" type="array" class="[Lorg.opensourcephysics.cabrillo.tracker.PointMass$FrameData;">
          <property name="[0]" type="object"><object class="FrameData">
            <property name="x" type="double">10.0</property><property name="y" type="double">20.0</property>
          </object></property>
          <property name="[1]" type="object"><object class="FrameData">
            <property name="x" type="double">12.5</property><property name="y" type="double">18.0</property>
          </object></property>
        </property>
      </object>
    </property>
  </property>
</object>
"""


def test_tracker_project(tmp_path):
    path = tmp_path / "pendulum.trk"
    path.write_text(TRK, encoding="utf-8")
    result = signals.tracker(path)
    track = result["tracks"][0]
    assert track["name"] == "ball" and track["mass"] == 0.05
    assert track["frames"] == [{"frame": 0, "x": 10.0, "y": 20.0}, {"frame": 1, "x": 12.5, "y": 18.0}]


def test_expressions_cannot_build_huge_integers():
    from engine.domains.science.physics.expressions import ExpressionError, compile_expression

    with pytest.raises(ExpressionError, match="overflows"):
        compile_expression("9**9**9**9")({})
    with pytest.raises(ExpressionError, match="overflows"):
        compile_expression("x**x**x")({"x": 10})
    assert compile_expression("2^10 + x")({"x": 1}) == 1025.0
    with pytest.raises(ExpressionError):
        compile_expression("x.__class__")
    # the dimensional check computes a constant exponent in floats, never a huge integer
    assert units.check_expression("L**(1/2)", {"L": "m^2"})["si_base"] == "m"
    with pytest.raises(units.UnitError, match="exponent"):
        units.check_expression("L**(10**100000000)", {"L": "m"})


def test_ray_matrix_medium_persists_after_an_interface():
    # into glass (n 1.5) through a flat interface, then 10 mm of glass: det = n1 / n2 still holds
    r = simulate.ray_matrices([{"type": "interface", "n1": 1.0, "n2": 1.5}, {"type": "space", "d": 10}])
    assert r["n_end"] == 1.5 and r["check"]["agrees"]


def test_hydrogen_like_ion_warns_about_the_proton_mass():
    assert "warning" in theory.hydrogen_like(Z=2, n_upper=3, n_lower=2)
    assert "warning" not in theory.hydrogen_like(Z=2, n_upper=3, n_lower=2, nucleus_mass_u=4.001506)
    assert "warning" not in theory.hydrogen_like(Z=1)


def test_audio_echo_from_the_envelope(tmp_path):
    rate = 8000
    t = np.arange(int(rate * 3.0)) / rate
    clicks = np.zeros_like(t)
    for start in (0.5, 0.8):                                     # a burst and its echo 0.3 s later
        clicks[(t >= start) & (t < start + 0.02)] = 0.8
    signal = clicks * np.sin(2 * np.pi * 440 * t)
    path = tmp_path / "echo.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes((signal * 32767).astype("<i2").tobytes())
    data = signals.audio(path)
    assert data["envelope_repeat_s"] == pytest.approx(0.3, abs=0.01)
