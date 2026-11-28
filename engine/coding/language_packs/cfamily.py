"""
The C / C++ language pack: CMake, Meson, autotools and Makefile projects. The note says the build system, the C / C++
standard, whether compile_commands.json exists (clang-tidy and the language server need it), the tests (CTest,
GoogleTest, Catch2, doctest) and the package manager (vcpkg, Conan); the pack's tools lint (clang-tidy, Cppcheck), check
the formatting (clang-format) and run a compiler syntax check.
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.coding.language_packs import SearchSpec
from engine.coding.language_packs.pack_kit import joined, make_pack, read_text

TESTS = (("enable_testing", "CTest"), ("GTest", "GoogleTest"), ("gtest", "GoogleTest"), ("Catch2", "Catch2"),
         ("doctest", "doctest"), ("Boost.Test", "Boost.Test"))


def facts(root: Path) -> list[str]:
    parts = []
    text = read_text(root / "CMakeLists.txt")
    if text:
        project = re.search(r"project\s*\(\s*([\w-]+)", text, re.IGNORECASE)
        minimum = re.search(r"cmake_minimum_required\s*\(\s*VERSION\s+([\d.]+)", text, re.IGNORECASE)
        parts.append("CMake" + (f" project {project.group(1)}" if project else "")
                     + (f" (minimum {minimum.group(1)})" if minimum else ""))
        for variable, label in (("CMAKE_CXX_STANDARD", "C++"), ("CMAKE_C_STANDARD", "C")):
            match = re.search(variable + r"\s+(\d+)", text)
            if match:
                parts.append(f"{label}{match.group(1)}")
    for name, label in (("meson.build", "Meson"), ("configure.ac", "autotools"), ("Makefile", "Makefile"),
                        ("conanfile.txt", "Conan"), ("conanfile.py", "Conan"), ("vcpkg.json", "vcpkg")):
        if (root / name).exists():
            parts.append(label)
    commands = next((p for p in ("compile_commands.json", "build/compile_commands.json") if (root / p).exists()), "")
    parts.append(f"compile_commands.json: {commands}" if commands else
                 "no compile_commands.json (cmake -DCMAKE_EXPORT_COMPILE_COMMANDS=ON for clang-tidy / clangd)")
    found = ["; ".join(dict.fromkeys(parts)) + "."]
    tests = [label for key, label in TESTS if key in text]
    if tests:
        found.append(f"tests: {joined(dict.fromkeys(tests))}.")
    return found


RULES = (
    "Build out of tree (cmake -S . -B build), warnings on (-Wall -Wextra); memory / undefined-behaviour bugs: rebuild "
    "with -fsanitize=address,undefined and run the failing test; debugger gdb (Linux) / lldb (macOS, Windows LLVM).",
)

SEARCH = SearchSpec("c++", "c++", ("en.cppreference.com", "cmake.org", "clang.llvm.org"))

PACK = make_pack("cfamily", "C / C++", facts, RULES, search=SEARCH)
