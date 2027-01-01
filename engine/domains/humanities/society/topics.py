"""
Topic of a news item and opinion / news separation, computed (never guessed by the model).

classify() scores each topic from four signals, strongest first:
  - the sections in the article's address (/politica/, /sport/calcio/, /spettacoli/...): Italian outlets file every
    article under a section, the most reliable signal;
  - the feed's <category> values;
  - the topic hints of the source (La Gazzetta dello Sport -> sport);
  - Italian / English keywords of the title and summary (whole words).
The best score wins; no signal = "other". Items of a LOCAL source are filed under "local" (the user's area) with
their own topic kept as `subtopic`.

is_opinion(): columns, editorials, comments and letters (address sections, categories, title markers) are kept
apart from the news in every digest.
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlparse

# Topic ids -> English label (the digest headings; the model translates for the user)
TOPICS: dict[str, str] = {
    "local": "Local", "politics": "Politics and institutions", "world": "World", "economy": "Economy and work",
    "crime": "Justice and crime", "consumer": "Consumers, scams and recalls", "health": "Health",
    "science_tech": "Science and technology", "environment": "Environment and climate", "school": "School and education",
    "rights": "Rights and society", "sport": "Sport", "culture": "Culture, books and exhibitions",
    "entertainment": "Cinema, TV and streaming", "music": "Music", "games": "Comics, games and esports",
    "lifestyle": "Lifestyle, food and travel", "gossip": "Celebrities", "podcasts": "Podcasts",
    "other": "Other news",
}

# Address sections / category words -> topic
SECTIONS: dict[str, str] = {}
for _topic, _words in {
    "politics": "politica politics interni parlamento governo elezioni istituzioni",
    "world": "esteri mondo world europa ue international internazionale",
    "economy": "economia finanza lavoro economy business mercati soldi fisco tasse pensioni",
    "crime": "cronaca cronache giustizia crime nera",
    "consumer": "consumatori consumi truffe richiami risparmio",
    "health": "salute benessere health medicina sanita",
    "science_tech": "tecnologia tech scienza scienze science innovazione digitale",
    "environment": "ambiente clima green environment meteo",
    "school": "scuola universita istruzione education",
    "rights": "diritti societa migranti religione",
    "sport": ("sport calcio serie-a motori formula-1 f1 motogp tennis ciclismo basket volley pallavolo atletica "
              "rugby nuoto sci calciomercato"),
    "culture": "cultura libri arte mostre teatro idee",
    "entertainment": "spettacoli cinema tv serie-tv televisione streaming",
    "music": "musica music concerti",
    "games": "videogiochi gaming fumetti comics esports",
    "lifestyle": "lifestyle moda viaggi cucina food design casa motori-auto auto",
    "gossip": "gossip people vip",
    "podcasts": "podcast podcasts",
}.items():
    for _word in _words.split():
        SECTIONS[_word] = _topic

# Title / summary keywords (whole words, accents removed) -> topic
KEYWORDS: dict[str, tuple[str, ...]] = {
    "politics": ("governo", "parlamento", "senato", "camera dei deputati", "ministro", "ministra", "premier", "meloni",
                 "schlein", "elezioni", "referendum", "decreto", "legge di bilancio", "quirinale", "sindaco",
                 "consiglio regionale", "parliament", "government", "election", "minister"),
    "world": ("ucraina", "russia", "gaza", "israele", "onu", "nato", "casa bianca", "trump", "putin", "cina",
              "ukraine", "united nations"),
    "economy": ("inflazione", "pil", "spread", "borsa", "istat", "salari", "stipendi", "pensioni", "bonus", "tasse",
                "irpef", "bce", "inflation", "wages", "taxes", "sciopero", "sindacati", "occupazione",
                "partita iva", "partite iva"),
    "crime": ("arrestato", "arrestata", "arresto", "indagato", "indagata", "procura", "tribunale", "omicidio",
              "rapina", "processo", "sentenza", "carabinieri", "polizia", "arrested", "trial", "murder"),
    "consumer": ("truffa", "truffe", "phishing", "richiamo", "richiamati", "antitrust", "codacons", "consumatori",
                 "bollette", "scam", "recall"),
    "health": ("ospedale", "medici", "vaccino", "virus", "tumore", "sanita", "asl", "hospital", "vaccine"),
    "science_tech": ("intelligenza artificiale", "smartphone", "apple", "google", "spazio", "nasa", "esa",
                     "ricercatori", "scienziati", "artificial intelligence", "ai act"),
    "environment": ("clima", "alluvione", "maltempo", "siccita", "emissioni", "rinnovabili", "allerta meteo",
                    "climate", "flood", "wildfire"),
    "school": ("scuola", "studenti", "maturita", "universita", "insegnanti", "school", "students"),
    "rights": ("diritti", "migranti", "femminicidio", "gender", "lgbt", "discriminazione", "papa", "chiesa",
               "rights", "migrants"),
    "sport": ("serie a", "champions league", "gol", "allenatore", "campionato", "partita", "juventus", "inter",
              "milan", "napoli", "fiorentina", "lucchese", "formula 1", "motogp", "gran premio", "sinner", "tennis",
              "giro d'italia", "tour de france", "nazionale", "match", "goal", "coach"),
    "culture": ("libro", "romanzo", "scrittore", "scrittrice", "mostra", "museo", "teatro", "festival letterario",
                "premio strega", "book", "novel", "exhibition", "museum"),
    "entertainment": ("film", "serie tv", "netflix", "sanremo", "regista", "attore", "attrice", "cinema", "x factor",
                      "streaming", "series", "actor", "actress"),
    "music": ("album", "singolo", "concerto", "tour", "band", "rapper", "cantante", "canzone", "fimi", "song",
              "singer"),
    "games": ("videogioco", "videogiochi", "playstation", "nintendo", "xbox", "fumetto", "manga",
              "esports", "video game"),
    "lifestyle": ("ricetta", "ristorante", "vino", "moda", "viaggio", "vacanze", "sagra", "recipe", "travel",
                  "fashion"),
    "gossip": ("gossip", "fidanzata", "fidanzato", "flirt", "matrimonio vip", "influencer"),
}

OPINION_SECTIONS = {"opinioni", "opinione", "commenti", "commento", "editoriali", "editoriale", "rubriche", "rubrica",
                    "lettere", "blog", "blogs", "opinion", "opinions", "op-ed", "columns", "column", "il-commento"}
OPINION_TITLE = re.compile(r"^\s*(l['’]editoriale|editoriale|il commento|commento|l['’]opinione|opinione|"
                           r"la lettera|lettera|il punto|la rubrica|op-ed|opinion|comment)\b\s*[:|—-]?", re.IGNORECASE)


# Typographic apostrophes, read as the straight one: dropped by the ASCII fold, "l’economia" became "leconomia"
APOSTROPHES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u02bc": "'"})


def fold(text: str) -> str:
    """Lower case without accents (whole-word matching across "sanità" / "sanita"); a curly apostrophe is a straight
    one, so "dell’economia" keeps "economia" as a word."""
    plain = unicodedata.normalize("NFKD", (text or "").translate(APOSTROPHES)).encode("ascii", "ignore").decode()
    return plain.lower()


def _sections(url: str) -> list[str]:
    path = urlparse(url or "").path.lower()
    return [segment for segment in re.split(r"/+", path) if segment and not segment.isdigit()][:6]


def _category_words(categories: list[str]) -> list[str]:
    words = []
    for category in categories or []:
        for part in re.split(r"[/,>|]+", fold(category)):
            part = part.strip()
            if part:
                words.append(re.sub(r"\s+", "-", part))
    return words


# Phrases where a sport keyword means something else ("partita IVA" is a VAT number, not a match)
NOT_SPORT = re.compile(r"\bpartit[ae] (?:iva|doppia)\b")
_KEYWORD_PATTERNS = {topic: re.compile(r"\b(" + "|".join(re.escape(fold(w)) for w in words) + r")\b")
                     for topic, words in KEYWORDS.items()}


def scores(title: str, summary: str, url: str = "", categories: list[str] | None = None,
           hints: list[str] | None = None) -> dict[str, float]:
    found: dict[str, float] = {}

    def add(topic: str, value: float) -> None:
        if topic in TOPICS:
            found[topic] = found.get(topic, 0.0) + value

    sections = _sections(url)
    for position, segment in enumerate(sections[:-1] or sections):   # the last segment is usually the article slug
        if segment in SECTIONS:
            add(SECTIONS[segment], 3.0 if position == 0 else 2.0)
    for word in _category_words(categories or []):
        if word in SECTIONS:
            add(SECTIONS[word], 3.0)
        else:
            for piece in word.split("-"):
                if piece in SECTIONS:
                    add(SECTIONS[piece], 1.5)
    for hint in hints or []:
        add(hint, 1.0)
    text = fold(f"{title} {title} {summary}")                      # the title counts twice
    for topic, pattern in _KEYWORD_PATTERNS.items():
        hits = len(pattern.findall(NOT_SPORT.sub(" ", text) if topic == "sport" else text))
        if hits:
            add(topic, min(hits, 3) * 0.75)
    return found


def classify(title: str, summary: str = "", url: str = "", categories: list[str] | None = None,
             hints: list[str] | None = None) -> str:
    """The topic id of an item ("other" when no signal)."""
    found = scores(title, summary, url, categories, [h for h in hints or [] if h != "local"])
    if not found:
        return "other"
    order = list(TOPICS)
    return max(found, key=lambda topic: (found[topic], -order.index(topic)))


def is_opinion(title: str, url: str = "", categories: list[str] | None = None) -> bool:
    """A column, editorial, comment or letter (kept apart from the news)."""
    if OPINION_TITLE.match(title or ""):
        return True
    if any(segment in OPINION_SECTIONS for segment in _sections(url)[:-1]):
        return True
    return any(word in OPINION_SECTIONS for word in _category_words(categories or []))


def topic_id(text: str) -> str:
    """A topic id from a user's word ("sport", "politica", "Cinema") or "" when it is not a known topic."""
    key = fold(text).strip().replace(" ", "-")
    if key in TOPICS:
        return key
    if key in SECTIONS:
        return SECTIONS[key]
    for topic, label in TOPICS.items():
        if key and key in fold(label).replace(" ", "-"):
            return topic
    return ""


def mentions(text: str, words: list[str]) -> list[str]:
    """The words / phrases of `words` that appear in `text` (whole words, case and accents ignored)."""
    folded = fold(text)
    return [w for w in words if w.strip() and re.search(r"\b" + re.escape(fold(w).strip()) + r"\b", folded)]
