"""
L8.1: README.md and the user manual (docs/manual/*.md) say what CarlEgid does, never how well. A quality or speed
word, a percentage or an "N times faster" in their prose is allowed only on a line that points to docs/CLAIMS.md
(engine/maintenance/evaluation/claims.py covers the comparatives on the same pages; this is the stricter word list).
Code (fenced blocks, `inline`) is skipped: option values such as `--effort fast` or a mode named `accurate` are names,
not claims. A threshold of a rule ("kept only if at least 2 % faster") is skipped too: it says when CarlEgid does
something, not how well it does it, so it counts only inside a sentence that states the rule (if, when, only...).

The README describes no persons either: CarlEgid has only the Entity (CLAUDE.md, "Entity, not persons"). The manual
may speak of the people who use CarlEgid (quotas per person), never of synthetic persons or a personality.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
MANUAL = sorted((ROOT / "docs" / "manual").glob("*.md"))

QUALITY_OR_SPEED = re.compile(
    r"\b(?:fast|faster|fastest|quicker|quickest|best|better|worse|accurate|efficient|efficiently|instant|instantly|"
    r"blazing|superior|outperforms?|state[- ]of[- ]the[- ]art|high[- ]quality|excellent|powerful|lightning)\b"
    r"|\b\d+(?:\.\d+)?\s*%"
    r"|\b\d+(?:\.\d+)?\s*(?:x|×|times)\s+(?:faster|quicker|slower|less|fewer|more|smaller|cheaper|lower|higher)\b",
    re.IGNORECASE)
THRESHOLD = re.compile(
    r"\b(?:at\s+least|at\s+most|no\s+more\s+than)\s+\d+(?:\.\d+)?\s*(?:%|x|×|times)"
    r"(?:\s+(?:faster|slower|quicker|leaner|heavier|more|less|fewer|later|earlier|smaller|larger))?", re.IGNORECASE)
RULE_WORDS = re.compile(r"\b(?:if|when|where|until|unless|only|must|rule|kept)\b", re.IGNORECASE)
PERSONS = re.compile(r"\bsynthetic\s+persons?\b|\bpersons?\b|\bpersonalit(?:y|ies)\b", re.IGNORECASE)
SYNTHETIC_PERSONS = re.compile(r"\bsynthetic\s+persons?\b|\bpersonalit(?:y|ies)\b", re.IGNORECASE)
INLINE_CODE = re.compile(r"`[^`\n]*`")


def _blank(text: str) -> str:
    return re.sub(r"[^\n]", " ", text)


def _without_thresholds(text: str) -> str:
    """The thresholds of rules blanked (newlines kept, so a rule wrapped over two lines is still one phrase)."""
    def blank(match: re.Match) -> str:
        start = max(text.rfind(end, 0, match.start()) for end in (". ", ".\n", "\n\n"))
        return _blank(match.group(0)) if RULE_WORDS.search(text[start + 1:match.start()]) else match.group(0)
    return THRESHOLD.sub(blank, text)


def prose_lines(text: str) -> list[tuple[int, str]]:
    """(line number, text) of the prose: fenced blocks dropped, inline code and rule thresholds blanked."""
    kept, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            kept.append(None)
            continue
        kept.append(None if fenced else line)
    prose = _without_thresholds(INLINE_CODE.sub(lambda match: _blank(match.group(0)), "\n".join(
        line or "" for line in kept)))
    return [(number, line) for number, (line, original) in enumerate(zip(prose.split("\n"), kept), 1)
            if original is not None]


def unbacked_words(text: str) -> list[str]:
    return [f"{number}: {match.group(0)}" for number, line in prose_lines(text) if "CLAIMS.md" not in line
            for match in [QUALITY_OR_SPEED.search(line)] if match]


def person_words(text: str, pattern: re.Pattern = PERSONS) -> list[str]:
    return [f"{number}: {match.group(0)}" for number, line in prose_lines(text)
            for match in [pattern.search(line)] if match]


def test_the_readme_states_no_quality_or_speed_without_a_claims_link():
    assert unbacked_words(README.read_text(encoding="utf-8")) == []


def test_the_manual_states_no_quality_or_speed_without_a_claims_link():
    assert len(MANUAL) >= 8
    found = {page.name: unbacked_words(page.read_text(encoding="utf-8")) for page in MANUAL}
    assert {name: words for name, words in found.items() if words} == {}


def test_the_readme_describes_no_persons():
    assert person_words(README.read_text(encoding="utf-8")) == []


def test_the_manual_describes_no_synthetic_persons():
    found = {page.name: person_words(page.read_text(encoding="utf-8"), SYNTHETIC_PERSONS) for page in MANUAL}
    assert {name: words for name, words in found.items() if words} == {}


def test_the_checks_find_what_they_must_and_skip_code():
    text = ("CarlEgid is fast.\nIt answers 3x faster than before.\nIt saves 40 % of the memory.\n"
            "It is the best ([claims](docs/CLAIMS.md)).\nRun `--effort fast` or the `accurate` mode.\n"
            "```\nfast code block\n```\nFastAPI routes, a personal assistant, 4x upscaling.\n"
            "The synthetic persons sleep.\nA person rests.\n")
    assert unbacked_words(text) == ["1: fast", "2: 3x faster", "3: 40 %"]
    assert person_words(text) == ["10: synthetic persons", "11: person"]
    assert person_words(text, SYNTHETIC_PERSONS) == ["10: synthetic persons"]


def test_a_rule_threshold_is_not_a_claim_but_a_bare_number_is():
    text = ("A drafter stays on only where a measurement shows it at least 10% faster.\n"
            "It is kept only if it solved at\nleast 15% more of the runs, and at most 1.5 times later.\n"
            "CarlEgid trains at least 20% faster.\nIt is 10% faster.\n\nAt least 3x faster.\n"
            "```\nkept only if at least 5 % faster\n```\nIt is kept if at least 2 % faster, yet fast.\n")
    assert unbacked_words(text) == ["4: 20%", "5: 10%", "7: 3x faster", "11: fast"]
