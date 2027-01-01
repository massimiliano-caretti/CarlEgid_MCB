"""
Shared pieces of the per-language convention detectors beyond Python and JS/TS (conventions_native.py: Go, Rust,
C/C++; conventions_managed.py: Java/Kotlin, C#). Each language is a `Language`: its suffixes, its test-file rule, the
configuration files it reads (part of the digest stamp) and its detector. Deterministic, offline, bounded reads.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from engine.coding.knowledge.base import MAJORITY, MAX_SAMPLE_BYTES, MAX_SAMPLE_FILES, _read
from engine.coding.knowledge.detection import _indentation, _share, sample_files

TEST_SAMPLE_FILES = 25
MAX_GLOBBED = 10
MIN_NAMES = 5                                   # names counted before a naming line is stated


@dataclass(frozen=True)
class Language:
    name: str                                   # "Go", "Rust", "C/C++", "Java/Kotlin", "C#"
    suffixes: frozenset[str]
    is_test: Callable[[Path], bool]
    configs: tuple[str, ...]                    # configuration files read (relative to the root)
    detect: Callable[[Path, list[Path]], list[str]]
    globs: tuple[str, ...] = ()                 # configuration files found by pattern (e.g. "*/*.csproj")

    def split(self, files: list[Path]) -> tuple[list[Path], list[Path]]:
        """(code, tests) of this language among the project's files."""
        own = [f for f in files if f.suffix.lower() in self.suffixes]
        return [f for f in own if not self.is_test(f)], [f for f in own if self.is_test(f)]

    def sampled(self, root: Path, files: list[Path]) -> list[Path]:
        """The files the detector reads: its code and test samples plus the configuration files that exist."""
        code, tests = self.split(files)
        return (sample_files(root, code, set(self.suffixes)) + sample_files(root, tests, set(self.suffixes), TEST_SAMPLE_FILES)
                + [Path(name) for name in self.configs if (root / name).is_file()]
                + [path.relative_to(root) for path in globbed(root, self.globs)])


def globbed(root: Path, patterns: tuple[str, ...], limit: int = MAX_GLOBBED) -> list[Path]:
    """Files matching `patterns` under the root (sorted, at most `limit`)."""
    found: list[Path] = []
    for pattern in patterns:
        found += sorted(path for path in root.glob(pattern) if path.is_file())
    return found[:limit]


def read_texts(root: Path, files: list[Path], suffixes: frozenset[str], limit: int = MAX_SAMPLE_FILES) -> list[str]:
    """The texts of a spread sample of `files`, within the byte budget of the Python detector."""
    texts: list[str] = []
    budget = MAX_SAMPLE_BYTES
    for relative in sample_files(root, files, set(suffixes), limit):
        text = _read(root / relative, 120_000)
        budget -= len(text)
        if budget < 0:
            break
        texts.append(text)
    return texts


def strip_comments_and_strings(text: str) -> str:
    """C-family source without comments and string / char literals (so names and braces are counted on code only)."""
    return re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])\'', " ", text, flags=re.DOTALL)


def indentation_line(label: str, texts: list[str]) -> list[str]:
    indent = _indentation([line for text in texts for line in text.splitlines()])
    if not indent:
        return []
    unit, count = indent.most_common(1)[0]
    if _share(count, sum(indent.values())) < MAJORITY:
        return []
    return [f"{label} indentation: {'tabs' if unit == 'tabs' else f'{unit} spaces'}"]


def naming_style(name: str) -> str:
    if re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+", name):
        return "snake_case"
    if re.fullmatch(r"[a-z][a-z0-9]*(?:[A-Z][a-z0-9]*)+", name):
        return "camelCase"
    if re.fullmatch(r"[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)*", name):
        return "PascalCase"
    return ""                                   # one lowercase word fits every style: not counted


def dominant_style(names: list[str]) -> str:
    """The naming style shared by most of `names` ("" below MIN_NAMES counted names or without a majority)."""
    styles = Counter(style for style in map(naming_style, names) if style)
    total = sum(styles.values())
    if total < MIN_NAMES:
        return ""
    style, count = styles.most_common(1)[0]
    return style if _share(count, total) >= MAJORITY else ""


def brace_style(texts: list[str]) -> str:
    """'same line' or 'next line' (Allman) for the opening braces of blocks, by majority ("" when unclear)."""
    same = next_line = 0
    for text in texts:
        code = strip_comments_and_strings(text)
        same += len(re.findall(r"\)[ \t]*(?:const[ \t]*)?(?:noexcept[ \t]*)?(?:override[ \t]*)?\{[ \t]*$", code, re.MULTILINE))
        next_line += len(re.findall(r"\)[ \t]*(?:const[ \t]*)?\n[ \t]*\{[ \t]*$", code, re.MULTILINE))
    total = same + next_line
    if total < MIN_NAMES:
        return ""
    if _share(same, total) >= MAJORITY:
        return "same line"
    return "next line (Allman)" if _share(next_line, total) >= MAJORITY else ""


def most_common_folder(tests: list[Path], depth: int = 1) -> str:
    folders = Counter(Path(*t.parts[:depth]).as_posix() if len(t.parts) > depth else "." for t in tests)
    return folders.most_common(1)[0][0] if folders else ""


def configured(root: Path, names: tuple[str, ...]) -> Path | None:
    """The first of `names` that exists under the root."""
    return next((root / name for name in names if (root / name).is_file()), None)


def ini_values(text: str, keys: tuple[str, ...]) -> dict[str, str]:
    """`key = value` / `key: value` pairs of a flat configuration text (first occurrence of each key)."""
    found: dict[str, str] = {}
    for key in keys:
        match = re.search(rf"^\s*{re.escape(key)}\s*[:=]\s*([^#\n]+?)\s*$", text, re.MULTILINE)
        if match:
            found[key] = match.group(1).strip().strip("'\"")
    return found
