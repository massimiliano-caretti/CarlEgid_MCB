"""
Retrieval helpers of the document index: query analysis, full-text query building and rank fusion.

  - exact_terms()            the distinctive strings of a query (codes, IDs, names with digits or dashes, acronyms):
                             they are searched as exact phrases and let a chunk through the relevance gate even when
                             its embedding is not close to the question (an invoice number has no "meaning")
  - fts_query()              the FTS5 MATCH expression of a query (words OR'ed, exact terms as phrases)
  - rrf_fuse()               Reciprocal Rank Fusion of separately retrieved rankings (dense, sparse, sub-questions)
  - is_complex_question()    cheap gate: only multi-part questions are decomposed
  - heuristic_subquestions() the parts of a multi-part question found without a model ("?", ";", numbered lists)
  - decompose_query()        heuristic first; a structured side question to a small model only when needed and
                             only when that model fits next to the loaded one (engine/llm/residency/residency.py)
"""

from __future__ import annotations

import logging
import re
import unicodedata

logger = logging.getLogger(__name__)

RRF_K = 60
MAX_FTS_TERMS = 16
MAX_SUBQUESTIONS = 4
MIN_SUBQUESTION_WORDS = 3

WORD = re.compile(r"\w+", re.UNICODE)
# A token with a digit, an inner separator (- _ . / :), an acronym or a CamelCase name: searched as it is written
# (words joined by - . / : or by an inner "_": two alternatives, because "_" is also a \w character and one
# alternative with both made the matching of a long snake_case token exponential)
EXACT_TOKEN = re.compile(r"^(?=.*\d)[\w./:#-]{2,}$|^\w+(?:[-./:]\w+)+$|^\w+_\w+$|^[A-Z]{2,}\d*$|^[a-z]+[A-Z]\w*$"
                         r"|^[A-Z][a-z0-9]+[A-Z]\w*$")
QUOTED = re.compile(r"[\"“”«»']([^\"“”«»']{3,80})[\"“”«»']")
# Function words of the main interface languages (they would match almost every chunk)
STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "it", "for", "on", "with", "as", "at", "by", "be", "this",
    "that", "from", "are", "was", "were", "what", "which", "who", "whom", "how", "when", "where", "why", "do", "does",
    "did", "my", "me", "i", "you", "your", "our", "we", "they", "their", "there", "about", "can", "could", "should",
    "would", "has", "have", "had", "not", "no", "yes", "if", "then", "than", "so", "all", "any", "some", "into",
    "il", "lo", "la", "le", "gli", "un", "uno", "una", "di", "da", "del", "della", "dei", "delle", "nel", "nella",
    "che", "chi", "cosa", "come", "quando", "dove", "perché", "per", "con", "su", "tra", "fra", "e", "o", "è", "sono",
    "mio", "mia", "miei", "mie", "quale", "quali", "quanto", "quanti", "al", "alla", "ai", "agli", "ed", "non", "si",
    "el", "los", "las", "de", "que", "qué", "y", "en", "es", "por", "para", "cómo", "cuál",
    "les", "des", "du", "et", "est", "une", "pour", "dans", "quel", "quelle", "qui", "quoi",
    "der", "die", "das", "und", "ist", "ein", "eine", "mit", "von", "zu", "wie", "wer", "welche",
    "os", "dos", "em", "um", "uma", "com", "qual",
}
# Signals of a question that asks several things at once (multilingual user-facing data)
MULTI_ASK = re.compile(
    r"\b(compare|comparison|difference between|differences between|versus|vs\.?|both|as well as|and also|respectively|"
    r"confronta|confronto|differenz[ae] tra|sia\b.+\bsia|rispettivamente|e anche|"
    r"compara|diferencia entre|tanto|comparer|différence entre|vergleiche|unterschied zwischen|sowohl)\b",
    re.IGNORECASE)
ENUMERATION = re.compile(r"(?:^|\n)\s*(?:\d+[.)]|[-*•])\s+")
SPLIT_POINTS = re.compile(r"(?<=\?)\s+|;\s+|\n+")


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def exact_terms(query: str) -> list[str]:
    """Distinctive strings of the query, as written: quoted phrases, codes, IDs, acronyms, CamelCase names."""
    found: list[str] = []
    for phrase in QUOTED.findall(query or ""):
        if phrase.strip() and phrase.strip() not in found:
            found.append(phrase.strip())
    for raw in (query or "").split():
        token = raw.strip(".,;:!?()[]{}\"'«»“”")
        if len(token) < 2 or token in found:
            continue
        if token.isdigit():
            if len(token) >= 4:                       # a year, a number of a document; not "3" or "12"
                found.append(token)
        elif EXACT_TOKEN.match(token):
            found.append(token)
    return found[:8]


def query_words(query: str) -> list[str]:
    """Content words of the query, lower-cased, function words removed, order kept, no duplicates."""
    words: list[str] = []
    for word in WORD.findall(_fold(query or "").lower()):
        if (len(word) >= 2 or word.isdigit()) and word not in STOPWORDS and word not in words:
            words.append(word)
    return words


def phrase_query(text: str) -> str:
    """An FTS5 phrase: the words of the text, consecutive (quotes escaped)."""
    return '"' + text.replace('"', '""') + '"'


_phrase = phrase_query


def fts_query(query: str) -> str:
    """FTS5 MATCH expression: every content word OR'ed, the exact terms as phrases ("" when nothing is searchable)."""
    from engine.agents.virtual_context.index import tokenize      # code-aware: parseConfig -> parse, config

    parts = [_phrase(term) for term in exact_terms(query)]
    parts += [_phrase(word) for word in query_words(query)]
    parts += [_phrase(token) for token in tokenize(query or "")
              if token.isalnum() and token not in STOPWORDS and len(token) >= 3]
    unique = list(dict.fromkeys(parts))[:MAX_FTS_TERMS]
    return " OR ".join(unique)


def contains_exact(text: str, terms: list[str]) -> bool:
    """True when the text contains one of the exact terms (case-insensitive, whitespace-tolerant)."""
    if not terms:
        return False
    haystack = " ".join((text or "").lower().split())
    return any(" ".join(term.lower().split()) in haystack for term in terms)


def rrf_fuse(rankings: list[list[str]], k: int = RRF_K, weights: list[float] | None = None) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion: score(d) = sum over rankings of weight / (k + rank of d), best first."""
    scores: dict[str, float] = {}
    for index, ranking in enumerate(rankings):
        weight = weights[index] if weights and index < len(weights) else 1.0
        for rank, item in enumerate(dict.fromkeys(ranking), 1):
            scores[item] = scores.get(item, 0.0) + weight / (k + rank)
    return sorted(scores.items(), key=lambda pair: pair[1], reverse=True)


# --------------------------------------------------------------------------- #
# Query decomposition
# --------------------------------------------------------------------------- #

def is_complex_question(query: str) -> bool:
    """Cheap gate: a question with several asks (two question marks, a list, a comparison, a long chain of clauses)."""
    text = (query or "").strip()
    words = len(text.split())
    if words < 8:
        return False
    if text.count("?") >= 2 or len(ENUMERATION.findall(text)) >= 2:
        return True
    if MULTI_ASK.search(text) and words >= 10:
        return True
    return words >= 30 and len(re.findall(r"[;,]", text)) >= 3


def heuristic_subquestions(query: str) -> list[str]:
    """Parts of a multi-part question that can be found without a model ([] when there is only one)."""
    text = ENUMERATION.sub("\n", query or "")
    parts = [part.strip(" -*•\t") for part in SPLIT_POINTS.split(text)]
    parts = [part for part in parts if len(part.split()) >= MIN_SUBQUESTION_WORDS]
    unique = list(dict.fromkeys(parts))
    return unique[:MAX_SUBQUESTIONS] if len(unique) >= 2 else []


DECOMPOSE_SCHEMA = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {"type": "string"}}},
    "required": ["questions"],
}
DECOMPOSE_PROMPT = (
    "Split this question into at most {limit} short, self-contained search queries, one per thing it asks "
    "(same language as the question). If it asks only one thing, return it unchanged as the only item. "
    "Answer with JSON {{\"questions\": [...]}}.\n\nQuestion: {question}"
)


async def decompose_query(query: str, client=None, model: str | None = None, residency=None) -> list[str]:
    """
    Sub-questions of a complex question ([] for a simple one, or when no decomposition is available).
    Heuristic split first; then, only if a small model is configured and fits next to the loaded models without
    evicting them, one structured side question (constrained JSON). Never raises.
    """
    if not is_complex_question(query):
        return []
    parts = heuristic_subquestions(query)
    if parts or client is None or not model:
        return parts
    try:
        options: dict = {"temperature": 0, "num_predict": 200}
        if residency is not None:
            if not await residency.fits_alongside(model):
                return []                            # loading it would evict the main model: not worth it
            options.update(await residency.resident_options(model))
        from engine.coding.assist.structured import ask_json

        data = await ask_json(client, model, [{"role": "user", "content": DECOMPOSE_PROMPT.format(
            limit=MAX_SUBQUESTIONS, question=query[:1500])}], DECOMPOSE_SCHEMA, options, retries=0)
    except Exception as exc:                          # a help: the plain query is searched anyway
        logger.info("Query decomposition skipped: %s", exc)
        return []
    questions = [str(q).strip() for q in (data or {}).get("questions", []) if str(q).strip()]
    questions = [q for q in dict.fromkeys(questions) if len(q.split()) >= 2][:MAX_SUBQUESTIONS]
    return questions if len(questions) >= 2 else []
