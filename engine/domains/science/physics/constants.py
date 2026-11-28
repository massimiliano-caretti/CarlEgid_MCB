"""
Physical constants of the Physics agent: the CODATA 2022 recommended values (NIST, "The 2022 CODATA Recommended
Values of the Fundamental Physical Constants", https://physics.nist.gov/cuu/Constants/), with their standard
uncertainty (0 = exact in the SI since 2019) and unit. Kept as data so that every value the agent uses is CITED and
never recalled by the model; the helper in the agent's Python checks them against scipy.constants when installed.

Lookup is by key ("h", "k_B"), by name ("Planck constant") or by a few common aliases, case-insensitive.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

SOURCE = "CODATA 2022 recommended values (NIST, https://physics.nist.gov/cuu/Constants/)"


@dataclass(frozen=True)
class Constant:
    key: str
    name: str
    value: float
    uncertainty: float          # standard uncertainty, same unit; 0 = exact (SI 2019)
    unit: str
    aliases: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        data = asdict(self)
        data.pop("aliases")
        data["exact"] = self.uncertainty == 0
        data["relative_uncertainty"] = abs(self.uncertainty / self.value) if self.value else 0.0
        data["source"] = SOURCE
        return data


_TABLE = (
    Constant("c", "speed of light in vacuum", 299792458.0, 0.0, "m s^-1", ("speed of light", "light speed")),
    Constant("h", "Planck constant", 6.62607015e-34, 0.0, "J Hz^-1", ("planck",)),
    Constant("hbar", "reduced Planck constant", 1.0545718176461565e-34, 0.0, "J s", ("h-bar", "dirac constant")),
    Constant("e", "elementary charge", 1.602176634e-19, 0.0, "C", ("electron charge", "charge of the electron")),
    Constant("k_B", "Boltzmann constant", 1.380649e-23, 0.0, "J K^-1", ("boltzmann", "kb", "k")),
    Constant("N_A", "Avogadro constant", 6.02214076e23, 0.0, "mol^-1", ("avogadro", "avogadro number", "na")),
    Constant("R", "molar gas constant", 8.31446261815324, 0.0, "J mol^-1 K^-1", ("gas constant",)),
    Constant("G", "Newtonian constant of gravitation", 6.6743e-11, 1.5e-15, "m^3 kg^-1 s^-2",
             ("gravitational constant", "newton constant", "big g")),
    Constant("g_n", "standard acceleration of gravity", 9.80665, 0.0, "m s^-2", ("standard gravity", "g0")),
    Constant("epsilon_0", "vacuum electric permittivity", 8.8541878188e-12, 1.4e-21, "F m^-1",
             ("permittivity of free space", "electric constant", "eps0")),
    Constant("mu_0", "vacuum magnetic permeability", 1.25663706127e-06, 2e-16, "N A^-2",
             ("permeability of free space", "magnetic constant", "mu0")),
    Constant("Z_0", "characteristic impedance of vacuum", 376.730313412, 5.9e-08, "ohm", ("impedance of free space",)),
    Constant("m_e", "electron mass", 9.1093837139e-31, 2.8e-40, "kg", ("mass of the electron",)),
    Constant("m_p", "proton mass", 1.67262192595e-27, 5.2e-37, "kg", ("mass of the proton",)),
    Constant("m_n", "neutron mass", 1.67492750056e-27, 8.5e-37, "kg", ("mass of the neutron",)),
    Constant("m_mu", "muon mass", 1.883531627e-28, 4.2e-36, "kg", ("mass of the muon",)),
    Constant("m_alpha", "alpha particle mass", 6.644657345e-27, 2.1e-36, "kg", ()),
    Constant("m_d", "deuteron mass", 3.3435837768e-27, 1e-36, "kg", ()),
    Constant("m_u", "atomic mass constant", 1.66053906892e-27, 5.2e-37, "kg",
             ("atomic mass unit", "dalton", "amu", "unified atomic mass unit")),
    Constant("m_e_c2", "electron mass energy equivalent in MeV", 0.51099895069, 1.6e-10, "MeV",
             ("electron rest energy",)),
    Constant("m_p_c2", "proton mass energy equivalent in MeV", 938.27208943, 2.9e-07, "MeV", ("proton rest energy",)),
    Constant("m_n_c2", "neutron mass energy equivalent in MeV", 939.56542194, 4.8e-07, "MeV",
             ("neutron rest energy",)),
    Constant("m_mu_c2", "muon mass energy equivalent in MeV", 105.6583755, 2.3e-06, "MeV", ("muon rest energy",)),
    Constant("m_u_c2", "atomic mass constant energy equivalent in MeV", 931.49410372, 2.9e-07, "MeV",
             ("atomic mass unit energy",)),
    Constant("alpha", "fine-structure constant", 0.0072973525643, 1.1e-12, "", ("fine structure constant",)),
    Constant("R_inf", "Rydberg constant", 10973731.568157, 1.2e-05, "m^-1", ("rydberg",)),
    Constant("Ry_eV", "Rydberg constant times hc in eV", 13.60569312299, 1.5e-11, "eV", ("rydberg energy",)),
    Constant("a_0", "Bohr radius", 5.29177210544e-11, 8.2e-21, "m", ("bohr radius",)),
    Constant("E_h", "Hartree energy", 4.359744722206e-18, 4.8e-30, "J", ("hartree",)),
    Constant("sigma", "Stefan-Boltzmann constant", 5.6703744191844314e-08, 0.0, "W m^-2 K^-4",
             ("stefan boltzmann", "stefan-boltzmann")),
    Constant("b_wien", "Wien wavelength displacement law constant", 0.0028977719551851727, 0.0, "m K",
             ("wien constant", "wien")),
    Constant("c_1", "first radiation constant", 3.7417718521927573e-16, 0.0, "W m^2", ()),
    Constant("c_2", "second radiation constant", 0.014387768775039337, 0.0, "m K", ()),
    Constant("F", "Faraday constant", 96485.33212331001, 0.0, "C mol^-1", ("faraday",)),
    Constant("mu_B", "Bohr magneton", 9.2740100657e-24, 2.9e-33, "J T^-1", ("bohr magneton",)),
    Constant("mu_N", "nuclear magneton", 5.0507837393e-27, 1.6e-36, "J T^-1", ("nuclear magneton",)),
    Constant("g_e", "electron g factor", -2.00231930436092, 3.6e-13, "", ("electron g-factor",)),
    Constant("r_e", "classical electron radius", 2.8179403205e-15, 1.3e-24, "m", ()),
    Constant("sigma_e", "Thomson cross section", 6.6524587051e-29, 6.2e-38, "m^2", ("thomson",)),
    Constant("lambda_C", "Compton wavelength", 2.42631023538e-12, 7.6e-22, "m", ("compton wavelength",)),
    Constant("eV", "electron volt", 1.602176634e-19, 0.0, "J", ("electronvolt",)),
    Constant("Phi_0", "magnetic flux quantum", 2.0678338484619295e-15, 0.0, "Wb", ("flux quantum",)),
    Constant("R_K", "von Klitzing constant", 25812.807459304513, 0.0, "ohm", ("von klitzing",)),
    Constant("K_J", "Josephson constant", 483597848416983.6, 0.0, "Hz V^-1", ("josephson",)),
    Constant("l_P", "Planck length", 1.616255e-35, 1.8e-40, "m", ()),
    Constant("m_P", "Planck mass", 2.176434e-08, 2.4e-13, "kg", ()),
    Constant("t_P", "Planck time", 5.391247e-44, 6e-49, "s", ()),
    Constant("T_P", "Planck temperature", 1.416784e32, 1.6e27, "K", ()),
    Constant("atm", "standard atmosphere", 101325.0, 0.0, "Pa", ("atmosphere",)),
    Constant("n_0", "Loschmidt constant (273.15 K, 101.325 kPa)", 2.686780111798444e25, 0.0, "m^-3", ("loschmidt",)),
    Constant("V_m", "molar volume of ideal gas (273.15 K, 101.325 kPa)", 0.022413969545014137, 0.0, "m^3 mol^-1",
             ("molar volume",)),
)

CONSTANTS: dict[str, Constant] = {c.key: c for c in _TABLE}
# scipy.constants.physical_constants names of the measured ones (the helper's check)
SCIPY_NAMES = {"mu_0": "vacuum mag. permeability", "Phi_0": "mag. flux quantum"}


def _norm(text: str) -> str:
    return re.sub(r"[\s_\-.']+", " ", str(text or "").strip().lower())


_INDEX: dict[str, Constant] = {}
for _c in _TABLE:
    for _name in (_c.key, _c.name, *_c.aliases):
        _INDEX.setdefault(_norm(_name), _c)
# case matters for a few symbols (k / K, e / E)
_EXACT = {c.key: c for c in _TABLE}


def lookup(query: str) -> Constant:
    """The constant named by `query` (key, CODATA name or alias); ValueError with suggestions when unknown."""
    text = str(query or "").strip()
    if text in _EXACT:
        return _EXACT[text]
    found = _INDEX.get(_norm(text))
    if found is not None:
        return found
    words = set(_norm(text).split())
    close = [c.key for c in _TABLE if words and words <= set(_norm(c.name).split())]
    hint = f"; did you mean {', '.join(close[:6])}?" if close else "; constants(list) shows them all"
    raise ValueError(f"unknown constant {query!r}{hint}")


def constants(names: list[str] | str | None = None) -> dict:
    """The requested constants (all of them when `names` is empty), each with value, uncertainty, unit, source."""
    if isinstance(names, str):
        names = [names]
    if not names or names == ["list"]:
        return {"source": SOURCE, "constants": [c.to_dict() for c in _TABLE]}
    rows = []
    for name in names:
        try:
            rows.append(lookup(name).to_dict())
        except ValueError as exc:
            rows.append({"query": name, "error": str(exc)})
    return {"source": SOURCE, "constants": rows}


def value(key: str) -> float:
    return CONSTANTS[key].value
