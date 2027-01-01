"""
Numbers the items of TODO_LIST.md 1..N in file order and rewrites its counts table, so a removed or added item
never leaves a gap or a stale count.

    python scripts/dev/todo_renumber.py [--check] [path]

An item is a line `N. <mark> ID — text` (or `- <mark> ID — text`, the way to write a new one) between the first part
heading (`## 1.`) and the appendix (`## Appendix`); marks ⬜ ⚠️ ❓ 🚫. The appendix keeps its lines unnumbered. The
table between the counts markers has one row per part (`## N.`) and per phase (`### N.M`). --check: exit 1 when the
numbers or the table are not current (nothing written).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[2] / "docs" / "private" / "TODO_LIST.md"
MARKS = ("⬜", "⚠️", "❓", "🚫")
ITEM = re.compile(r"^(?:\d+\. |- )(⬜|⚠️|❓|🚫) ")
START, END = "<!-- counts:start -->", "<!-- counts:end -->"


# --------------------------------------------------------------------------- #
# Numbering: every item line of the parts gets the next number
# --------------------------------------------------------------------------- #
def renumber(lines: list[str]) -> tuple[list[str], list[tuple[str, int, str]]]:
    """The lines with the items numbered, and (section kind, number, mark) per item ('part' / 'phase' headings
    are recorded as (kind, 0, heading text))."""
    out, rows, number, inside = [], [], 0, False
    for line in lines:
        if line.startswith("## "):
            inside = bool(re.match(r"## \d+\.", line))
            if inside:
                rows.append(("part", 0, line[3:].strip()))
        elif inside and line.startswith("### "):
            rows.append(("phase", 0, line[4:].strip()))
        match = ITEM.match(line) if inside else None
        if match:
            number += 1
            line = f"{number}. {line[match.start(1):]}"
            rows.append(("item", number, match.group(1)))
        out.append(line)
    return out, rows


# --------------------------------------------------------------------------- #
# Counts table: one row per part and per phase
# --------------------------------------------------------------------------- #
def table(rows: list[tuple[str, int, str]]) -> list[str]:
    """The markdown table of the parts and phases: number range, items, items per mark."""
    sections: list[dict] = []
    for kind, number, value in rows:
        if kind in ("part", "phase"):
            sections.append({"kind": kind, "title": value, "numbers": [], "marks": dict.fromkeys(MARKS, 0)})
            continue
        part = next(section for section in reversed(sections) if section["kind"] == "part")
        for section in {id(sections[-1]): sections[-1], id(part): part}.values():   # its phase and its part
            section["numbers"].append(number)
            section["marks"][value] += 1
    head = ["| Part / phase | Numbers | Items | " + " | ".join(MARKS) + " |", "|---|---|---|---|---|---|---|"]
    body = []
    for section in sections:
        numbers = section["numbers"]
        span = f"{numbers[0]}-{numbers[-1]}" if numbers else "-"
        title = f"**{section['title']}**" if section["kind"] == "part" else section["title"]
        counts = " | ".join(str(section["marks"][mark]) for mark in MARKS)
        body.append(f"| {title} | {span} | {len(numbers)} | {counts} |")
    return head + body


def current(text: str) -> str:
    """The file text with fresh numbers and a fresh counts table."""
    lines, rows = renumber(text.split("\n"))
    if START not in lines or END not in lines:
        raise SystemExit(f"TODO_LIST: the markers {START} / {END} are missing")
    first, last = lines.index(START), lines.index(END)
    return "\n".join(lines[: first + 1] + table(rows) + lines[last:])


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
def main(argv: list[str]) -> int:
    check = "--check" in argv
    paths = [arg for arg in argv if not arg.startswith("--")]
    path = Path(paths[0]) if paths else DEFAULT
    text = path.read_text(encoding="utf-8")
    fresh = current(text)
    if check:
        if fresh != text:
            print(f"{path}: numbers or counts table out of date: run python scripts/dev/todo_renumber.py",
                  file=sys.stderr)
            return 1
        return 0
    if fresh != text:
        path.write_text(fresh, encoding="utf-8")
    items = sum(1 for kind, _, _ in renumber(fresh.split("\n"))[1] if kind == "item")
    print(f"{path}: {items} items numbered 1..{items}, counts table rewritten")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
