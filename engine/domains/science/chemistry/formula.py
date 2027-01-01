"""
Chemical formulas and equations, computed exactly.

Formulas: element symbols with counts, groups in ( ) [ ] { } with multipliers, hydrates and adducts joined by "·",
"*" or "." ("CuSO4·5H2O", "CaCl2.2H2O"), deuterium as "D". Charges: "^2-", " 2-", "-2", "+", "[3+]", or the usual
"SO42-" / "Fe3+" (the last digit before the sign is the charge when more digits precede it, or when the species is
one element: "Fe3+" is iron(III), "NH4+" is ammonium, "N3-" is read as nitride). The interpretation is always
returned ("parsed"), so a different reading is visible at once.

Equations: species separated by " + " (spaces around the plus: "Fe+3" is a charge), sides by "->", "→", "=", "⇌" or
"<=>", the electron as "e-" or "e". Balancing finds the exact rational null space of the element (and charge)
matrix; one dimension = one balance, scaled to the smallest integers and CHECKED by recounting every element and
the charge on both sides; more dimensions = independent reactions mixed together (reported, never guessed).

Oxidation states follow the textbook rules (F -1; group 1 +1; group 2 +2; H +1, -1 with metals only; O -2; Cl / Br / I
-1 without O or F) and solve the one element left by the charge balance; when the rules contradict the charge (H2O2,
KO2) the lowest-priority rule is dropped and the result is flagged. Several unknown elements: not determined
(they need the structure). The value can be fractional (an average, e.g. Fe in Fe3O4).

Mass spectrometry: monoisotopic mass (most abundant isotope of each element), ion m/z for the common adducts (the
electron mass included), isotope patterns by exact convolution (checked: the mean mass of the pattern equals the mean
isotopic mass computed directly), formulas from an accurate mass within a ppm window (CHNOPS + halogens, integer
RDBE >= 0 for a neutral closed-shell molecule).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from fractions import Fraction

from engine.domains.science.chemistry.elements import ELECTRON_MASS, ELEMENTS, ISOTOPES, WEIGHTS_SOURCE

DEUTERIUM_WEIGHT = 2.01410177812
NONMETALS = {"H", "He", "B", "C", "N", "O", "F", "Ne", "Si", "P", "S", "Cl", "Ar", "Ge", "As", "Se", "Br", "Kr",
             "Sb", "Te", "I", "Xe", "At", "Rn"}


class FormulaError(ValueError):
    """A formula or an equation that cannot be read or computed (the message says why)."""


@dataclass
class Formula:
    text: str
    counts: dict[str, int]                    # element -> atoms (D kept separate from H)
    charge: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def hill(self) -> str:
        """Hill notation (C first, then H, then alphabetical; without carbon all alphabetical) with the charge."""
        counts = dict(self.counts)
        order = (["C", "H"] if "C" in counts else []) + sorted(k for k in counts if not ("C" in counts and k in "CH"))
        text = "".join(f"{k}{counts[k] if counts[k] != 1 else ''}" for k in order if k in counts)
        if self.charge:
            text += f"^{abs(self.charge) if abs(self.charge) != 1 else ''}{'+' if self.charge > 0 else '-'}"
        return text


_CHARGE_PATTERNS = (
    re.compile(r"\s*\^\{?\(?(\d*)([+-])\)?\}?\s*$"),          # ^2-  ^{2+}  ^+
    re.compile(r"\s*\[(\d*)([+-])\]\s*$"),                    # [3+]
    re.compile(r"\s+(\d*)([+-])\s*$"),                        # " 2-"
    re.compile(r"([+-])(\d+)\s*$"),                           # -2  +3 (sign first)
    re.compile(r"([+-]+)\s*$"),                               # +  --  +++
)


def _split_charge(text: str) -> tuple[str, int, str]:
    """(formula body, charge, how the charge was read)."""
    for index, pattern in enumerate(_CHARGE_PATTERNS):
        match = pattern.search(text)
        if not match:
            continue
        body = text[:match.start()]
        if index == 3:
            sign, digits = match.group(1), match.group(2)
            return body, int(digits) * (1 if sign == "+" else -1), "sign then number"
        if index == 4:
            signs = match.group(1)
            if len(set(signs)) > 1:
                raise FormulaError(f"unclear charge {signs!r} in {text!r}")
            body_digits = re.search(r"(\d+)$", body)
            magnitude = len(signs)
            if magnitude == 1 and body_digits:
                digits = body_digits.group(1)
                stem = body[:body_digits.start()]
                single_element = re.fullmatch(r"[A-Z][a-z]?", stem) is not None
                if len(digits) >= 2 or single_element:
                    # "SO42-" = SO4 + 2-, "Fe3+" = Fe + 3+ (one element), "NH4+" stays NH4 + 1+
                    return body[:-1], int(digits[-1]) * (1 if signs == "+" else -1), "last digit read as the charge"
            return body, magnitude * (1 if signs[0] == "+" else -1), "signs"
        digits, sign = match.group(1), match.group(2)
        return body, (int(digits) if digits else 1) * (1 if sign == "+" else -1), "explicit"
    return text, 0, ""


_TOKEN = re.compile(r"([A-Z][a-z]?|D)(\d*)|([(\[{])|([)\]}])(\d*)")


def _parse_part(text: str, original: str) -> dict[str, int]:
    stack: list[dict[str, int]] = [{}]
    position = 0
    for match in _TOKEN.finditer(text):
        if match.start() != position:
            raise FormulaError(f"cannot read {text[position:match.start()]!r} in {original!r}")
        position = match.end()
        if match.group(1):
            symbol = match.group(1)
            if symbol not in ELEMENTS and symbol != "D":
                raise FormulaError(f"unknown element {symbol!r} in {original!r} (symbols are case-sensitive: Co is "
                                   "cobalt, CO carbon monoxide)")
            stack[-1][symbol] = stack[-1].get(symbol, 0) + int(match.group(2) or 1)
        elif match.group(3):
            stack.append({})
        else:
            if len(stack) == 1:
                raise FormulaError(f"unbalanced brackets in {original!r}")
            group = stack.pop()
            times = int(match.group(5) or 1)
            for symbol, count in group.items():
                stack[-1][symbol] = stack[-1].get(symbol, 0) + count * times
    if position != len(text):
        raise FormulaError(f"cannot read {text[position:]!r} in {original!r}")
    if len(stack) != 1:
        raise FormulaError(f"unbalanced brackets in {original!r}")
    return stack[0]


def parse(text: str) -> Formula:
    """A formula with its counts and charge; FormulaError when it cannot be read."""
    original = str(text or "").strip()
    if not original:
        raise FormulaError("empty formula")
    body, charge, how = _split_charge(original)
    notes = [f"charge {charge:+d} ({how})"] if charge else []
    counts: dict[str, int] = {}
    for part in re.split(r"\s*[·•*]\s*|\.(?=\d*[A-Z(\[])", body.strip()):
        if not part:
            continue
        lead = re.match(r"^(\d+)(?=[A-Z(\[{])", part)
        times = int(lead.group(1)) if lead else 1
        for symbol, count in _parse_part(part[lead.end():] if lead else part, original).items():
            counts[symbol] = counts.get(symbol, 0) + count * times
    if not counts:
        raise FormulaError(f"no element in {original!r}")
    return Formula(original, counts, charge, notes)


def weight_of(symbol: str) -> float:
    return DEUTERIUM_WEIGHT if symbol == "D" else ELEMENTS[symbol].weight


def molar_mass(text: str) -> dict:
    """Molar mass (g/mol) with the mass composition; checked: the mass fractions add up to 100 %."""
    formula = parse(text)
    contributions = {symbol: count * weight_of(symbol) for symbol, count in formula.counts.items()}
    total = sum(contributions.values())
    composition = [{"element": symbol, "atoms": formula.counts[symbol], "atomic_weight": weight_of(symbol),
                    "mass_g_per_mol": round(value, 6), "mass_percent": round(100 * value / total, 4)}
                   for symbol, value in contributions.items()]
    radioactive = [s for s in formula.counts if s != "D" and ELEMENTS[s].radioactive]
    notes = list(formula.notes)
    if radioactive:
        notes.append("no standard atomic weight for " + ", ".join(radioactive) + ": the mass number of the "
                     "longest-lived isotope was used")
    if "D" in formula.counts:
        notes.append("D counted as deuterium (2H, 2.01410 u)")
    percent_sum = sum(100 * value / total for value in contributions.values())
    return {"formula": formula.text, "hill": formula.hill, "charge": formula.charge,
            "molar_mass_g_per_mol": round(total, 6), "composition": composition, "notes": notes,
            "source": WEIGHTS_SOURCE,
            "check": {"mass_percent_sum": round(percent_sum, 9), "agrees": abs(percent_sum - 100) < 1e-9}}


# --------------------------------------------------------------------------- #
# Equations
# --------------------------------------------------------------------------- #

_ARROW = re.compile(r"\s*(?:<=>|<->|⇌|⇄|->|→|=>|=)\s*")
_ELECTRON = {"e", "e-", "e^-", "e⁻"}


def _species(side: str) -> list[tuple[int | None, str]]:
    items = []
    for raw in re.split(r"\s+\+\s+", side.strip()):
        raw = raw.strip()
        if not raw:
            continue
        lead = re.match(r"^(\d+)\s*(?=[A-Za-z(\[])", raw)
        coefficient = int(lead.group(1)) if lead else None
        items.append((coefficient, raw[lead.end():] if lead else raw))
    return items


def _states(text: str) -> str:
    """Strips state labels: (s) (l) (g) (aq)."""
    return re.sub(r"\s*\((s|l|g|aq|cr|sol)\)\s*$", "", text, flags=re.IGNORECASE)


def _null_space(matrix: list[list[Fraction]]) -> list[list[Fraction]]:
    """Basis of the exact rational null space (Gauss-Jordan)."""
    rows = [row[:] for row in matrix]
    columns = len(rows[0]) if rows else 0
    pivots = []
    rank = 0
    for column in range(columns):
        pivot = next((r for r in range(rank, len(rows)) if rows[r][column] != 0), None)
        if pivot is None:
            continue
        rows[rank], rows[pivot] = rows[pivot], rows[rank]
        lead = rows[rank][column]
        rows[rank] = [value / lead for value in rows[rank]]
        for r in range(len(rows)):
            if r != rank and rows[r][column] != 0:
                factor = rows[r][column]
                rows[r] = [a - factor * b for a, b in zip(rows[r], rows[rank])]
        pivots.append(column)
        rank += 1
        if rank == len(rows):
            break
    free = [c for c in range(columns) if c not in pivots]
    basis = []
    for free_column in free:
        vector = [Fraction(0)] * columns
        vector[free_column] = Fraction(1)
        for r, column in enumerate(pivots):
            vector[column] = -rows[r][free_column]
        basis.append(vector)
    return basis


def _integers(vector: list[Fraction]) -> list[int]:
    denominator = 1
    for value in vector:
        denominator = denominator * value.denominator // math.gcd(denominator, value.denominator)
    integers = [int(value * denominator) for value in vector]
    divisor = 0
    for value in integers:
        divisor = math.gcd(divisor, abs(value))
    return [value // (divisor or 1) for value in integers]


def _side_text(coefficients: list[int], names: list[str]) -> str:
    return " + ".join(f"{c if c != 1 else ''}{n}" for c, n in zip(coefficients, names))


def balance(equation: str) -> dict:
    """The balanced equation (smallest integers), checked by recounting atoms and charge on both sides."""
    sides = _ARROW.split(str(equation or "").strip())
    if len(sides) != 2:
        raise FormulaError("write the equation with one arrow: reactants -> products")
    left, right = _species(sides[0]), _species(sides[1])
    if not left or not right:
        raise FormulaError("reactants and products are both needed")
    names = [name for _, name in left + right]
    signs = [1] * len(left) + [-1] * len(right)
    parsed = []
    for name in names:
        clean = _states(name)
        parsed.append(Formula(clean, {}, -1) if clean in _ELECTRON else parse(clean))
    notes = []
    if any(c is not None for c, _ in left + right):
        notes.append("the coefficients written in the equation were ignored and recomputed")
    elements = sorted({symbol for f in parsed for symbol in f.counts})
    matrix = [[Fraction(sign * f.counts.get(symbol, 0)) for f, sign in zip(parsed, signs)] for symbol in elements]
    if any(f.charge for f in parsed):
        matrix.append([Fraction(sign * f.charge) for f, sign in zip(parsed, signs)])
    basis = _null_space(matrix)
    if not basis:
        raise FormulaError("this equation cannot be balanced: check the formulas (an element or the charge appears "
                           "on one side only)")
    if len(basis) > 1:
        raise FormulaError(f"{len(basis)} independent balances exist (the equation mixes independent reactions or "
                           "lacks a constraint): give the ratio of two species or split it into reactions")
    coefficients = _integers(basis[0])
    if all(c <= 0 for c in coefficients):
        coefficients = [-c for c in coefficients]
    if any(c <= 0 for c in coefficients):
        raise FormulaError("no balance with all coefficients positive: a species is on the wrong side or not "
                           "involved")
    # check: recount every element and the charge on both sides
    count = len(left)
    recount = {}
    for symbol in elements:
        a = sum(c * f.counts.get(symbol, 0) for c, f in zip(coefficients[:count], parsed[:count]))
        b = sum(c * f.counts.get(symbol, 0) for c, f in zip(coefficients[count:], parsed[count:]))
        recount[symbol] = [a, b]
    charges = [sum(c * f.charge for c, f in zip(coefficients[:count], parsed[:count])),
               sum(c * f.charge for c, f in zip(coefficients[count:], parsed[count:]))]
    agrees = all(a == b for a, b in recount.values()) and charges[0] == charges[1]
    names_clean = [_states(n) if _states(n) not in _ELECTRON else "e-" for n in names]
    text = f"{_side_text(coefficients[:count], names_clean[:count])} -> " \
           f"{_side_text(coefficients[count:], names_clean[count:])}"
    return {"balanced": text, "coefficients": dict(zip(names_clean, coefficients)),
            "reactants": names_clean[:count], "products": names_clean[count:], "notes": notes,
            "check": {"atoms_left_right": recount, "charge_left_right": charges, "agrees": agrees}}


# --------------------------------------------------------------------------- #
# Oxidation states
# --------------------------------------------------------------------------- #

def _rules(formula: Formula) -> list[tuple[str, int, str]]:
    """(element, state, rule) of the textbook rules, highest priority first."""
    symbols = set(formula.counts)
    rules = []
    if "F" in symbols:
        rules.append(("F", -1, "fluorine is always -1"))
    for symbol in symbols:
        element = ELEMENTS.get(symbol)
        if element and element.group == 1 and symbol != "H":
            rules.append((symbol, 1, "group 1 metals are +1"))
        elif element and element.group == 2:
            rules.append((symbol, 2, "group 2 metals are +2"))
    if "H" in symbols:
        others = symbols - {"H"}
        if others and all(s not in NONMETALS for s in others):
            rules.append(("H", -1, "hydrogen is -1 in metal hydrides"))
        else:
            rules.append(("H", 1, "hydrogen is +1 with non-metals"))
    if "O" in symbols and "F" not in symbols:
        rules.append(("O", -2, "oxygen is -2 (not in peroxides / superoxides)"))
    if not symbols & {"O", "F"}:
        for symbol in ("Cl", "Br", "I"):
            if symbol in symbols and len(symbols) > 1:
                rules.append((symbol, -1, "halogens are -1 without oxygen or fluorine"))
    return rules


def oxidation_states(text: str) -> dict:
    formula = parse(text)
    if len(formula.counts) == 1:
        symbol, count = next(iter(formula.counts.items()))
        value = Fraction(formula.charge, count)
        return {"formula": formula.text, "states": {symbol: str(value)}, "rules": ["an element alone: charge / atoms"],
                "notes": [], "check": {"sum": str(value * count), "charge": formula.charge, "agrees": True}}
    rules = _rules(formula)
    notes = []
    for dropped in range(len(rules) + 1):
        used = rules[:len(rules) - dropped] if dropped else rules
        known = {symbol: Fraction(state) for symbol, state, _ in used}
        unknown = [s for s in formula.counts if s not in known]
        rest = Fraction(formula.charge) - sum(known[s] * formula.counts[s] for s in known)
        if len(unknown) == 1:
            known[unknown[0]] = rest / formula.counts[unknown[0]]
        elif unknown:
            break
        elif rest != 0:
            continue
        if dropped:
            notes.append("rule dropped because it contradicts the charge: " +
                         "; ".join(rule for _, _, rule in rules[len(rules) - dropped:]))
        total = sum(known[s] * formula.counts[s] for s in formula.counts)
        fractional = [s for s, v in known.items() if v.denominator != 1]
        if fractional:
            notes.append("fractional value = the AVERAGE of atoms in different states (" + ", ".join(fractional) + ")")
        return {"formula": formula.text, "states": {s: str(known[s]) for s in formula.counts},
                "rules": [rule for _, _, rule in used], "notes": notes,
                "check": {"sum": str(total), "charge": formula.charge, "agrees": total == formula.charge}}
    raise FormulaError("oxidation states not determined by the rules: several elements are free (they need the "
                       "structure); give the state of one of them")


# --------------------------------------------------------------------------- #
# Stoichiometry
# --------------------------------------------------------------------------- #

def limiting_reagent(equation: str, amounts: dict, actual_yield: dict | None = None) -> dict:
    """
    amounts: {"species": {"g": 10} | {"mol": 0.2} | number of grams}. Moles / coefficient decide the limiting
    reagent; theoretical yields of every product, what is left of the others, percent yield when an actual mass of a
    product is given ({"species": grams}).
    """
    balanced = balance(equation)
    coefficients = balanced["coefficients"]
    moles = {}
    for name, value in (amounts or {}).items():
        if name not in balanced["reactants"]:
            raise FormulaError(f"{name!r} is not a reactant of {balanced['balanced']}")
        if isinstance(value, dict):
            if "mol" in value:
                moles[name] = float(value["mol"])
            elif "g" in value:
                moles[name] = float(value["g"]) / molar_mass(name)["molar_mass_g_per_mol"]
            else:
                raise FormulaError(f"amount of {name}: give g or mol")
        else:
            moles[name] = float(value) / molar_mass(name)["molar_mass_g_per_mol"]
    if not moles:
        raise FormulaError("give the amount of at least one reactant")
    extent = {name: moles[name] / coefficients[name] for name in moles}
    limiting = min(extent, key=extent.get)
    xi = extent[limiting]
    products = {}
    for name in balanced["products"]:
        if name == "e-":
            continue
        mass = molar_mass(name)["molar_mass_g_per_mol"]
        products[name] = {"mol": xi * coefficients[name], "g": xi * coefficients[name] * mass}
    leftover = {name: {"mol": moles[name] - xi * coefficients[name],
                       "g": (moles[name] - xi * coefficients[name]) * molar_mass(name)["molar_mass_g_per_mol"]}
                for name in moles if name != limiting}
    result = {"balanced": balanced["balanced"], "moles_given": moles, "limiting_reagent": limiting,
              "reaction_extent_mol": xi, "theoretical_yield": products, "excess_left": leftover}
    if actual_yield:
        result["percent_yield"] = {name: 100.0 * float(grams) / products[name]["g"]
                                   for name, grams in actual_yield.items() if name in products}
    # check: the mass of reactants consumed equals the mass of products formed (conservation of mass)
    consumed = sum(xi * coefficients[n] * molar_mass(n)["molar_mass_g_per_mol"] for n in balanced["reactants"]
                   if n != "e-")
    formed = sum(p["g"] for p in products.values())
    result["check"] = {"mass_consumed_g": consumed, "mass_formed_g": formed,
                       "agrees": abs(consumed - formed) <= 1e-6 * max(consumed, 1e-12) + 1e-9}
    return result


# --------------------------------------------------------------------------- #
# Mass spectrometry
# --------------------------------------------------------------------------- #

# adduct -> (formula added, formula removed, charge)
ADDUCTS = {
    "M": ("", "", 0), "M+": ("", "", 1), "M-": ("", "", -1),
    "M+H": ("H", "", 1), "M+Na": ("Na", "", 1), "M+K": ("K", "", 1), "M+NH4": ("NH4", "", 1),
    "M+2H": ("H2", "", 2), "M+3H": ("H3", "", 3), "M+H-H2O": ("H", "H2O", 1),
    "M-H": ("", "H", -1), "M+Cl": ("Cl", "", -1), "M+HCOO": ("HCOO", "", -1), "M+CH3COO": ("CH3COO", "", -1),
    "M-2H": ("", "H2", -2),
}


def _monoisotopic(counts: dict[str, int]) -> float:
    total = 0.0
    for symbol, count in counts.items():
        if symbol == "D":
            total += count * ISOTOPES["H"][1][1]
            continue
        if symbol not in ISOTOPES:
            raise FormulaError(f"no isotope data for {symbol} (exact masses cover H C N O F Na Si P S Cl K Br I)")
        total += count * ISOTOPES[symbol][0][1]
    return total


def _adduct(name: str) -> tuple[dict[str, int], dict[str, int], int]:
    key = re.sub(r"[\[\]\s]", "", str(name or "M")).rstrip("+-") or "M"
    raw = re.sub(r"[\[\]\s]", "", str(name or "M"))
    if raw in ADDUCTS:
        key = raw
    if key not in ADDUCTS:
        raise FormulaError(f"unknown adduct {name!r}: one of {', '.join(ADDUCTS)}")
    added, removed, charge = ADDUCTS[key]
    return (parse(added).counts if added else {}), (parse(removed).counts if removed else {}), charge


def exact_mass(text: str, adduct: str = "M") -> dict:
    formula = parse(text)
    neutral = _monoisotopic(formula.counts)
    added, removed, charge = _adduct(adduct)
    counts = dict(formula.counts)
    for symbol, count in added.items():
        counts[symbol] = counts.get(symbol, 0) + count
    for symbol, count in removed.items():
        counts[symbol] = counts.get(symbol, 0) - count
        if counts[symbol] < 0:
            raise FormulaError(f"{adduct}: the formula has not enough {symbol}")
    charge = charge or formula.charge
    ion_mass = _monoisotopic({k: v for k, v in counts.items() if v}) - charge * ELECTRON_MASS
    result = {"formula": formula.hill, "monoisotopic_mass_u": round(neutral, 6), "adduct": adduct,
              "notes": ["monoisotopic = the most abundant isotope of each element; the electron mass is included in "
                        "ion m/z"]}
    if charge:
        result["ion_formula"] = Formula("", {k: v for k, v in counts.items() if v}, charge).hill
        result["mz"] = round(ion_mass / abs(charge), 6)
    return result


def isotope_pattern(text: str, threshold_percent: float = 0.1, adduct: str = "M") -> dict:
    """Isotope peaks by exact convolution (nominal-mass bins, intensity-weighted exact masses), normalised to 100."""
    formula = parse(text)
    added, removed, charge = _adduct(adduct)
    counts = dict(formula.counts)
    for symbol, count in added.items():
        counts[symbol] = counts.get(symbol, 0) + count
    for symbol, count in removed.items():
        counts[symbol] = counts.get(symbol, 0) - count
    if "D" in counts:
        raise FormulaError("isotope patterns of labelled (D) formulas are not computed")
    charge = charge or formula.charge
    distribution = {0: (1.0, 0.0)}                     # nominal offset -> (probability, probability x mass)
    prune = 1e-12
    for symbol, count in counts.items():
        if count <= 0:
            continue
        if symbol not in ISOTOPES:
            raise FormulaError(f"no isotope data for {symbol}")
        isotopes = ISOTOPES[symbol]
        base = isotopes[0][0]
        for _ in range(count):
            new: dict[int, list[float]] = {}
            for offset, (p, pm) in distribution.items():
                mean = pm / p if p else 0.0
                for number, mass, abundance in isotopes:
                    q = p * abundance
                    if q < prune:
                        continue
                    key = offset + number - base
                    entry = new.setdefault(key, [0.0, 0.0])
                    entry[0] += q
                    entry[1] += q * (mean + mass)
            distribution = {k: (v[0], v[1]) for k, v in new.items()}
    top = max(p for p, _ in distribution.values())
    divisor = abs(charge) or 1
    peaks = [{"offset": k, "mass": round((pm / p - charge * ELECTRON_MASS) / divisor, 5),
              "relative_percent": round(100 * p / top, 3), "probability": p}
             for k, (p, pm) in sorted(distribution.items()) if 100 * p / top >= threshold_percent]
    total_p = sum(p for p, _ in distribution.values())
    mean_pattern = sum(pm for _, pm in distribution.values()) / total_p
    mean_direct = sum(count * sum(m * a for _, m, a in ISOTOPES[s]) / sum(a for _, _, a in ISOTOPES[s])
                      for s, count in counts.items() if count > 0)
    return {"formula": Formula("", {k: v for k, v in counts.items() if v}, charge).hill, "adduct": adduct,
            "peaks": [{k: v for k, v in peak.items() if k != "probability"} for peak in peaks],
            "notes": ["peaks within the same nominal mass are merged (their intensity-weighted exact mass)",
                      "abundances are representative natural values: real samples vary slightly"],
            "check": {"mean_mass_of_pattern": round(mean_pattern, 6), "mean_mass_direct": round(mean_direct, 6),
                      "probability_kept": round(total_p, 9),
                      "agrees": abs(mean_pattern - mean_direct) < 1e-3 and total_p > 0.999}}


def formulas_from_mass(mass: float, ppm: float = 5.0, adduct: str = "M", ranges: dict | None = None,
                       limit: int = 15) -> dict:
    """
    Candidate neutral formulas whose monoisotopic mass (or ion m/z with the adduct) is within `ppm` of `mass`, with
    integer RDBE >= 0 (closed-shell neutral molecules: this also enforces the nitrogen rule). Ranges: element ->
    [min, max] (default C 0-60, H 0-120, N 0-6, O 0-15, S 0-2, P 0-1; halogens only when asked).
    """
    default = {"C": (0, 60), "H": (0, 120), "N": (0, 6), "O": (0, 15), "S": (0, 2), "P": (0, 1)}
    limits = dict(default)
    for symbol, span in (ranges or {}).items():
        if symbol not in ISOTOPES:
            raise FormulaError(f"no isotope data for {symbol}")
        low, high = (span if isinstance(span, (list, tuple)) else (0, span))
        limits[symbol] = (int(low), int(high))
    added, removed, charge = _adduct(adduct)
    shift = _monoisotopic(added) - _monoisotopic(removed) - charge * ELECTRON_MASS
    target = float(mass) * (abs(charge) or 1) - shift
    tolerance = target * ppm * 1e-6
    heavy = [s for s in limits if s != "H"]
    h_mass = ISOTOPES["H"][0][1]
    masses = {s: ISOTOPES[s][0][1] for s in limits}
    found = []

    def walk(index: int, counts: dict[str, int], partial: float) -> None:
        if len(found) > 20000:
            return
        if index == len(heavy):
            rest = target - partial
            h = round(rest / h_mass)
            low, high = limits.get("H", (0, 0))
            if not low <= h <= high:
                return
            total = partial + h * h_mass
            if abs(total - target) > tolerance:
                return
            c = counts.get("C", 0) + counts.get("Si", 0)
            n = counts.get("N", 0) + counts.get("P", 0)
            x = sum(counts.get(s, 0) for s in ("F", "Cl", "Br", "I")) + counts.get("Na", 0) + counts.get("K", 0)
            rdbe2 = 2 * c + 2 + n - h - x
            if rdbe2 < 0 or rdbe2 % 2:
                return
            full = {**{k: v for k, v in counts.items() if v}, **({"H": h} if h else {})}
            if not full:
                return
            found.append((abs(total - target) / target * 1e6, total, full, rdbe2 // 2))
            return
        symbol = heavy[index]
        low, high = limits[symbol]
        for count in range(low, high + 1):
            value = partial + count * masses[symbol]
            if value > target + tolerance:
                break
            counts[symbol] = count
            walk(index + 1, counts, value)
        counts.pop(symbol, None)

    walk(0, {}, 0.0)
    found.sort(key=lambda item: item[0])
    candidates = [{"formula": Formula("", counts, 0).hill, "neutral_mass": round(total, 6),
                   "error_ppm": round((total - target) / target * 1e6, 3), "rdbe": rdbe}
                  for _, total, counts, rdbe in found[:limit]]
    return {"measured": mass, "adduct": adduct, "neutral_mass_target": round(target, 6), "ppm_window": ppm,
            "ranges": {k: list(v) for k, v in limits.items()}, "candidates": candidates,
            "count": len(found), "notes": ["candidates only: confirm with the isotope pattern, fragments and "
                                           "chemistry; several formulas fit a mass within a few ppm"]}
