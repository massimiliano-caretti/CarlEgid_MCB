"""
The user's Zotero library, read only, on this computer (never the zotero.org cloud):

  local API      Zotero 7 serves its library on http://127.0.0.1:23119/api/ when "Allow other applications on this
                 computer to communicate with Zotero" is on (Settings > Advanced). Collections, items and exports in
                 the formats Zotero itself writes (bibtex, biblatex, csljson, ris).
  Better BibTeX  when the Better BibTeX plugin is installed, its pull export
                 (http://127.0.0.1:23119/better-bibtex/export/collection?/<library>/<collection>.biblatex) gives the
                 user's stable citation keys.
  zotero.sqlite  when Zotero is closed: the database is opened READ-ONLY and immutable (sqlite URI mode=ro,
                 immutable=1: no lock, no journal, nothing written), items rebuilt from its tables (title, creators,
                 date, DOI, container, pages, URL, citation key) and returned as bibliography entries.

Both endpoints are on the loopback interface only; nothing leaves the computer.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from urllib.parse import quote, urlsplit

from engine.domains.science.academic.bibliography import make_key
from engine.integrations.science_databases.client import ScienceDbError

DEFAULT_URL = "http://127.0.0.1:23119"
EXPORT_FORMATS = ("bibtex", "biblatex", "csljson", "ris")
# Zotero item types -> BibTeX types
ITEM_TYPES = {"journalArticle": "article", "conferencePaper": "inproceedings", "book": "book",
              "bookSection": "incollection", "thesis": "phdthesis", "report": "techreport", "webpage": "online",
              "preprint": "misc", "manuscript": "unpublished", "magazineArticle": "article",
              "newspaperArticle": "article", "dataset": "misc", "computerProgram": "misc"}
SKIPPED_TYPES = ("attachment", "note", "annotation")
FIELD_MAP = {"title": "title", "DOI": "doi", "url": "url", "volume": "volume", "issue": "number", "pages": "pages",
             "publisher": "publisher", "ISSN": "issn", "ISBN": "isbn", "abstractNote": "abstract",
             "publicationTitle": "journal", "proceedingsTitle": "booktitle", "bookTitle": "booktitle",
             "university": "school", "institution": "institution", "citationKey": "citationkey",
             "archiveID": "eprint"}


class ZoteroError(ValueError):
    """The library cannot be read (the text says what the user can do)."""


def local_url(url: str) -> str:
    """The configured Zotero URL, refused unless it is on this computer (loopback)."""
    text = str(url or DEFAULT_URL).rstrip("/")
    host = (urlsplit(text).hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ZoteroError(f"academic.zotero_url must point to this computer (127.0.0.1), not {host or text!r}")
    return text


# --------------------------------------------------------------------------- #
# Local API and Better BibTeX (session = engine/integrations/science_databases/client.Session)
# --------------------------------------------------------------------------- #

NOT_RUNNING = ("Zotero's local API does not answer on {url}: start Zotero 7 and turn on Settings > Advanced > "
               "\"Allow other applications on this computer to communicate with Zotero\" (or close Zotero and use "
               "source 'sqlite').")


async def collections(session, url: str) -> list[dict]:
    base = local_url(url)
    try:
        fetched = await session.get("zotero", f"{base}/api/users/0/collections", params={"limit": 100})
    except ScienceDbError as exc:                     # connection refused: Zotero closed or the API off
        raise ZoteroError(NOT_RUNNING.format(url=base) + f" ({exc})") from exc
    rows = fetched.json() if fetched.data else []
    return [{"key": str((row.get("data") or row).get("key") or row.get("key") or ""),
             "name": str((row.get("data") or {}).get("name") or ""),
             "items": (row.get("meta") or {}).get("numItems")} for row in rows if isinstance(row, dict)]


async def export(session, url: str, fmt: str, collection: str = "", limit: int = 100) -> str:
    if fmt not in EXPORT_FORMATS:
        raise ZoteroError(f"format: one of {', '.join(EXPORT_FORMATS)}")
    base = local_url(url)
    path = f"/api/users/0/collections/{quote(collection)}/items/top" if collection else "/api/users/0/items/top"
    try:
        fetched = await session.get("zotero", base + path, params={"format": fmt, "limit": max(1, min(limit, 100))})
    except ScienceDbError as exc:
        raise ZoteroError(NOT_RUNNING.format(url=base) + f" ({exc})") from exc
    return fetched.text


async def better_bibtex(session, url: str, collection_path: str, fmt: str = "biblatex") -> str:
    """Better BibTeX pull export of a collection ('My Library/Thesis' style path); its own citation keys."""
    base = local_url(url)
    if fmt not in ("biblatex", "bibtex", "csljson"):
        raise ZoteroError("Better BibTeX format: biblatex, bibtex or csljson")
    target = "/".join(quote(part) for part in collection_path.strip("/").split("/") if part)
    try:
        fetched = await session.get("zotero", f"{base}/better-bibtex/export/collection?/1/{target}.{fmt}",
                                    accept_status=(404,))
    except ScienceDbError as exc:
        raise ZoteroError(NOT_RUNNING.format(url=base) + f" ({exc})") from exc
    if fetched.status == 404:
        raise ZoteroError("Better BibTeX did not answer for that collection: check that the plugin is installed "
                          "(https://retorque.re/zotero-better-bibtex/installation/) and the collection path.")
    return fetched.text


# --------------------------------------------------------------------------- #
# zotero.sqlite, read-only
# --------------------------------------------------------------------------- #

def default_database(data_dir: str = "") -> Path:
    folder = Path(str(data_dir)).expanduser() if str(data_dir or "").strip() else Path.home() / "Zotero"
    return folder / "zotero.sqlite"


def _connect(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise ZoteroError(f"no Zotero database at {path} (set academic.zotero_data_dir to the Zotero data folder)")
    uri = f"file:{quote(str(path.resolve()))}?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _field_table(connection: sqlite3.Connection) -> str:
    names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
    return "fieldsCombined" if "fieldsCombined" in names else "fields"


def read_database(path: Path, collection: str = "", limit: int = 2000) -> list[dict]:
    """Bibliography entries of the library (or of one collection, by name or key); trashed items left out."""
    connection = _connect(path)
    try:
        fields_table = _field_table(connection)
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        query = ("SELECT items.itemID, items.key, itemTypes.typeName FROM items "
                 "JOIN itemTypes ON itemTypes.itemTypeID = items.itemTypeID")
        where, params = [], []
        if "deletedItems" in tables:
            where.append("items.itemID NOT IN (SELECT itemID FROM deletedItems)")
        if collection:
            where.append("items.itemID IN (SELECT itemID FROM collectionItems JOIN collections USING (collectionID) "
                         "WHERE collections.collectionName = ? OR collections.key = ?)")
            params += [collection, collection]
        if where:
            query += " WHERE " + " AND ".join(where)
        rows = connection.execute(query + " ORDER BY items.itemID LIMIT ?", (*params, int(limit))).fetchall()
        entries = []
        for number, row in enumerate(rows, 1):
            if row["typeName"] in SKIPPED_TYPES:
                continue
            values = {r[0]: r[1] for r in connection.execute(
                f"SELECT f.fieldName, v.value FROM itemData d JOIN {fields_table} f ON f.fieldID = d.fieldID "
                "JOIN itemDataValues v ON v.valueID = d.valueID WHERE d.itemID = ?", (row["itemID"],))}
            creators = connection.execute(
                "SELECT c.lastName, c.firstName, t.creatorType FROM itemCreators ic "
                "JOIN creators c ON c.creatorID = ic.creatorID "
                "JOIN creatorTypes t ON t.creatorTypeID = ic.creatorTypeID "
                "WHERE ic.itemID = ? ORDER BY ic.orderIndex", (row["itemID"],)).fetchall()
            entries.append(_entry(row["typeName"], row["key"], values, creators, number))
        return entries
    except sqlite3.Error as exc:
        raise ZoteroError(f"the Zotero database is not readable as expected: {exc}") from exc
    finally:
        connection.close()


def _entry(item_type: str, item_key: str, values: dict, creators, number: int) -> dict:
    kind = ITEM_TYPES.get(item_type, "misc")
    fields: dict[str, str] = {}
    for name, value in values.items():
        target = FIELD_MAP.get(name)
        if target and value:
            if target == "journal" and kind != "article":
                target = "booktitle"
            fields.setdefault(target, str(value))
    date = str(values.get("date") or "")
    year = re.search(r"\b(\d{4})\b", date)
    if year:
        fields["year"] = year.group(1)
    if values.get("archiveID", "").lower().startswith("arxiv:"):
        fields["eprint"] = values["archiveID"].split(":", 1)[1]
        fields["archiveprefix"] = "arXiv"
    authors = [f"{c['lastName']}, {c['firstName']}" if c["firstName"] else c["lastName"]
               for c in creators if c["creatorType"] == "author"]
    editors = [f"{c['lastName']}, {c['firstName']}" if c["firstName"] else c["lastName"]
               for c in creators if c["creatorType"] == "editor"]
    if authors:
        fields["author"] = " and ".join(authors)
    if editors:
        fields["editor"] = " and ".join(editors)
    key = fields.pop("citationkey", "")
    extra = str(values.get("extra") or "")
    pinned = re.search(r"^Citation Key:\s*(\S+)", extra, re.MULTILINE)          # Better BibTeX's pinned key
    entry = {"type": kind, "key": key or (pinned.group(1) if pinned else ""), "fields": fields, "line": number,
             "zotero_key": item_key}
    if not entry["key"]:
        entry["key"] = make_key(entry, number)
    return entry


def collection_names(path: Path) -> list[dict]:
    connection = _connect(path)
    try:
        return [{"key": row["key"], "name": row["collectionName"]} for row in connection.execute(
            "SELECT key, collectionName FROM collections ORDER BY collectionName")]
    except sqlite3.Error as exc:
        raise ZoteroError(f"the Zotero database is not readable as expected: {exc}") from exc
    finally:
        connection.close()
