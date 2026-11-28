"""The counts the documentation states (domain agents, their families, the built-in specialists), derived from the
registry, so no README or manual can fall behind the code.

    python scripts/dev/doc_counts.py            # the counts, and every stale one in the dev docs (exit 1 if any)

The public README and manual live only in the export (~/PYTHON CODE/CarlEgid_export, written by hand there):
sync_export.py stamps the counts into them on every sync (stamp_tree) and --check-private fails on a stale one.
In the dev tree the living docs (README.md, docs/*.md) are checked by tests/tooling/test_doc_counts.py; dated
reviews and reports (a date or REPORT / REVIEW / AUDIT / EVAL / BENCH in the name) record the state of their day and
are left as written.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

DEV = Path(__file__).resolve().parents[2]
WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen twenty").split()
NUMBER = r"(?<![\d.,])(\d+|" + "|".join(WORDS) + r")(?![.,]\d)"   # never a section number ("4.9 Specialists")
# what -> the phrase that states it (group 1 = the number)
PHRASES = {
    "domain_agents": re.compile(rf"\b{NUMBER} (?:built-in )?domain agents\b", re.IGNORECASE),
    "families": re.compile(rf"\bdomain agents in {NUMBER} families\b", re.IGNORECASE),
    "specialists": re.compile(rf"\b{NUMBER} (?:built-in |general )?specialists\b", re.IGNORECASE),
}
HISTORICAL = re.compile(r"\d{4}-\d{2}-\d{2}|REPORT|REVIEW|AUDIT|EVAL|BENCH|^R\d", re.IGNORECASE)
EXPORT_DOCS = ("README.md", "docs/manual")          # the export's hand-written docs


def counts() -> dict[str, int]:
    """The registry's numbers: built-in domain agents (BUILTIN_MODULES, the opt-in ones excluded), their family
    folders (engine/domains/<family>/), the built-in specialists (specialists.ORDER)."""
    if str(DEV) not in sys.path:
        sys.path.insert(0, str(DEV))
    from engine.agents.specialists.specialists import ORDER
    from engine.domains.framework.registry import BUILTIN_MODULES

    return {"domain_agents": len(BUILTIN_MODULES),
            "families": len({module.split(".")[2] for module in BUILTIN_MODULES}),
            "specialists": len(ORDER)}


def _value(word: str) -> int:
    return int(word) if word.isdigit() else WORDS.index(word.lower())


def stale(text: str, real: dict[str, int]) -> list[tuple[int, str, int]]:
    """(line, stated phrase, real number) of every count the text states wrong."""
    found = []
    for what, phrase in PHRASES.items():
        for match in phrase.finditer(text):
            if _value(match.group(1)) != real[what]:
                found.append((text.count("\n", 0, match.start()) + 1, match.group(0), real[what]))
    return sorted(found)


def stamp(text: str, real: dict[str, int]) -> str:
    """The text with every stated count set to the real one (a number word stays a word, a digit a digit)."""
    for what, phrase in PHRASES.items():
        def fix(match: re.Match, what: str = what) -> str:
            word, number = match.group(1), real[what]
            new = str(number) if word.isdigit() or number >= len(WORDS) else WORDS[number]
            new = new.capitalize() if word[:1].isupper() else new
            start = match.start(1) - match.start(0)
            return match.group(0)[:start] + new + match.group(0)[start + len(word):]
        text = phrase.sub(fix, text)
    return text


def living_docs(root: Path = DEV) -> list[Path]:
    """README.md and docs/*.md of the dev tree, without the dated reviews and reports."""
    docs = [root / "README.md"] + sorted((root / "docs").glob("*.md"))
    return [path for path in docs if path.is_file() and not HISTORICAL.search(path.stem)]


def export_docs(root: Path) -> list[Path]:
    """The export's README.md and docs/manual/**/*.md."""
    out = []
    for name in EXPORT_DOCS:
        path = root / name
        out += sorted(path.rglob("*.md")) if path.is_dir() else [path] if path.is_file() else []
    return out


def stamp_tree(paths: list[Path], real: dict[str, int]) -> int:
    """Stamps the real counts into the files; how many files changed."""
    changed = 0
    for path in paths:
        text = path.read_text(encoding="utf-8")
        new = stamp(text, real)
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed += 1
    return changed


def report(paths: list[Path], real: dict[str, int], root: Path) -> list[str]:
    """"path:line: stated (real N)" of every stale count."""
    return [f"{path.relative_to(root)}:{line}: {said} (real {number})" for path in paths
            for line, said, number in stale(path.read_text(encoding="utf-8"), real)]


def main() -> int:
    real = counts()
    print(real)
    hits = report(living_docs(), real, DEV)
    for hit in hits:
        print("STALE COUNT", hit)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
