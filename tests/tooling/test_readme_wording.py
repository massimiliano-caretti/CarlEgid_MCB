"""
L8.1: README.md says what CarlEgid does, never how well. A quality or speed word, a percentage or an "N times
faster" in its prose is allowed only on a line that points to docs/CLAIMS.md (engine/maintenance/evaluation/claims.py
covers the comparatives; this is the stricter word list for the README alone). Code (fenced blocks, `inline`) is
skipped: option values such as `--effort fast` or a mode named `accurate` are names, not claims.

The README describes no persons either: CarlEgid has only the Entity (CLAUDE.md, "Entity, not persons").
"""

from __future__ import annotations

import re
from pathlib import Path

README = Path(__file__).resolve().parents[2] / "README.md"

QUALITY_OR_SPEED = re.compile(
    r"\b(?:fast|faster|fastest|quicker|quickest|best|better|worse|accurate|efficient|efficiently|instant|instantly|"
    r"blazing|superior|outperforms?|state[- ]of[- ]the[- ]art|high[- ]quality|excellent|powerful|lightning)\b"
    r"|\b\d+(?:\.\d+)?\s*%"
    r"|\b\d+(?:\.\d+)?\s*(?:x|×|times)\s+(?:faster|quicker|slower|less|fewer|more|smaller|cheaper|lower|higher)\b",
    re.IGNORECASE)
PERSONS = re.compile(r"\bsynthetic\s+persons?\b|\bpersons?\b|\bpersonalit(?:y|ies)\b", re.IGNORECASE)
INLINE_CODE = re.compile(r"`[^`]*`")


def prose_lines(text: str) -> list[tuple[int, str]]:
    """(line number, text) of the prose: fenced blocks dropped, inline code blanked."""
    lines, fenced = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if not fenced:
            lines.append((number, INLINE_CODE.sub(" ", line)))
    return lines


def unbacked_words(text: str) -> list[str]:
    return [f"{number}: {match.group(0)}" for number, line in prose_lines(text) if "CLAIMS.md" not in line
            for match in [QUALITY_OR_SPEED.search(line)] if match]


def person_words(text: str) -> list[str]:
    return [f"{number}: {match.group(0)}" for number, line in prose_lines(text)
            for match in [PERSONS.search(line)] if match]


def test_the_readme_states_no_quality_or_speed_without_a_claims_link():
    assert unbacked_words(README.read_text(encoding="utf-8")) == []


def test_the_readme_describes_no_persons():
    assert person_words(README.read_text(encoding="utf-8")) == []


def test_the_checks_find_what_they_must_and_skip_code():
    text = ("CarlEgid is fast.\nIt answers 3x faster than before.\nIt saves 40 % of the memory.\n"
            "It is the best ([claims](docs/CLAIMS.md)).\nRun `--effort fast` or the `accurate` mode.\n"
            "```\nfast code block\n```\nFastAPI routes, a personal assistant, 4x upscaling.\n"
            "The synthetic persons sleep.\nA person rests.\n")
    assert unbacked_words(text) == ["1: fast", "2: 3x faster", "3: 40 %"]
    assert person_words(text) == ["10: synthetic persons", "11: person"]
