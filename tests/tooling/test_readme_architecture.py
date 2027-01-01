"""
C6: every folder the README's architecture names exists, and every versioned path its "What / Where" table gives
exists too. The README was realigned with the code on 2026-11-07; a folder moved or renamed since fails here.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDER = re.compile(r"(?<![\w./-])([a-z_]+)/")
TABLE_PATH = re.compile(r"`([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*/?)`")


def _section(title: str) -> str:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    start = text.index(f"\n## {title}\n")
    end = text.find("\n## ", start + 1)
    return text[start:end if end > 0 else len(text)]


def _architecture_folders() -> dict[str, list[str]]:
    """{'interface': [...], 'engine': [...]}: the diagram's left column is the interface, the right one the engine."""
    diagram = _section("Architecture").split("```")[1]
    found: dict[str, list[str]] = {"interface": [], "engine": []}
    column = next(line.index("engine/") for line in diagram.splitlines() if "engine/" in line)
    for line in diagram.splitlines():
        left, _, right = line.partition("──HTTP/SSE──▶") if "──" in line else (line[:column], "", line[column:])
        found["interface"] += FOLDER.findall(left)
        outer = FOLDER.findall(re.sub(r"\([^)]*\)", "", right))
        found["engine"] += outer                      # "(personality/, ...)" are folders of the line's first one
        found["engine"] += [f"{outer[0]}/{inner}" for group in re.findall(r"\(([^)]*)\)", right)
                            for inner in FOLDER.findall(group) if outer]
    return found


def test_the_diagram_names_folders():
    """Without this a diagram the parser no longer reads would pass every check below."""
    found = _architecture_folders()
    assert {"interface", "css", "js"} <= set(found["interface"])
    assert {"engine", "api", "agents", "tools", "llm", "core"} <= set(found["engine"])


def test_every_folder_of_the_architecture_exists():
    missing = []
    for side, names in _architecture_folders().items():
        for name in names:
            path = ROOT / name if name == side else ROOT / side / name
            if not path.is_dir():
                missing.append(f"{side}: {name}/")
    assert missing == []


def test_every_versioned_path_of_the_table_exists():
    rows = [line for line in _section("Architecture").splitlines()
            if line.startswith("|") and line.rstrip().endswith("| yes |")]
    assert rows, "the table of versioned paths was not found"
    paths = [path for row in rows for path in TABLE_PATH.findall(row) if "/" in path and "*" not in path]
    assert len(paths) >= 5
    assert [path for path in paths if not (ROOT / path).exists()] == []
