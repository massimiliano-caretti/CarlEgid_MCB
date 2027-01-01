"""
PUB-NEG: every recorded result is published, the unfavourable ones too. Each folder under eval/results must be linked
by a row of docs/CLAIMS.md or docs/COMPARISONS.md (a link whose target is inside that folder: a claim, a description,
or a line of "Null and negative results"); a folder nobody links is a result kept out of sight.

    python scripts/ci/check_results_rows.py          exit 1, listing the folders without a row

Run by the fast stage of scripts/ci/verify.py.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "eval" / "results"
PAGES = (ROOT / "docs" / "CLAIMS.md", ROOT / "docs" / "COMPARISONS.md")
LINK = re.compile(r"\]\((?P<target>[^)\s]+)\)")


def linked_folders(pages=PAGES, results: Path = RESULTS) -> set[str]:
    """The folders of eval/results that a link of these pages points into."""
    found: set[str] = set()
    for page in pages:
        if not page.is_file():
            continue
        for match in LINK.finditer(page.read_text(encoding="utf-8")):
            target = (page.parent / match.group("target")).resolve()
            try:
                relative = target.relative_to(results.resolve())
            except ValueError:
                continue
            if relative.parts and target.exists():
                found.add(relative.parts[0])
    return found


def missing(pages=PAGES, results: Path = RESULTS) -> list[str]:
    folders = sorted(path.name for path in results.iterdir() if path.is_dir()) if results.is_dir() else []
    linked = linked_folders(pages, results)
    return [folder for folder in folders if folder not in linked]


def main() -> int:
    absent = missing()
    if absent:
        print("Result folders with no row in docs/CLAIMS.md or docs/COMPARISONS.md (publish them, unfavourable or not):")
        for folder in absent:
            print(f"  eval/results/{folder}")
        return 1
    print(f"every result folder has a row ({len(linked_folders())} folders)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
