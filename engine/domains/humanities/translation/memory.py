"""
Translation memories: the user's reviewed translations, reused with computed match scores.

Storage: one SQLite file per memory (data/translation/memories/<name>.sqlite, owner only), table `tu` (source and
target language as primary subtags "it" / "en" plus the full tags, source, target, origin, created). A pair of
identical (languages, source, target) is stored once. Drafts are NEVER stored: a memory holds reviewed translations
only, so it never turns a machine draft into a "100% match".

Filled from: TMX 1.4 files (import / export), bilingual files with reviewed targets (XLIFF, PO, Qt .ts,
.xcstrings: any Catalogue), a monolingual file and its translation (same keys), and two parallel texts aligned
sentence by sentence (align(): the Gale-Church length-based method, 1-1 / 1-0 / 0-1 / 2-1 / 1-2 / 2-2 beads).

Match score (0-100), as CAT tools show it: 100 = identical source; 99 = identical apart from case, spaces and
punctuation; otherwise 100 x (1 - token edit distance / longer token count), tokens = words, numbers, placeholders
and punctuation marks. lookup() returns the matches at or above a threshold, best first; pretranslate() fills the
untranslated units of a catalogue: 100% matches as reviewed translations (exact_final), fuzzy matches as DRAFTS.
"""

from __future__ import annotations

import math
import re
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from engine.domains.humanities.translation.placeholders import TOKEN
from engine.domains.humanities.translation.units import Catalogue, TranslationFormatError, Unit

MAX_CANDIDATES = 4000
NAME = re.compile(r"^[\w][\w.-]{0,63}$")
SCORE_TOKEN = re.compile(TOKEN.pattern + r"|\d+(?:[.,]\d+)*|\w+|[^\w\s]", re.UNICODE)
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def primary(language: str) -> str:
    return (language or "").strip().lower().replace("_", "-").split("-")[0]


def score_tokens(text: str) -> list[str]:
    return SCORE_TOKEN.findall(text or "")


def _edit_distance(a: list[str], b: list[str]) -> int:
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, token in enumerate(a, 1):
        current = [i]
        for j, other in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (token != other)))
        previous = current
    return previous[-1]


def _loose(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", (text or "").lower()).split())


def match_score(a: str, b: str) -> int:
    """100 identical, 99 same words (case / spaces / punctuation differ), else the token similarity."""
    if a == b:
        return 100
    if " ".join(a.split()) == " ".join(b.split()) or _loose(a) == _loose(b):
        return 99
    ta, tb = score_tokens(a), score_tokens(b)
    longest = max(len(ta), len(tb))
    if not longest:
        return 0
    return min(98, max(0, math.floor(100 * (1 - _edit_distance(ta, tb) / longest))))


@dataclass
class Match:
    score: int
    source: str
    target: str
    origin: str

    def to_dict(self) -> dict:
        return {"score": self.score, "source": self.source, "target": self.target, "origin": self.origin}


class TranslationMemory:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS tu (id INTEGER PRIMARY KEY, src TEXT, tgt TEXT, src_tag TEXT, "
                       "tgt_tag TEXT, source TEXT, target TEXT, length INTEGER, origin TEXT, created REAL, "
                       "UNIQUE (src, tgt, source, target))")
            db.execute("CREATE INDEX IF NOT EXISTS tu_pair ON tu (src, tgt, length)")

    @classmethod
    def named(cls, folder: Path, name: str) -> "TranslationMemory":
        if not NAME.match(name or ""):
            raise TranslationFormatError("memory name: letters, digits, '.', '_' or '-' (up to 64)")
        return cls(Path(folder) / f"{name}.sqlite")

    @contextmanager
    def _db(self):
        """A connection committed on success and always closed."""
        db = sqlite3.connect(self.path)
        try:
            with db:
                yield db
        finally:
            db.close()

    def add(self, pairs: list[tuple[str, str]], source_language: str, target_language: str, origin: str) -> int:
        """Store reviewed (source, target) pairs; returns how many were new."""
        src, tgt = primary(source_language), primary(target_language)
        if not src or not tgt:
            raise TranslationFormatError("the source and target languages are needed (e.g. en, it)")
        rows = [(src, tgt, source_language, target_language, s.strip(), t.strip(), len(score_tokens(s)), origin,
                 time.time()) for s, t in pairs if (s or "").strip() and (t or "").strip()]
        with self._db() as db:
            before = db.total_changes
            db.executemany("INSERT OR IGNORE INTO tu (src, tgt, src_tag, tgt_tag, source, target, length, origin, "
                           "created) VALUES (?,?,?,?,?,?,?,?,?)", rows)
            return db.total_changes - before

    def add_catalogue(self, catalogue: Catalogue, source_language: str, target_language: str, origin: str) -> dict:
        """The reviewed translations of a bilingual catalogue (drafts and untranslated units skipped)."""
        pairs, drafts = [], 0
        for unit in catalogue.units:
            if not unit.translated:
                continue
            if unit.draft:
                drafts += 1
                continue
            if unit.plural and unit.target_plural:
                forms = list(unit.target_plural.values())
                pairs += [(unit.plural.get("one", unit.source), forms[0]), (unit.plural.get("other", ""), forms[-1])]
            else:
                pairs.append((unit.source, unit.target or ""))
        added = self.add(pairs, source_language or catalogue.source_language,
                         target_language or catalogue.target_language, origin)
        return {"pairs": len(pairs), "added": added, "drafts_skipped": drafts}

    def lookup(self, segment: str, source_language: str, target_language: str, threshold: int = 70,
               limit: int = 5) -> list[Match]:
        src, tgt = primary(source_language), primary(target_language)
        length = len(score_tokens(segment))
        low = max(0, math.floor(length * threshold / 100))
        high = math.ceil(length * 100 / max(threshold, 1)) + 1
        with self._db() as db:
            rows = db.execute("SELECT source, target, origin FROM tu WHERE src=? AND tgt=? AND length BETWEEN ? AND ? "
                              "ORDER BY abs(length - ?) LIMIT ?", (src, tgt, low, high, length, MAX_CANDIDATES))
            found = [Match(match_score(segment, s), s, t, o) for s, t, o in rows.fetchall()]
        found = [m for m in found if m.score >= threshold]
        found.sort(key=lambda m: (-m.score, m.source))
        return found[:limit]

    def stats(self) -> dict:
        with self._db() as db:
            pairs = db.execute("SELECT src, tgt, count(*) FROM tu GROUP BY src, tgt").fetchall()
        return {"memory": self.path.stem, "pairs": [{"source": s, "target": t, "units": n} for s, t, n in pairs],
                "units": sum(n for _, _, n in pairs)}

    def all_pairs(self, source_language: str, target_language: str) -> list[tuple[str, str, str]]:
        with self._db() as db:
            return db.execute("SELECT source, target, origin FROM tu WHERE src=? AND tgt=? ORDER BY id",
                              (primary(source_language), primary(target_language))).fetchall()


def pretranslate(catalogue: Catalogue, memory: TranslationMemory, source_language: str, target_language: str,
                 threshold: int = 75, exact_final: bool = True) -> dict:
    """Fill the untranslated units from the memory; fuzzy matches are drafts. The report counts each band."""
    bands = {"100": 0, "95-99": 0, "85-94": 0, "75-84": 0, "below": 0, "no_match": 0}
    filled = []
    for unit in catalogue.translatable():
        if unit.translated or unit.plural:
            continue
        matches = memory.lookup(unit.source, source_language, target_language, threshold, 1)
        if not matches:
            bands["no_match"] += 1
            continue
        best = matches[0]
        unit.target = best.target
        unit.draft = not (best.score == 100 and exact_final)
        unit.state = f"tm {best.score}%"
        filled.append({"key": unit.key, "score": best.score, "draft": unit.draft})
        bands["100" if best.score == 100 else "95-99" if best.score >= 95 else "85-94" if best.score >= 85
              else "75-84" if best.score >= 75 else "below"] += 1
    return {"filled": len(filled), "bands": bands, "units": filled[:200]}


# --------------------------------------------------------------------------- #
# TMX
# --------------------------------------------------------------------------- #

def read_tmx(data: bytes) -> tuple[list[tuple[str, str, str, str]], str]:
    """(source language, target language, source, target) of every pair of a TMX file, and its srclang."""
    from engine.domains.humanities.translation.xmlfmt import parse, plain

    root, _ = parse(data)
    if root.tag != "tmx":
        raise TranslationFormatError("not a TMX file (root element is not <tmx>)")
    header = root.find("header")
    srclang = header.get("srclang", "") if header is not None else ""
    pairs = []
    for tu in root.iter("tu"):
        variants = [(tuv.get(XML_LANG) or tuv.get("lang") or "", plain(tuv.find("seg")) if tuv.find("seg") is not None
                     else "") for tuv in tu.iter("tuv")]
        if len(variants) < 2:
            continue
        source = next((v for v in variants if primary(v[0]) == primary(srclang)), variants[0]) \
            if srclang and srclang != "*all*" else variants[0]
        for language, text in variants:
            if (language, text) != source:
                pairs.append((source[0], language, source[1], text))
    return pairs, srclang


def import_tmx(memory: TranslationMemory, data: bytes, origin: str) -> dict:
    pairs, _ = read_tmx(data)
    groups: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for src, tgt, source, target in pairs:
        groups.setdefault((src, tgt), []).append((source, target))
    added = sum(memory.add(items, src, tgt, origin) for (src, tgt), items in groups.items())
    return {"pairs": len(pairs), "added": added, "languages": sorted(f"{s}->{t}" for s, t in groups)}


def write_tmx(pairs: list[tuple[str, str, str]], source_language: str, target_language: str) -> bytes:
    root = ET.Element("tmx", {"version": "1.4"})
    ET.SubElement(root, "header", {"creationtool": "CarlEgid", "creationtoolversion": "1", "segtype": "sentence",
                                   "o-tmf": "carlegid", "adminlang": "en", "srclang": source_language,
                                   "datatype": "plaintext"})
    body = ET.SubElement(root, "body")
    for source, target, origin in pairs:
        tu = ET.SubElement(body, "tu")
        if origin:
            ET.SubElement(tu, "prop", {"type": "x-origin"}).text = origin
        for language, text in ((source_language, source), (target_language, target)):
            tuv = ET.SubElement(tu, "tuv", {XML_LANG: language})
            ET.SubElement(tuv, "seg").text = text
    ET.indent(root)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n").encode()


# --------------------------------------------------------------------------- #
# Alignment of parallel texts (Gale & Church 1993)
# --------------------------------------------------------------------------- #

BEADS = {(1, 1): 0.89, (1, 0): 0.0099, (0, 1): 0.0099, (2, 1): 0.089, (1, 2): 0.089, (2, 2): 0.011}
VARIANCE = 6.8


def _norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _bead_cost(source_chars: int, target_chars: int, ratio: float, prior: float) -> float:
    if source_chars == 0 and target_chars == 0:
        return 0.0
    mean = (source_chars + target_chars / ratio) / 2
    delta = (target_chars - source_chars * ratio) / math.sqrt(max(mean, 1) * VARIANCE)
    probability = max(2 * (1 - _norm_cdf(abs(delta))), 1e-12)
    return -math.log(prior) - math.log(probability)


def align(source_sentences: list[str], target_sentences: list[str]) -> list[tuple[str, str]]:
    """Sentence pairs of two parallel texts (1-0 / 0-1 beads, unmatched sentences, are left out)."""
    n, m = len(source_sentences), len(target_sentences)
    if not n or not m:
        return []
    ls = [len(s) for s in source_sentences]
    lt = [len(t) for t in target_sentences]
    ratio = (sum(lt) / sum(ls)) if sum(ls) else 1.0
    cost = [[math.inf] * (m + 1) for _ in range(n + 1)]
    back: list[list[tuple[int, int] | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    cost[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            if cost[i][j] == math.inf:
                continue
            for (di, dj), prior in BEADS.items():
                a, b = i + di, j + dj
                if a > n or b > m:
                    continue
                value = cost[i][j] + _bead_cost(sum(ls[i:a]), sum(lt[j:b]), ratio, prior)
                if value < cost[a][b]:
                    cost[a][b], back[a][b] = value, (di, dj)
    pairs = []
    i, j = n, m
    while i or j:
        di, dj = back[i][j]
        if di and dj:
            pairs.append((" ".join(source_sentences[i - di:i]), " ".join(target_sentences[j - dj:j])))
        i, j = i - di, j - dj
    return list(reversed(pairs))


def align_texts(source_text: str, target_text: str) -> list[tuple[str, str]]:
    """Paragraph by paragraph when both texts have the same number of paragraphs, else the whole texts."""
    from engine.domains.arts.writing.text import paragraphs, sentences

    source_paragraphs, target_paragraphs = paragraphs(source_text), paragraphs(target_text)
    if len(source_paragraphs) == len(target_paragraphs) and len(source_paragraphs) > 1:
        pairs = []
        for source, target in zip(source_paragraphs, target_paragraphs):
            pairs += align(sentences(source), sentences(target))
        return pairs
    return align(sentences(source_text), sentences(target_text))


def unit_pairs(source: Catalogue, target: Catalogue) -> list[tuple[str, str]]:
    """A monolingual file and its translation matched by key (JSON, .strings, strings.xml, .properties...)."""
    values: dict[str, Unit] = {unit.key: unit for unit in target.units}
    return [(unit.source, values[unit.key].source) for unit in source.units
            if unit.key in values and unit.source.strip() and values[unit.key].source.strip()]
