"""
Medicines: the package leaflet split into its sections, a lookup in a local medicines list, interactions from a
local OPEN dataset. Everything offline; nothing here comes from the model.

  leaflet_sections(text)        the six standard sections of an EU package leaflet (QRD template), Italian or
                                English: what it is and what it is used for, before you take it, how to take it,
                                possible side effects, how to store it, contents of the pack
  MedicineList(path)            a CSV of medicines (the AIFA open-data list of authorised medicines, or any table
                                with a name and an active-ingredient column): search by brand or ingredient
  Interactions(path)            a CSV of interacting pairs (ingredient A, ingredient B, severity, description, source,
                                optional licence: else known_licence(source));
                                which open dataset fills it is the user's choice (health.interactions_file): CarlEgid
                                ships none, and "no interaction found" is only ever said about the dataset checked

Ingredient names are compared through a deterministic INN normaliser (inn_key), so the Italian and English names of
the same substance meet and a list in either language matches the dataset: lower case, accents removed, the irregular
aliases below, Italian chemistry words translated (cloruro -> chloride, calcio -> calcium...), salt, hydrate and ester
words dropped (sodium / sodico, hydrochloride / cloridrato, besylate / besilato, medoxomil, "sale di calcio"...;
strict_inn_key keeps the cation and the anion, so "potassio cloruro" = "Potassium chloride" but not "Sodium
chloride": engine/formats/health/drug_data.py tries it first), the word "acid" / "acido" dropped
("acido folico" / "folic acid"), a small explicit alias table for the irregular common cases (paracetamolo /
acetaminophen, adrenalina / epinephrine, rifampicina / rifampin, iperico / St John's wort...), then spelling rules
applied to both sides: ph -> f, h dropped (th -> t, ch -> c), y -> i, x -> s, k -> c, nf -> mf (anfetamina), double
letters made single, -ium -> -io, and the final vowel dropped, which covers the suffix pairs -ina/-ine, -cina/-cin,
-olo/-ol, -azolo/-azole, -ato/-ate, -ene/-en ("claritromicina" / "clarithromycin", "tizanidina" / "tizanidine",
"esomeprazolo" / "esomeprazole"). Names that still differ are reported as not found, never assumed.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

SECTION_KEYS = ("what_it_is", "before_use", "how_to_use", "side_effects", "storage", "contents")
SECTION_TITLES = {
    "what_it_is": "What it is and what it is used for",
    "before_use": "What you need to know before you take it",
    "how_to_use": "How to take it",
    "side_effects": "Possible side effects",
    "storage": "How to store it",
    "contents": "Contents of the pack and other information",
}
_HEADINGS = {
    "what_it_is": r"che\s+cos['’]?\s*[eè]\b.{0,80}?\s+e\s+a\s+cosa\s+serve|what\s+.{0,80}?\s+is\s+and\s+what\s+it\s+is"
                  r"\s+used\s+for",
    "before_use": r"cosa\s+deve\s+sapere\s+prima\s+di\s+(?:prendere|usare|assumere|utilizzare|ricevere)|what\s+you\s+"
                  r"need\s+to\s+know\s+before\s+you\s+(?:take|use|are\s+given|receive)",
    "how_to_use": r"come\s+(?:prendere|usare|assumere|utilizzare|viene\s+somministrato)|how\s+to\s+(?:take|use)|"
                  r"how\s+.{0,40}?\s+is\s+given",
    "side_effects": r"possibili\s+effetti\s+indesiderati|possible\s+side\s+effects",
    "storage": r"come\s+conservare|how\s+to\s+store",
    "contents": r"contenuto\s+della\s+confezione|contents\s+of\s+the\s+pack",
}
SALT_WORDS = {"sodium", "sodico", "sodica", "potassium", "potassico", "potassica", "hydrochloride", "cloridrato",
              "besylate", "besilato", "maleate", "maleato", "mesylate", "mesilato", "succinate", "succinato",
              "tartrate", "tartrato", "sulfate", "sulphate", "solfato", "fumarate", "fumarato", "citrate", "citrato",
              "dihydrate", "diidrato", "monohydrate", "monoidrato", "calcium", "calcico", "magnesium", "magnesico",
              "hyclate", "iclato", "bromide", "bromuro", "acetate", "acetato", "phosphate", "fosfato", "trihydrate",
              "triidrato", "hemihydrate", "emiidrato", "oxalate", "ossalato", "sesquihydrate", "sesquidrato",
              "hexahydrate", "esaidrato", "anhydrous", "anidro", "anidra", "medoxomil", "cilexetil", "erbumine",
              "sale"}
# Words that only fill a salt's name ("rosuvastatina sale di calcio"): dropped with the salt words
FILLER_WORDS = {"di", "of"}
# Hydrate / filler words: the only ones the STRICT key drops (it keeps the cation and the anion, so "sodium chloride"
# and "potassium chloride" stay two substances; drug_data.py matches a dataset with it first)
HYDRATE_WORDS = {"dihydrate", "diidrato", "monohydrate", "monoidrato", "trihydrate", "triidrato", "hemihydrate",
                 "emiidrato", "sesquihydrate", "sesquidrato", "hexahydrate", "esaidrato", "anhydrous", "anidro",
                 "anidra", "sale", "di", "of"}
# Italian chemistry words -> English, applied word by word by the strict key ("potassio cloruro" meets "Potassium
# chloride", "magnesio idrossido" meets "Magnesium hydroxide")
CHEMISTRY_WORDS = {"sodio": "sodium", "potassio": "potassium", "calcio": "calcium", "magnesio": "magnesium",
                   "ferro": "iron", "ferroso": "ferrous", "ferrico": "ferric", "zinco": "zinc", "alluminio": "aluminum",
                   "aluminium": "aluminum", "litio": "lithium", "cloruro": "chloride", "bicarbonato": "bicarbonate",
                   "carbonato": "carbonate", "idrossido": "hydroxide", "ossido": "oxide", "ioduro": "iodide",
                   "fluoruro": "fluoride", "solfato": "sulfate", "sulphate": "sulfate", "citrato": "citrate",
                   "fosfato": "phosphate", "acetato": "acetate", "lattato": "lactate", "gluconato": "gluconate",
                   "bromuro": "bromide", "glucosio": "glucose", "destrosio": "dextrose"}


ACID_WORDS = {"acid", "acido"}
# Irregular names the spelling rules cannot join: the Italian (or British / older INN) name -> the name an open
# dataset uses. Compared without accents and case; a multi-word key matches whole words.
INN_ALIASES = {
    "paracetamolo": "acetaminophen", "paracetamol": "acetaminophen",
    "acido acetilsalicilico": "aspirin", "acetilsalicilico": "aspirin", "acetylsalicylic": "aspirin",
    "adrenalina": "epinephrine", "adrenaline": "epinephrine",
    "noradrenalina": "norepinephrine", "noradrenaline": "norepinephrine",
    "petidina": "meperidine", "pethidine": "meperidine",
    "rifampicina": "rifampin", "rifampicin": "rifampin",
    "iperico": "st john's wort", "erba di san giovanni": "st john's wort", "hypericum": "st john's wort",
    "blu di metilene": "methylene blue", "metiltioninio": "methylene blue", "methylthioninium": "methylene blue",
    "ergometrina": "ergonovine", "ergometrine": "ergonovine",
    "metilergometrina": "methylergonovine", "methylergometrine": "methylergonovine",
    "salbutamolo": "albuterol", "salbutamol": "albuterol",
    "glibenclamide": "glyburide",
    "amfepramone": "diethylpropion",
    "lisdexamefetamine": "lisdexamfetamine",          # the spelling of one open dataset
    "moclobamide": "moclobemide",                     # idem
    "pompelmo": "grapefruit", "succo di pompelmo": "grapefruit",
    "frusemide": "furosemide",
    "oestradiol": "estradiol",
}


# Licence of a row whose file has no licence column, by a word of its source column (first match wins)
KNOWN_LICENCES = (
    ("ONC High-Priority", "no licence declared: facts from the US ONC-sponsored high-priority list (public domain)"),
    ("DDInter", "CC BY-NC-SA 4.0: personal non-commercial use only, never redistributed"),
    ("AIFA", "CC BY 4.0 (Fonte: AIFA)"),
)


class MedicineDataError(ValueError):
    pass


def known_licence(source: str) -> str:
    """The licence of a dataset named in a row's source, or a plain "not stated" (never guessed)."""
    for word, licence in KNOWN_LICENCES:
        if word.lower() in str(source or "").lower():
            return licence
    return "not stated in the dataset (see the SOURCE.txt kept with it)"


def leaflet_sections(text: str) -> dict[str, str]:
    """{section key: text} of a package leaflet; the sections not found are absent. The numbered heading of each
    section ("1. Che cos'è ... e a cosa serve") is found once, the first time after the table of contents."""
    flat = text or ""
    positions: dict[str, int] = {}
    for key, pattern in _HEADINGS.items():
        matches = [m.start() for m in re.finditer(rf"(?:^|\n)\s*\d?\.?\s*(?:{pattern})", flat, re.IGNORECASE)]
        if matches:
            # leaflets list the six headings first (contents): the body heading is the LAST occurrence
            positions[key] = matches[-1]
    ordered = sorted(positions.items(), key=lambda item: item[1])
    sections = {}
    for index, (key, start) in enumerate(ordered):
        end = ordered[index + 1][1] if index + 1 < len(ordered) else len(flat)
        sections[key] = flat[start:end].strip()
    return sections


def _plain(text: str) -> str:
    """Lower case, accents removed."""
    decomposed = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _spelling(word: str) -> str:
    """One word in a spelling shared by its Italian and English INN (see the module docstring)."""
    word = word.replace("ph", "f").replace("h", "").replace("y", "i").replace("x", "s").replace("k", "c")
    word = word.replace("nf", "mf").replace("ae", "e")
    word = re.sub(r"(.)\1+", r"\1", word)                # double letters: teofillina / theophylline
    if word.endswith("ium"):
        word = word[:-3] + "io"                           # litio / lithium
    if len(word) > 4 and word[-1] in "aeio":
        word = word[:-1]                                  # -ina/-ine, -olo/-ol, -azolo/-azole, -cina/-cin...
    return word


def _key_words(name: str, dropped: set[str]) -> list[str]:
    # the aliases first: some hold a filler word ("erba di san giovanni", "succo di pompelmo")
    def bare(text: str) -> str:                         # apostrophes removed: "St John's wort" -> "st johns wort"
        return _plain(text).replace("'", "")

    phrase = f" {' '.join(re.findall(r'[a-z0-9]+', bare(name)))} "
    for alias in sorted(INN_ALIASES, key=len, reverse=True):        # longest first: "acido acetilsalicilico"
        if f" {bare(alias)} " in phrase:
            phrase = phrase.replace(f" {bare(alias)} ", f" {bare(INN_ALIASES[alias])} ")
    words = [CHEMISTRY_WORDS.get(w, w) for w in phrase.split()]
    return [_spelling(w) for w in words if w not in dropped and w not in ACID_WORDS]


def inn_key(name: str) -> str:
    """The normalised form of an ingredient name, the same for its Italian and English INN (deterministic, offline);
    salt words dropped ("amlodipina besilato" = "amlodipine", "atorvastatina calcio triidrato" = "atorvastatin")."""
    return " ".join(_key_words(name, SALT_WORDS | FILLER_WORDS))


def strict_inn_key(name: str) -> str:
    """inn_key that KEEPS the salt's cation and anion (only hydrate / filler words dropped, the Italian chemistry
    words translated, the words sorted): "potassio cloruro" = "Potassium chloride", and != "Sodium chloride"."""
    return " ".join(sorted(_key_words(name, HYDRATE_WORDS)))


def same_substance(a: str, b: str) -> bool:
    left, right = inn_key(a), inn_key(b)
    return bool(left) and bool(right) and (left == right or f" {left} " in f" {right} " or f" {right} " in f" {left} ")


def _rows(path: Path) -> tuple[list[str], list[list[str]]]:
    path = Path(path).expanduser()
    if not path.is_file():
        raise MedicineDataError(f"the file {path} does not exist")
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace") if b"\xef\xbb\xbf" in raw[:3] or _utf8(raw) else \
        raw.decode("latin-1")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if not rows:
        raise MedicineDataError(f"{path.name} is empty")
    return [h.strip().lower() for h in rows[0]], rows[1:]


def _utf8(raw: bytes) -> bool:
    try:
        raw.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _column(header: list[str], names: tuple[str, ...]) -> int | None:
    for name in names:
        if name in header:
            return header.index(name)
    return None


@dataclass
class MedicineList:
    """A local list of authorised medicines (AIFA open data: denominazione, pa_associati, codice_atc, forma...)."""
    path: Path

    NAME = ("denominazione", "medicinale", "farmaco", "nome", "name", "product name", "brand")
    INGREDIENT = ("pa_associati", "principio_attivo", "principio attivo", "principi attivi", "active ingredient",
                  "active_ingredient", "active substance", "active_substance", "ingredient", "substance")
    EXTRA = {"atc": ("codice_atc", "atc", "atc code"), "form": ("forma", "pharmaceutical form", "dosage form", "form"),
             "pack": ("descrizione", "confezione", "package", "pack"), "aic": ("codice_aic", "aic", "aic code"),
             "holder": ("ragione_sociale", "titolare", "marketing authorisation holder", "company"),
             "status": ("stato_amministrativo", "status"), "leaflet": ("link", "fi", "leaflet", "url")}

    def search(self, query: str, limit: int = 20) -> list[dict]:
        header, rows = _rows(self.path)
        name, ingredient = _column(header, self.NAME), _column(header, self.INGREDIENT)
        if name is None and ingredient is None:
            raise MedicineDataError("the medicines file needs a name column (denominazione) or an active-ingredient "
                                    "column (pa_associati / principio_attivo)")
        extras = {key: _column(header, names) for key, names in self.EXTRA.items()}
        wanted = str(query or "").strip().lower()
        found, seen = [], set()
        for row in rows:
            def cell(index, r=row):
                return r[index].strip() if index is not None and index < len(r) else ""

            brand, substance = cell(name), cell(ingredient)
            if wanted not in brand.lower() and wanted not in substance.lower() and not same_substance(wanted, substance):
                continue
            item = {"name": brand, "active_ingredient": substance,
                    **{key: cell(index) for key, index in extras.items() if cell(index)}}
            key = (brand.lower(), substance.lower(), item.get("form", ""), item.get("pack", ""))
            if key in seen:
                continue
            seen.add(key)
            found.append(item)
            if len(found) >= limit:
                break
        return found

    def brand_ingredients(self, brands: list[str]) -> dict[str, list[str]]:
        """{brand: its active ingredients} for the names that are EXACTLY a medicine's name in the list (one pass;
        a name that is not a brand is left out: it is taken as an ingredient)."""
        header, rows = _rows(self.path)
        name, ingredient = _column(header, self.NAME), _column(header, self.INGREDIENT)
        if name is None or ingredient is None:
            return {}
        wanted = {str(b).strip().lower(): str(b).strip() for b in brands if str(b).strip()}
        found: dict[str, list[str]] = {}
        for row in rows:
            if max(name, ingredient) >= len(row):
                continue
            brand = row[name].strip().lower()
            if brand in wanted and row[ingredient].strip():
                bucket = found.setdefault(wanted[brand], [])
                if row[ingredient].strip() not in bucket:
                    bucket.append(row[ingredient].strip())
        return found


@dataclass
class Interactions:
    """A local table of interacting ingredient pairs, from the open dataset the user chose."""
    path: Path

    A = ("drug_a", "ingredient_a", "substance_a", "drug1", "drug 1", "drug_1", "farmaco_a", "principio_a", "object")
    B = ("drug_b", "ingredient_b", "substance_b", "drug2", "drug 2", "drug_2", "farmaco_b", "principio_b",
         "precipitant")
    SEVERITY = ("severity", "level", "gravità", "gravita", "livello")
    TEXT = ("description", "effect", "descrizione", "effetto", "mechanism", "management", "note")
    SOURCE = ("source", "fonte", "reference", "riferimento")
    LICENCE = ("licence", "license", "licenza")

    def check(self, ingredients: list[str]) -> tuple[list[dict], list[str]]:
        """(interactions found among the ingredients, ingredients that appear nowhere in the dataset)."""
        header, rows = _rows(self.path)
        a, b = _column(header, self.A), _column(header, self.B)
        if a is None or b is None:
            raise MedicineDataError("the interactions file needs two ingredient columns (drug_a, drug_b)")
        severity, text, source, licence = (_column(header, self.SEVERITY), _column(header, self.TEXT),
                                           _column(header, self.SOURCE), _column(header, self.LICENCE))
        names = [i for i in dict.fromkeys(str(x).strip() for x in ingredients) if i]
        present: set[str] = set()
        found = []
        for row in rows:
            def cell(index, r=row):
                return r[index].strip() if index is not None and index < len(r) else ""

            left, right = cell(a), cell(b)
            hit_left = [n for n in names if same_substance(n, left)]
            hit_right = [n for n in names if same_substance(n, right)]
            present.update(hit_left + hit_right)
            for first in hit_left:
                for second in hit_right:
                    if first != second:
                        found.append({"pair": [first, second], "dataset_pair": [left, right],
                                      "severity": cell(severity), "description": cell(text), "source": cell(source),
                                      "licence": cell(licence) or known_licence(cell(source))})
        unique, seen = [], set()
        for item in found:
            key = frozenset(item["pair"]) | {item["description"]}
            if key not in seen:
                seen.add(key)
                unique.append(item)
        return unique, [n for n in names if n not in present]
