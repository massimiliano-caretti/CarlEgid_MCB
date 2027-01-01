"""
L5.3 maintainability report per area: test coverage of every engine area, the least covered modules, and a split
plan for every file over the line limit (tests/support/structure_allowlist.json). Writes docs/MAINTAINABILITY.md.

  COVERAGE_FILE=/tmp/x/.coverage python -m pytest -q -p no:cacheprovider --cov=engine --cov-report= \\
      tests/unit tests/tooling tests/integration/robustness tests/interface        (about 70 min, no GPU)
  COVERAGE_FILE=/tmp/x/.coverage python -m coverage json -o /tmp/x/cov.json
  python scripts/dev/maintainability_report.py --coverage /tmp/x/cov.json [--coverage more.json] [--out FILE]

Coverage is line coverage of the test process. Code that runs in another process is not seen (SUBPROCESS: the
sandbox helpers run in the sandbox's Python, often another environment): it is reported apart, never as uncovered.
The module map is docs/DEPENDENCY_MAP.md (scripts/dev/dependency_map.py).
Split plan: the file's own sections (`# ---` banners with a title, else its top-level classes / functions) grouped
in order into parts of at most PART_LINES, each part named after its sections: a plan to review, never applied.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST = ROOT / "tests" / "support" / "structure_allowlist.json"
TARGET = 80.0                              # the L5.3 gate: line coverage per area
PART_LINES = 450                           # a split part at most this long (the code limit is 600)
LOW = 60.0                                 # a module under this (and big enough) is listed
LOW_MIN_STATEMENTS = 80
SUBPROCESS = ("sandbox/helpers/",                          # the sandbox's own Python (often another environment)
              "sandbox/network/relay.py",                  # started inside the sandbox before the command
              "coding/runtime_trace/py_tracer.py",          # runs inside the traced program
              "llm/activation_steering/worker.py", "llm/activation_steering/cli.py",
              "llm/activation_steering/steer_core.py",      # the steering worker, in the Python with torch
              "llm/activation_steering/decode_loop.py", "llm/activation_steering/decode_linears.py",
              "llm/activation_steering/int4_gemv.py", "llm/activation_steering/int4_triton.py")
BANNER = re.compile(r"^# ?[-=]{10,}")
# L5.3b: the files over the limit that run in another process are kept whole on purpose (owner's decision), with why
KEPT_WHOLE = {
    "engine/sandbox/helpers/": (
        "it runs in the agent's own Python inside the task sandbox, not in the engine: the engine starts the helper by "
        "its file path, and the helper (or the agent's script) finds the pylib modules by their folder on sys.path / "
        "PYTHONPATH (engine/tools/code/math.py, execution.py, domains/science/mathematics): they are read by file, "
        "outside the engine package, often by another environment, and a split would move code that Python must find "
        "at a fixed place"),
    "engine/coding/runtime_trace/py_tracer.py": (
        "a standalone script copied, alone, next to the traced program and run inside it "
        "(engine/coding/runtime_trace/__init__.py): it imports nothing of CarlEgid and must stay one file"),
}


def area_of(relative: str) -> str:
    parts = relative.split("/")
    return parts[0] if len(parts) > 1 else "(top level)"


def coverage_rows(runs: list[dict]) -> list[tuple[str, int, int]]:
    """(module, statements, covered) with the executed lines of every run joined (a full run plus a targeted one)."""
    statements: dict[str, int] = {}
    executed: dict[str, set[int]] = defaultdict(set)
    for data in runs:
        for name, value in data.get("files", {}).items():
            relative = name.replace("\\", "/").split("engine/", 1)[-1]
            statements[relative] = max(statements.get(relative, 0), value["summary"]["num_statements"])
            executed[relative] |= set(value.get("executed_lines") or [])
    return [(relative, count, min(count, len(executed[relative]))) for relative, count in statements.items()]


def area_table(rows: list[tuple[str, int, int]]) -> list[str]:
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    apart = [0, 0, 0]
    for relative, statements, covered in rows:
        bucket = apart if relative.startswith(SUBPROCESS) else totals[area_of(relative)]
        bucket[0] += statements
        bucket[1] += covered
        bucket[2] += 1
    lines = ["| Area | Coverage | Statements | Files | Gate (>= 80 %) |", "|---|---|---|---|---|"]
    measured = [0, 0]
    for area, (statements, covered, files) in sorted(totals.items(), key=lambda kv: kv[1][1] / max(1, kv[1][0])):
        if not statements or area == "(top level)":              # main.py / launch.py: entry points only
            continue
        percent = covered / statements * 100
        measured[0] += statements
        measured[1] += covered
        lines.append(f"| {area} | {percent:.1f} % | {statements} | {files} | {'ok' if percent >= TARGET else 'MISS'} |")
    total = measured[1] / max(1, measured[0]) * 100
    lines.append(f"| **all measured** | **{total:.1f} %** | {measured[0]} | | {'ok' if total >= TARGET else 'MISS'} |")
    if apart[0]:
        lines.append(f"| run in another process (SUBPROCESS, not measurable here) | {apart[1] / apart[0] * 100:.1f} % seen | "
                     f"{apart[0]} | {apart[2]} | apart |")
    return lines


def low_modules(rows: list[tuple[str, int, int]], limit: int = 30) -> list[str]:
    low = sorted((covered / statements * 100, statements, relative) for relative, statements, covered in rows
                 if statements >= LOW_MIN_STATEMENTS and not relative.startswith(SUBPROCESS)
                 and covered / statements * 100 < LOW)
    lines = ["| Module | Coverage | Statements |", "|---|---|---|"]
    lines += [f"| engine/{relative} | {percent:.1f} % | {statements} |" for percent, statements, relative in low[:limit]]
    if len(low) > limit:
        lines.append(f"| ... {len(low) - limit} more | | |")
    return lines


def sections(path: Path) -> list[tuple[str, int, int]]:
    """(title, first line, last line) of the file's banner sections, else of its top-level definitions."""
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    marks = []
    for index in range(len(lines) - 2):
        if BANNER.match(lines[index]) and BANNER.match(lines[index + 2]) and lines[index + 1].startswith("#"):
            title = lines[index + 1].strip("# ").strip()
            if title:
                marks.append((title, index + 1))
    if len(marks) < 2:
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return []
        marks = [(getattr(node, "name", type(node).__name__), node.lineno) for node in tree.body
                 if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))]
    spans = []
    for index, (title, start) in enumerate(marks):
        end = marks[index + 1][1] - 1 if index + 1 < len(marks) else len(lines)
        spans.append((title, start, end))
    return spans


def split_plan(path: Path) -> list[str]:
    parts: list[list[tuple[str, int, int]]] = [[]]
    for span in sections(path):
        current = parts[-1]
        if current and span[2] - current[0][1] + 1 > PART_LINES:
            parts.append([])
        parts[-1].append(span)
    plan = []
    for part in parts:
        if part:
            titles = ", ".join(title for title, _, _ in part[:4]) + (" ..." if len(part) > 4 else "")
            plan.append(f"lines {part[0][1]}-{part[-1][2]} ({part[-1][2] - part[0][1] + 1}): {titles}")
    return plan


def oversized() -> list[str]:
    listed = json.loads(ALLOWLIST.read_text(encoding="utf-8")).get("files", {})
    lines = []
    for name, limit in sorted(listed.items(), key=lambda kv: -kv[1]):
        path = ROOT / name
        if not name.startswith("engine/") or not path.exists() or path.suffix != ".py":
            continue
        now = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
        reason = next((why for prefix, why in KEPT_WHOLE.items() if name.startswith(prefix)), None)
        if reason:
            lines.append(f"- `{name}`: {now} lines (listed {limit}); kept whole: {reason}")
            continue
        plan = split_plan(path)
        lines.append(f"- `{name}`: {now} lines (listed {limit}); {len(plan)} parts")
        lines += [f"    - {step}" for step in plan]
    return lines


def report(runs: list[dict]) -> str:
    version = (ROOT / "config" / "VERSION").read_text(encoding="utf-8").strip()
    out = ["# Maintainability per area (L5.3)", "",
           f"Generated on {date.today().isoformat()} at {version} by scripts/dev/maintainability_report.py (its "
           "docstring has the commands). Module map: docs/DEPENDENCY_MAP.md.", ""]
    if not runs:
        out += ["Coverage: not measured in this run (pass --coverage).", ""]
    else:
        rows = coverage_rows(runs)
        out += ["## Line coverage per area", "", *area_table(rows), "",
                f"## Least covered modules (under {LOW:.0f} %, at least {LOW_MIN_STATEMENTS} statements)", "",
                *low_modules(rows), ""]
    out += [f"## Split plans for the files over the line limit (parts of at most {PART_LINES} lines)", "",
            "Engine files still over the limit. Those that run in another process are kept whole on purpose (L5.3b, "
            "the owner's decision): each says why; the others get a plan to review, never applied by this script.",
            "", *oversized(), ""]
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--coverage", type=Path, action="append", default=[],
                        help="coverage json (python -m coverage json); repeatable: their executed lines are joined")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "MAINTAINABILITY.md")
    args = parser.parse_args()
    runs = [json.loads(path.read_text(encoding="utf-8")) for path in args.coverage]
    args.out.write_text(report(runs), encoding="utf-8")
    print(f"written {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
