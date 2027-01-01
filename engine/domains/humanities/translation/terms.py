"""
Term bases: the user's approved terminology, looked up in every segment and checked by the QA.

Storage: one SQLite file per term base (data/translation/termbases/<name>.sqlite, owner only), table `term`
(primary language subtags, source term, target term, status, note, origin). Status: "preferred", "admitted" or
"forbidden" (a target term that must not be used: the QA reports it).

Filled from TBX (TBX v2 / TBX-Basic <martif> termEntry / langSet / tig | ntig, and TBX v3 <tbx> conceptEntry /
langSec / termSec; status from administrativeStatus / normativeAuthorization), CSV / TSV glossaries (a header row
of language codes: "en,it,note"; or two columns with the languages given) and single terms added by hand.
Exported as TBX-Basic (v2) or CSV.

Matching (find_terms): whole words, case-insensitive; a term of four letters or more also matches with up to two
extra letters at the end ("file" -> "files", "server" -> "servers", "stampante" -> "stampanti" through the stem):
an approximation of inflection, said in the report. target_has(): the same rule on the target side.
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from xml.etree import ElementTree as ET

from engine.domains.humanities.translation.memory import NAME, XML_LANG, primary
from engine.domains.humanities.translation.units import TranslationFormatError

STATUSES = ("preferred", "admitted", "forbidden")
FORBIDDEN_VALUES = ("deprecatedterm-admn-sts", "supersededterm-admn-sts", "deprecated", "superseded", "forbidden",
                    "notrecommended", "deprecatedterm")
PREFERRED_VALUES = ("preferredterm-admn-sts", "preferred")


def _pattern(term: str) -> re.Pattern:
    words = term.strip()
    stem = re.escape(words[:-1] if len(words) >= 5 and words[-1].lower() in "aeiou" else words)
    tail = r"\w{0,2}" if len(words) >= 4 else ""
    return re.compile(rf"(?<!\w){stem}{tail}(?!\w)", re.IGNORECASE)


def contains(text: str, term: str) -> bool:
    return bool(term.strip()) and bool(_pattern(term).search(text or ""))


class TermBase:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS term (id INTEGER PRIMARY KEY, src TEXT, tgt TEXT, source TEXT, "
                       "target TEXT, status TEXT, note TEXT, origin TEXT, created REAL, "
                       "UNIQUE (src, tgt, source, target))")

    @classmethod
    def named(cls, folder: Path, name: str) -> "TermBase":
        if not NAME.match(name or ""):
            raise TranslationFormatError("term base name: letters, digits, '.', '_' or '-' (up to 64)")
        return cls(Path(folder) / f"{name}.sqlite")

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path)
        try:
            with db:
                yield db
        finally:
            db.close()

    def add(self, rows: list[tuple[str, str, str, str]], source_language: str, target_language: str,
            origin: str) -> int:
        """rows = (source term, target term, status, note); returns how many were new or changed."""
        src, tgt = primary(source_language), primary(target_language)
        if not src or not tgt:
            raise TranslationFormatError("the source and target languages are needed (e.g. en, it)")
        clean = []
        for source, target, status, note in rows:
            status = status if status in STATUSES else "preferred"
            if (source or "").strip() and (target or "").strip():
                clean.append((src, tgt, source.strip(), target.strip(), status, note or "", origin, time.time()))
        with self._db() as db:
            before = db.total_changes
            db.executemany("INSERT INTO term (src, tgt, source, target, status, note, origin, created) "
                           "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT (src, tgt, source, target) DO UPDATE SET "
                           "status=excluded.status, note=excluded.note", clean)
            return db.total_changes - before

    def entries(self, source_language: str, target_language: str) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT source, target, status, note FROM term WHERE src=? AND tgt=? ORDER BY "
                              "lower(source)", (primary(source_language), primary(target_language))).fetchall()
        return [{"source": s, "target": t, "status": st, "note": n} for s, t, st, n in rows]

    def find_terms(self, text: str, source_language: str, target_language: str) -> list[dict]:
        """The entries whose source term occurs in text, grouped by source term."""
        found: dict[str, dict] = {}
        for entry in self.entries(source_language, target_language):
            if contains(text, entry["source"]):
                item = found.setdefault(entry["source"].lower(), {"source": entry["source"], "approved": [],
                                                                  "forbidden": [], "note": entry["note"]})
                item["forbidden" if entry["status"] == "forbidden" else "approved"].append(entry["target"])
        return list(found.values())

    def stats(self) -> dict:
        with self._db() as db:
            pairs = db.execute("SELECT src, tgt, count(*) FROM term GROUP BY src, tgt").fetchall()
        return {"termbase": self.path.stem, "pairs": [{"source": s, "target": t, "terms": n} for s, t, n in pairs]}


def _status(values: list[str]) -> str:
    lowered = [v.strip().lower() for v in values]
    if any(v in FORBIDDEN_VALUES for v in lowered):
        return "forbidden"
    if any(v in PREFERRED_VALUES for v in lowered) or not lowered:
        return "preferred"
    return "admitted"


def read_tbx(data: bytes, source_language: str, target_language: str) -> list[tuple[str, str, str, str]]:
    """(source term, target term, status of the target term, note) of a TBX file for one language pair."""
    from engine.domains.humanities.translation.xmlfmt import _local, parse, plain

    root, _ = parse(data)
    if _local(root.tag) not in ("martif", "tbx"):
        raise TranslationFormatError("not a TBX file (root element is not <martif> or <tbx>)")
    src, tgt = primary(source_language), primary(target_language)
    rows = []
    for entry in root.iter():
        if _local(entry.tag) not in ("termEntry", "conceptEntry"):
            continue
        notes = [plain(n) for n in entry if _local(n.tag) in ("descrip", "note", "descripGrp")]
        terms: dict[str, list[tuple[str, str]]] = {}
        for section in entry.iter():
            if _local(section.tag) not in ("langSet", "langSec"):
                continue
            language = primary(section.get(XML_LANG) or section.get("lang") or "")
            for holder in section.iter():
                if _local(holder.tag) not in ("tig", "ntig", "termSec"):
                    continue
                term = next((plain(t) for t in holder.iter() if _local(t.tag) == "term"), "")
                statuses = [plain(n) for n in holder.iter() if _local(n.tag) == "termNote"
                            and n.get("type") in ("administrativeStatus", "normativeAuthorization")]
                if term.strip():
                    terms.setdefault(language, []).append((term.strip(), _status(statuses)))
        for source, source_status in terms.get(src, []):
            if source_status == "forbidden":
                continue
            for target, status in terms.get(tgt, []):
                rows.append((source, target, status, " ".join(n.strip() for n in notes if n.strip())))
    return rows


def read_csv_glossary(text: str, source_language: str, target_language: str) -> list[tuple[str, str, str, str]]:
    sample = text[:4096]
    delimiter = "\t" if sample.count("\t") > sample.count(",") and sample.count("\t") > sample.count(";") else \
        ";" if sample.count(";") > sample.count(",") else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if not rows:
        return []
    header = [primary(cell) for cell in rows[0]]
    src, tgt = primary(source_language), primary(target_language)
    if src in header and tgt in header:
        si, ti = header.index(src), header.index(tgt)
        ni = next((i for i, cell in enumerate(rows[0]) if cell.strip().lower() in ("note", "notes", "nota",
                                                                                 "definition")), None)
        st = next((i for i, cell in enumerate(rows[0]) if cell.strip().lower() == "status"), None)
        body = rows[1:]
    else:
        si, ti, ni, st = 0, 1, (2 if rows and len(rows[0]) > 2 else None), None
        body = rows[1:] if {c.strip().lower() for c in rows[0][:2]} & {"source", "target", "term"} else rows
    out = []
    for row in body:
        if len(row) > max(si, ti):
            status = row[st].strip().lower() if st is not None and len(row) > st else "preferred"
            note = row[ni] if ni is not None and len(row) > ni else ""
            out.append((row[si], row[ti], status if status in STATUSES else "preferred", note))
    return out


def write_tbx(entries: list[dict], source_language: str, target_language: str) -> bytes:
    root = ET.Element("martif", {"type": "TBX-Basic", XML_LANG: source_language})
    header = ET.SubElement(root, "martifHeader")
    ET.SubElement(ET.SubElement(header, "fileDesc"), "sourceDesc").append(_p("CarlEgid term base"))
    body = ET.SubElement(ET.SubElement(root, "text"), "body")
    grouped: dict[str, list[dict]] = {}
    for entry in entries:
        grouped.setdefault(entry["source"], []).append(entry)
    for number, (source, items) in enumerate(grouped.items(), 1):
        term_entry = ET.SubElement(body, "termEntry", {"id": f"t{number}"})
        if items[0].get("note"):
            ET.SubElement(term_entry, "descrip", {"type": "definition"}).text = items[0]["note"]
        _lang_set(term_entry, source_language, [(source, "preferred")])
        _lang_set(term_entry, target_language, [(item["target"], item["status"]) for item in items])
    ET.indent(root)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n").encode()


def _p(text: str) -> ET.Element:
    element = ET.Element("p")
    element.text = text
    return element


def _lang_set(parent: ET.Element, language: str, terms: list[tuple[str, str]]) -> None:
    lang_set = ET.SubElement(parent, "langSet", {XML_LANG: language})
    values = {"preferred": "preferredTerm-admn-sts", "admitted": "admittedTerm-admn-sts",
              "forbidden": "deprecatedTerm-admn-sts"}
    for term, status in terms:
        tig = ET.SubElement(lang_set, "tig")
        ET.SubElement(tig, "term").text = term
        ET.SubElement(tig, "termNote", {"type": "administrativeStatus"}).text = values.get(status, values["preferred"])


def write_csv(entries: list[dict], source_language: str, target_language: str) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([source_language, target_language, "status", "note"])
    for entry in entries:
        writer.writerow([entry["source"], entry["target"], entry["status"], entry["note"]])
    return buffer.getvalue().encode("utf-8")
