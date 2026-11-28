"""
Units and dimensional analysis of the Physics agent, in CarlEgid's own process (no library needed): a unit is a
factor to SI and a vector of exponents over the seven SI base dimensions (length, mass, time, current, temperature,
amount, luminous intensity).

  parse_unit       "kg m s^-2", "km/h", "µF", "N·m", "m s-1", "J/(mol K)", "kWh", "Mpc" -> Unit(factor, dims)
  convert          value from one unit to another (dimensions must agree; °C / °F / K / °R handled as affine scales
                   when they stand alone)
  dimensions       the SI dimensions of a unit and the named SI unit it equals, if any
  check_expression the dimensions of an algebraic expression of quantities with units ("h*c/lam" with lam in nm):
                   adding quantities of different dimensions, or a non-dimensionless argument of exp / log / sin...,
                   is reported as an error; the result is compared with the expected unit when one is given.

Pint (in the agent's Python) is the independent check of conversions when it is installed (the helper's units_check).
"""

from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass

BASE = ("m", "kg", "s", "A", "K", "mol", "cd")
ZERO = (0, 0, 0, 0, 0, 0, 0)


def _d(m=0, kg=0, s=0, A=0, K=0, mol=0, cd=0) -> tuple:
    return (m, kg, s, A, K, mol, cd)


class UnitError(ValueError):
    """A unit or an expression that cannot be read, or dimensions that do not agree."""


@dataclass(frozen=True)
class Unit:
    factor: float                 # value in SI = value in this unit * factor
    dims: tuple                   # exponents over BASE

    def __mul__(self, other: "Unit") -> "Unit":
        return Unit(self.factor * other.factor, tuple(a + b for a, b in zip(self.dims, other.dims)))

    def __truediv__(self, other: "Unit") -> "Unit":
        return Unit(self.factor / other.factor, tuple(a - b for a, b in zip(self.dims, other.dims)))

    def __pow__(self, exponent: float) -> "Unit":
        return Unit(self.factor ** exponent, tuple(_clean(a * exponent) for a in self.dims))


def _clean(x: float):
    return int(round(x)) if abs(x - round(x)) < 1e-9 else round(x, 6)


PREFIXES = {"Y": 1e24, "Z": 1e21, "E": 1e18, "P": 1e15, "T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3, "h": 1e2,
            "da": 1e1, "d": 1e-1, "c": 1e-2, "m": 1e-3, "µ": 1e-6, "μ": 1e-6, "u": 1e-6, "n": 1e-9, "p": 1e-12,
            "f": 1e-15, "a": 1e-18, "z": 1e-21, "y": 1e-24}

_J = _d(m=2, kg=1, s=-2)
_DAY = 86400.0
_YEAR = 365.25 * _DAY                                   # Julian year (IAU)
_AU = 149597870700.0                                    # IAU 2012, exact
_LY = 299792458.0 * _YEAR
_PC = _AU * 648000 / math.pi                            # IAU 2015 definition
_EV = 1.602176634e-19
_CAL = 4.184                                            # thermochemical calorie
_LB = 0.45359237

# symbol -> (factor to SI, dims, takes SI prefixes)
UNITS: dict[str, tuple[float, tuple, bool]] = {
    # base
    "m": (1.0, _d(m=1), True), "g": (1e-3, _d(kg=1), True), "s": (1.0, _d(s=1), True), "A": (1.0, _d(A=1), True),
    "K": (1.0, _d(K=1), True), "mol": (1.0, _d(mol=1), True), "cd": (1.0, _d(cd=1), True),
    # derived SI
    "Hz": (1.0, _d(s=-1), True), "N": (1.0, _d(m=1, kg=1, s=-2), True), "Pa": (1.0, _d(m=-1, kg=1, s=-2), True),
    "J": (1.0, _J, True), "W": (1.0, _d(m=2, kg=1, s=-3), True), "C": (1.0, _d(s=1, A=1), True),
    "V": (1.0, _d(m=2, kg=1, s=-3, A=-1), True), "F": (1.0, _d(m=-2, kg=-1, s=4, A=2), True),
    "ohm": (1.0, _d(m=2, kg=1, s=-3, A=-2), True), "Ω": (1.0, _d(m=2, kg=1, s=-3, A=-2), True),
    "S": (1.0, _d(m=-2, kg=-1, s=3, A=2), True), "Wb": (1.0, _d(m=2, kg=1, s=-2, A=-1), True),
    "T": (1.0, _d(kg=1, s=-2, A=-1), True), "H": (1.0, _d(m=2, kg=1, s=-2, A=-2), True),
    "lm": (1.0, _d(cd=1), True), "lx": (1.0, _d(m=-2, cd=1), True), "Bq": (1.0, _d(s=-1), True),
    "Gy": (1.0, _d(m=2, s=-2), True), "Sv": (1.0, _d(m=2, s=-2), True), "kat": (1.0, _d(s=-1, mol=1), True),
    "rad": (1.0, ZERO, True), "sr": (1.0, ZERO, False),
    # accepted with the SI and common non-SI units
    "L": (1e-3, _d(m=3), True), "l": (1e-3, _d(m=3), True), "eV": (_EV, _J, True), "Wh": (3600.0, _J, True),
    "min": (60.0, _d(s=1), False), "h": (3600.0, _d(s=1), False), "d": (_DAY, _d(s=1), False),
    "day": (_DAY, _d(s=1), False), "yr": (_YEAR, _d(s=1), True), "year": (_YEAR, _d(s=1), False),
    "a": (_YEAR, _d(s=1), False), "deg": (math.pi / 180, ZERO, False), "°": (math.pi / 180, ZERO, False),
    "arcmin": (math.pi / 10800, ZERO, False), "arcsec": (math.pi / 648000, ZERO, False),
    "mas": (math.pi / 648000e3, ZERO, False), "rev": (2 * math.pi, ZERO, False), "rpm": (2 * math.pi / 60, _d(s=-1), False),
    "t": (1e3, _d(kg=1), True), "u": (1.66053906892e-27, _d(kg=1), False), "Da": (1.66053906892e-27, _d(kg=1), True),
    "bar": (1e5, _d(m=-1, kg=1, s=-2), True), "atm": (101325.0, _d(m=-1, kg=1, s=-2), False),
    "Torr": (101325.0 / 760, _d(m=-1, kg=1, s=-2), True), "mmHg": (133.322387415, _d(m=-1, kg=1, s=-2), False),
    "psi": (6894.757293168361, _d(m=-1, kg=1, s=-2), False), "cal": (_CAL, _J, True), "Cal": (1e3 * _CAL, _J, False),
    "erg": (1e-7, _J, False), "dyn": (1e-5, _d(m=1, kg=1, s=-2), False), "G": (1e-4, _d(kg=1, s=-2, A=-1), False),
    "Gs": (1e-4, _d(kg=1, s=-2, A=-1), False), "Ci": (3.7e10, _d(s=-1), True), "b": (1e-28, _d(m=2), True),
    "barn": (1e-28, _d(m=2), True), "M": (1e3, _d(m=-3, mol=1), True), "Å": (1e-10, _d(m=1), False),
    "angstrom": (1e-10, _d(m=1), False), "au": (_AU, _d(m=1), False), "AU": (_AU, _d(m=1), False),
    "ly": (_LY, _d(m=1), True), "pc": (_PC, _d(m=1), True), "Jy": (1e-26, _d(kg=1, s=-2), True),
    "hp": (745.69987158227022, _d(m=2, kg=1, s=-3), False), "c0": (299792458.0, _d(m=1, s=-1), False),
    # imperial / US customary
    "in": (0.0254, _d(m=1), False), "inch": (0.0254, _d(m=1), False), "ft": (0.3048, _d(m=1), False),
    "yd": (0.9144, _d(m=1), False), "mi": (1609.344, _d(m=1), False), "nmi": (1852.0, _d(m=1), False),
    "lb": (_LB, _d(kg=1), False), "oz": (_LB / 16, _d(kg=1), False), "lbf": (_LB * 9.80665, _d(m=1, kg=1, s=-2), False),
    "mph": (0.44704, _d(m=1, s=-1), False), "kn": (1852.0 / 3600, _d(m=1, s=-1), False),
    "knot": (1852.0 / 3600, _d(m=1, s=-1), False), "gal": (3.785411784e-3, _d(m=3), False),
    "BTU": (1055.05585262, _J, False), "kgf": (9.80665, _d(m=1, kg=1, s=-2), False),
    # temperatures (affine: see convert; inside compound units they count as temperature differences)
    "°C": (1.0, _d(K=1), False), "degC": (1.0, _d(K=1), False), "°F": (5 / 9, _d(K=1), False),
    "degF": (5 / 9, _d(K=1), False), "°R": (5 / 9, _d(K=1), False),
}
TEMPERATURE_OFFSETS = {"K": (1.0, 0.0), "°C": (1.0, 273.15), "degC": (1.0, 273.15), "°F": (5 / 9, 459.67 * 5 / 9),
                       "degF": (5 / 9, 459.67 * 5 / 9), "°R": (5 / 9, 0.0)}
# named SI units recognised in results
NAMED = {_d(m=1, kg=1, s=-2): "N", _J: "J", _d(m=2, kg=1, s=-3): "W", _d(m=-1, kg=1, s=-2): "Pa",
         _d(s=1, A=1): "C", _d(m=2, kg=1, s=-3, A=-1): "V", _d(m=-2, kg=-1, s=4, A=2): "F",
         _d(m=2, kg=1, s=-3, A=-2): "ohm", _d(m=-2, kg=-1, s=3, A=2): "S", _d(m=2, kg=1, s=-2, A=-1): "Wb",
         _d(kg=1, s=-2, A=-1): "T", _d(m=2, kg=1, s=-2, A=-2): "H", _d(s=-1): "Hz (or Bq)", _d(m=1, s=-1): "m/s",
         _d(m=1, s=-2): "m/s^2", _d(m=1, kg=1, s=-1): "kg m/s (momentum)", _d(m=2, kg=1, s=-1): "J s (action)",
         ZERO: "dimensionless"}
QUANTITY = {_d(m=1): "length", _d(kg=1): "mass", _d(s=1): "time", _d(A=1): "electric current",
            _d(K=1): "temperature", _d(mol=1): "amount of substance", _d(cd=1): "luminous intensity",
            _d(m=1, s=-1): "velocity", _d(m=1, s=-2): "acceleration", _d(m=1, kg=1, s=-2): "force",
            _J: "energy / work / torque", _d(m=2, kg=1, s=-3): "power", _d(m=-1, kg=1, s=-2): "pressure / stress",
            _d(s=1, A=1): "electric charge", _d(m=2, kg=1, s=-3, A=-1): "voltage", _d(kg=1, s=-2, A=-1):
            "magnetic flux density", _d(s=-1): "frequency / activity", _d(m=1, kg=1, s=-1): "momentum",
            _d(m=2, kg=1, s=-1): "action / angular momentum", _d(m=3): "volume", _d(m=2): "area",
            _d(kg=1, m=-3): "density", ZERO: "dimensionless"}

_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+")
_TOKEN = re.compile(r"\s*(?:(?P<num>\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)|(?P<unit>°[CFR]|[A-Za-zµμΩÅ°]+)(?P<exp>-?\d+)?"
                    r"|(?P<op>\^|\*|/|\(|\)|-))")


def _symbol(name: str) -> Unit:
    entry = UNITS.get(name)
    if entry is not None:
        return Unit(entry[0], entry[1])
    for size in (2, 1):                                   # a prefix + a prefixable unit ("km", "µF", "daN")
        prefix, rest = name[:size], name[size:]
        if prefix in PREFIXES and rest in UNITS and UNITS[rest][2]:
            factor, dims, _ = UNITS[rest]
            return Unit(PREFIXES[prefix] * factor, dims)
    raise UnitError(f"unknown unit {name!r}")


def _prepare(text: str) -> str:
    text = str(text or "").strip().translate(_SUPERSCRIPTS)
    text = text.replace("**", "^").replace("·", "*").replace("⋅", "*").replace("×", "*")
    text = re.sub(r"\^([-+]?\d+)", lambda m: "^" + m.group(1).lstrip("+"), text)
    return re.sub(r"\^\(\s*(-?\d+(?:\.\d+)?)\s*(?:/\s*(\d+))?\s*\)",
                  lambda m: f"^{float(m.group(1)) / float(m.group(2) or 1)!r}", text)


def _tokens(text: str) -> list[tuple[str, str]]:
    tokens, position = [], 0
    while position < len(text):
        if text[position:].strip() == "":
            break
        found = _TOKEN.match(text, position)
        if not found or found.end() == position:
            raise UnitError(f"cannot read the unit at {text[position:position + 12]!r}")
        if found.group("num") is not None:
            tokens.append(("num", found.group("num")))
        elif found.group("unit") is not None:
            tokens.append(("unit", found.group("unit")))
            if found.group("exp"):
                tokens += [("op", "^"), ("num", found.group("exp"))]
        else:
            tokens.append(("op", found.group("op")))
        position = found.end()
    return tokens


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]):
        self.tokens, self.i = tokens, 0

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def take(self) -> tuple[str, str]:
        token = self.tokens[self.i]
        self.i += 1
        return token

    def expression(self) -> Unit:
        value = self.term()
        while True:
            token = self.peek()
            if token == ("op", "*"):
                self.take()
                value = value * self.term()
            elif token == ("op", "/"):
                self.take()
                value = value / self.term()
            elif token is not None and (token[0] in ("unit", "num") or token == ("op", "(")):
                value = value * self.term()                  # "kg m s^-2": a space multiplies
            else:
                return value

    def term(self) -> Unit:
        value = self.factor()
        if self.peek() == ("op", "^"):
            self.take()
            sign = -1.0 if self.peek() == ("op", "-") else 1.0
            if sign < 0:
                self.take()
            kind, text = self.take()
            if kind != "num":
                raise UnitError("an exponent must be a number")
            value = value ** (sign * float(text))
        return value

    def factor(self) -> Unit:
        token = self.peek()
        if token is None:
            raise UnitError("the unit ends too early")
        kind, text = self.take()
        if kind == "num":
            return Unit(float(text), ZERO)
        if kind == "unit":
            return _symbol(text)
        if text == "(":
            inner = self.expression()
            if self.peek() != ("op", ")"):
                raise UnitError("a parenthesis is not closed")
            self.take()
            return inner
        raise UnitError(f"unexpected {text!r}")


def parse_unit(text: str) -> Unit:
    """A unit expression -> Unit (factor to SI, dims). "" or "1" = dimensionless."""
    prepared = _prepare(text)
    if prepared in ("", "1", "-", "dimensionless"):
        return Unit(1.0, ZERO)
    parser = _Parser(_tokens(prepared))
    unit = parser.expression()
    if parser.peek() is not None:
        raise UnitError(f"cannot read the unit {text!r} after {parser.peek()[1]!r}")
    return unit


def dims_text(dims: tuple) -> str:
    parts = [f"{name}^{exp}" if exp != 1 else name for name, exp in zip(BASE, dims) if exp]
    return " ".join(parts) or "1"


def dimensions(unit: str) -> dict:
    parsed = parse_unit(unit)
    return {"unit": unit, "si_factor": parsed.factor, "si_base": dims_text(parsed.dims),
            "named_si_unit": NAMED.get(parsed.dims, ""), "quantity": QUANTITY.get(parsed.dims, "")}


def convert(value: float, from_unit: str, to_unit: str) -> dict:
    """value [from_unit] -> [to_unit]; temperatures alone are converted as affine scales (0 °C = 273.15 K)."""
    source, target = str(from_unit).strip(), str(to_unit).strip()
    value = float(value)
    if source in TEMPERATURE_OFFSETS and target in TEMPERATURE_OFFSETS:
        scale_a, offset_a = TEMPERATURE_OFFSETS[source]
        scale_b, offset_b = TEMPERATURE_OFFSETS[target]
        kelvin = value * scale_a + offset_a
        result = (kelvin - offset_b) / scale_b
        return {"value": value, "from": source, "to": target, "result": result,
                "note": "absolute temperatures (affine scales); for a temperature DIFFERENCE 1 °C = 1 K"}
    a, b = parse_unit(source), parse_unit(target)
    if a.dims != b.dims:
        raise UnitError(f"{source} ({dims_text(a.dims)}) and {target} ({dims_text(b.dims)}) have different "
                        "dimensions: not convertible")
    return {"value": value, "from": source, "to": target, "result": value * a.factor / b.factor,
            "factor": a.factor / b.factor, "si_base": dims_text(a.dims)}


# --------------------------------------------------------------------------- #
# Dimensions of an expression
# --------------------------------------------------------------------------- #

_DIMENSIONLESS_FUNCTIONS = {"exp", "log", "ln", "log10", "sin", "cos", "tan", "asin", "acos", "atan", "sinh",
                            "cosh", "tanh"}


_EXPONENT_OPERATIONS = {ast.Add: float.__add__, ast.Sub: float.__sub__, ast.Mult: float.__mul__,
                        ast.Div: float.__truediv__, ast.Pow: float.__pow__}


def _constant_exponent(node: ast.BinOp) -> float:
    """A constant exponent such as (1/2), computed in floats (a Python integer power could take minutes)."""
    operation = _EXPONENT_OPERATIONS.get(type(node.op))
    try:
        left, right = float(node.left.value), float(node.right.value)
        if operation is None:
            raise TypeError
        return float(operation(left, right))
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        raise UnitError(f"cannot use {ast.unparse(node)!r} as an exponent") from None


def _expression_dims(node: ast.AST, variables: dict[str, tuple], problems: list[str]) -> tuple:
    if isinstance(node, ast.Expression):
        return _expression_dims(node.body, variables, problems)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return ZERO
    if isinstance(node, ast.Name):
        if node.id in ("pi", "e"):
            return ZERO
        if node.id not in variables:
            raise UnitError(f"{node.id!r} has no unit: give it in variables (name -> unit) or use a constant key")
        return variables[node.id]
    if isinstance(node, ast.UnaryOp):
        return _expression_dims(node.operand, variables, problems)
    if isinstance(node, ast.BinOp):
        left = _expression_dims(node.left, variables, problems)
        if isinstance(node.op, ast.Pow):
            exponent = node.right
            if isinstance(exponent, ast.UnaryOp) and isinstance(exponent.operand, ast.Constant):
                power = -float(exponent.operand.value) if isinstance(exponent.op, ast.USub) else float(
                    exponent.operand.value)
            elif isinstance(exponent, ast.Constant):
                power = float(exponent.value)
            elif isinstance(exponent, ast.BinOp) and all(isinstance(n, ast.Constant) for n in (exponent.left,
                                                                                                exponent.right)):
                power = _constant_exponent(exponent)
            else:
                if _expression_dims(exponent, variables, problems) != ZERO:
                    problems.append(f"the exponent {ast.unparse(exponent)!r} must be dimensionless")
                if left != ZERO:
                    problems.append(f"a quantity with dimensions ({ast.unparse(node.left)}) raised to a variable "
                                    "power")
                return ZERO
            return tuple(_clean(a * power) for a in left)
        right = _expression_dims(node.right, variables, problems)
        if isinstance(node.op, ast.Mult):
            return tuple(a + b for a, b in zip(left, right))
        if isinstance(node.op, ast.Div):
            return tuple(a - b for a, b in zip(left, right))
        if isinstance(node.op, (ast.Add, ast.Sub)):
            if left != right:
                problems.append(f"{ast.unparse(node.left)!r} [{dims_text(left)}] and {ast.unparse(node.right)!r} "
                                f"[{dims_text(right)}] are added or subtracted but have different dimensions")
            return left
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        name = node.func.id
        arguments = [_expression_dims(a, variables, problems) for a in node.args]
        if name == "sqrt" and len(arguments) == 1:
            return tuple(_clean(a / 2) for a in arguments[0])
        if name == "abs" and len(arguments) == 1:
            return arguments[0]
        if name in _DIMENSIONLESS_FUNCTIONS:
            for argument, raw in zip(arguments, node.args):
                if argument != ZERO:
                    problems.append(f"the argument of {name}() ({ast.unparse(raw)}) must be dimensionless, it is "
                                    f"[{dims_text(argument)}]")
            return ZERO
        raise UnitError(f"function {name}() is not known to the dimensional check")
    raise UnitError(f"not allowed in the expression: {type(node).__name__}")


def check_expression(expression: str, variables: dict[str, str] | None = None, expected: str | None = None) -> dict:
    """
    Dimensions of `expression` given the unit of each variable (names of CODATA constants such as h, c, k_B, G,
    epsilon_0 may be used without a unit: theirs is taken). Problems (sums of different dimensions, dimensional
    arguments of transcendental functions, a result different from `expected`) are listed; consistent = no problem.
    """
    from engine.domains.science.physics.constants import CONSTANTS

    text = str(expression or "").replace("^", "**").strip()
    if "=" in text:
        left, right = text.split("=", 1)
        text = f"({left}) - ({right})"                  # an equation: both sides must agree
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise UnitError(f"cannot read the expression: {exc.msg}") from None
    units = {name: parse_unit(unit).dims for name, unit in (variables or {}).items()}
    used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    from_constants = {}
    for name in used - set(units) - {"pi", "e", "sqrt", "abs", *_DIMENSIONLESS_FUNCTIONS}:
        if name in CONSTANTS:
            units[name] = parse_unit(CONSTANTS[name].unit).dims
            from_constants[name] = CONSTANTS[name].unit
    problems: list[str] = []
    dims = _expression_dims(tree, units, problems)
    result = {"expression": expression, "si_base": dims_text(dims), "named_si_unit": NAMED.get(dims, ""),
              "quantity": QUANTITY.get(dims, ""), "constants_used": from_constants}
    if expected not in (None, ""):
        wanted = parse_unit(str(expected)).dims
        result["expected"] = {"unit": expected, "si_base": dims_text(wanted)}
        if wanted != dims and "=" not in str(expression):
            problems.append(f"the result is [{dims_text(dims)}] but {expected} is [{dims_text(wanted)}]")
    result["problems"] = problems
    result["consistent"] = not problems
    return result
