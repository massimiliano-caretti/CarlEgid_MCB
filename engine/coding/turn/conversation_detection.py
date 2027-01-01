"""
Conversation or coding: the kind of a turn in a chat bound to a code folder.

Without this module every message of a chat with a code folder is a coding request (task_detection.is_coding_request
with project_open=True): "which Mac should I buy?" gets the coding prompt, the code tools and the repository map, and a
small model starts reading the project's files to answer a question about hardware. Here the turn is classified first;
a CONVERSATION turn is answered directly (normal chat tools such as web search stay available, the coding prompt
sections and the code tools are not pushed), while anything that plausibly refers to the code stays a CODING turn
exactly as before. The folder stays attached: the next coding request finds it as it was.

Deterministic signals first, in this order (the first that decides wins):
  1. code signals -> coding: a code block, a traceback, a source file, inline code, a strong code word
     (task_detection.has_code_clue); software vocabulary (code, file, bug, commit...); a file name, a path (not a
     date such as 15/06/2026) or a snake_case symbol; the project's own name; a code-like file attached (source,
     configuration, notebook, log: not a PDF or a document). The AMBIGUOUS software words (function, class, test,
     error, "non funziona"...: they have everyday meanings) need two signals: two of them, or one with another code
     signal; one alone decides coding only when the message has no everyday-topic word ("la funzione del fegato",
     "first class flight" go on to step 4)
  2. a message made only of greetings / thanks / chit-chat -> conversation
  3. the previous turn was a coding one -> coding (a follow-up), unless the message clearly changes subject (at least
     two everyday-topic words: shopping, hardware to buy, weather, places, travel, food, news, sport... or a link to an
     ordinary web page)
  4. at least one everyday-topic word or a link to an ordinary web page -> conversation
  5. the previous turn was a conversation (or a media request) -> conversation (the subject goes on)
  6. a word that names one of the project's source files or folders -> coding (the names are read only here)
  7. still unsure: the user's own labelled examples (thumbs up / down on the kind of earlier turns,
     engine/coding/turn/turn_kind_votes.py): the same request already labelled takes that kind; then, when the embedding
     model answers, the nearest of two small sets of example requests (coding / conversation, the user's examples
     joined to them), and conversation only with a clear margin; otherwise coding (the behaviour before this module).
     A vote therefore never overturns a decision of steps 1-6, with one exception: a thumbs down on a coding turn
     decided by ONE ambiguous software word alone marks that word "not a code word" for the user, and step 1 then
     ignores it for that user's messages (undoing or changing the vote removes the mark).
"Redo as coding" (a regenerated turn with request.turn_kind = "coding") is coding without classifying.
No model call. The decision is recorded on the turn's run (decision "turn_kind" and the part "turn_kind", which the next
turn reads for steps 3 and 5). agent.conversation_detection = false: the classification is not made at all and every
turn is as before (task_detection.is_coding_request).

Patterns are multilingual user-input data (Italian and English, keep both when editing), matched on lower-cased text.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.coding.turn.task_detection import CODE_WORDS, FALSE_FRIENDS, has_code_clue, is_media_request
from engine.coding.turn.turn_kind_votes import normalized, user_examples, user_not_code_words
from engine.core.i18n import mark
from engine.core.service_views import ChatContext, ConversationStorage, ModelAccess
from engine.core import foreign_dirs

logger = logging.getLogger(__name__)

CODING, CONVERSATION, MEDIA = "coding", "conversation", "media"
PART = "turn_kind"                                  # part of the run read by the next turn
SETTING = "conversation_detection"

# Note of a conversation turn (turn note, dynamic part): the folder is still there, the model just should not explore it
CONVERSATION_NOTE = (
    "[This message is a conversation, not a request about the code of the open project: answer it directly. Web "
    "search and the other chat tools are available if you need them; do not read, search or change the project's "
    "files unless the user asks about them.]"
)

TOPIC_HITS_TO_LEAVE_CODING = 2                      # a follow-up of a coding turn leaves it only on a clear change
EMBEDDING_MARGIN = 0.05                             # conversation only when clearly nearer (cosine) than to coding
VOCABULARY_TTL_S = 300.0                            # the project's file names, cached per folder
MAX_FILES = 3000                                    # source files looked at, at most
MIN_NAME_CHARS = 4

# --------------------------------------------------------------------------- #
# Signals
# --------------------------------------------------------------------------- #

# Software vocabulary: in a chat bound to a code folder ONE of these is enough to stay in coding mode
SOFTWARE_WORDS = re.compile(
    r"\b(?:codice|code|coding|files?|director(?:y|ies)|repo\w*|variabil[ei]|variables?|import\w*|bug\w*|"
    r"eccezion[ei]|exceptions?|stack ?trace|avvis[oi] (?:di|del) (?:compilazione|python)|compil\w+|deploy\w*|"
    r"dipendenz\w+|dependenc\w+|commit\w*|pull request|diff|refactor\w*|endpoint\w*|backend|frontend|database|db|"
    r"script\w*|configs?|debug\w*|lint\w*|docker\w*|implementa\w*|implement\w*)\b",
    re.IGNORECASE,
)
# AMBIGUOUS software words: they also have everyday meanings (the liver's function, a first class flight, a maths test,
# an error in a bank transfer, a washing machine that does not work, a postal package, a bookshop, the bees). Two
# different ones (or one with any other code signal) decide coding; ONE alone decides coding only when the message has
# no everyday topic, otherwise the topic steps decide ("la funzione del fegato" is a conversation). A thumbs down on a
# coding turn decided by them alone marks them "not a code word" for that user (engine/coding/turn/turn_kind_votes.py)
AMBIGUOUS_SOFTWARE_WORDS = re.compile(
    r"\b(?:cartell[ae]|folders?|percors[oi]|paths?|progett[oi]|projects?|funzion[ei]|functions?|metod[oi]|methods?|"
    r"class[ei]|class(?:es)?|modul[oi]|modules?|pacchett[oi]|packages?|librer(?:ia|ie)|librar(?:y|ies)|"
    r"tests?|testa\w*|testing|error[ei]?|errors|crash\w*|logs?|warnings?|build|install\w*|branch\w*|merge|patch|"
    r"api|server|schema|quer(?:y|ies)|login|interfaccia|ui|component[ei]|components?|pulsant[ei]|buttons?|"
    r"render\w*|pipeline|sorgent[ei]|source|"
    r"non funziona\w*|doesn'?t work|does not work|not working|is broken|si blocca|si rompe|fallisc\w+|"
    r"fails?|failing|failed)\b",
    re.IGNORECASE,
)
AMBIGUOUS_TO_DECIDE = 2                             # distinct ambiguous words that decide coding by themselves
# A file name with a known extension, a path, a snake_case / dotted symbol
FILE_NAME = re.compile(r"\b[\w-]+\.(?:py|pyi|js|mjs|cjs|ts|tsx|jsx|java|c|cc|cpp|h|hpp|rs|go|rb|php|cs|kt|swift|sh|"
                       r"sql|r|ipynb|toml|ya?ml|json|md|rst|txt|cfg|ini|lock|xml|html?|css|scss|vue|svelte|log|"
                       r"csv|env|gradle|dockerfile)\b", re.IGNORECASE)
PATH = re.compile(r"(?<![\w/])(?:\.{1,2}/|~/)[\w.-]+|\b[\w.-]+/[\w.-]+/[\w./-]+|\b[\w-]+/[\w./-]*\.[a-z]{1,5}\b",
                  re.IGNORECASE)
NUMBERS_ONLY = re.compile(r"[\d/.\-]+")             # a "path" of digits only is a date or a fraction (15/06/2026)
SYMBOL = re.compile(r"\b[a-z][a-z0-9]*_[a-z0-9_]+\b|\b\w+\.\w+\(|\b[a-z]\w*\(\)")
URL = re.compile(r"https?://[^\s<>\"')]+|\bwww\.[^\s<>\"')]+", re.IGNORECASE)
CODE_HOSTS = re.compile(r"github|gitlab|bitbucket|stackoverflow|stackexchange|pypi\.org|npmjs|readthedocs|"
                        r"docs\.|developer\.|localhost|127\.0\.0\.1|crates\.io|pkg\.go\.dev|huggingface", re.IGNORECASE)

# Greetings, thanks, small talk: a message made ONLY of these (at least one GREETING, the fillers alone are not enough:
# "ok" / "sì" / "perfetto" after a coding turn answer its question and stay a follow-up) is a conversation
GREETINGS = (r"ciao|salve|buongiorno|buonasera|buonanotte|hey|hi|hello|hola|grazie|thanks|thank you|thx|come va|"
             r"come stai|tutto bene|how are you|how is it going|what's up|a dopo|a presto|bye|goodbye|arrivederci|"
             r"buona giornata|good morning|good evening|good night|anche a te|you too|e tu|and you|sei pronto|"
             r"are you ready|ci sei|are you there")
FILLERS = (r"ok|okay|perfetto|ottimo|bene|great|good|nice|cool|mille|tante|molte|many|so much|davvero|really|very|"
           r"molto|that's|that is|it's|it is|è")
CHITCHAT_ONLY = re.compile(rf"^(?:\s*(?:{GREETINGS}|{FILLERS})\b[\s!?.,;:)(]*)+$", re.IGNORECASE)
HAS_GREETING = re.compile(rf"\b(?:{GREETINGS})\b", re.IGNORECASE)

# Everyday topics (not about code): each match is one "topic hit"
TOPIC_WORDS = re.compile(
    r"\b(?:"
    # shopping, prices, products to buy
    r"compr\w+|acquist\w+|prezz[oi]|cost[aoi]|costano|offert[ae]|sconto|negozio|shop\w*|buy\w*|purchas\w+|"
    r"price[sd]?|cheap\w*|economic\w*|how much|quanto costa|spedizione|shipping|amazon|ebay|"
    # hardware and devices
    r"mac ?studio|macbook\w*|mac mini|imac|iphone\w*|ipad\w*|laptop\w*|portatil[ei]|computer|pc|desktop|tablet|"
    r"smartphone|telefon\w+|cellular\w*|monitor|schermo|stampante|printer|cav[oi]|cables?|"
    r"adattator[ei]|adapters?|thunderbolt|usb-?c|hdmi|ethernet|wi-?fi|ssd|hard disk|ram|gpu|scheda video|"
    r"cuffie|headphones|fotocamera|tv|televisor\w*|"
    # weather, places, travel, food
    r"meteo|weather|pioggia|piove|rain\w*|temperatur\w+|umidit\w+|humidity|vento|wind|neve|snow|forecast|previsioni|"
    r"città|city|cities|dove siamo|where are we|mappa|maps?|ristorant\w+|restaurants?|pub|"
    r"hotel|albergo|museo|museum|negozi|volo|voli|flights?|tren[oi]|trains?|viaggi\w*|travel\w*|trip|vacanz\w+|"
    r"holiday\w*|aeroporto|airport|ricett\w+|recipes?|cucin\w+|cook\w*|cena|dinner|pranzo|lunch|colazione|breakfast|"
    # news, sport, people, culture, health, time
    r"notizi\w+|news|partit\w+|match|calcio|football|soccer|tennis|campionato|elezion\w+|elections?|"
    r"politic\w+|film|movies?|serie tv|libr[oi]|books?|canzon\w+|songs?|barzellett\w+|jokes?|poesi\w+|poems?|"
    r"medico|doctor|sintom\w+|symptoms?|farmac\w+|medicine|dieta|diet|palestra|gym|"
    r"che ore sono|what time is it|che giorno|what day|compleanno|birthday|regalo|gift|"
    r"chi è|chi era|who is|who was|capitale|capital of|traduc\w+|tradurre|translat\w+|"
    # home appliances, school, the body, money and bookings (the everyday meanings of the ambiguous software words)
    r"lavatrice|lavastoviglie|frigo\w*|forno|caldaia|condizionatore|aspirapolvere|washing machine|dishwasher|fridge|"
    r"oven|boiler|vacuum cleaner|matematica|scuola|esam[ei]|compit[oi]|interrogazione|maths?|exams?|homework|school|"
    r"fegato|cuore|ren[ei]|polmon[ei]|stomaco|pressione|liver|heart|kidneys?|lungs?|stomach|blood pressure|"
    r"bonific\w+|banca|bank|conto corrente|carta di credito|credit card|mutuo|mortgage|bollett\w+|"
    r"prenot\w+|book(?:ing)? a|booked"
    r")\b",
    re.IGNORECASE,
)

# Phrases that by themselves change the subject (they count as two topic hits)
STRONG_TOPICS = re.compile(
    r"\b(?:che tempo fa|previsioni del tempo|weather forecast|what'?s the weather|dove siamo|dove ci troviamo|"
    r"where are we|che ore sono|what time is it|raccontami|tell me a joke|come stai|how are you|cosa devo comprare|"
    r"cosa devo acquistare|what should i buy|quale mi consigli|which one should i buy|dove si trova|mi trovi una?|"
    r"trovami una?|cercami una?|find me an?)\b",
    re.IGNORECASE,
)

# Example requests of the embedding tie-break (multilingual data: Italian and English)
CODING_EXAMPLES = (
    "fix the bug in this function", "why does this test fail", "explain how this module works",
    "add a new option to the project", "where is the login handled", "rename this variable everywhere",
    "correggi l'errore nel programma", "come funziona questa parte del progetto", "dove viene gestito il salvataggio",
    "aggiungi una nuova opzione all'applicazione", "perché l'avvio è così lento", "spiegami cosa fa questo modulo",
)
CONVERSATION_EXAMPLES = (
    "what's the weather like tomorrow", "which laptop should I buy", "recommend a restaurant nearby",
    "how are you today", "who won the match yesterday", "how much does a flight to Rome cost",
    "che tempo fa domani", "quale computer mi conviene comprare", "consigliami un ristorante qui vicino",
    "raccontami una barzelletta", "chi ha vinto la partita ieri", "quanto costa un volo per Roma",
)


@dataclass(frozen=True)
class TurnKind:
    kind: str                                         # coding | conversation | media
    reason: str                                       # English, marked for translation
    signals: tuple[str, ...] = ()
    scores: dict = field(default_factory=dict)        # embedding tie-break: similarities (empty when not used)
    unsure: bool = False                              # deterministic signals did not decide
    ambiguous_words: tuple[str, ...] = ()             # coding decided by ONE ambiguous software word alone (votable)

    @property
    def coding(self) -> bool:
        return self.kind == CODING


# Reasons (shown on the run page)
R_CODE = mark("the message refers to code")
R_FILES = mark("a code file is attached")
R_CHITCHAT = mark("greeting or small talk")
R_FOLLOW_UP = mark("follow-up of a coding turn")
R_TOPIC_CHANGE = mark("change of subject after a coding turn")
R_PROJECT_NAMES = mark("names a file or folder of the project")
R_TOPIC = mark("everyday question, not about the code")
R_CONTINUES = mark("continues a conversation")
R_EMBEDDING = mark("nearer to everyday questions than to coding requests")
R_UNSURE = mark("not sure: coding, as before")
R_MEDIA = mark("request to create media")
R_FORCED = mark("redone as coding at your request")
R_VOTED = mark("the same request you labelled earlier")
R_EMBEDDING_VOTES = mark("nearer to your examples of everyday questions")


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), SETTING, True))


# --------------------------------------------------------------------------- #
# Deterministic classification
# --------------------------------------------------------------------------- #

def _strip_urls(text: str) -> tuple[str, list[str]]:
    urls = URL.findall(text)
    return URL.sub(" ", text), urls


AMBIGUOUS_SIGNAL = "ambiguous words: "             # prefix of the signal of the ambiguous software words


def _ambiguous_words(cleaned: str, not_code_words: set[str] | frozenset) -> list[str]:
    """Distinct ambiguous software words of a message (lower-cased), less the user's "not a code word" ones."""
    return sorted({w.lower() for w in AMBIGUOUS_SOFTWARE_WORDS.findall(cleaned)} - set(not_code_words))


def has_path(plain: str) -> bool:
    """A path in the message; a "path" of digits only (a date such as 15/06/2026, a fraction) is not one."""
    return any(not NUMBERS_ONLY.fullmatch(match.group(0)) for match in PATH.finditer(plain))


def code_signals(text: str, project_name_words: set[str] | frozenset = frozenset(),
                 not_code_words: set[str] | frozenset = frozenset()) -> list[str]:
    """
    The code signals of a message (empty: nothing points to the code). The ambiguous software words make ONE signal
    starting with AMBIGUOUS_SIGNAL (it decides alone only without an everyday topic, see classify); two distinct ones
    are a plain software-words signal. not_code_words: the user's "not a code word" ones, ignored.
    """
    found = []
    if has_code_clue(text):
        found.append("code clue")
    plain, urls = _strip_urls(text)
    if any(CODE_HOSTS.search(url) for url in urls):
        found.append("code link")
    cleaned = FALSE_FRIENDS.sub(" ", plain)
    ambiguous = _ambiguous_words(cleaned, not_code_words)
    # The task_detection code words that are not ambiguous here (python, sql, regex...) count as before
    words = SOFTWARE_WORDS.findall(cleaned) or [w for w in CODE_WORDS.findall(cleaned)
                                                if not AMBIGUOUS_SOFTWARE_WORDS.fullmatch(w)]
    if words or len(ambiguous) >= AMBIGUOUS_TO_DECIDE:
        found.append("software words: " + ", ".join(sorted({w.lower() for w in words} | set(ambiguous))[:4]))
    elif ambiguous:
        found.append(AMBIGUOUS_SIGNAL + ", ".join(ambiguous[:4]))
    if FILE_NAME.search(plain) or has_path(plain):
        found.append("file or path")
    if SYMBOL.search(plain):
        found.append("symbol")
    lowered = {w for w in re.findall(r"\w+", plain.lower())}
    named = sorted(lowered & set(project_name_words))
    if named:
        found.append("project name: " + named[0])
    return found


def topic_hits(text: str) -> list[str]:
    """Everyday-topic words of a message; a strong phrase ("che tempo fa", "where are we") counts as two."""
    plain, _ = _strip_urls(text)
    hits = {m.lower() for m in TOPIC_WORDS.findall(plain)}
    for phrase in STRONG_TOPICS.findall(plain):
        hits |= {phrase.lower(), phrase.lower() + " (strong)"}
    return sorted(hits)


def ordinary_links(text: str) -> list[str]:
    return [url for url in URL.findall(text) if not CODE_HOSTS.search(url)]


def is_chitchat(text: str) -> bool:
    stripped = (text or "").strip()
    return (bool(stripped) and len(stripped) <= 80 and bool(CHITCHAT_ONLY.match(stripped))
            and bool(HAS_GREETING.search(stripped)))


def _words(text: str) -> set[str]:
    words = set()
    for word in re.findall(r"[^\W\d_]{%d,}" % MIN_NAME_CHARS, _strip_urls(text)[0].lower()):
        words.add(word)
        if word.endswith("s"):
            words.add(word[:-1])
    return words


def classify(text: str, *, previous_kind: str = "", code_files: bool = False,
             project_names: set[str] | frozenset = frozenset(),
             project_name_words: set[str] | frozenset = frozenset(),
             not_code_words: set[str] | frozenset = frozenset()) -> TurnKind:
    """
    Deterministic kind of a message in a chat bound to a code folder. `previous_kind`: kind of the chat's previous
    turn ("" = unknown); `code_files`: a code-like file is attached (source, configuration, notebook, log; not a PDF or
    a document); `project_names`: lower-cased names (stems and parts) of the project's source files and folders;
    `project_name_words`: the words of the project folder's name; `not_code_words`: the user's "not a code word"
    ambiguous words. A result with unsure=True is coding unless a tie-break (embeddings) decides otherwise.
    """
    text = text or ""
    if is_media_request(text):
        return TurnKind(MEDIA, R_MEDIA, ("media request",))
    signals = code_signals(text, project_name_words, not_code_words)
    topics, links = topic_hits(text), ordinary_links(text)
    # ONE ambiguous software word alone yields to an everyday topic ("non funziona la lavatrice"); two signals win
    ambiguous_only = len(signals) == 1 and signals[0].startswith(AMBIGUOUS_SIGNAL)
    if signals and not (ambiguous_only and (topics or links)):
        words = tuple(signals[0][len(AMBIGUOUS_SIGNAL):].split(", ")) if ambiguous_only else ()
        return TurnKind(CODING, R_CODE, tuple(signals), ambiguous_words=words)
    if code_files:
        return TurnKind(CODING, R_FILES, ("attached file",))
    if is_chitchat(text):
        return TurnKind(CONVERSATION, R_CHITCHAT, ("small talk",))
    conversation_signals = tuple([f"topic: {t}" for t in topics[:6]] + (["web link"] if links else []))
    if previous_kind == CODING:
        if len(topics) >= TOPIC_HITS_TO_LEAVE_CODING or links:
            return TurnKind(CONVERSATION, R_TOPIC_CHANGE, conversation_signals)
        return TurnKind(CODING, R_FOLLOW_UP, ("previous turn: coding",) + conversation_signals)
    if topics or links:
        return TurnKind(CONVERSATION, R_TOPIC, conversation_signals)
    if previous_kind in (CONVERSATION, MEDIA):
        return TurnKind(CONVERSATION, R_CONTINUES, (f"previous turn: {previous_kind}",))
    named = sorted(_words(text) & set(project_names))
    if named:
        return TurnKind(CODING, R_PROJECT_NAMES, tuple(f"project file: {n}" for n in named[:4]))
    return TurnKind(CODING, R_UNSURE, (), unsure=True)


# --------------------------------------------------------------------------- #
# Project vocabulary (names of files and folders), cached per folder
# --------------------------------------------------------------------------- #

_vocabulary: dict[str, tuple[float, frozenset]] = {}
MAX_CACHED_FOLDERS = 32


def _name_parts(name: str) -> set[str]:
    parts = {p for p in re.split(r"[^a-z0-9]+|_", name.lower()) if len(p) >= MIN_NAME_CHARS and not p.isdigit()}
    whole = name.lower()
    if len(whole) >= MIN_NAME_CHARS and re.fullmatch(r"[a-z]+", whole):
        parts.add(whole)
    return parts


def project_vocabulary(root: Path | None) -> frozenset:
    """Lower-cased names of the project's source files and folders (stems and their snake / kebab parts)."""
    if root is None:
        return frozenset()
    key = str(root)
    cached = _vocabulary.get(key)
    now = time.monotonic()
    if cached and now - cached[0] < VOCABULARY_TTL_S:
        return cached[1]
    words: set[str] = set()
    try:
        from engine.coding.analysis.code_map import SOURCE_SUFFIXES
        from engine.coding.workspace.paths import IGNORED_DIRS
        seen = 0
        for folder, dirs, files in foreign_dirs.walk(root):
            dirs[:] = [d for d in dirs if d not in IGNORED_DIRS and not d.startswith(".")]   # pruned, never walked
            for name in files:
                stem, suffix = os.path.splitext(name)
                if suffix.lower() in SOURCE_SUFFIXES:
                    words |= _name_parts(stem)
                    seen += 1
            if folder != str(root):
                words |= _name_parts(os.path.basename(folder))
            if seen >= MAX_FILES:
                break
    except Exception as exc:                          # a help: an unreadable folder just gives no names
        logger.debug("Project names not read: %s", exc)
    vocabulary = frozenset(words)
    _vocabulary[key] = (now, vocabulary)
    while len(_vocabulary) > MAX_CACHED_FOLDERS:
        _vocabulary.pop(next(iter(_vocabulary)))
    return vocabulary


def project_name_words(root: Path | None) -> frozenset:
    return frozenset(_name_parts(Path(root).name)) if root is not None else frozenset()


# --------------------------------------------------------------------------- #
# Embedding tie-break (only for unsure messages)
# --------------------------------------------------------------------------- #

_example_vectors: dict[str, tuple[list, list]] = {}
_user_vectors: dict[tuple[str, str], list] = {}      # (embedding model, text) -> vector of a user's example
MAX_USER_VECTORS = 2048


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


async def _user_example_vectors(ollama: Any, model: str, examples: list[tuple[str, str]]) -> tuple[list, list]:
    """(coding vectors, conversation vectors) of the user's labelled examples, embedded once and cached."""
    missing = sorted({text for text, _ in examples if (model, text) not in _user_vectors})
    if missing:
        for text, vector in zip(missing, await ollama.embed(model, missing)):
            _user_vectors[(model, text)] = vector
        while len(_user_vectors) > MAX_USER_VECTORS:
            _user_vectors.pop(next(iter(_user_vectors)))
    coding = [_user_vectors[(model, text)] for text, kind in examples if kind == CODING and (model, text) in _user_vectors]
    conversation = [_user_vectors[(model, text)] for text, kind in examples
                    if kind == CONVERSATION and (model, text) in _user_vectors]
    return coding, conversation


async def embedding_tie_break(services: ModelAccess, text: str, examples: list[tuple[str, str]] | None = None) -> TurnKind | None:
    """
    Nearest example set (coding / conversation) of an unsure message; None when embeddings are not available.
    examples: the user's labelled (text, kind) examples, joined to the two sets (None / [] = the built-in sets only).
    """
    ollama = getattr(services, "ollama", None)
    model = getattr(getattr(getattr(services, "settings", None), "memory", None), "embedding_model", "")
    if ollama is None or not model or not text.strip():
        return None
    try:
        if model not in _example_vectors:
            vectors = await ollama.embed(model, list(CODING_EXAMPLES + CONVERSATION_EXAMPLES))
            _example_vectors[model] = (vectors[:len(CODING_EXAMPLES)], vectors[len(CODING_EXAMPLES):])
        (query,) = await ollama.embed(model, [text])
        user_coding, user_conversation = await _user_example_vectors(ollama, model, examples) if examples else ([], [])
    except Exception as exc:
        logger.info("Turn kind: embeddings not available (%s)", exc)
        return None
    coding_vectors, conversation_vectors = _example_vectors[model]
    coding_best = max((_cosine(query, v) for v in [*coding_vectors, *user_coding]), default=0.0)
    conversation_best = max((_cosine(query, v) for v in conversation_vectors), default=0.0)
    user_best = max((_cosine(query, v) for v in user_conversation), default=-math.inf)   # none: never wins
    scores = {"coding": round(coding_best, 3), "conversation": round(max(conversation_best, user_best), 3)}
    signals = ("embeddings",) + (("your examples",) if examples else ())
    if max(conversation_best, user_best) >= coding_best + EMBEDDING_MARGIN:
        reason = R_EMBEDDING_VOTES if user_best > conversation_best else R_EMBEDDING
        return TurnKind(CONVERSATION, reason, signals, scores, unsure=True)
    return TurnKind(CODING, R_UNSURE, signals, scores, unsure=True)


def voted_kind(text: str, examples: list[tuple[str, str]]) -> TurnKind | None:
    """Nearest-example check: the same request (case, spaces, punctuation aside) the user labelled; newest wins."""
    wanted = normalized(text)
    if not wanted:
        return None
    for example, kind in examples:
        if normalized(example) == wanted and kind in (CODING, CONVERSATION):
            return TurnKind(kind, R_VOTED, ("your label",), unsure=True)
    return None


# --------------------------------------------------------------------------- #
# The turn
# --------------------------------------------------------------------------- #

def previous_kind(task_store: Any, conversation_id: str) -> str:
    """The kind recorded by the chat's previous run ("" when there is none). The current run is skipped."""
    try:
        rows = task_store.runs(conversation_id)
        if rows and rows[-1].get("status") == "running":
            rows = rows[:-1]
        if not rows:
            return ""
        return str((task_store.state(rows[-1]["id"]).get(PART) or {}).get("kind") or "")
    except Exception as exc:
        logger.debug("Previous turn kind not read: %s", exc)
        return ""


# Attachments that point to the code: source files, configuration, notebooks, logs, patches. A PDF, a Word document,
# a spreadsheet, an image or an archive is not a code signal (the message decides)
CODE_ATTACHMENT = re.compile(r"\.(?:py|pyi|js|mjs|cjs|ts|tsx|jsx|java|c|cc|cpp|h|hpp|rs|go|rb|php|cs|kt|swift|sh|"
                             r"bash|zsh|ps1|bat|sql|r|jl|m|lua|pl|scala|dart|ipynb|toml|ya?ml|json|ini|cfg|conf|lock|"
                             r"xml|html?|css|scss|vue|svelte|log|env|gradle|patch|diff|tex|mk|cmake|proto|graphql)$|"
                             r"(?:^|/)(?:dockerfile|makefile|cmakelists\.txt|requirements\.txt)$", re.IGNORECASE)
CODE_MIME = re.compile(r"^(?:text/x-|application/(?:json|x-python|x-sh|x-ipynb|javascript|x-yaml|toml|xml)|"
                       r"text/(?:javascript|css|html|xml))", re.IGNORECASE)


def is_code_attachment(attachment: Any) -> bool:
    """A code-like attachment (by its name, or by its media type when the name says nothing)."""
    if not isinstance(attachment, dict) or attachment.get("kind") in ("proposal", "card", "image"):
        return False
    name = str(attachment.get("name") or attachment.get("filename") or "")
    if CODE_ATTACHMENT.search(name):
        return True
    mime = str(attachment.get("mime_type") or attachment.get("mime") or "")
    return not os.path.splitext(name)[1] and bool(CODE_MIME.match(mime))


def _has_code_files(services: ConversationStorage, conversation_id: str) -> bool:
    """The user message of this turn carries a code-like file."""
    try:
        messages = services.conversations.list_messages(conversation_id)
        last_user = next((m for m in reversed(messages) if m.get("role") == "user"), None)
    except Exception:
        return False
    return any(is_code_attachment(attachment) for attachment in (last_user or {}).get("attachments") or [])


async def for_turn(services: ChatContext, task_store: Any, request: Any, conversation_id: str, user_text: str,
                   project_root: Path | None, plan_turn: bool) -> TurnKind | None:
    """
    The kind of this turn, or None when the classification does not apply (setting off, no code folder, a plan, an
    approved plan, a resumed turn): the caller then decides as before (task_detection.is_coding_request).
    """
    if project_root is None or plan_turn:
        return None
    if getattr(request, "turn_kind", None) == CODING:      # "Redo as coding": the user's choice, nothing classified
        return TurnKind(CODING, R_FORCED, ("redo as coding",))
    if not enabled(services.settings):
        return None
    if getattr(request, "plan_approved", False) or getattr(request, "resume_request", "") \
            or getattr(request, "resume_state", None):
        return None
    previous = previous_kind(task_store, conversation_id) if task_store is not None else ""
    not_code = user_not_code_words(services, getattr(request, "user_id", None))
    decided = classify(user_text, previous_kind=previous, code_files=_has_code_files(services, conversation_id),
                       project_names=frozenset(), project_name_words=project_name_words(project_root),
                       not_code_words=not_code)
    if decided.unsure:                                # the project's file names only when nothing else decided
        names = await asyncio.to_thread(project_vocabulary, project_root)
        decided = classify(user_text, previous_kind=previous, project_names=names,
                           project_name_words=project_name_words(project_root), not_code_words=not_code)
    if decided.unsure:                                # the user's labelled examples weigh only here
        examples = user_examples(services, getattr(request, "user_id", None))
        decided = voted_kind(user_text, examples) or await embedding_tie_break(services, user_text, examples) or decided
    return decided


def record(recorder: Any, decided: TurnKind) -> None:
    """The decision on the Run page and the part the next turn reads."""
    if recorder is None:
        return
    try:
        recorder.decision(PART, f"{decided.kind}: {decided.reason}", turn_kind=decided.kind, reason=decided.reason,
                          signals=list(decided.signals), scores=decided.scores, unsure=decided.unsure)
        part = {"kind": decided.kind, "reason": decided.reason}
        if decided.ambiguous_words:                   # a thumbs down marks them "not a code word" for the user
            part["ambiguous_words"] = list(decided.ambiguous_words)
        recorder.set_part(PART, part)
    except Exception as exc:                          # the run page is a help: never a reason to fail the turn
        logger.debug("Turn kind not recorded: %s", exc)


def show_on_turn(recorder: Any, decided: TurnKind, settings: Any) -> None:
    """
    The kind next to the answer in the turn view: stored with the turn statistics of the answer (never sent to the
    model), with the run id the optional thumbs vote on (engine/coding/turn/turn_kind_votes.py) when they are on.
    """
    from engine.agents.runs import activity
    from engine.coding.turn.turn_kind_votes import VOTABLE, enabled as votes_enabled

    tracker = activity.current()
    if tracker is None or not isinstance(getattr(tracker, "turn_extra", None), dict):
        return
    run_id = getattr(recorder, "run_id", None)
    tracker.turn_extra[PART] = {"kind": decided.kind, "reason": decided.reason, "run_id": run_id,
                                "votes": bool(run_id) and decided.kind in VOTABLE and votes_enabled(settings)}
