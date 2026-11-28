"""
Local medicine datasets of the Health agent besides the medicines list and the ONC pairs (medicines.py): the AIFA
ingredient and ATC tables, the DDInter 2.0 interaction pairs, and the crosswalk between them. Offline, read only;
CarlEgid ships none of the data (the owner downloads them once; see TO_DO_INSTAL/TO_DO_INSTAL.md).

  AifaTables(folder)    AIFA open data (CC BY 4.0, "Fonte: AIFA"), ";"-separated:
                          PA_confezioni.csv  CODICE_AIC; PRINCIPIO_ATTIVO; QUANTITA; UNITA_MISURA (ingredients per pack)
                          atc.csv            CODICE_ATC; DESCRIZIONE (level-5 descriptions = Italian ingredient names)
                        brand -> active ingredient comes from the medicines list (codice_aic, pa_associati,
                        codice_atc); the pack's strengths from PA_confezioni; ingredient -> ATC from atc.csv
  DDInter(folder)       ddinter_downloads_code_<X>.csv of DDInter 2.0 (CC BY-NC-SA 4.0: personal non-commercial use,
                        never redistributed): DDInterID_A, Drug_A, DDInterID_B, Drug_B, Level (Major / Moderate /
                        Minor / Unknown), English INNs, no description. One file per ATC anatomical group: a file
                        holds the pairs where at least one drug has an ATC code of that group (a drug may have
                        several), so a pair whose two drugs are BOTH only in groups not downloaded is missing.
  crosswalk(...)        one ingredient (Italian or English) -> its DDInter names and its AIFA ATC codes: the strict INN
                        key first (salt kept: "potassio cloruro" -> "Potassium chloride"), then the salt-stripped key
                        when it names ONE substance (an ambiguous stripped key, e.g. "cloruro" for sodium / potassium
                        / calcium chloride, is reported, never guessed). Homeopathic names, solutions and the drugs
                        absent from the download stay unmatched and are listed as such.

Nothing here is medical advice: the Health agent shows each row with its source and licence and says that a pair not
found is NOT a sign of safety (the pharmacist or the doctor decides).
"""

from __future__ import annotations

import csv
import re
import threading
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path

from engine.formats.health.medicines import MedicineDataError, inn_key, strict_inn_key

AIFA_SOURCE = "Fonte: AIFA (open data, drive.aifa.gov.it/farmaci)"
AIFA_LICENCE = "CC BY 4.0"
DDINTER_SOURCE = "DDInter 2.0 (ddinter2.scbdd.com)"
DDINTER_LICENCE = "CC BY-NC-SA 4.0: personal non-commercial use only, never redistributed"
ATC_GROUPS = "ABCDGHJLMNPRSV"                # the 14 anatomical main groups of the ATC classification
DDINTER_FILE = re.compile(r"^ddinter_downloads_code_([A-Z])\.csv$", re.IGNORECASE)
SEVERITY_ORDER = {"major": 0, "moderate": 1, "minor": 2, "unknown": 3}
COMPONENT_SPLIT = re.compile(r"\s*[/+;]\s*")         # never "e" / "and" / ",": "vitamina e", "sodio cloruro, ..."


def components(name: str) -> list[str]:
    """The ingredients of a combination as AIFA writes it ("AMLODIPINA/ATORVASTATINA", "x + y")."""
    return [part.strip() for part in COMPONENT_SPLIT.split(str(name or "")) if part.strip()]


def _read(path: Path, delimiter: str) -> list[dict[str, str]]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    reader = csv.DictReader(text.splitlines(), delimiter=delimiter)
    return [{str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()} for row in reader]


def _signature(paths: list[Path]) -> tuple:
    return tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in paths)


_cache: dict[tuple, object] = {}
_cache_lock = threading.Lock()


def _cached(kind: str, paths: list[Path], build):
    """One parsed copy per file set, rebuilt when a file changes (the tables are read once, not per question)."""
    key = (kind, _signature(paths))
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    value = build()
    with _cache_lock:
        for old in [k for k in _cache if k[0] == kind]:
            del _cache[old]
        _cache[key] = value
    return value


# --------------------------------------------------------------------------- #
# AIFA: ingredients per pack, ATC codes
# --------------------------------------------------------------------------- #

@dataclass
class AifaTables:
    folder: Path

    @property
    def ingredients_file(self) -> Path:
        return Path(self.folder).expanduser() / "PA_confezioni.csv"

    @property
    def atc_file(self) -> Path:
        return Path(self.folder).expanduser() / "atc.csv"

    def available(self) -> dict[str, bool]:
        return {"PA_confezioni.csv": self.ingredients_file.is_file(), "atc.csv": self.atc_file.is_file()}

    def atc_names(self) -> dict[str, str]:
        """{ATC code: Italian description} (empty without atc.csv)."""
        if not self.atc_file.is_file():
            return {}

        def build():
            return {row.get("codice_atc", "").upper(): row.get("descrizione", "")
                    for row in _read(self.atc_file, ";") if row.get("codice_atc")}
        return _cached("aifa_atc", [self.atc_file], build)

    def _atc_index(self) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        """Level-5 ATC codes by the strict and by the salt-stripped key of their Italian name."""
        names = self.atc_names()

        def build():
            strict: dict[str, list[str]] = {}
            loose: dict[str, list[str]] = {}
            for code, text in names.items():
                if len(code) == 7:
                    strict.setdefault(strict_inn_key(text), []).append(code)
                    loose.setdefault(inn_key(text), []).append(code)
            return strict, loose
        return _cached("aifa_atc_index", [self.atc_file], build) if names else ({}, {})

    def atc_of(self, ingredient: str) -> list[str]:
        """The level-5 ATC codes whose AIFA name is this ingredient (strict key first, then salt-stripped)."""
        strict, loose = self._atc_index()
        return sorted(strict.get(strict_inn_key(ingredient)) or loose.get(inn_key(ingredient)) or [])

    def pack_ingredients(self, aic_codes: list[str]) -> dict[str, list[dict]]:
        """{AIC code: [{ingredient, quantity, unit}]} from PA_confezioni.csv for the packs asked."""
        wanted = {str(code).strip().zfill(9) for code in aic_codes if str(code).strip()}
        if not wanted or not self.ingredients_file.is_file():
            return {}
        found: dict[str, list[dict]] = {}
        with self.ingredients_file.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
            for row in csv.reader(handle, delimiter=";"):
                if len(row) < 2 or row[0].strip().zfill(9) not in wanted:
                    continue
                name = row[1].strip()
                if not name or name.upper() == "N.D.":
                    continue
                quantity = row[2].strip() if len(row) > 2 else ""
                unit = row[3].strip() if len(row) > 3 else ""
                item = {"ingredient": name}
                if quantity and unit and unit.upper() != "N.D.":
                    item.update({"quantity": quantity, "unit": unit})
                found.setdefault(row[0].strip().zfill(9), []).append(item)
        return found

    def enrich(self, items: list[dict]) -> list[dict]:
        """Medicines-list rows (search results) with their ATC description and the pack's ingredient strengths."""
        names = self.atc_names()
        packs = self.pack_ingredients([item.get("aic", "") for item in items])
        out = []
        for item in items:
            extra = dict(item)
            atc = str(item.get("atc") or "").upper()
            if atc and names.get(atc):
                extra["atc_description"] = names[atc]
            aic = str(item.get("aic") or "").strip().zfill(9) if item.get("aic") else ""
            if aic and packs.get(aic):
                extra["ingredients"] = packs[aic]
            extra["source"] = f"{AIFA_SOURCE}, {AIFA_LICENCE}"
            out.append(extra)
        return out


# --------------------------------------------------------------------------- #
# DDInter 2.0
# --------------------------------------------------------------------------- #

@dataclass
class _DDInterIndex:
    groups: str                                              # ATC groups downloaded, e.g. "ABDHLPRV"
    names: set[str] = field(default_factory=set)
    strict: dict[str, set[str]] = field(default_factory=dict)
    loose: dict[str, set[str]] = field(default_factory=dict)
    pairs: dict[frozenset, str] = field(default_factory=dict)    # {frozenset(name_a, name_b): level}


@dataclass
class DDInter:
    folder: Path

    def files(self) -> list[Path]:
        folder = Path(self.folder).expanduser()
        if not folder.is_dir():
            return []
        return sorted(p for p in folder.iterdir() if p.is_file() and DDINTER_FILE.match(p.name))

    def available(self) -> bool:
        return bool(self.files())

    def groups(self) -> str:
        return "".join(sorted({DDINTER_FILE.match(p.name).group(1).upper() for p in self.files()}))

    def missing_groups(self) -> str:
        have = self.groups()
        return "".join(g for g in ATC_GROUPS if g not in have)

    def index(self) -> _DDInterIndex:
        files = self.files()
        if not files:
            raise MedicineDataError(f"no DDInter file (ddinter_downloads_code_<X>.csv) in {self.folder}")

        def build() -> _DDInterIndex:
            index = _DDInterIndex(self.groups())
            for path in files:
                for row in _read(path, ","):
                    a, b = row.get("drug_a", ""), row.get("drug_b", "")
                    if not a or not b or a == b:
                        continue
                    level = row.get("level", "") or "Unknown"
                    key = frozenset((a, b))
                    old = index.pairs.get(key)
                    if old is None or SEVERITY_ORDER.get(level.lower(), 9) < SEVERITY_ORDER.get(old.lower(), 9):
                        index.pairs[key] = level
                    index.names.update((a, b))
            for name in index.names:
                index.strict.setdefault(strict_inn_key(name), set()).add(name)
                index.loose.setdefault(inn_key(name), set()).add(name)
            return index
        return _cached("ddinter", files, build)

    def resolve(self, ingredient: str) -> tuple[list[str], str]:
        """
        (DDInter names, how): "strict"; "salt-stripped" (one name, or the salts of a substance that DDInter also
        lists bare: "Benzylpenicillin" with its potassium / sodium salts); "ambiguous: a, b..." (different substances
        sharing an anion, e.g. the chlorides: none used); "not in DDInter".
        """
        index = self.index()
        strict = index.strict.get(strict_inn_key(ingredient))
        if strict:
            return sorted(strict), "strict"
        loose_key = inn_key(ingredient)
        loose = index.loose.get(loose_key) if loose_key else None
        if not loose:
            return [], "not in DDInter"
        bare = " ".join(sorted(loose_key.split()))
        if len(loose) == 1 or any(strict_inn_key(name) == bare for name in loose):
            return sorted(loose), "salt-stripped"
        return [], "ambiguous: " + ", ".join(sorted(loose))

    def check(self, ingredients: list[str]) -> tuple[list[dict], dict[str, dict]]:
        """(rows found among the ingredients, {ingredient: {ddinter: names, match: how}})."""
        index = self.index()
        names = [i for i in dict.fromkeys(str(x).strip() for x in ingredients) if i]
        resolved = {}
        for name in names:
            found, how = self.resolve(name)
            resolved[name] = {"ddinter": found, "match": how}
        rows = []
        for first, second in combinations(names, 2):
            for a in resolved[first]["ddinter"]:
                for b in resolved[second]["ddinter"]:
                    level = index.pairs.get(frozenset((a, b)))
                    if level:
                        rows.append({"pair": [first, second], "dataset_pair": [a, b], "severity": level,
                                     "description": f"DDInter level {level} (the download has no mechanism text)",
                                     "source": DDINTER_SOURCE, "licence": DDINTER_LICENCE})
        rows.sort(key=lambda r: SEVERITY_ORDER.get(r["severity"].lower(), 9))
        return rows, resolved


# --------------------------------------------------------------------------- #
# Crosswalk and coverage
# --------------------------------------------------------------------------- #

def crosswalk(ingredient: str, aifa: AifaTables | None, ddinter: DDInter | None) -> dict:
    """One ingredient: its AIFA ATC codes (with descriptions) and its DDInter names, and how they were matched."""
    entry: dict = {"ingredient": ingredient}
    if aifa is not None:
        codes = aifa.atc_of(ingredient)
        names = aifa.atc_names()
        entry["atc"] = [{"code": code, "description": names.get(code, "")} for code in codes]
    if ddinter is not None and ddinter.available():
        found, how = ddinter.resolve(ingredient)
        entry["ddinter"] = found
        entry["ddinter_match"] = how
    return entry


def coverage_gaps(entries: list[dict], ddinter: DDInter, found_pairs: set[frozenset]) -> list[dict]:
    """
    Pairs with no DDInter row that the DDInter download CANNOT have: both ingredients have AIFA ATC codes and none of
    them is in a downloaded group. A pair with an ingredient of unknown ATC is listed as "coverage unknown".
    """
    groups = ddinter.groups()
    gaps = []
    for left, right in combinations(entries, 2):
        pair = [left["ingredient"], right["ingredient"]]
        if frozenset(pair) in found_pairs:
            continue
        if not left.get("ddinter") or not right.get("ddinter"):
            continue                                  # the "not in DDInter" list already says it
        left_groups = {c["code"][0] for c in left.get("atc") or []}
        right_groups = {c["code"][0] for c in right.get("atc") or []}
        if not left_groups or not right_groups:
            gaps.append({"pair": pair, "coverage": "unknown (ATC code not found in atc.csv)"})
        elif not (left_groups | right_groups) & set(groups):
            gaps.append({"pair": pair, "coverage": f"NOT covered: ATC groups {''.join(sorted(left_groups))} and "
                                                   f"{''.join(sorted(right_groups))} were not downloaded (have "
                                                   f"{groups}); the pair may exist in DDInter but not here"})
    return gaps
