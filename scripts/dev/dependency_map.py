"""
C5: the dependency map of the engine, per subsystem, generated from the code (never written by hand).

    python scripts/dev/dependency_map.py           writes docs/DEPENDENCY_MAP.md
    python scripts/dev/dependency_map.py --check   exit code 1 when the file is not what the code gives

The import graph is the one import-linter checks (grimp, run-time imports only: an import under TYPE_CHECKING
creates no dependency). A subsystem is a package directly under engine/; its layer comes from the layers contract
of .importlinter, so an import that goes up a layer is marked as such (each is one of the contract's listed
exceptions). tests/tooling/test_dependency_map.py fails when the committed map is stale.
"""

from __future__ import annotations

import argparse
import configparser
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "DEPENDENCY_MAP.md"
COMMAND = "python scripts/dev/dependency_map.py"


# ---------------------------------------------------------------- the graph

def layers() -> dict[str, int]:
    """{subsystem: rank}, 0 = the top layer of the layers contract; siblings on one line share a rank."""
    config = configparser.ConfigParser()
    config.read(ROOT / ".importlinter", encoding="utf-8")
    lines = [line.strip() for line in config["importlinter:contract:layers"]["layers"].splitlines() if line.strip()]
    return {name.strip().removeprefix("engine."): rank for rank, line in enumerate(lines)
            for name in line.replace("|", ":").split(":")}


def edges() -> tuple[Counter, Counter, Counter]:
    """(modules per subsystem, imports per (subsystem, subsystem), imports per (subsystem.child, subsystem))."""
    import grimp

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    graph = grimp.build_graph("engine", exclude_type_checking_imports=True, cache_dir=None)
    modules: Counter = Counter()
    between: Counter = Counter()
    from_child: Counter = Counter()
    for module in graph.modules:
        parts = module.split(".")
        if len(parts) < 2:
            continue
        source = parts[1]
        modules[source] += 1
        child = parts[2] if len(parts) > 2 else "(package)"
        for imported in graph.find_modules_directly_imported_by(module):
            target = imported.split(".")
            if len(target) < 2 or target[1] == source:
                continue
            between[(source, target[1])] += 1
            from_child[(f"{source}.{child}", target[1])] += 1
    return modules, between, from_child


# ---------------------------------------------------------------- the page

def render() -> str:
    rank = layers()
    modules, between, from_child = edges()
    names = sorted(modules, key=lambda name: (rank.get(name, -1), name))
    upward = {(source, target) for source, target in between
              if source in rank and target in rank and rank[target] < rank[source]}

    def targets(counts: Counter, source: str) -> str:
        found = sorted(((target, n) for (s, target), n in counts.items() if s == source), key=lambda t: (-t[1], t[0]))
        return ", ".join(f"{target} {n}" + (" ↑" if (source.split(".")[0], target) in upward else "")
                         for target, n in found) or "—"

    importers: dict[str, set[str]] = defaultdict(set)
    for source, target in between:
        importers[target].add(source)
    out = ["# Dependency map of the engine", "",
           f"Generated from the code by `{COMMAND}`; never edit it by hand (tests/tooling/test_dependency_map.py",
           "fails when it is stale). Run-time imports only, the graph import-linter checks. *Layer*: the rank in the",
           "layers contract of `.importlinter` (0 = top; a subsystem outside the contract has none). An import marked",
           "↑ goes up a layer: each is one of the contract's listed exceptions. The numbers count module-to-module",
           "imports.", "",
           "## Subsystems", "",
           "| Subsystem | Layer | Modules | Imports (subsystem, imports) | Imported by |",
           "|---|---|---|---|---|"]
    for name in names:
        out.append(f"| {name} | {rank.get(name, '—')} | {modules[name]} | {targets(between, name)} | "
                   f"{len(importers[name])} |")
    for name in names:
        children = sorted({source for source, _ in from_child if source.split(".")[0] == name})
        if not children:
            continue
        out += ["", f"## {name}", "", "| Part | Imports |", "|---|---|"]
        out += [f"| {child.split('.', 1)[1]} | {targets(from_child, child)} |" for child in children]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="exit code 1 when docs/DEPENDENCY_MAP.md is stale")
    args = parser.parse_args(argv)
    text = render()
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(f"{OUT.relative_to(ROOT)} is stale: run {COMMAND}")
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"written {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
