"""The physics theory's constants and checks (PhysicsError, the cross-check helpers)."""

from __future__ import annotations

import math


from engine.domains.science.physics.constants import SOURCE, value


C = value("c")
H = value("h")
HBAR = value("hbar")
QE = value("e")
KB = value("k_B")
NA = value("N_A")
G = value("G")
EPS0 = value("epsilon_0")
MU0 = value("mu_0")
ME = value("m_e")
SIGMA_SB = value("sigma")
B_WIEN = value("b_wien")
RY_EV = value("Ry_eV")
MEV = 1e6 * QE
HC_EV_NM = H * C / QE * 1e9                      # 1239.84... eV nm
M_SUN = 1.98840987e30                            # kg, IAU 2015 nominal GM_sun / G (CODATA G)
GM_SUN = 1.3271244e20                            # m^3 s^-2, IAU 2015 nominal (exact by resolution B3)
AU = 149597870700.0
PC = AU * 648000 / math.pi
M_H1_U = 1.00782503223                           # atomic mass of 1H in u (AME2020)
M_N_U = 1.00866491606                            # neutron mass in u (CODATA 2022)
U_MEV = value("m_u_c2")


class PhysicsError(ValueError):
    """Inputs that do not define the problem (the message says what is missing)."""


def _need(**values) -> None:
    missing = [name for name, v in values.items() if v is None]
    if missing:
        raise PhysicsError(f"give {', '.join(missing)}")


def _agree(a: float, b: float, rel: float = 1e-9, absolute: float = 1e-30) -> bool:
    return abs(a - b) <= max(rel * max(abs(a), abs(b)), absolute)


def _out(**data) -> dict:
    data.setdefault("constants", SOURCE)
    return data


PLANCK18 = {"H0": 67.66, "Om0": 0.30966, "source": "Planck 2018 (TT,TE,EE+lowE+lensing+BAO), as astropy Planck18"}
