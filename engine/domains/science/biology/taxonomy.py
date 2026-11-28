"""
Taxonomy: the NCBI Taxonomy offline, and the public biodiversity databases online (declared services).

Offline: the user downloads NCBI's taxdump (taxdump.tar.gz, public domain) once and unpacks names.dmp and nodes.dmp
into biology.taxonomy_dir. The first lookup builds a compact SQLite index in CarlEgid's own data folder
(<data>/biology/taxonomy.sqlite: scientific and common names, parent and rank of every node; a one-time job of a few
minutes; the user's folder is only read) and every later lookup is instant: name -> taxid (exact, then prefix), the full lineage with ranks, the children count.

Online (the tool calls engine/domains/framework/online.ensure_online first; public, anonymous reads):
  gbif      species match (backbone taxonomy, confidence and match type) and occurrence records (count, a sample
            with coordinates, date, basis of record; optional country filter)
  col       Catalogue of Life (ChecklistBank, the latest release "3LR"): accepted name, status, classification
  obis      Ocean Biodiversity Information System: marine occurrence records (count, coordinates, depth, date)
Every answer gives the URL of each item for the citations.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

from engine.domains.science.biology.numeric import BiologyError

INDEX_NAME = "taxonomy.sqlite"
NAME_CLASSES = ("scientific name", "genbank common name", "common name", "synonym", "equivalent name")
GBIF_MATCH = "https://api.gbif.org/v1/species/match"
GBIF_OCCURRENCES = "https://api.gbif.org/v1/occurrence/search"
COL_SEARCH = "https://api.checklistbank.org/dataset/3LR/nameusage/search"
OBIS_OCCURRENCES = "https://api.obis.org/v3/occurrence"


# --------------------------------------------------------------------------- #
# NCBI taxdump, offline
# --------------------------------------------------------------------------- #

def _split(line: str) -> list[str]:
    return [part.strip() for part in line.rstrip("\t|\n").split("\t|\t")]


def build_index(folder: Path, target: Path) -> Path:
    """names.dmp + nodes.dmp of `folder` -> the SQLite index `target` (rebuilt when the dump is newer)."""
    folder, target = Path(folder), Path(target)
    names, nodes = folder / "names.dmp", folder / "nodes.dmp"
    if not names.is_file() or not nodes.is_file():
        raise BiologyError(f"names.dmp and nodes.dmp not found in {folder}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.stat().st_mtime >= max(names.stat().st_mtime, nodes.stat().st_mtime):
        return target
    partial = target.with_suffix(".building")
    if partial.exists():
        partial.unlink()                       # CarlEgid's own half-built index (its data folder) of an interrupted run
    connection = sqlite3.connect(partial)
    try:
        connection.execute("CREATE TABLE nodes (taxid INTEGER PRIMARY KEY, parent INTEGER, rank TEXT)")
        connection.execute("CREATE TABLE names (taxid INTEGER, name TEXT COLLATE NOCASE, class TEXT)")
        with nodes.open(encoding="utf-8", errors="replace") as handle:
            batch = []
            for line in handle:
                parts = _split(line)
                if len(parts) >= 3:
                    batch.append((int(parts[0]), int(parts[1]), parts[2]))
                if len(batch) >= 50_000:
                    connection.executemany("INSERT INTO nodes VALUES (?, ?, ?)", batch)
                    batch = []
            connection.executemany("INSERT INTO nodes VALUES (?, ?, ?)", batch)
        with names.open(encoding="utf-8", errors="replace") as handle:
            batch = []
            for line in handle:
                parts = _split(line)
                if len(parts) >= 4 and parts[3] in NAME_CLASSES:
                    batch.append((int(parts[0]), parts[1], parts[3]))
                if len(batch) >= 50_000:
                    connection.executemany("INSERT INTO names VALUES (?, ?, ?)", batch)
                    batch = []
            connection.executemany("INSERT INTO names VALUES (?, ?, ?)", batch)
        connection.execute("CREATE INDEX names_name ON names (name)")
        connection.execute("CREATE INDEX names_taxid ON names (taxid)")
        connection.execute("CREATE INDEX nodes_parent ON nodes (parent)")
        connection.commit()
    finally:
        connection.close()
    partial.replace(target)
    return target


def lookup(folder: Path, index: Path, query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Taxa matching a name (or a numeric taxid): taxid, scientific name, rank, lineage, common names."""
    connection = sqlite3.connect(f"file:{build_index(folder, index)}?mode=ro", uri=True)
    try:
        text = str(query or "").strip()
        if not text:
            raise BiologyError("give a name or a taxid")
        if text.isdigit():
            ids = [int(text)]
        else:
            ids = [row[0] for row in connection.execute(
                "SELECT DISTINCT taxid FROM names WHERE name = ? LIMIT ?", (text, limit))]
            if not ids:
                ids = [row[0] for row in connection.execute(
                    "SELECT DISTINCT taxid FROM names WHERE name LIKE ? LIMIT ?", (text + "%", limit))]
        results = []
        for taxid in ids:
            node = connection.execute("SELECT parent, rank FROM nodes WHERE taxid = ?", (taxid,)).fetchone()
            if node is None:
                continue
            lineage, current, seen = [], taxid, set()
            while current not in seen:
                seen.add(current)
                row = connection.execute("SELECT parent, rank FROM nodes WHERE taxid = ?", (current,)).fetchone()
                if row is None:
                    break
                name = _scientific(connection, current)
                lineage.append({"taxid": current, "name": name, "rank": row[1]})
                if row[0] == current:
                    break
                current = row[0]
            commons = [r[0] for r in connection.execute(
                "SELECT name FROM names WHERE taxid = ? AND class IN ('genbank common name', 'common name')",
                (taxid,))]
            children = connection.execute("SELECT COUNT(*) FROM nodes WHERE parent = ? AND taxid != ?",
                                          (taxid, taxid)).fetchone()[0]
            results.append({"taxid": taxid, "name": _scientific(connection, taxid), "rank": node[1],
                            "common_names": commons, "children": children, "lineage": list(reversed(lineage)),
                            "url": f"https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id={taxid}"})
        return results
    finally:
        connection.close()


def _scientific(connection, taxid: int) -> str:
    row = connection.execute("SELECT name FROM names WHERE taxid = ? AND class = 'scientific name'",
                             (taxid,)).fetchone()
    return row[0] if row else str(taxid)


def lineage_text(item: dict) -> str:
    ranks = [f"{node['rank']}: {node['name']}" for node in item["lineage"]
             if node["rank"] not in ("no rank", "clade") and node["name"] != "root"]
    return " > ".join(ranks)


# --------------------------------------------------------------------------- #
# Online (the caller has declared the service with online.ensure_online)
# --------------------------------------------------------------------------- #

async def gbif(session, name: str, occurrences: int = 0, country: str = "") -> tuple[str, list[tuple[str, str]]]:
    match = (await session.get("gbif", GBIF_MATCH, params={"name": name, "verbose": "false"})).json()
    if not match.get("usageKey"):
        return f"GBIF: no match for {name!r} (matchType {match.get('matchType', 'NONE')}).", []
    key = match["usageKey"]
    url = f"https://www.gbif.org/species/{key}"
    classification = " > ".join(str(match.get(rank)) for rank in ("kingdom", "phylum", "class", "order", "family",
                                                                  "genus", "species") if match.get(rank))
    lines = [f"GBIF backbone: {match.get('scientificName')} ({match.get('rank', '').lower()}, status "
             f"{match.get('status', '?')}, match {match.get('matchType')} confidence {match.get('confidence')}) {url}",
             f"classification: {classification}"]
    links = [(url, str(match.get("scientificName") or name))]
    if occurrences:
        params = {"taxonKey": key, "limit": max(1, min(int(occurrences), 50))}
        if country:
            params["country"] = country.upper()[:2]
        found = (await session.get("gbif", GBIF_OCCURRENCES, params=params)).json()
        lines.append(f"GBIF occurrences{' in ' + country.upper() if country else ''}: {found.get('count', 0)} records "
                     "(sample below)")
        for record in found.get("results") or []:
            record_url = f"https://www.gbif.org/occurrence/{record.get('key')}"
            lines.append(f"- {record.get('scientificName')}: {record.get('decimalLatitude')}, "
                         f"{record.get('decimalLongitude')} ({record.get('country', '')}) "
                         f"{record.get('eventDate', '')} {record.get('basisOfRecord', '')} {record_url}")
            links.append((record_url, f"GBIF occurrence {record.get('key')}"))
    return "\n".join(lines), links


async def catalogue_of_life(session, name: str, limit: int = 5) -> tuple[str, list[tuple[str, str]]]:
    found = (await session.get("col", COL_SEARCH, params={"q": name, "limit": max(1, min(limit, 20))})).json()
    results = found.get("result") or []
    if not results:
        return f"Catalogue of Life: nothing found for {name!r}.", []
    lines, links = [f"Catalogue of Life (latest release) search {name!r}:"], []
    for item in results:
        usage = item.get("usage") or {}
        name_info = usage.get("name") or {}
        identifier = usage.get("id") or item.get("id") or ""
        url = f"https://www.catalogueoflife.org/data/taxon/{quote(str(identifier))}"
        classification = " > ".join(f"{c.get('rank', '')}: {c.get('name', '')}"
                                    for c in item.get("classification") or [] if c.get("rank") in
                                    ("kingdom", "phylum", "class", "order", "family", "genus"))
        lines.append(f"- {name_info.get('scientificName', '?')} {name_info.get('authorship', '')} "
                     f"({name_info.get('rank', '')}, {usage.get('status', '')}) {url}"
                     + (f"\n  {classification}" if classification else ""))
        links.append((url, str(name_info.get("scientificName") or name)))
    return "\n".join(lines), links


async def obis(session, name: str, limit: int = 10) -> tuple[str, list[tuple[str, str]]]:
    found = (await session.get("obis", OBIS_OCCURRENCES,
                               params={"scientificname": name, "size": max(1, min(limit, 50))})).json()
    total = found.get("total", 0)
    url = f"https://obis.org/taxon/?q={quote(name)}"
    lines = [f"OBIS marine occurrences of {name}: {total} records {url}"]
    for record in found.get("results") or []:
        lines.append(f"- {record.get('scientificName')}: {record.get('decimalLatitude')}, "
                     f"{record.get('decimalLongitude')}, depth {record.get('depth', '?')} m, {record.get('eventDate', '')}"
                     f" ({record.get('datasetName', record.get('dataset_id', ''))})")
    return "\n".join(lines), [(url, f"OBIS {name}")]
