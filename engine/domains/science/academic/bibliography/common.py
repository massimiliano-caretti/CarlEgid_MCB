"""Shared pieces of the bibliographies: identifier patterns, entry types, required fields, authors, DOIs, years."""

from __future__ import annotations

import re
import unicodedata


DOI = re.compile(r"^10\.\d{4,9}/\S+$")
DOI_IN_TEXT = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>{}]+)", re.IGNORECASE)
ARXIV_IN_TEXT = re.compile(r"(?:arxiv[:\s/.]*(?:abs/|pdf/)?)(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?",
                           re.IGNORECASE)
DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
CONTAINERS = ("journal", "journaltitle", "booktitle")
MONTHS = {m: m.capitalize() for m in ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec")}

# Required fields of the standard BibTeX / BibLaTeX entry types ("a|b": either is enough)
REQUIRED: dict[str, tuple[str, ...]] = {
    "article": ("author", "title", "journal|journaltitle", "year|date"),
    "book": ("author|editor", "title", "publisher", "year|date"),
    "inbook": ("author|editor", "title", "chapter|pages", "publisher", "year|date"),
    "incollection": ("author", "title", "booktitle", "publisher", "year|date"),
    "inproceedings": ("author", "title", "booktitle", "year|date"),
    "conference": ("author", "title", "booktitle", "year|date"),
    "proceedings": ("title", "year|date"),
    "phdthesis": ("author", "title", "school|institution", "year|date"),
    "mastersthesis": ("author", "title", "school|institution", "year|date"),
    "thesis": ("author", "title", "type", "institution|school", "year|date"),
    "techreport": ("author", "title", "institution", "year|date"),
    "report": ("author", "title", "type", "institution", "year|date"),
    "manual": ("title",),
    "unpublished": ("author", "title", "note"),
    "online": ("author|editor", "title", "url", "year|date|urldate"),
    "misc": (),
}

# RIS / CSL / EndNote types <-> BibTeX types
RIS_TYPES = {"JOUR": "article", "JFULL": "article", "MGZN": "article", "NEWS": "article", "CONF": "inproceedings",
             "CPAPER": "inproceedings", "BOOK": "book", "EBOOK": "book", "CHAP": "incollection",
             "ECHAP": "incollection", "THES": "phdthesis", "RPRT": "techreport", "ELEC": "online", "WEB": "online",
             "UNPB": "unpublished", "GEN": "misc", "DATA": "misc", "COMP": "misc"}
BIB_TO_RIS = {"article": "JOUR", "inproceedings": "CONF", "conference": "CONF", "proceedings": "CONF",
              "book": "BOOK", "inbook": "CHAP", "incollection": "CHAP", "phdthesis": "THES", "mastersthesis": "THES",
              "thesis": "THES", "techreport": "RPRT", "report": "RPRT", "online": "ELEC", "unpublished": "UNPB",
              "manual": "GEN", "misc": "GEN"}
CSL_TYPES = {"article-journal": "article", "article": "article", "article-magazine": "article",
             "article-newspaper": "article", "paper-conference": "inproceedings", "book": "book",
             "chapter": "incollection", "thesis": "phdthesis", "report": "techreport", "webpage": "online",
             "manuscript": "unpublished", "dataset": "misc", "software": "misc", "post-weblog": "online"}
BIB_TO_CSL = {"article": "article-journal", "inproceedings": "paper-conference", "conference": "paper-conference",
              "proceedings": "book", "book": "book", "inbook": "chapter", "incollection": "chapter",
              "phdthesis": "thesis", "mastersthesis": "thesis", "thesis": "thesis", "techreport": "report",
              "report": "report", "online": "webpage", "unpublished": "manuscript", "manual": "book",
              "misc": "document"}
ENDNOTE_TYPES = {"journal article": "article", "conference paper": "inproceedings",
                 "conference proceedings": "inproceedings", "book": "book", "book section": "incollection",
                 "thesis": "phdthesis", "report": "techreport", "web page": "online", "electronic article": "article",
                 "unpublished work": "unpublished", "generic": "misc"}


class BibliographyError(ValueError):
    """The text cannot be read in that format (the message says where)."""


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #

def plain(text: str) -> str:
    """The text without LaTeX markup, accents folded, lower-case, single spaces (for comparisons only)."""
    text = re.sub(r"\\[a-zA-Z]+\s*", " ", str(text or ""))
    text = re.sub(r"\\.", "", text)
    text = unicodedata.normalize("NFKD", text.replace("{", "").replace("}", ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def normal_doi(value: str) -> str:
    """'https://doi.org/10.1/ABC' -> '10.1/abc' (DOIs are case-insensitive); '' when it is not a DOI."""
    text = DOI_PREFIX.sub("", str(value or "").strip()).strip().rstrip(".")
    return text.lower() if DOI.match(text) else ""


def arxiv_id(entry: dict) -> str:
    """The arXiv identifier of an entry (eprint with archivePrefix arXiv, an arXiv URL / journal note), version cut."""
    fields = entry.get("fields", {})
    if str(fields.get("archiveprefix") or fields.get("eprinttype") or "").lower() == "arxiv" and fields.get("eprint"):
        return re.sub(r"v\d+$", "", str(fields["eprint"]).strip())
    for name in ("url", "journal", "note", "howpublished", "eprint"):
        match = ARXIV_IN_TEXT.search(str(fields.get(name) or ""))
        if match:
            return match.group(1)
    return ""


def split_authors(value: str) -> list[tuple[str, str]]:
    """BibTeX author list -> [(family, given)]; "Last, First" and "First Last"; {Braced Names} kept whole."""
    names, depth, current = [], 0, ""
    tokens = re.split(r"(\{|\}|\s+and\s+)", str(value or ""))
    for token in tokens:
        if token == "{":
            depth += 1
        elif token == "}":
            depth -= 1
        if depth == 0 and re.fullmatch(r"\s+and\s+", token or ""):
            names.append(current)
            current = ""
        else:
            current += token or ""
    names.append(current)
    authors = []
    for name in (n.strip() for n in names):
        if not name:
            continue
        if name.startswith("{") and name.endswith("}") and name.count("{") == 1:
            authors.append((name[1:-1], ""))
        elif "," in name:
            family, _, given = name.partition(",")
            authors.append((family.strip(), given.strip()))
        else:
            parts = name.split()
            authors.append((parts[-1], " ".join(parts[:-1])))
    return authors


def join_authors(authors: list[tuple[str, str]]) -> str:
    return " and ".join(f"{family}, {given}" if given else (f"{{{family}}}" if " " in family else family)
                        for family, given in authors)


def year_of(entry: dict) -> str:
    fields = entry.get("fields", {})
    match = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", str(fields.get("year") or fields.get("date") or ""))
    return match.group(1) if match else ""


