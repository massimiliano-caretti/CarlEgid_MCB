"""
Version ordering of the package ecosystems, for the OFFLINE vulnerability matching (osvdb.py).

  pypi     PEP 440 through `packaging` (requirements/engine.txt), generic order when a version is not PEP 440
  semver   npm, crates.io, Go (a leading "v" ignored), NuGet, Packagist, RubyGems: numbers, then a pre-release sorts
           BEFORE its release (1.0.0-rc.1 < 1.0.0)
  debian   the dpkg algorithm (epoch:upstream-revision; "~" sorts before everything, even the end) for Debian / Ubuntu
  generic  everything else: runs of digits compared as numbers, runs of letters as text

compare(ecosystem, a, b) -> -1 / 0 / 1.
"""

from __future__ import annotations

import re
from functools import cmp_to_key

SEMVER_ECOSYSTEMS = ("npm", "crates.io", "go", "nuget", "packagist", "rubygems", "hex", "pub", "swifturl")
DEBIAN_ECOSYSTEMS = ("debian", "ubuntu")


def _sign(value: int) -> int:
    return (value > 0) - (value < 0)


# --------------------------------------------------------------------------- #
# Generic
# --------------------------------------------------------------------------- #

def _chunks(version: str) -> list[tuple[int, int | str]]:
    return [(0, int(part)) if part.isdigit() else (1, part.lower())
            for part in re.findall(r"\d+|[A-Za-z]+", version or "")]


def compare_generic(a: str, b: str) -> int:
    left, right = _chunks(a), _chunks(b)
    for x, y in zip(left, right):
        if x != y:
            if x[0] != y[0]:
                return -1 if x[0] == 1 else 1             # a letter run (rc, beta) sorts before a number run
            return -1 if x[1] < y[1] else 1
    return _sign(len(left) - len(right))


# --------------------------------------------------------------------------- #
# SemVer
# --------------------------------------------------------------------------- #

def _semver(version: str) -> tuple[list[int], list[str]] | None:
    text = (version or "").strip().lstrip("vV").split("+", 1)[0]
    main, _, pre = text.partition("-")
    numbers = main.split(".")
    if not numbers or not all(n.isdigit() for n in numbers):
        return None
    return [int(n) for n in numbers] + [0] * (3 - len(numbers)), (pre.split(".") if pre else [])


def compare_semver(a: str, b: str) -> int:
    left, right = _semver(a), _semver(b)
    if left is None or right is None:
        return compare_generic(a, b)
    if left[0] != right[0]:
        return -1 if left[0] < right[0] else 1
    pre_a, pre_b = left[1], right[1]
    if not pre_a or not pre_b:
        return _sign(len(pre_b) - len(pre_a)) if (pre_a or pre_b) else 0      # a pre-release < its release
    for x, y in zip(pre_a, pre_b):
        if x == y:
            continue
        if x.isdigit() and y.isdigit():
            return -1 if int(x) < int(y) else 1
        if x.isdigit() != y.isdigit():
            return -1 if x.isdigit() else 1
        return -1 if x < y else 1
    return _sign(len(pre_a) - len(pre_b))


# --------------------------------------------------------------------------- #
# Debian (dpkg)
# --------------------------------------------------------------------------- #

def _order(char: str) -> int:
    if char == "~":
        return -1
    if char.isdigit():
        return 0
    if char.isalpha():
        return ord(char)
    return ord(char) + 256


def _dpkg_part(a: str, b: str) -> int:
    i = j = 0
    while i < len(a) or j < len(b):
        first_diff = 0
        while (i < len(a) and not a[i].isdigit()) or (j < len(b) and not b[j].isdigit()):
            ac = _order(a[i]) if i < len(a) and not a[i].isdigit() else 0
            bc = _order(b[j]) if j < len(b) and not b[j].isdigit() else 0
            if ac != bc:
                return _sign(ac - bc)
            i += 1
            j += 1
        while i < len(a) and a[i] == "0":
            i += 1
        while j < len(b) and b[j] == "0":
            j += 1
        while i < len(a) and a[i].isdigit() and j < len(b) and b[j].isdigit():
            if not first_diff:
                first_diff = ord(a[i]) - ord(b[j])
            i += 1
            j += 1
        if i < len(a) and a[i].isdigit():
            return 1
        if j < len(b) and b[j].isdigit():
            return -1
        if first_diff:
            return _sign(first_diff)
    return 0


def _dpkg_split(version: str) -> tuple[int, str, str]:
    text = (version or "").strip()
    epoch, _, rest = text.partition(":") if ":" in text else ("0", "", text)
    upstream, _, revision = rest.rpartition("-") if "-" in rest else (rest, "", "")
    return (int(epoch) if epoch.isdigit() else 0), upstream, revision


def compare_debian(a: str, b: str) -> int:
    ea, ua, ra = _dpkg_split(a)
    eb, ub, rb = _dpkg_split(b)
    if ea != eb:
        return -1 if ea < eb else 1
    return _dpkg_part(ua, ub) or _dpkg_part(ra, rb)


# --------------------------------------------------------------------------- #
# PyPI
# --------------------------------------------------------------------------- #

def compare_pypi(a: str, b: str) -> int:
    try:
        from packaging.version import InvalidVersion, Version
    except ImportError:                                     # pragma: no cover - packaging comes with pip
        return compare_generic(a, b)
    try:
        left, right = Version(a), Version(b)
    except InvalidVersion:
        return compare_generic(a, b)
    return -1 if left < right else 1 if left > right else 0


def compare(ecosystem: str, a: str, b: str) -> int:
    """-1 / 0 / 1 for the two versions in the ordering of the ecosystem (OSV names: "PyPI", "Debian:12"...)."""
    family = (ecosystem or "").split(":", 1)[0].strip().lower()
    if family == "pypi":
        return compare_pypi(a, b)
    if family in DEBIAN_ECOSYSTEMS:
        return compare_debian(a, b)
    if family in SEMVER_ECOSYSTEMS:
        return compare_semver(a, b)
    return compare_generic(a, b)


def sort_key(ecosystem: str):
    return cmp_to_key(lambda a, b: compare(ecosystem, a, b))
