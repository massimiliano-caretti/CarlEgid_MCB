"""Cleaning: duplicates (DOI, arXiv id, title + year), missing required fields, normalised values, merging."""

from __future__ import annotations

import re

from engine.domains.science.academic.bibliography.common import (
    CONTAINERS, DOI_PREFIX, REQUIRED, arxiv_id, normal_doi, plain, year_of,
)
from engine.domains.science.academic.bibliography.formats import make_key


# --------------------------------------------------------------------------- #
# Cleaning
# --------------------------------------------------------------------------- #

def _identity(entry: dict) -> list[str]:
    ids = []
    doi = normal_doi(entry["fields"].get("doi", ""))
    if doi:
        ids.append("doi:" + doi)
    arxiv = arxiv_id(entry)
    if arxiv:
        ids.append("arxiv:" + arxiv.lower())
    title = plain(entry["fields"].get("title", ""))
    if len(title) > 12:
        ids.append(f"title:{title}|{year_of(entry)}")
    return ids


def duplicate_groups(entries: list[dict]) -> list[list[int]]:
    """Indexes of the entries that describe the same work (same DOI, arXiv id or title + year), in file order."""
    parent = list(range(len(entries)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen: dict[str, int] = {}
    for index, entry in enumerate(entries):
        for identity in _identity(entry):
            if identity in seen:
                parent[find(index)] = find(seen[identity])
            else:
                seen[identity] = index
    groups: dict[int, list[int]] = {}
    for index in range(len(entries)):
        groups.setdefault(find(index), []).append(index)
    return [sorted(group) for group in groups.values() if len(group) > 1]


def missing_fields(entry: dict) -> list[str]:
    fields = entry["fields"]
    return [need for need in REQUIRED.get(entry["type"], ())
            if not any(str(fields.get(name) or "").strip() for name in need.split("|"))]


def clean(entries: list[dict], merge: bool = False) -> dict:
    """
    Normalised copies of the entries and the report: {"entries", "changes", "missing", "problems", "duplicates",
    "merged_keys"}. Nothing is invented: a missing field stays missing (listed).
    """
    cleaned, changes, missing, problems = [], [], {}, []
    keys_seen: dict[str, int] = {}
    for entry in entries:
        fields = {name: " ".join(str(value).split()) for name, value in entry["fields"].items()}
        new = {"type": entry["type"].lower(), "key": entry["key"].strip(), "fields": fields, "line": entry.get("line")}
        key = new["key"]
        if not key:
            new["key"] = make_key(new, len(cleaned) + 1)
            changes.append(f"{new['key']}: no key, '{new['key']}' given")
        if new["key"] in keys_seen:
            problems.append(f"{new['key']}: the same key is used twice (lines {keys_seen[new['key']]} and "
                            f"{entry.get('line')})")
        keys_seen.setdefault(new["key"], entry.get("line") or 0)
        url = fields.get("url", "")
        if not fields.get("doi") and re.match(r"https?://(?:dx\.)?doi\.org/", url, re.IGNORECASE):
            fields["doi"] = url
            changes.append(f"{new['key']}: DOI taken from the doi.org URL")
        if fields.get("doi"):
            doi = normal_doi(fields["doi"])
            if not doi:
                problems.append(f"{new['key']}: malformed DOI {fields['doi']!r}")
            elif doi != fields["doi"]:
                bare = DOI_PREFIX.sub("", fields["doi"]).strip().rstrip(".")
                if bare != fields["doi"]:
                    changes.append(f"{new['key']}: DOI {fields['doi']!r} -> {bare!r}")
                fields["doi"] = bare
        pages = fields.get("pages", "")
        fixed = re.sub(r"\s*(?:–|—|-{1,3})\s*", "--", pages)
        if pages and fixed != pages:
            fields["pages"] = fixed
            changes.append(f"{new['key']}: pages {pages!r} -> {fixed!r}")
        if fields.get("year") and not re.fullmatch(r"\d{4}", fields["year"]):
            problems.append(f"{new['key']}: year {fields['year']!r} is not a 4-digit year")
        title = fields.get("title", "")
        letters = re.sub(r"[^A-Za-z]", "", title)
        if len(letters) > 15 and letters.isupper():
            problems.append(f"{new['key']}: the title is all in capitals")
        if new["type"] not in REQUIRED:
            problems.append(f"{new['key']}: entry type @{new['type']} is not a standard BibTeX / BibLaTeX type")
        need = missing_fields(new)
        if need:
            missing[new["key"]] = need
        cleaned.append(new)
    groups = duplicate_groups(cleaned)
    duplicates = [[cleaned[i]["key"] for i in group] for group in groups]
    merged_keys: dict[str, str] = {}
    if merge and groups:
        drop = set()
        for group in groups:
            keep = cleaned[group[0]]
            for index in group[1:]:
                other = cleaned[index]
                has_container = any(keep["fields"].get(n) for n in CONTAINERS)
                for name, value in other["fields"].items():
                    if not (has_container and name in CONTAINERS):
                        keep["fields"].setdefault(name, value)
                merged_keys[other["key"]] = keep["key"]
                drop.add(index)
        for group in groups:                       # the kept entries may have received the missing fields
            keep = cleaned[group[0]]
            if keep["key"] in missing:
                still = missing_fields(keep)
                if still:
                    missing[keep["key"]] = still
                else:
                    missing.pop(keep["key"])
            for index in group[1:]:
                missing.pop(cleaned[index]["key"], None)
        cleaned = [entry for index, entry in enumerate(cleaned) if index not in drop]
    return {"entries": cleaned, "changes": changes, "missing": missing, "problems": problems,
            "duplicates": duplicates, "merged_keys": merged_keys}
