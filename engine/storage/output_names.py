"""
New, non-clobbering output names: the one place that picks the name of a file (or folder) a tool writes.

An earlier result is never replaced: when <stem><suffix> exists, the next free <stem>_2<suffix>, <stem>_3<suffix>...
is used (separator and first number are per caller, the default is "_" and 2). Stems coming from the model or from
a user's file name are cleaned to one safe path component first ("..", "/" and absolute paths never leave the
folder).

  clean_stem(text, fallback, limit=, dots=, strip=)   the safe stem ("dotted": keeps "." and "-"; plain: keeps "-")
  clean_suffix(suffix)                                 a suffix that never carries a path ("/", "..")
  free_file(folder, stem, suffix, ...)                 folder/<stem><suffix> or the next free numbered name
  unique_output(folder, stem, suffix, fallback=...)    the cleaned stem + free_file (creates the folder)
  free_sibling(path)                                   path, or <stem>_2<suffix>... next to it
  free_folder(parent, stem, create=)                   parent/<stem> or <stem>_2..., created by default
  free_stem(folder, stem, suffixes, extras=)           a stem none of whose <stem><extra><suffix> files exists
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

_DOTTED = re.compile(r"[^\w.-]+")
_PLAIN = re.compile(r"[^\w\-]+")
_SUFFIX_CHARS = re.compile(r"[^\w.-]+")
_DOT_RUNS = re.compile(r"\.{2,}")


def clean_stem(text: object, fallback: str, *, limit: int | None = None, dots: bool = True,
               strip: bool = True) -> str:
    """
    One safe file-name component: every run of other characters becomes "_", then the edges are stripped ("._" for
    dotted stems, "_" for plain ones) and the result cut to `limit` characters; `fallback` when nothing is left.
    """
    pattern = _DOTTED if dots else _PLAIN
    stem = pattern.sub("_", str(text))
    if strip:
        stem = stem.strip("._" if dots else "_")
    if limit is not None:
        stem = stem[:limit]
    return stem or fallback


def clean_suffix(suffix: str) -> str:
    """A suffix from the model never carries a path ("/", ".."): other characters dropped, dot runs collapsed."""
    return _DOT_RUNS.sub(".", _SUFFIX_CHARS.sub("", suffix))


def free_file(folder: Path, stem: str, suffix: str, *, separator: str = "_", first: int = 2,
              mkdir: bool = True) -> Path:
    """folder/<stem><suffix>, or <stem><separator><first><suffix>, ... : the first name that does not exist."""
    if mkdir:
        folder.mkdir(parents=True, exist_ok=True)
    candidate, number = folder / f"{stem}{suffix}", first
    while candidate.exists():
        candidate, number = folder / f"{stem}{separator}{number}{suffix}", number + 1
    return candidate


def unique_output(folder: Path, stem: str, suffix: str, *, fallback: str, limit: int | None = None,
                  safe_suffix: bool = False) -> Path:
    """folder/stem.suffix, or stem_2, stem_3... so that no existing file is replaced (stem cleaned, folder created)."""
    folder.mkdir(parents=True, exist_ok=True)
    stem = clean_stem(stem, fallback, limit=limit)
    if safe_suffix:
        suffix = clean_suffix(suffix)
    return free_file(folder, stem, suffix, mkdir=False)


def free_sibling(path: Path) -> Path:
    """`path`, or <stem>_2, <stem>_3... next to it when it exists: an existing file is never replaced."""
    candidate, number = path, 2
    while candidate.exists():
        candidate, number = path.with_name(f"{path.stem}_{number}{path.suffix}"), number + 1
    return candidate


def free_folder(parent: Path, stem: str, *, create: bool = True) -> Path:
    """parent/<stem>, or <stem>_2...: a folder that does not exist yet (parent created; the folder too by default)."""
    parent.mkdir(parents=True, exist_ok=True)
    candidate = free_file(parent, stem, "", mkdir=False)
    if create:
        candidate.mkdir()
    return candidate


def free_stem(folder: Path, stem: str, suffixes: Iterable[str], *, extras: Iterable[str] = ("",)) -> str:
    """<stem>, or <stem>_2, <stem>_3... so that none of <folder>/<stem><extra><suffix> exists yet."""
    endings = [f"{extra}{suffix}" for suffix in suffixes for extra in extras]
    candidate, number = stem, 2
    while any((Path(folder) / f"{candidate}{ending}").exists() for ending in endings):
        candidate, number = f"{stem}_{number}", number + 1
    return candidate
