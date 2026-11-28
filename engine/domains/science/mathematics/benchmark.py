"""
A test set of mathematics problems with known answers, to MEASURE the errors of the Mathematics agent (and of the
laboratory under it). Each problem has the request a user would write (Italian or English), the laboratory operation
that computes it, and the expected answer written independently (textbook values).

  - tests/unit/domains/science/mathematics/test_mathematics_lab.py runs every problem through carlegid_math and checks the expected answer
    (the laboratory's own error rate: it must be 0);
  - score_answer(text, expected) scores a final answer of the agent (a chat reply) against the expected value: a
    measurement run collects the replies of a live model and counts the misses (a live campaign, not a unit test).

Expected values are strings: a number (compared with a relative tolerance), or several numbers separated by ";"
(all must appear in the answer, in any order).
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Problem:
    key: str
    request: str
    operation: str
    args: dict
    expected: str                              # "1.7724538509" or "2; 3"
    path: str = "result"                       # where the value is in the laboratory's answer (dotted keys)


PROBLEMS: tuple[Problem, ...] = (
    Problem("gauss_integral", "Calcola l'integrale di exp(-x^2) su tutta la retta reale", "integral",
            {"expression": "exp(-x^2)", "variable": "x", "lower": "-oo", "upper": "oo"}, "1.7724538509055159",
            "result.decimal"),
    Problem("quadratic", "Solve x^2 - 5x + 6 = 0", "solve", {"equation": "x^2 - 5*x + 6 = 0"}, "2; 3",
            "result.solutions"),
    Problem("extraneous_root", "Risolvi sqrt(x + 3) = x - 3", "solve", {"equation": "sqrt(x+3) = x - 3"}, "6",
            "result.solutions"),
    Problem("limit_sinx", "lim x->0 sin(x)/x", "limit", {"expression": "sin(x)/x", "point": "0"}, "1"),
    Problem("basel", "Sum of 1/n^2 for n from 1 to infinity", "series_convergence", {"term": "1/n^2"},
            "1.6449340668482264", "result.decimal"),
    Problem("determinant", "Determinante di [[2, 1], [1, 3]]", "matrix_properties", {"matrix": [[2, 1], [1, 3]]}, "5",
            "result.determinant"),
    Problem("eigen_sum", "Autovalori della matrice [[4, 1], [2, 3]]", "eigen", {"matrix": [[4, 1], [2, 3]]}, "2; 5",
            "result.eigen"),
    Problem("hyperbolic_angle_sum", "Somma degli angoli del triangolo iperbolico di vertici 0, 0.5, 0.5i nel disco di "
            "Poincaré", "hyperbolic_triangle", {"model": "disk", "vertices": [[0, 0], [0.5, 0], [0, 0.5]]},
            "151.92751306", "result.angle_sum_deg"),
    Problem("octant_triangle", "Area of the spherical triangle with three right angles on the unit sphere",
            "spherical_triangle", {"angles": [90, 90, 90]}, "1.5707963268", "result.area"),
    Problem("sphere_curvature", "Scalar curvature of the sphere of radius R", "riemannian", {"preset": "sphere"},
            "2/R**2", "result.scalar_curvature"),
    Problem("ode_ivp", "Solve y'' + y = 0 with y(0) = 1, y'(0) = 0", "ode_solve",
            {"equation": "y'' + y = 0", "initial": {"y(0)": 1, "y'(0)": 0}}, "cos(x)"),
    Problem("binomial", "P(X = 3) for X ~ Binomial(10, 0.3)", "distribution",
            {"name": "binomial", "parameters": {"n": 10, "p": 0.3}, "x": 3}, "0.266827932", "result.pmf P(X = x)"),
    Problem("derangements", "Quanti sono gli sconvolgimenti (derangements) di 6 oggetti?", "count",
            {"kind": "derangements", "n": 6}, "265"),
    Problem("crt", "x = 2 mod 3, x = 3 mod 5, x = 2 mod 7", "crt", {"residues": [2, 3, 2], "moduli": [3, 5, 7]}, "23",
            "result.x"),
    Problem("rsa_d", "RSA with p = 61, q = 53, e = 17: the private exponent (Carmichael)", "rsa",
            {"p": 61, "q": 53, "e": 17}, "413", "result.private_exponent_d"),
    Problem("shortest", "Shortest path length from a to e", "shortest_path",
            {"edges": [["a", "b", 4], ["a", "c", 2], ["b", "c", 1], ["b", "d", 5], ["c", "d", 8], ["d", "e", 3]],
             "source": "a", "target": "e"}, "11", "result.length"),
    Problem("lp", "Massimizza 3x + 5y con x <= 4, 2y <= 12, 3x + 2y <= 18", "linear_program",
            {"c": [3, 5], "A_ub": [[1, 0], [0, 2], [3, 2]], "b_ub": [4, 12, 18], "maximize": True}, "36",
            "result.optimum"),
    Problem("laplace", "Laplace transform of sin(2t)/2 inverse of 1/(s^2+4)", "laplace",
            {"expression": "1/(s^2 + 4)", "inverse": True}, "sin(2*t)/2"),
    Problem("black_scholes", "European call S = K = 100, T = 1, r = 5%, sigma = 20%", "option",
            {"S": 100, "K": 100, "T": 1, "r": 0.05, "sigma": 0.2}, "10.4505835722", "result.call"),
    Problem("nash_coordination", "Nash equilibria (pure and mixed) of the battle of the sexes [[2,0],[0,1]] / [[1,0],[0,2]]", "nash",
            {"A": [[2, 0], [0, 1]], "B": [[1, 0], [0, 2]]}, "3", "result.equilibria.__len__"),
)


def extract(answer: dict, path: str):
    value = answer
    for part in path.split("."):
        if part == "__len__":
            return len(value)
        value = value[part] if isinstance(value, dict) else value
    return value


NUMBER = re.compile(r"[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?")


def _numbers(text: str) -> list[float]:
    return [float(n.replace(",", ".")) for n in NUMBER.findall(text)]


def score_answer(text: str, expected: str, rel: float = 1e-6) -> bool:
    """True when every expected value appears in the answer text (numbers within `rel`, formulas verbatim after
    removing spaces)."""
    compact = re.sub(r"\s+", "", str(text))
    found = _numbers(str(text))
    for part in (p.strip() for p in expected.split(";")):
        try:
            target = float(part)
        except ValueError:
            if re.sub(r"\s+", "", part) not in compact:
                return False
            continue
        if not any(abs(v - target) <= rel * max(1.0, abs(target)) for v in found):
            return False
    return True
