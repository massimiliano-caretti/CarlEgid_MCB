"""
The acceptance check of the football agent's report (engine/agents/delegation/acceptance.py report_check): the play
the tools computed reaches the person whole. Live 2026-11-08: the column of Il 13 had 13 events and the report listed
8 of them ("tutte le 8 partite"), with the right chance; the slip's picks were once swapped for others.

  problems(report, outputs) -> [] when the report holds, for the latest football_slip / football_pools result:
      every played event (both teams named), the chance of the whole play, and the help line of the disclaimer
A failed check gets the run's one retry with these problems as its note.
"""

from __future__ import annotations

import re
import unicodedata

HELP_LINE = "800 558 822"
ROW = re.compile(r"^\|\s*\d+\s*\|\s*(?P<home>[^|]+?)\s+-\s+(?P<away>[^|(]+?)\s*(?:\([^|]*\))?\s*\|", re.MULTILINE)
CHANCE = re.compile(r"\*\*Chance that (?:the whole slip|this play) wins[^*]*?:\s*(?P<value>[\d.]+%)")


def _plain(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    folded = re.sub(r"(?<=\d),(?=\d)", ".", folded)            # "0,018%" (Italian) is "0.018%"
    return re.sub(r"[^a-z0-9%.]+", " ", folded)


def _numbers(text: str) -> set[str]:
    """Every number of a text without thousands separators ("5.415" and "5415" alike)."""
    return {n.replace(".", "") for n in re.findall(r"\d[\d.]*", text)} | set(re.findall(r"\d+\.\d+", text))


def _named(team: str, text: str) -> bool:
    """The team in the report, as on the coupon ("Barcellona") or as in the archive ("Barcelona")."""
    from engine.domains.everyday.football.totocalcio import ITALIAN

    names = [team, ITALIAN.get(team.strip().lower(), "")]
    return any(name and f" {_plain(name).strip()} " in f" {text} " for name in names)


def _played(output: str) -> list[tuple[str, str]]:
    """The events of the play's own table (the first table after 'The slip' / 'The column')."""
    start = max(output.find("## The slip"), output.find("## The column"))
    if start < 0:
        return []
    table = output[start:output.find("\n\n**", start) if "\n\n**" in output[start:] else None]
    return [(m["home"].strip(), m["away"].strip()) for m in ROW.finditer(table)]


def problems(report: str, outputs: list[str]) -> list[str]:
    computed = [o for o in outputs if str(o).startswith("Present THIS")]
    if not computed:
        return []
    output = str(computed[-1])
    text = _plain(report)
    found: list[str] = []
    missing = [f"{home} - {away}" for home, away in _played(output) if not (_named(home, text) and _named(away, text))]
    if missing:
        found.append(f"the report leaves out {len(missing)} played event(s) of the computed play: "
                     f"{'; '.join(missing)}. Copy the play's table as the tool wrote it (every row, same signs).")
    chance = CHANCE.search(output)
    if chance:
        value = chance["value"].rstrip("%")
        one_in = re.search(r"\(1 in ([\d.]+)\)", output[chance.end():chance.end() + 80])
        said = value in text or value.rstrip("0").rstrip(".") in text or (
            one_in is not None and one_in.group(1).replace(".", "") in _numbers(text))
        if not said:
            found.append(f"the chance of the whole play ({chance['value']}) is missing: give it as the tool wrote it.")
    if HELP_LINE.replace(" ", "") not in re.sub(r"\s", "", report or ""):
        found.append(f"the disclaimer's help line ({HELP_LINE}) is missing: end with the tool's DISCLAIMER.")
    return found


__all__ = ["problems"]
