"""
The one random-rational sampler of CarlEgid's mathematics helpers: the `math` tool (agent_helpers/math_engine.py) and
the mathematical laboratory (pylib/carlegid_math) both check a symbolic result that still has free symbols by
substituting random exact rationals for them, and both draw those values here, so the two give the same points for
the same symbols.

Policy (one for every caller):
- one fixed seed (SEED): the same points on every run, so a verdict and its counterexample are reproducible;
- exact rationals p/q (q from a list of primes), so the substitution itself rounds nothing; zero is never drawn (the
  commonest pole and special point); integer symbols get small integers (2..19, never the degenerate 0 and 1);
- the symbols' assumptions are honoured: a positive / nonnegative symbol is never negative, a negative / nonpositive
  one never positive. A symbol with no sign assumption gets a random sign (`positive=False`: identities must hold
  everywhere, a negative value is often the counterexample) or a positive value (`positive=True`: parameters are
  mostly lengths, rates, masses, and a negative one would put many closed forms on another branch);
- poles are skipped: sample_points yields up to `count * ATTEMPTS` points and the caller draws on, skipping a point
  where an expression has a pole, leaves its domain or cannot be evaluated, until `count` usable ones were checked.

Needs SymPy only (passed in by the caller, so this module itself imports nothing heavy). Plain module, no package:
math_engine.py runs in a sandbox that can read this file and nothing else of the library.
"""

from __future__ import annotations

import random

SEED = 11                                      # the one fixed seed of every random-rational check
ATTEMPTS = 6                                   # points drawn per point wanted: room to skip poles
DENOMINATORS = (7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67, 71, 73, 79, 83, 89, 97)


def ordered(symbols) -> list:
    """The symbols in a reproducible order: a list keeps its order, a set is sorted by name."""
    if isinstance(symbols, (set, frozenset)):
        return sorted(symbols, key=lambda s: s.name)
    return list(symbols)


def sample_value(sp, symbol, generator: random.Random, positive: bool = False):
    """A random exact rational (an integer for an integer symbol) for one symbol, its assumptions honoured."""
    if symbol.is_integer:
        value = sp.Integer(generator.randint(2, 19))
    else:
        value = sp.Rational(generator.randint(1, 300), generator.choice(DENOMINATORS))
    if symbol.is_negative or symbol.is_nonpositive:
        return -value
    if symbol.is_positive or symbol.is_nonnegative or positive:
        return value
    return -value if generator.random() < 0.5 else value


def sample_points(sp, symbols, count: int, positive: bool = False, seed: int = SEED):
    """Up to count * ATTEMPTS assignments {symbol: rational}: the caller skips the unusable ones (poles, outside the
    domain) and stops once `count` were usable."""
    symbols = ordered(symbols)
    generator = random.Random(seed)
    for _ in range(count * ATTEMPTS):
        yield {symbol: sample_value(sp, symbol, generator, positive) for symbol in symbols}

