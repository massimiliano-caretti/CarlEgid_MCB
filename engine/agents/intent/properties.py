"""
Requested properties of a deliverable (EV-1: EV26-13 + EV26-14 + EV26-25, agent.deliverable_checks, off).

The Intent Contract's checklist for a turn that is not coding (the coding turn keeps engine/agents/modes/
requirements.py): from the user's own words, deterministically (no model call, microseconds), the properties a
document, spreadsheet / CSV, AppliCE, sound, video, 3D model or picture must have, each with an ID (P1, P2...) and
the words it came from:

  total      a total the result must show: the number the request states ("totale 35"), else the one the input table
             gives (engine/tools/framework/domain_probes.py: quantity x price, or its one amount column)
  count      N rows / columns / pages / slides / sections ("at least" / "at most" kept as a bound)
  section    a named part: "sections: Introduction, Methods", "with a separate note", "con un riepilogo"
  duration   the length of a sound or a video ("30 seconds", "almeno 12 s"), in seconds
  size       a physical size of a 3D model ("120 mm", "12 x 8 x 4 cm", in mm) or of a picture / video ("1920x1080", px)
  format     the file format asked ("as CSV", "in PDF", "un file Excel")

Each property ends with one status (engine/agents/review/deliverable_check.py): passed, failed, unverified (with the
reason) or inapplicable. A failed one keeps the deliverable "partial": it is never shown complete.

The patterns are multilingual user-input data (it, en, fr, es, de, pt), matched on lower-cased text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from engine.core.i18n import localization_fields

PENDING, PASSED, FAILED, UNVERIFIED, INAPPLICABLE = "pending", "passed", "failed", "unverified", "inapplicable"
COMPLETE, PARTIAL = "complete", "partial"
TOTAL, COUNT, SECTION, DURATION, SIZE, FORMAT = "total", "count", "section", "duration", "size", "format"
EQUAL, AT_LEAST, AT_MOST = "eq", "min", "max"
# The kinds of deliverable (domain_probes.kind_of) and the request words that ask for one
DOCUMENT, TABLE, AUDIO, VIDEO, MODEL3D, IMAGE, APPLICE = "document", "table", "audio", "video", "model3d", "image", "applice"
MAX_PROPERTIES = 12
MAX_SECTIONS = 8
WORDS_CHARS = 80

# --------------------------------------------------------------------------- #
# Patterns (user input data)
# --------------------------------------------------------------------------- #

NUMBER = r"\d+(?:[ '’.,]\d+)*"
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                "ten": 10, "twelve": 12, "twenty": 20, "uno": 1, "una": 1, "due": 2, "tre": 3, "quattro": 4,
                "cinque": 5, "sei": 6, "sette": 7, "otto": 8, "nove": 9, "dieci": 10, "dodici": 12, "venti": 20,
                "deux": 2, "trois": 3, "dos": 2, "tres": 3, "zwei": 2, "drei": 3, "dois": 2, "três": 3}
COUNT_NUMBER = NUMBER + "|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))
AT_LEAST_WORDS = (r"at least|no less than|minimum|min\.?|almeno|minimo|non meno di|au moins|al menos|mindestens|"
                  r"pelo menos|no menos de|>=|≥")
AT_MOST_WORDS = (r"at most|no more than|up to|maximum|max\.?|under|less than|massimo|al massimo|non più di|fino a|"
                 r"meno di|sotto i|au plus|jusqu'à|como máximo|hasta|höchstens|bis zu|no máximo|até|<=|≤")
BOUND = re.compile(rf"(?:(?P<least>{AT_LEAST_WORDS})|(?P<most>{AT_MOST_WORDS}))\s*(?:di\s+|de\s+|of\s+)?$")

TOTAL_WORD = r"(?<![\w-])(?:grand[ -]total|total[ei]?|totaux|totales|totaal|somma|summe|gesamt(?:summe|betrag)?|insgesamt)\b"
TOTAL_ASKED = re.compile(TOTAL_WORD)
TOTAL_STATED = re.compile(
    TOTAL_WORD + r"\s*(?:(?:must|should|has to|needs to|will|ought to)\s+(?:be|equal|come to)|deve\s+(?:essere|fare|dare|"
    r"risultare|venire)|dovrebbe\s+(?:essere|fare|dare)|doit\s+être|debe\s+ser|deve\s+ser|muss\s+sein|soll\s+sein|"
    r"is|è|e'|sia|ist|est|es|é|=|:|pari\s+a|equal\s+to|of|di|de|von|da)?\s*(?:[€$£]|eur\b|euro\b)?\s*(" + NUMBER + r")"
    r"(?!\s*(?:%|[x×*]|rows?|righe|items?|voci|elementi|products?|prodotti|lines?|records?|entries|pezzi|units?))")

COUNT_UNITS = {
    "rows": r"rows?|righe|riga|lines?|records?|entries|items?|voci|elementi|products?|prodotti|lignes|filas|zeilen|"
            r"linhas|registros?",
    "columns": r"columns?|colonne|colonnes|columnas|spalten|colunas",
    "pages": r"pages?|pagine|pagina|páginas?|seiten",
    "slides": r"slides?|diapositive|diapositives|diapositivas|folien|lucidi",
    "sections": r"sections?|sezioni|sezione|chapters?|capitoli|secciones|abschnitte|kapitel|seções|capítulos",
}
COUNT_PATTERN = re.compile(r"(?<![\w.,])(" + COUNT_NUMBER + r")\s+(?:\w+\s+)?(" + "|".join(COUNT_UNITS.values()) + r")\b")

DURATION_UNITS = {1.0: r"s|secs?|seconds?|secondi|secondo|secondes?|segundos?|sekunden?",
                  60.0: r"mins?|minutes?|minuti|minuto|minutos?|minuten?",
                  3600.0: r"h|hours?|ore|ora|heures?|horas?|stunden?"}
DURATION_PATTERN = re.compile(r"(?<![\w.,])(" + COUNT_NUMBER + r"|mezzo|half an?)\s*(" + "|".join(DURATION_UNITS.values())
                      + r")\b(?!\s*(?:ago|fa|before|prima)\b)")
EVERY = re.compile(r"\b(?:every|each|ogni|chaque|cada|alle|jede[nr]?)\s*$")

LENGTH_UNITS = {"mm": 1.0, "millimeter": 1.0, "millimetre": 1.0, "millimetri": 1.0, "millimetro": 1.0,
                "cm": 10.0, "centimeter": 10.0, "centimetre": 10.0, "centimetri": 10.0, "centimetro": 10.0,
                "m": 1000.0, "meter": 1000.0, "metre": 1000.0, "metri": 1000.0, "metro": 1000.0,
                "inch": 25.4, "inches": 25.4, "pollici": 25.4, "pollice": 25.4, '"': 25.4}
LENGTH_UNIT = (r"mm|millimet(?:er|re|ri|ro)s?|cm|centimet(?:er|re|ri|ro)s?|m|met(?:er|re|ri|ro)s?|inch(?:es)?|"
               r"pollic[ei]|\"")
PIXELS = r"px|pixels?|pixel"
DIMENSIONS = re.compile(r"(?<![\w.,])(" + NUMBER + r")\s*[x×*]\s*(" + NUMBER + r")(?:\s*[x×*]\s*(" + NUMBER + r"))?"
                        r"\s*(" + LENGTH_UNIT + "|" + PIXELS + r")?(?![\w])")
ONE_LENGTH = re.compile(r"(?<![\w.,x×*])(" + NUMBER + r")\s*(" + LENGTH_UNIT + "|" + PIXELS + r")(?![\w])")

FORMATS: dict[str, tuple[str, ...]] = {
    "csv": (".csv",), "tsv": (".tsv",), "xlsx": (".xlsx", ".xlsm", ".xls", ".ods"), "excel": (".xlsx", ".xlsm", ".xls"),
    "pdf": (".pdf",), "docx": (".docx", ".doc", ".odt"), "word": (".docx", ".doc", ".odt"),
    "markdown": (".md", ".markdown"), "md": (".md", ".markdown"), "html": (".html", ".htm"), "json": (".json",),
    "txt": (".txt",), "pptx": (".pptx", ".odp"), "powerpoint": (".pptx",), "mp3": (".mp3",), "wav": (".wav",),
    "flac": (".flac",), "ogg": (".ogg", ".oga", ".opus"), "mp4": (".mp4", ".m4v"), "webm": (".webm",),
    "mov": (".mov",), "gif": (".gif",), "png": (".png",), "jpg": (".jpg", ".jpeg"), "jpeg": (".jpg", ".jpeg"),
    "svg": (".svg",), "webp": (".webp",), "stl": (".stl",), "obj": (".obj",), "glb": (".glb",), "gltf": (".gltf", ".glb"),
    "3mf": (".3mf",), "ply": (".ply",),
}
FORMAT_NAMES = "|".join(sorted((re.escape(name) for name in FORMATS), key=len, reverse=True))
# "as CSV", "in PDF", "into a .xlsx", "in formato Excel", "un file CSV", "a PDF": the format of the result (never the
# one of an input: "from a CSV", "dal PDF")
FORMAT_ASKED = re.compile(
    r"(?<!from )(?<!dal )(?<!dalla )(?<!dallo )(?<!da )(?<!du )(?<!von )(?<!aus )(?<!del )(?<!do )"
    r"\b(?:as|in|into|to|in formato|formato|come|en|au format|als|como|em|para|a|an|un|una|uno|une|ein|eine|um|uma)\s+"
    r"(?:an?\s+|un\s+|una\s+|file\s+|un file\s+|a file\s+)?\.?(" + FORMAT_NAMES + r")\b(?!\s*(?:file\s+)?(?:allegat|attached|"
    r"joint|adjunt|angeh))")

# Named parts: a closed vocabulary of the usual parts of a report, each with its words in six languages
PARTS: dict[str, tuple[str, ...]] = {
    "note": ("note", "notes", "nota", "notas", "remarque", "anmerkung", "anmerkungen", "notiz", "hinweis", "hinweise"),
    "summary": ("summary", "riepilogo", "sommario", "sintesi", "riassunto", "résumé", "resumen", "zusammenfassung",
                "resumo", "abstract"),
    "introduction": ("introduction", "intro", "introduzione", "premessa", "introducción", "einleitung", "einführung",
                     "introdução"),
    "conclusion": ("conclusion", "conclusions", "conclusione", "conclusioni", "conclusión", "conclusiones", "fazit",
                   "schluss", "schlussfolgerung", "conclusão", "conclusões"),
    "references": ("references", "bibliography", "riferimenti", "bibliografia", "fonti", "sources", "références",
                   "referencias", "literatur", "quellen", "referências"),
    "appendix": ("appendix", "appendice", "allegato", "annexe", "apéndice", "anexo", "anhang", "apêndice"),
    "recommendations": ("recommendations", "raccomandazioni", "consigli", "recommandations", "recomendaciones",
                        "empfehlungen", "recomendações"),
    "methods": ("methods", "method", "metodi", "metodo", "metodologia", "méthodes", "métodos", "methoden", "methodik"),
    "results": ("results", "risultati", "résultats", "resultados", "ergebnisse"),
    "table": ("table", "tabella", "tableau", "tabla", "tabelle", "tabela"),
    "chart": ("chart", "graph", "plot", "grafico", "diagramma", "graphique", "gráfico", "diagramm", "schaubild"),
}
PART_OF = {word: key for key, words in PARTS.items() for word in words}
PART_WORDS = "|".join(sorted((re.escape(word) for word in PART_OF), key=len, reverse=True))
PART_ASKED = re.compile(
    r"\b(?:with|and|plus|including|include|includes|also|con|e|ed|più|anche|includi|avec|et|aussi|y|incluye|mit|und|"
    r"auch|com|inclui)\s+(?:(?:a|an|the|one|un|una|uno|un'|il|la|lo|l'|i|le|gli|une|des|el|los|las|ein|eine|einen|"
    r"einer|der|die|das|um|uma|o|os|as)\s*)?(?:(?:separate|separata|separato|distinct|short|brief|breve|piccol[ao]|"
    r"final|finale|small|séparée?|separada|kurze?n?|eigene[nr]?)\s+)?(" + PART_WORDS + r")\b"
    r"|\b(?:a|an|one|un|una|une|ein|eine|um|uma)\s+(?:separate|separata|separato|distinct|séparée?|separada|eigene[nr]?)"
    r"\s+(" + PART_WORDS + r")\b")
SECTION_LIST = re.compile(
    r"\b(?:sections?|sezioni|headings?|titoli|parts?|parti|chapters?|capitoli|secciones|abschnitte|seções|rubriques)"
    r"\s*(?::|called|named|chiamate|intitolate|denominate|come|nommées|llamadas|namens)?\s*"
    r"((?:[\"'«“]?[\w][\w' -]{0,40}[\"'»”]?\s*(?:,|;|\band\b|\be\b|\bet\b|\by\b|\bund\b)\s*){1,7}[\"'«“]?[\w][\w' -]{0,40}"
    r"[\"'»”]?)")
LIST_SPLIT = re.compile(r"\s*(?:,|;|\band\b|\be\b|\bet\b|\by\b|\bund\b)\s*")
LEADING_ARTICLE = re.compile(r"^(?:the|a|an|il|la|lo|l'|le|les|el|los|las|der|die|das|o|os|as)\s+", re.IGNORECASE)

# Words that name a kind of deliverable: a property of that kind with no such file is a missing part (failed), one
# of a kind nobody asked for is "inapplicable" (the 30 minutes of the video being summarised in a document)
ASKED_KINDS: dict[str, re.Pattern] = {
    DOCUMENT: re.compile(r"\b(?:report|document|documento|doc|relazione|rapporto|resoconto|letter|lettera|essay|"
                         r"articolo|article|memo|verbale|pdf|word|docx|markdown|rapport|informe|bericht|relatório|"
                         r"presentation|presentazione|slides?|pptx)\b"),
    TABLE: re.compile(r"\b(?:csv|tsv|spreadsheet|foglio(?: di calcolo)?|excel|xlsx|tabella|table|tableur|hoja de "
                      r"cálculo|tabelle|planilha|workbook)\b"),
    AUDIO: re.compile(r"\b(?:audio|song|track|brano|canzone|music|musica|podcast|jingle|sound|suono|melod\w+|mp3|wav|"
                      r"flac|chanson|canción|lied|música)\b"),
    VIDEO: re.compile(r"\b(?:video|clip|filmato|film|animation|animazione|mp4|webm|vidéo|vídeo)\b"),
    MODEL3D: re.compile(r"\b(?:3d|stl|mesh|glb|gltf|3mf|obj|stampa 3d|3d print\w*|modello|model|oggetto|object|pezzo|"
                        r"part|objet|objeto|modell)\b"),
    IMAGE: re.compile(r"\b(?:image|picture|immagine|foto|photo|disegno|drawing|logo|icon|icona|poster|illustrazione|"
                      r"illustration|png|jpe?g|webp|imagen|bild|imagem|wallpaper|sfondo)\b"),
    APPLICE: re.compile(r"\b(?:applice|app|web ?page|pagina web|pagina|page|dashboard|sito|website|landing)\b"),
}
# What names an input, not a result, in the three words before a kind word
INPUT_BEFORE = re.compile(r"\b(?:this|these|that|the attached|attached|from|questo|questa|quest'|quel(?:lo|la)?|"
                          r"allegat[oa]|da|dal|dalla|dallo|ce|cette|du|este|esta|dieses|diesem|diesen|aus|deste|desta)"
                          r"\b(?:\s+(?!(?:into|a|an|un|una|une|to|as|in|come|en|ein\w*)\b)[\w'-]+){0,2}\s*$")
FORMAT_KIND = {".csv": TABLE, ".tsv": TABLE, ".xlsx": TABLE, ".xlsm": TABLE, ".xls": TABLE, ".ods": TABLE,
               ".mp3": AUDIO, ".wav": AUDIO, ".flac": AUDIO, ".ogg": AUDIO, ".mp4": VIDEO, ".webm": VIDEO,
               ".mov": VIDEO, ".m4v": VIDEO, ".gif": IMAGE, ".png": IMAGE, ".jpg": IMAGE, ".jpeg": IMAGE,
               ".svg": IMAGE, ".webp": IMAGE, ".stl": MODEL3D, ".obj": MODEL3D, ".glb": MODEL3D, ".gltf": MODEL3D,
               ".3mf": MODEL3D, ".ply": MODEL3D}

# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #


@dataclass
class Property:
    """One requested property: what to check, from which words, and (after the check) its status."""
    id: str
    kind: str
    words: str                                      # the user's own words it came from
    expected: float | None = None                   # total, count, duration (s); size: the largest side
    values: tuple[float, ...] = ()                  # size: every side asked (mm or px), largest first
    unit: str = ""                                  # count: rows | columns | pages | slides | sections; size: mm | px
    bound: str = EQUAL                              # eq | min | max
    name: str = ""                                  # section: the part's key or its own name; format: the format
    status: str = PENDING
    reason: Any = ""                                # msg() text: the evidence, or why it could not be checked
    file: str = ""                                  # the file the evidence comes from

    def row(self) -> dict:
        """The card / delivery row: the words, the status and the reason (localizable)."""
        return {"id": self.id, "kind": self.kind, "text": self.words, "status": self.status,
                "reason": str(self.reason or ""), **localization_fields(self.reason, "reason_"),
                **({"file": self.file} if self.file else {})}


@dataclass
class PropertySet:
    items: list[Property] = field(default_factory=list)
    asked: set[str] = field(default_factory=set)    # the deliverable kinds the request names
    formats: set[str] = field(default_factory=set)  # the suffixes of the formats asked

    def __bool__(self) -> bool:
        return bool(self.items)

    def outcome(self) -> str:
        """partial: a property failed (a missing part included); unverified: one could not be checked; complete:
        every applicable one passed; "" without properties."""
        statuses = {item.status for item in self.items}
        if not self.items:
            return ""
        if FAILED in statuses:
            return PARTIAL
        if statuses & {UNVERIFIED, PENDING}:
            return UNVERIFIED
        return COMPLETE

    def rows(self) -> list[dict]:
        return [item.row() for item in self.items]

    def failed(self) -> list[Property]:
        return [item for item in self.items if item.status == FAILED]


# --------------------------------------------------------------------------- #
# Numbers
# --------------------------------------------------------------------------- #

def parse_number(text: str) -> float | None:
    """A number as people write it: "35", "35,50", "1.234,56", "1,234.56", "1 234", "1'234" (None when it is not one).
    A single separator followed by exactly three digits groups thousands; otherwise it is the decimal mark."""
    raw = re.sub(r"(?<=\d)[ '’](?=\d{3}\b)", "", str(text or "").strip())
    word = NUMBER_WORDS.get(raw.lower())
    if word is not None:
        return float(word)
    if not re.fullmatch(r"[+-]?\d[\d.,]*", raw):
        return None
    if "," in raw and "." in raw:
        decimal = "," if raw.rfind(",") > raw.rfind(".") else "."
        raw = raw.replace("." if decimal == "," else ",", "").replace(decimal, ".")
    elif raw.count(",") + raw.count(".") >= 1:
        mark = "," if "," in raw else "."
        parts = raw.split(mark)
        if len(parts) > 2 or (len(parts[-1]) == 3 and len(parts[0].lstrip("+-")) <= 3 and parts[0].lstrip("+-") != "0"):
            raw = raw.replace(mark, "")                     # thousands
        else:
            raw = raw.replace(mark, ".")
    try:
        return float(raw)
    except ValueError:
        return None


def _bound_before(text: str, start: int) -> str:
    match = BOUND.search(text[max(0, start - 24):start].rstrip())
    if match is None:
        return EQUAL
    return AT_LEAST if match.group("least") else AT_MOST


def _words(text: str, match: re.Match) -> str:
    start, end = match.span()
    return " ".join(text[max(0, start):end].split())[:WORDS_CHARS]


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #

def _totals(text: str) -> list[Property]:
    stated = TOTAL_STATED.search(text)
    if stated is not None:
        return [Property("", TOTAL, _words(text, stated), expected=parse_number(stated.group(1)))]
    asked = TOTAL_ASKED.search(text)
    return [Property("", TOTAL, _words(text, asked))] if asked is not None else []


def _counts(text: str) -> list[Property]:
    found = []
    for match in COUNT_PATTERN.finditer(text):
        value = parse_number(match.group(1))
        unit = next(name for name, pattern in COUNT_UNITS.items() if re.fullmatch(pattern, match.group(2)))
        if value is None or value <= 0 or value != int(value):
            continue
        found.append(Property("", COUNT, _words(text, match), expected=value, unit=unit,
                              bound=_bound_before(text, match.start())))
    return found


def _durations(text: str) -> list[Property]:
    found = []
    for match in DURATION_PATTERN.finditer(text):
        number = match.group(1)
        value = 0.5 if number in ("mezzo", "half a", "half an") else parse_number(number)
        if not value or EVERY.search(text[:match.start()]):
            continue
        scale = next(factor for factor, pattern in DURATION_UNITS.items() if re.fullmatch(pattern, match.group(2)))
        found.append(Property("", DURATION, _words(text, match), expected=value * scale, unit="s",
                              bound=_bound_before(text, match.start())))
    return found


def _length_unit(unit: str) -> tuple[str, float]:
    unit = unit.lower()
    if re.fullmatch(PIXELS, unit):
        return "px", 1.0
    if unit in LENGTH_UNITS:
        return "mm", LENGTH_UNITS[unit]
    stem = unit.rstrip("s")
    for name, factor in LENGTH_UNITS.items():
        if name.rstrip("s") == stem:
            return "mm", factor
    return "", 0.0


def _sizes(text: str) -> list[Property]:
    found, taken = [], []
    for match in DIMENSIONS.finditer(text):
        numbers = [parse_number(value) for value in match.groups()[:3] if value]
        unit, factor = _length_unit(match.group(4) or "")
        if not unit and all(n and n >= 16 and n == int(n) for n in numbers):
            unit, factor = "px", 1.0                  # "1920x1080" with no unit: pixels
        if not unit or any(not n for n in numbers):
            continue
        values = tuple(sorted((n * factor for n in numbers), reverse=True))
        found.append(Property("", SIZE, _words(text, match), expected=values[0], values=values, unit=unit,
                              bound=_bound_before(text, match.start())))
        taken.append(match.span())
    for match in ONE_LENGTH.finditer(text):
        if any(start <= match.start() < end for start, end in taken):
            continue
        value = parse_number(match.group(1))
        unit, factor = _length_unit(match.group(2))
        if not value or not unit:
            continue
        found.append(Property("", SIZE, _words(text, match), expected=value * factor, values=(value * factor,),
                              unit=unit, bound=_bound_before(text, match.start())))
    return found


def _section_names(text: str) -> list[tuple[str, str]]:
    """(name, words) of the parts asked: the explicit lists first, then the usual parts named with an article."""
    names: list[tuple[str, str]] = []
    for match in SECTION_LIST.finditer(text):
        for piece in LIST_SPLIT.split(match.group(1)):
            name = LEADING_ARTICLE.sub("", piece.strip(" \"'«»“”.")).strip()
            if not name or len(name.split()) > 4 or re.search(r"\d", name) or BOUND.search(name.split()[0] + " "):
                break                                   # the list ended: "..., Results, at least 10 rows"
            names.append((PART_OF.get(name.lower(), name), name))
    for match in PART_ASKED.finditer(text):
        word = (match.group(1) or match.group(2) or "").lower()
        names.append((PART_OF[word], _words(text, match)))
    unique, seen = [], set()
    for key, words in names:
        if key.lower() not in seen:
            seen.add(key.lower())
            unique.append((key, words))
    return unique[:MAX_SECTIONS]


def _sections(text: str) -> list[Property]:
    return [Property("", SECTION, words, name=key) for key, words in _section_names(text)]


def _formats(text: str) -> list[Property]:
    found, seen = [], set()
    for match in FORMAT_ASKED.finditer(text):
        name = match.group(1).lower()
        suffixes = FORMATS[name]
        if suffixes[0] in seen:
            continue
        seen.add(suffixes[0])
        found.append(Property("", FORMAT, _words(text, match), name=name))
    return found


def asked_kinds(text: str) -> set[str]:
    """The kinds of deliverable the request names (lower-cased text): not a file name's suffix ("ordini.csv") nor
    an input ("this 30 minute video", "dal PDF allegato")."""
    kinds = set()
    for kind, pattern in ASKED_KINDS.items():
        for match in pattern.finditer(text):
            before = text[max(0, match.start() - 40):match.start()]
            if before.endswith(".") or INPUT_BEFORE.search(before):
                continue
            kinds.add(kind)
            break
    return kinds


def requested_properties(request: str) -> PropertySet:
    """Every requested property of the request, numbered P1.. in the order of the kinds above (no model call)."""
    text = " ".join(str(request or "").lower().split())
    if not text:
        return PropertySet()
    items = [*_totals(text), *_counts(text), *_sections(text), *_durations(text), *_sizes(text), *_formats(text)]
    formats = {suffix for item in items if item.kind == FORMAT for suffix in FORMATS[item.name]}
    kinds = asked_kinds(text) | {FORMAT_KIND[suffix] for suffix in formats if suffix in FORMAT_KIND}
    if formats & {".pdf", ".docx", ".doc", ".odt", ".md", ".markdown", ".html", ".htm", ".txt", ".pptx", ".odp"}:
        kinds.add(DOCUMENT)
    for index, item in enumerate(items[:MAX_PROPERTIES], 1):
        item.id = f"P{index}"
    return PropertySet(items[:MAX_PROPERTIES], kinds, formats)


__all__ = ["APPLICE", "AT_LEAST", "AT_MOST", "AUDIO", "COMPLETE", "COUNT", "DOCUMENT", "DURATION", "EQUAL", "FAILED",
           "FORMAT", "FORMATS", "IMAGE", "INAPPLICABLE", "MODEL3D", "PARTIAL", "PARTS", "PASSED", "PENDING", "Property",
           "PropertySet", "SECTION", "SIZE", "TABLE", "TOTAL", "UNVERIFIED", "VIDEO", "asked_kinds", "parse_number",
           "requested_properties"]
