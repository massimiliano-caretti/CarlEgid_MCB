"""
The periodic table used by the chemistry computations.

Atomic weights: the IUPAC CIAAW conventional / abridged standard atomic weights (2021 values; elements with an
interval such as H, C, N, O use the conventional value: 1.008, 12.011, 14.007, 15.999). Elements without a stable
isotope have no standard atomic weight: the mass number of their longest-lived isotope is given and flagged
(`radioactive`), as periodic tables print it in brackets ([98] for Tc).

Group, period and block are derived from Z (lanthanides 57-71 and actinides 89-103 are reported as the f-block
series, without a group number). Other properties (electronegativity, radii, ionisation energies, electron
configurations of the exceptions) come from mendeleev when it is installed, through run_python.

ISOTOPES: exact masses (u) and natural abundances (atom fraction) of the elements common in organic mass
spectrometry, from the AME / IUPAC isotopic compositions tables, for exact masses and isotope patterns.
"""

from __future__ import annotations

from dataclasses import dataclass

# (Z, symbol, name, atomic weight, radioactive: True when the weight is the mass number of the longest-lived isotope)
_TABLE = (
    (1, "H", "hydrogen", 1.008), (2, "He", "helium", 4.002602), (3, "Li", "lithium", 6.94),
    (4, "Be", "beryllium", 9.0121831), (5, "B", "boron", 10.81), (6, "C", "carbon", 12.011),
    (7, "N", "nitrogen", 14.007), (8, "O", "oxygen", 15.999), (9, "F", "fluorine", 18.998403163),
    (10, "Ne", "neon", 20.1797), (11, "Na", "sodium", 22.98976928), (12, "Mg", "magnesium", 24.305),
    (13, "Al", "aluminium", 26.9815384), (14, "Si", "silicon", 28.085), (15, "P", "phosphorus", 30.973761998),
    (16, "S", "sulfur", 32.06), (17, "Cl", "chlorine", 35.45), (18, "Ar", "argon", 39.95),
    (19, "K", "potassium", 39.0983), (20, "Ca", "calcium", 40.078), (21, "Sc", "scandium", 44.955907),
    (22, "Ti", "titanium", 47.867), (23, "V", "vanadium", 50.9415), (24, "Cr", "chromium", 51.9961),
    (25, "Mn", "manganese", 54.938043), (26, "Fe", "iron", 55.845), (27, "Co", "cobalt", 58.933194),
    (28, "Ni", "nickel", 58.6934), (29, "Cu", "copper", 63.546), (30, "Zn", "zinc", 65.38),
    (31, "Ga", "gallium", 69.723), (32, "Ge", "germanium", 72.630), (33, "As", "arsenic", 74.921595),
    (34, "Se", "selenium", 78.971), (35, "Br", "bromine", 79.904), (36, "Kr", "krypton", 83.798),
    (37, "Rb", "rubidium", 85.4678), (38, "Sr", "strontium", 87.62), (39, "Y", "yttrium", 88.905838),
    (40, "Zr", "zirconium", 91.222), (41, "Nb", "niobium", 92.90637), (42, "Mo", "molybdenum", 95.95),
    (43, "Tc", "technetium", 98), (44, "Ru", "ruthenium", 101.07), (45, "Rh", "rhodium", 102.90549),
    (46, "Pd", "palladium", 106.42), (47, "Ag", "silver", 107.8682), (48, "Cd", "cadmium", 112.414),
    (49, "In", "indium", 114.818), (50, "Sn", "tin", 118.710), (51, "Sb", "antimony", 121.760),
    (52, "Te", "tellurium", 127.60), (53, "I", "iodine", 126.90447), (54, "Xe", "xenon", 131.293),
    (55, "Cs", "caesium", 132.90545196), (56, "Ba", "barium", 137.327), (57, "La", "lanthanum", 138.90547),
    (58, "Ce", "cerium", 140.116), (59, "Pr", "praseodymium", 140.90766), (60, "Nd", "neodymium", 144.242),
    (61, "Pm", "promethium", 145), (62, "Sm", "samarium", 150.36), (63, "Eu", "europium", 151.964),
    (64, "Gd", "gadolinium", 157.249), (65, "Tb", "terbium", 158.925354), (66, "Dy", "dysprosium", 162.500),
    (67, "Ho", "holmium", 164.930329), (68, "Er", "erbium", 167.259), (69, "Tm", "thulium", 168.934219),
    (70, "Yb", "ytterbium", 173.045), (71, "Lu", "lutetium", 174.9668), (72, "Hf", "hafnium", 178.486),
    (73, "Ta", "tantalum", 180.94788), (74, "W", "tungsten", 183.84), (75, "Re", "rhenium", 186.207),
    (76, "Os", "osmium", 190.23), (77, "Ir", "iridium", 192.217), (78, "Pt", "platinum", 195.084),
    (79, "Au", "gold", 196.966570), (80, "Hg", "mercury", 200.592), (81, "Tl", "thallium", 204.38),
    (82, "Pb", "lead", 207.2), (83, "Bi", "bismuth", 208.98040), (84, "Po", "polonium", 209),
    (85, "At", "astatine", 210), (86, "Rn", "radon", 222), (87, "Fr", "francium", 223), (88, "Ra", "radium", 226),
    (89, "Ac", "actinium", 227), (90, "Th", "thorium", 232.0377), (91, "Pa", "protactinium", 231.03588),
    (92, "U", "uranium", 238.02891), (93, "Np", "neptunium", 237), (94, "Pu", "plutonium", 244),
    (95, "Am", "americium", 243), (96, "Cm", "curium", 247), (97, "Bk", "berkelium", 247),
    (98, "Cf", "californium", 251), (99, "Es", "einsteinium", 252), (100, "Fm", "fermium", 257),
    (101, "Md", "mendelevium", 258), (102, "No", "nobelium", 259), (103, "Lr", "lawrencium", 266),
    (104, "Rf", "rutherfordium", 267), (105, "Db", "dubnium", 268), (106, "Sg", "seaborgium", 269),
    (107, "Bh", "bohrium", 270), (108, "Hs", "hassium", 269), (109, "Mt", "meitnerium", 278),
    (110, "Ds", "darmstadtium", 281), (111, "Rg", "roentgenium", 282), (112, "Cn", "copernicium", 285),
    (113, "Nh", "nihonium", 286), (114, "Fl", "flerovium", 289), (115, "Mc", "moscovium", 290),
    (116, "Lv", "livermorium", 293), (117, "Ts", "tennessine", 294), (118, "Og", "oganesson", 294),
)
# Elements with a standard atomic weight although radioactive (Th, Pa, U have characteristic terrestrial compositions)
_NO_STANDARD_WEIGHT = {43, 61} | set(range(84, 90)) | set(range(93, 119))
_PERIOD_STARTS = (1, 3, 11, 19, 37, 55, 87, 119)
WEIGHTS_SOURCE = "IUPAC CIAAW conventional standard atomic weights (2021)"


@dataclass(frozen=True)
class Element:
    z: int
    symbol: str
    name: str
    weight: float
    radioactive: bool                         # no standard atomic weight: `weight` is a mass number

    @property
    def period(self) -> int:
        return next(index for index, start in enumerate(_PERIOD_STARTS[1:], 1) if self.z < start)

    @property
    def series(self) -> str:
        if 57 <= self.z <= 71:
            return "lanthanide"
        if 89 <= self.z <= 103:
            return "actinide"
        return ""

    @property
    def group(self) -> int | None:
        """IUPAC group 1-18 (None for the lanthanides and actinides)."""
        if self.series:
            return None
        period, position = self.period, self.z - _PERIOD_STARTS[self.period - 1] + 1
        if period == 1:
            return 1 if self.z == 1 else 18
        if period in (2, 3):
            return position if position <= 2 else position + 10
        if period in (4, 5):
            return position
        return position if position <= 2 else position - 14

    @property
    def block(self) -> str:
        if self.series:
            return "f"
        if self.z == 2:
            return "s"
        group = self.group or 0
        return "s" if group <= 2 else "d" if group <= 12 else "p"

    def to_dict(self) -> dict:
        return {"Z": self.z, "symbol": self.symbol, "name": self.name,
                "atomic_weight": f"[{self.weight:g}]" if self.radioactive else self.weight,
                "standard_weight": not self.radioactive, "group": self.group, "period": self.period,
                "block": self.block, "series": self.series or None}


ELEMENTS: dict[str, Element] = {
    symbol: Element(z, symbol, name, float(weight), z in _NO_STANDARD_WEIGHT) for z, symbol, name, weight in _TABLE}
BY_Z: dict[int, Element] = {element.z: element for element in ELEMENTS.values()}
BY_NAME: dict[str, Element] = {element.name: element for element in ELEMENTS.values()}
BY_NAME.update({"aluminum": ELEMENTS["Al"], "cesium": ELEMENTS["Cs"], "sulphur": ELEMENTS["S"]})

# Isotopes for mass spectrometry: symbol -> ((mass number, exact mass u, abundance atom fraction), ...), most abundant
# first. Deuterium "D" is accepted in formulas as 2H.
ISOTOPES: dict[str, tuple[tuple[int, float, float], ...]] = {
    "H": ((1, 1.00782503207, 0.999885), (2, 2.0141017778, 0.000115)),
    "C": ((12, 12.0, 0.9893), (13, 13.0033548378, 0.0107)),
    "N": ((14, 14.0030740048, 0.99636), (15, 15.0001088982, 0.00364)),
    "O": ((16, 15.99491461956, 0.99757), (17, 16.99913170, 0.00038), (18, 17.9991610, 0.00205)),
    "F": ((19, 18.99840322, 1.0),),
    "Na": ((23, 22.9897692809, 1.0),),
    "Si": ((28, 27.9769265325, 0.92223), (29, 28.976494700, 0.04685), (30, 29.97377017, 0.03092)),
    "P": ((31, 30.97376163, 1.0),),
    "S": ((32, 31.97207100, 0.9499), (33, 32.97145876, 0.0075), (34, 33.96786690, 0.0425),
          (36, 35.96708076, 0.0001)),
    "Cl": ((35, 34.96885268, 0.7576), (37, 36.96590259, 0.2424)),
    "K": ((39, 38.96370668, 0.932581), (41, 40.96182576, 0.067302), (40, 39.96399848, 0.000117)),
    "Br": ((79, 78.9183371, 0.5069), (81, 80.9162906, 0.4931)),
    "I": ((127, 126.904473, 1.0),),
}
ELECTRON_MASS = 0.000548579909065          # u (CODATA 2018)
ISOTOPES_SOURCE = "AME / IUPAC isotopic compositions (exact masses and representative abundances)"


def element(key: str | int) -> Element:
    """By symbol (case as written: "Co" vs "CO"), atomic number or English name; KeyError when unknown."""
    if isinstance(key, int) or str(key).isdigit():
        return BY_Z[int(key)]
    text = str(key).strip()
    if text in ELEMENTS:
        return ELEMENTS[text]
    if text.capitalize() in ELEMENTS:
        return ELEMENTS[text.capitalize()]
    return BY_NAME[text.lower()]
