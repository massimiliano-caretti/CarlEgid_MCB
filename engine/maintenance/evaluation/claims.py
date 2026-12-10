"""
The claims ledger check (TODO.md LAUNCH PLAN rule R6, L0.3): every public sentence about CarlEgid's quality or speed
lives in docs/CLAIMS.md as a bullet that links to a recorded public result (eval/results/<plan>/<run>.json), and the
result must still belong to its plan as written now (ledger.current). No link, no claim; a broken or stale link fails
CI.

A claim bullet:   - <the claim, with its number and interval> ([result](../eval/results/<plan>/<run>.json))
Lines that are not bullets (headings, the rules, notes) are free text.

The public pages are README.md and the user manual, docs/manual/*.md (L8.1); tests/tooling/test_readme_wording.py
holds the stricter word list for the same pages.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from engine.maintenance.evaluation import ledger, plans

CLAIMS = plans.ROOT / "docs" / "CLAIMS.md"
# L8.1: the README and every page of the user manual are public pages
MANUAL = tuple(sorted((plans.ROOT / "docs" / "manual").glob("*.md")))
PUBLIC_PAGES = (plans.ROOT / "README.md", *MANUAL)
COMPARATIVE = re.compile(r"\b(?:faster than|slower than|better than|outperforms?|beats|state[- ]of[- ]the[- ]art|"
                         r"the (?:best|fastest|most accurate)|più veloce di|migliore di|il migliore)\b", re.IGNORECASE)
LINK = re.compile(r"\]\((?P<path>[^)\s]+\.json)\)")
# L4.4: a public page never claims experience, feeling or consciousness (docs/CLAIMS.md "Words")
EXPERIENCE = re.compile(r"\b(?:(?:is|are|truly|really)\s+(?:conscious|sentient|self-aware)|(?:truly|really|genuinely)\s+"
                        r"(?:feels?|suffers?|experiences?)|has\s+(?:real\s+)?feelings|real\s+emotions|conscious\s+"
                        r"(?:being|mind|machine)|psychologically\s+(?:valid|accurate|faithful)|è\s+cosciente|"
                        r"prova\s+(?:davvero|realmente)|emozioni\s+(?:vere|reali)|sente\s+davvero)\b", re.IGNORECASE)


def problems(path: Path = CLAIMS, folder: Path = plans.PLANS) -> list[str]:
    """What is wrong with the claims ([] = every claim links to a current recorded result)."""
    if not path.is_file():
        return [f"{path} is missing"]
    found = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.lstrip().startswith(("- ", "* ")):
            continue
        links = [match.group("path") for match in LINK.finditer(line)]
        if not links:
            found.append(f"line {number}: a claim without a result link")
            continue
        for link in links:
            target = (path.parent / link).resolve()
            if not target.is_file():
                found.append(f"line {number}: {link} does not exist")
                continue
            try:
                entry = json.loads(target.read_text(encoding="utf-8"))
                plan = plans.load(str(entry["provenance"]["plan"]), folder)
            except (ValueError, KeyError, plans.PlanError) as exc:
                found.append(f"line {number}: {link} is not a recorded result of a valid plan ({exc})")
                continue
            if entry["provenance"].get("pre_registered") is False:   # transcribed runs made before the plan
                found.append(f"line {number}: {link} was not run under its plan (pre_registered: false)")
            elif not ledger.current(entry, plan):
                found.append(f"line {number}: {link} was recorded under an earlier version of its plan")
    return found


def page_label(page: Path) -> str:
    """The page as the reports name it: its path in the repository (two pages are called README.md)."""
    try:
        return page.resolve().relative_to(plans.ROOT.resolve()).as_posix()
    except ValueError:
        return page.name


def unbacked_comparatives(pages=PUBLIC_PAGES) -> list[str]:
    """Comparative or superlative sentences of the public pages that do not point to docs/CLAIMS.md (rule R6)."""
    found = []
    for page in pages:
        for number, line in enumerate(page.read_text(encoding="utf-8").splitlines(), 1):
            if COMPARATIVE.search(line) and "CLAIMS.md" not in line:
                found.append(f"{page_label(page)}:{number}: {line.strip()[:100]}")
    return found


def experience_claims(pages=PUBLIC_PAGES) -> list[str]:
    """Sentences of the public pages claiming experience or consciousness for the persons (L4.4: functional states)."""
    found = []
    for page in pages:
        for number, line in enumerate(page.read_text(encoding="utf-8").splitlines(), 1):
            if EXPERIENCE.search(line):
                found.append(f"{page_label(page)}:{number}: {line.strip()[:100]}")
    return found
