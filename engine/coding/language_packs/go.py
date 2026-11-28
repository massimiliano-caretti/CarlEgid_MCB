"""
The Go language pack: go.mod / go.work modules. The note says the module path, the go directive, the toolchain, the
direct requirements and whether golangci-lint is configured; the pack's tools lint (golangci-lint, else go vet), check
gofmt, build every package and run govulncheck (online, with the user's OK). Debugger: Delve.
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.coding.language_packs import SearchSpec
from engine.coding.language_packs.pack_kit import joined, make_pack, read_text


def _direct_requirements(text: str) -> list[str]:
    names = []
    for line in text.splitlines():
        match = re.match(r"^\s*(?:require\s+)?([\w.-]+\.[\w./-]+)\s+v[\w.+-]+\s*(//.*)?$", line)
        if match and "indirect" not in (match.group(2) or ""):
            names.append(match.group(1))
    return names


def facts(root: Path) -> list[str]:
    from engine.coding.language_packs.toolchains import project_files

    text = read_text(root / "go.mod")
    module = re.search(r"^module\s+(\S+)", text, re.MULTILINE)
    directive = re.search(r"^go\s+([\d.]+)", text, re.MULTILINE)
    toolchain = re.search(r"^toolchain\s+(\S+)", text, re.MULTILINE)
    parts = [f"module {module.group(1)}" if module else "Go code"]
    if directive:
        parts.append(f"go {directive.group(1)}")
    if toolchain:
        parts.append(f"toolchain {toolchain.group(1)}")
    if (root / "go.work").exists():
        parts.append("workspace (go.work)")
    parts.append(f"{len(project_files(root, ('_test.go',)))} test files")
    found = ["; ".join(parts) + "."]
    requires = _direct_requirements(text)
    if requires:
        found.append(f"direct requirements: {joined(requires, 8)}.")
    if any((root / name).exists() for name in (".golangci.yml", ".golangci.yaml", ".golangci.toml")):
        found.append("golangci-lint is configured for this project.")
    return found


RULES = (
    "Errors returned and wrapped (fmt.Errorf with %w), never ignored; table-driven tests (go test ./... -run Name); "
    "go mod tidy / go get only with the user's OK (they download); gofmt-clean code.",
)

SEARCH = SearchSpec("go", "go", ("go.dev", "pkg.go.dev"), "go")

PACK = make_pack("go", "Go", facts, RULES, search=SEARCH)
