"""Sound, standing waves, decibels; plasmas, diffusion, diffraction and flow."""

from __future__ import annotations

import math
from typing import Sequence


from engine.domains.science.physics.constants import value

from engine.domains.science.physics.theory.common import EPS0, KB, ME, PhysicsError, QE, _need, _out


# --------------------------------------------------------------------------- #
# Waves and acoustics
# --------------------------------------------------------------------------- #

def sound_speed(temperature_C: float = 20.0, gamma: float = 1.4, molar_mass_kg_mol: float = 0.0289647) -> dict:
    """Speed of sound in an ideal gas (dry air by default): sqrt(gamma R T / M), with the textbook linear rule."""
    T = float(temperature_C) + 273.15
    v = math.sqrt(float(gamma) * value("R") * T / float(molar_mass_kg_mol))
    return _out(speed_m_s=v, temperature_K=T, linear_rule_m_s=331.3 + 0.606 * float(temperature_C),
                note="dry air ideal gas; humidity raises it slightly")


def standing_waves(kind: str, length_m: float, speed_m_s: float | None = None, tension_N: float | None = None,
                   linear_density_kg_m: float | None = None, harmonics: int = 5) -> dict:
    """Harmonics of a string (fixed ends) or of an open / closed pipe."""
    if speed_m_s is None:
        _need(tension_N=tension_N, linear_density_kg_m=linear_density_kg_m)
        speed_m_s = math.sqrt(float(tension_N) / float(linear_density_kg_m))
    v, L = float(speed_m_s), float(length_m)
    kind = str(kind).lower()
    if kind in ("string", "open_pipe"):
        freqs = [n * v / (2 * L) for n in range(1, int(harmonics) + 1)]
    elif kind == "closed_pipe":
        freqs = [(2 * n - 1) * v / (4 * L) for n in range(1, int(harmonics) + 1)]
    else:
        raise PhysicsError("kind: string, open_pipe, closed_pipe")
    return _out(kind=kind, wave_speed_m_s=v, frequencies_Hz=freqs,
                note="closed pipe: odd harmonics only; end corrections neglected")


def doppler_sound(frequency_Hz: float, source_speed_m_s: float = 0.0, observer_speed_m_s: float = 0.0,
                  sound_speed_m_s: float = 343.0) -> dict:
    """Acoustic Doppler: speeds positive when source and observer approach each other."""
    v = float(sound_speed_m_s)
    if float(source_speed_m_s) >= v:
        raise PhysicsError("the source is supersonic: no Doppler formula (shock cone)")
    f = float(frequency_Hz) * (v + float(observer_speed_m_s)) / (v - float(source_speed_m_s))
    return _out(observed_Hz=f, shift_Hz=f - float(frequency_Hz))


def beats(f1_Hz: float, f2_Hz: float) -> dict:
    return _out(beat_frequency_Hz=abs(float(f1_Hz) - float(f2_Hz)), mean_frequency_Hz=(float(f1_Hz) +
                                                                                        float(f2_Hz)) / 2,
                beat_period_s=1 / abs(float(f1_Hz) - float(f2_Hz)) if f1_Hz != f2_Hz else math.inf)


def decibels(intensity_W_m2: float | None = None, level_dB: float | None = None, reference: float = 1e-12) -> dict:
    """Sound intensity level: L = 10 log10(I / I0), I0 = 1e-12 W/m^2 (or a level back to an intensity)."""
    if intensity_W_m2 is not None:
        level = 10 * math.log10(float(intensity_W_m2) / float(reference))
        return _out(level_dB=level, intensity_W_m2=float(intensity_W_m2))
    _need(level_dB=level_dB)
    return _out(level_dB=float(level_dB), intensity_W_m2=float(reference) * 10 ** (float(level_dB) / 10))


# --------------------------------------------------------------------------- #
# Plasma, biophysics, condensed matter, fluids
# --------------------------------------------------------------------------- #

def plasma(density_m3: float, temperature_eV: float, field_T: float | None = None) -> dict:
    """Electron plasma frequency, Debye length, plasma parameter, electron gyro-radius."""
    n, te = float(density_m3), float(temperature_eV)
    wp = math.sqrt(n * QE ** 2 / (EPS0 * ME))
    debye = math.sqrt(EPS0 * te * QE / (n * QE ** 2))
    data = {"plasma_frequency_Hz": wp / (2 * math.pi), "debye_length_m": debye,
            "particles_in_debye_sphere": 4 / 3 * math.pi * n * debye ** 3}
    if field_T is not None:
        vth = math.sqrt(te * QE / ME)
        data.update(electron_gyrofrequency_Hz=QE * float(field_T) / ME / (2 * math.pi),
                    electron_gyroradius_m=ME * vth / (QE * float(field_T)))
    return _out(**data)


def stokes_einstein(radius_m: float, viscosity_Pa_s: float = 1.0016e-3, temperature_K: float = 293.15,
                    distance_m: float | None = None) -> dict:
    """Diffusion coefficient of a sphere, D = kT / (6 pi eta r); mean time to diffuse a distance (3D: L^2 / 6D)."""
    d = KB * float(temperature_K) / (6 * math.pi * float(viscosity_Pa_s) * float(radius_m))
    data = {"diffusion_m2_s": d}
    if distance_m is not None:
        data.update(time_3d_s=float(distance_m) ** 2 / (6 * d), time_1d_s=float(distance_m) ** 2 / (2 * d))
    return _out(**data, note="default viscosity: water at 20 °C")


def bragg(wavelength_nm: float, d_nm: float | None = None, lattice_nm: float | None = None,
          hkl: Sequence[int] | None = None, order: int = 1) -> dict:
    """Bragg angle n lambda = 2 d sin(theta); d of a cubic lattice from (h k l)."""
    if d_nm is None:
        _need(lattice_nm=lattice_nm, hkl=hkl)
        h, k, l_ = (int(v) for v in hkl)
        d_nm = float(lattice_nm) / math.sqrt(h * h + k * k + l_ * l_)
    s = int(order) * float(wavelength_nm) / (2 * float(d_nm))
    if s > 1:
        raise PhysicsError("no reflection: n lambda > 2 d")
    theta = math.degrees(math.asin(s))
    return _out(d_nm=float(d_nm), theta_deg=theta, two_theta_deg=2 * theta)


def reynolds(speed_m_s: float, length_m: float, density_kg_m3: float = 998.2,
             viscosity_Pa_s: float = 1.0016e-3) -> dict:
    re_ = float(density_kg_m3) * float(speed_m_s) * float(length_m) / float(viscosity_Pa_s)
    regime = "laminar" if re_ < 2300 else "transitional" if re_ < 4000 else "turbulent"
    return _out(reynolds=re_, regime_in_a_pipe=regime, note="defaults: water at 20 °C; thresholds for pipe flow")


def stokes_settling(radius_m: float, density_sphere: float, density_fluid: float = 998.2,
                    viscosity_Pa_s: float = 1.0016e-3, g: float = 9.80665) -> dict:
    """Terminal speed of a small sphere in a viscous fluid (Stokes' law); the Reynolds number says if it applies."""
    v = 2 * (float(density_sphere) - float(density_fluid)) * g * float(radius_m) ** 2 / (9 * float(viscosity_Pa_s))
    re_ = float(density_fluid) * abs(v) * 2 * float(radius_m) / float(viscosity_Pa_s)
    return _out(terminal_speed_m_s=v, particle_reynolds=re_, stokes_valid=re_ < 1,
                note="valid for particle Reynolds < ~1; also the falling-ball viscometer")
