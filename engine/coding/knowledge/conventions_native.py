"""
Deterministic conventions of Go, Rust and C/C++ projects: formatter and linter configuration (.golangci.*, rustfmt /
clippy, .clang-format / .clang-tidy), indentation, naming, error idioms and the test layout, counted on sample files.
A line is stated only with a clear majority (MAJORITY) on enough names; nothing is guessed.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import yaml

from engine.coding.knowledge.base import MAJORITY, _read, _toml, is_test_path
from engine.coding.knowledge.conventions_common import (MIN_NAMES, Language, brace_style, configured, dominant_style,
                                                        indentation_line, ini_values, most_common_folder, read_texts,
                                                        strip_comments_and_strings)
from engine.coding.knowledge.detection import _percent, _share

GO_SUFFIXES = frozenset({".go"})
RUST_SUFFIXES = frozenset({".rs"})
C_SUFFIXES = frozenset({".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"})
HEADER_SUFFIXES = frozenset({".h", ".hh", ".hpp", ".hxx"})
GOLANGCI_FILES = (".golangci.yml", ".golangci.yaml", ".golangci.toml", ".golangci.json")
RUSTFMT_FILES = ("rustfmt.toml", ".rustfmt.toml")
CLIPPY_FILES = ("clippy.toml", ".clippy.toml")
CLANG_FORMAT_FILES = (".clang-format", "_clang-format")
NOT_FUNCTIONS = {"if", "for", "while", "switch", "return", "catch", "sizeof", "defined", "elif", "else", "do"}


def _joined(names, limit: int = 8) -> str:
    names = [str(name) for name in names]
    return ", ".join(names[:limit]) + (f" (+{len(names) - limit})" if len(names) > limit else "")


# --------------------------------------------------------------------------- #
# Go
# --------------------------------------------------------------------------- #

def _golangci(root: Path) -> list[str]:
    path = configured(root, GOLANGCI_FILES)
    if path is None:
        return []
    data: dict = {}
    if path.suffix == ".toml":
        data = _toml(path)
    else:
        try:
            loaded = yaml.safe_load(_read(path))
            data = loaded if isinstance(loaded, dict) else {}
        except yaml.YAMLError:
            data = {}
    linters = data.get("linters") if isinstance(data.get("linters"), dict) else {}
    formatters = data.get("formatters") if isinstance(data.get("formatters"), dict) else {}
    details = []
    if linters.get("default") or linters.get("enable-all"):
        details.append(f"default {linters.get('default') or 'all'}")
    if isinstance(linters.get("enable"), list) and linters["enable"]:
        details.append("linters " + _joined(linters["enable"]))
    if isinstance(formatters.get("enable"), list) and formatters["enable"]:
        details.append("formatters " + _joined(formatters["enable"]))
    return ["Go lint: golangci-lint" + (f" ({'; '.join(details)})" if details else " configured")]


def go_conventions(root: Path, files: list[Path]) -> list[str]:
    code, tests = GO.split(files)
    texts = read_texts(root, code, GO_SUFFIXES)
    if not texts:
        return []
    result = _golangci(root) + indentation_line("Go", texts)
    names = [m for text in texts for m in re.findall(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*[\[(]", text, re.MULTILINE)]
    if len(names) >= MIN_NAMES:
        underscored = sum(1 for name in names if "_" in name.strip("_"))
        if _share(underscored, len(names)) <= 1 - MAJORITY:
            exported = sum(1 for name in names if name[0].isupper())
            result.append(f"Go naming: MixedCaps, no underscores ({_percent(exported, len(names))} of functions exported)")
    body = "\n".join(texts)
    wrapped, errorf = len(re.findall(r"fmt\.Errorf\([^\n]*%w", body)), body.count("fmt.Errorf(")
    if errorf >= 3:
        if _share(wrapped, errorf) >= MAJORITY:
            result.append(f"Go errors: wrapped with fmt.Errorf(\"...: %w\") ({_percent(wrapped, errorf)})")
        elif wrapped == 0:
            result.append("Go errors: fmt.Errorf without %w wrapping")
    if len(re.findall(r"\berrors\.(?:Is|As)\(", body)) >= 2:
        result.append("Go errors: checked with errors.Is / errors.As")
    result += _go_tests(root, code, tests)
    return result


def _go_tests(root: Path, code: list[Path], tests: list[Path]) -> list[str]:
    if not tests:
        return []
    texts = read_texts(root, tests, GO_SUFFIXES, 25)
    body = "\n".join(texts)
    code_folders = {path.parent for path in code}
    beside = sum(1 for path in tests if path.parent in code_folders)
    layout = "beside the code (_test.go)" if _share(beside, len(tests)) >= MAJORITY else f"in {most_common_folder(tests)}/"
    black_box = sum(1 for text in texts if re.search(r"^package\s+\w+_test\b", text, re.MULTILINE))
    extras = [label for label, found in (
        ("table-driven cases", re.search(r"\[\]struct\s*\{", body) and "t.Run(" in body),
        ("testify", "github.com/stretchr/testify" in body),
        ("t.Parallel()", "t.Parallel()" in body),
        ("black-box package x_test", texts and _share(black_box, len(texts)) >= 0.5),
        ("benchmarks", re.search(r"^func\s+Benchmark\w+\(b \*testing\.B\)", body, re.MULTILINE))) if found]
    return [f"Go tests: testing package, {layout}" + (f"; uses {', '.join(extras)}" if extras else "")]


# --------------------------------------------------------------------------- #
# Rust
# --------------------------------------------------------------------------- #

def _rust_tools(root: Path, cargo: dict, body: str) -> list[str]:
    result = []
    rustfmt = next((_toml(root / name) for name in RUSTFMT_FILES if (root / name).is_file()), None)
    if rustfmt is not None:
        keys = ("hard_tabs", "tab_spaces", "edition", "imports_granularity", "group_imports", "use_small_heuristics")
        details = [f"{key}={rustfmt[key]}" for key in keys if key in rustfmt]
        result.append("rustfmt" + (f": {', '.join(details)}" if details else " configured"))
    lints = {}
    for table in (cargo.get("lints"), (cargo.get("workspace") or {}).get("lints")):
        if isinstance(table, dict):
            for group, entries in table.items():
                if isinstance(entries, dict):
                    lints.update({f"{group}::{name}": level for name, level in entries.items()})
    attributes = re.findall(r"#!\[(deny|warn|forbid)\(([\w:, ]+)\)\]", body)
    levels = [f"{name.strip()}={level}" for level, names in attributes for name in names.split(",") if name.strip()]
    levels += [f"{name}={level if isinstance(level, str) else (level or {}).get('level', '?')}" for name, level in lints.items()]
    if levels or configured(root, CLIPPY_FILES):
        result.append("Rust lints: " + (_joined(dict.fromkeys(levels)) if levels else "clippy.toml configured"))
    return result


def rust_conventions(root: Path, files: list[Path]) -> list[str]:
    code, tests = RUST.split(files)
    texts = read_texts(root, code, RUST_SUFFIXES)
    if not texts:
        return []
    cargo = _toml(root / "Cargo.toml")
    body = "\n".join(texts)
    result = _rust_tools(root, cargo, body) + indentation_line("Rust", texts)
    functions = re.findall(r"\bfn\s+([A-Za-z_]\w*)", body)
    types = re.findall(r"\b(?:struct|enum|trait)\s+([A-Za-z_]\w*)", body)
    naming = [label for label, found in (("snake_case functions", _lower_names(functions)),
                                         ("PascalCase types", dominant_style(types) == "PascalCase")) if found]
    if naming:
        result.append("Rust naming: " + ", ".join(naming))
    dependencies = {**(cargo.get("dependencies") or {}), **(cargo.get("dev-dependencies") or {})}
    errors = [name for name in ("thiserror", "anyhow", "eyre", "color-eyre", "snafu") if name in dependencies]
    production = re.sub(r"#\[cfg\(test\)\]\s*mod\s+\w+\s*\{.*", "", body, flags=re.DOTALL)
    questions = len(re.findall(r"\?[;.)\n]", production))
    unwraps = len(re.findall(r"\.(?:unwrap|expect)\(", production))
    if errors or questions + unwraps >= MIN_NAMES:
        line = "Rust errors: " + (f"{_joined(errors)}; " if errors else "")
        line += ("`?` propagation, unwrap/expect rare outside tests" if _share(questions, questions + unwraps) >= MAJORITY
                 else "unwrap/expect common" if _share(unwraps, questions + unwraps) >= 0.5 else "`?` and unwrap mixed")
        result.append(line)
    inline = sum(1 for text in texts if "#[cfg(test)]" in text)
    if inline or tests:
        layout = [part for part, found in ((f"inline #[cfg(test)] modules in {inline} sampled files", inline),
                                           (f"integration tests in {most_common_folder(tests)}/", tests)) if found]
        extras = [name for name in ("rstest", "proptest", "insta", "mockall", "criterion") if name in dependencies]
        result.append("Rust tests: " + "; ".join(layout) + (f"; uses {', '.join(extras)}" if extras else ""))
    return result


def _lower_names(names: list[str]) -> bool:
    """Names all lowercase (single words included): Rust snake_case even when no name has two words."""
    return len(names) >= MIN_NAMES and _share(sum(1 for n in names if re.fullmatch(r"[a-z_][a-z0-9_]*", n)), len(names)) >= MAJORITY


# --------------------------------------------------------------------------- #
# C / C++
# --------------------------------------------------------------------------- #

def c_test_rule(relative: Path) -> bool:
    return is_test_path(relative) or re.search(r"(?:_unittest|Test|Tests)\.\w+$", relative.name) is not None


def _c_tools(root: Path) -> list[str]:
    result = []
    path = configured(root, CLANG_FORMAT_FILES)
    if path is not None:
        values = ini_values(_read(path), ("IndentWidth", "ColumnLimit", "UseTab", "BreakBeforeBraces", "PointerAlignment"))
        result.append("clang-format" + (": " + ", ".join(f"{k}={v}" for k, v in values.items()) if values else " configured"))
    tidy = _read(root / ".clang-tidy")
    if tidy:
        checks = ini_values(tidy, ("Checks", "WarningsAsErrors"))
        result.append("clang-tidy" + (f": checks {checks['Checks'][:80]}" if checks.get("Checks") else " configured")
                      + ("; warnings as errors" if checks.get("WarningsAsErrors") else ""))
    return result


def c_conventions(root: Path, files: list[Path]) -> list[str]:
    code, tests = CFAMILY.split(files)
    texts = read_texts(root, code, C_SUFFIXES)
    if not texts:
        return []
    result = _c_tools(root) + indentation_line("C/C++", texts)
    stripped = [strip_comments_and_strings(text) for text in texts]
    body = "\n".join(stripped)
    functions = [name.split("::")[-1] for name in re.findall(
        r"^[A-Za-z_][\w:<>,\s*&]*?[\s*&]([A-Za-z_][\w:]*)\s*\([^;{)]*\)\s*(?:const\s*)?(?:noexcept\s*)?(?:override\s*)?\n?\s*\{",
        body, re.MULTILINE)]
    functions = [name for name in functions if name not in NOT_FUNCTIONS and not name.startswith("~")]
    types = re.findall(r"\b(?:class|struct)\s+([A-Za-z_]\w*)\s*(?:final\s*)?[:{]", body)
    naming = [f"{style} {kind}" for kind, names in (("functions", functions), ("types", types))
              if (style := dominant_style(names))]
    members = Counter()
    for name in set(re.findall(r"\b(m_[a-z]\w*|[a-z][a-z0-9_]*[a-z0-9]_)\b", body)):
        members["m_ prefix" if name.startswith("m_") else "trailing _"] += 1
    if sum(members.values()) >= MIN_NAMES:
        kind, count = members.most_common(1)[0]
        if _share(count, sum(members.values())) >= MAJORITY:
            naming.append(f"members with {kind}")
    if naming:
        result.append("C/C++ naming: " + ", ".join(naming))
    braces = brace_style(texts)
    if braces:
        result.append(f"C/C++ braces: {braces}")
    result += _c_headers(root, code)
    result += _c_tests(root, tests)
    return result


def _c_headers(root: Path, code: list[Path]) -> list[str]:
    headers = [path for path in code if path.suffix.lower() in HEADER_SUFFIXES]
    if len(headers) < 2:
        return []
    texts = read_texts(root, headers, HEADER_SUFFIXES)
    pragma = sum(1 for text in texts if re.search(r"^\s*#\s*pragma\s+once", text, re.MULTILINE))
    guards = sum(1 for text in texts if re.search(r"^\s*#\s*ifndef\s+\w+\s*\n\s*#\s*define\s", text, re.MULTILINE))
    parts = []
    if pragma + guards >= 2:
        if _share(pragma, pragma + guards) >= MAJORITY:
            parts.append("#pragma once")
        elif _share(guards, pragma + guards) >= MAJORITY:
            parts.append("#ifndef include guards")
    suffixes = Counter(path.suffix.lower() for path in headers)
    suffix, count = suffixes.most_common(1)[0]
    if _share(count, len(headers)) >= MAJORITY:
        parts.append(f"{suffix} headers")
    return ["C/C++ headers: " + ", ".join(parts)] if parts else []


def _c_tests(root: Path, tests: list[Path]) -> list[str]:
    cmake = _read(root / "CMakeLists.txt")
    if not tests and "add_test" not in cmake:
        return []
    body = "\n".join(read_texts(root, tests, C_SUFFIXES, 25)) + "\n" + cmake
    frameworks = [name for name, pattern in (("GoogleTest", r"gtest/gtest\.h|GTest::|gtest_discover_tests"),
                                             ("Catch2", r"catch2/|catch\.hpp|Catch2::"), ("doctest", r"doctest\.h|doctest::"),
                                             ("Boost.Test", r"boost/test/"), ("Unity", r"\bunity\.h\b"),
                                             ("CTest", r"\badd_test\s*\(|enable_testing\s*\("))
                  if re.search(pattern, body)]
    location = f" in {most_common_folder(tests)}/" if tests else ""
    return [f"C/C++ tests: {', '.join(frameworks) or 'test files'}{location}"]


GO = Language("Go", GO_SUFFIXES, is_test_path, GOLANGCI_FILES + ("go.mod",), go_conventions)
RUST = Language("Rust", RUST_SUFFIXES, is_test_path, RUSTFMT_FILES + CLIPPY_FILES + ("Cargo.toml",), rust_conventions)
CFAMILY = Language("C/C++", C_SUFFIXES, c_test_rule, CLANG_FORMAT_FILES + (".clang-tidy", "CMakeLists.txt"), c_conventions)
