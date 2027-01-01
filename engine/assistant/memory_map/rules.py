"""
The rules of the memory map (P33): what people, places, events and concepts ONE long-term memory names, read from its
own fields (name, description, content) and the day it was written. Pure functions, no model, no store.

  PEOPLE    a relation word of the user's life ("my sister", "sua sorella", "the user's boss": the roles of
            ROLES) is a person: the name it introduces ("sister Giulia", "sorella di nome Giulia"), or
            the role itself when no name follows; a capitalised name with a person cue next to it ("named Anna",
            "con Sara", "Anna's", "Luca, his brother", "Marco said") counts towards a person.
  PLACES    a capitalised name after a place word ("in Oxford", "a Roma", "near Turin"), more when it is where the
            user goes home ("back home to Turin": where_now.HOME).
  CONCEPTS  a capitalised name that is neither (Linux, FTIR, Python), or one after an interest word ("interested in
            Jazz"); and a word of the memory's own name (its kebab-case slug, the subject the extractor chose) that
            several memories share (index.py: CONCEPT_MIN_MEMORIES).
  EVENTS    each date the memory writes (date_words.written_dates; a date without its year is the first one after the
            memory was written), named by the event word next to it (trip, birthday, esame...); an event word with no
            date is an event of its own.

A name's cues are only COUNTED here (Mention.scores); index.py adds them up over all the user's memories and decides
its kind once, so "Oxford" is the same place in every memory that writes it. The spellings a confirmed memory
corrects (name_corrections: "Giulia (non Gïulia)") are applied first, so the two spellings are one person.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

from engine.core.awareness.time_awareness import MONTHS, WEEKDAYS
from engine.memory.correction_learner.common import LEARNED_MARK
from engine.memory.date_words import written_dates
from engine.memory.memory_dates import IT_MONTHS, IT_WEEKDAYS
from engine.memory.name_corrections import corrected
from engine.memory.turn_recall import written_anchor
from engine.memory.where_now import HOME

KINDS = ("person", "place", "event", "concept")
# a relative or a colleague the memory names: "sister Giulia"
ROLES = (r"fratello|sorella|madre|mamma|padre|pap[àa]|capo|amic[oa]|collega|figli[oa]|marito|moglie|compagn[oa]|"
         r"vicin[oa]|nonn[oa]|zi[oa]|brother|sister|mother|mum|mom|father|dad|boss|friend|colleague|son|daughter|"
         r"husband|wife|partner|neighbou?r|grand(?:mother|father)")
# capitalised words that are never a person (pronouns, greetings, the start of a sentence's common words)
NOT_NAMES = {"Lui", "Lei", "Io", "Tu", "Noi", "Voi", "Loro", "Questo", "Questa", "Quello", "Quella", "Ciao", "Sono",
             "Anche", "Oggi", "Ieri", "Domani", "Che", "Chi", "Non", "She", "He", "They", "This", "That", "It", "The",
             "Today", "Yesterday", "Everyone", "Tutto", "Tutti", "Qui", "Here", "There", "Dio", "God"}
MAX_TEXT_CHARS = 4000            # the part of a memory read (a memory is a few hundred characters; a pasted page is cut)
MAX_DATES_PER_MEMORY = 4         # a memory listing a whole calendar gives its first dates only
CUE_WINDOW = 40                  # characters looked at before and after a name for its cues

# Cue weights: a person cue is the most telling ("named", a role next to it), a lone preposition the least
W_ROLE_NAME, W_PERSON, W_PLACE, W_HOME, W_CONCEPT = 3, 2, 1, 3, 2

# Capitalised words that are never an entity of their own (CarlEgid, the framework, included): the memory's subject, articles, pronouns, the days and
# months (a date is an event, see EVENTS), the words a sentence starts with
STOP_WORDS = {word.casefold() for word in (
    *NOT_NAMES, *MONTHS, *WEEKDAYS, *IT_MONTHS, *IT_WEEKDAYS, "User", "Users", "Utente", "Assistant", "CarlEgid", "Why", "How",
    "Learned", "Always", "Never", "When", "If", "Se", "Quando", "Sempre", "Mai", "Il", "La", "Lo", "Le", "Gli", "Un",
    "Una", "Uno", "A", "An", "And", "Or", "But", "Of", "In", "On", "At", "To", "For", "With", "From", "By", "Per",
    "Con", "Da", "Di", "Del", "Della", "Nel", "Nella", "Ma", "Ed", "Also", "Has", "Have", "Is", "Was", "Will",
    "Wants", "Likes", "Prefers", "Uses", "Does", "Not", "No", "Yes", "Si", "Ok", "Mr", "Mrs", "Ms", "Dr", "Note",
    "Notes", "Reference", "Project", "Feedback", "Apply", "Origin", "Prefer", "Use", "Do", "Don't", "Every", "Each",
    "Ogni", "Some", "All", "Any", "Most", "Very", "Main", "First", "Last", "Next", "Old", "Our", "Your",
    "Their", "His", "Her", "My", "Mio", "Mia", "Suo", "Sua", "Questo", "Quella", "Then", "Now", "Ora", "Poi")}

_UPPER = "A-ZÀ-ÖØ-Þ"
_LOWER = "a-zß-öø-ÿ"
# A capitalised name of up to three words, acronyms among them ("Anna", "Anna Rossi", "New York City", "FTIR",
# "VS Code"): a word is capitalised ("Anna", "McLaren") or an acronym ("GPU3"), the words one space apart
_WORD = rf"(?:[{_UPPER}][{_UPPER}0-9]{{1,9}}(?![{_LOWER}])|[{_UPPER}][{_LOWER}]+(?:[{_UPPER}][{_LOWER}]+)*)"
NAME = re.compile(rf"(?<![\w'’-]){_WORD}(?:[ \t]+{_WORD}){{0,2}}(?![\w])")
_ROLE_WORDS = rf"(?:{ROLES})"
_ROLE_OWNER = (r"(?:(?:the\s+)?user['’]s|his|her|my|their|your|(?:(?:il|la|lo|i|le)\s+)?"
               r"(?:mio|mia|suo|sua|tuo|tua|miei|mie|suoi|sue))")
ROLE = re.compile(rf"\b{_ROLE_OWNER}\s+(?P<role>{_ROLE_WORDS})\b|\b(?P<role2>{_ROLE_WORDS})\s+(?:of the user|"
                  rf"dell['’]utente)\b", re.IGNORECASE)
# The name a role introduces, right after it: "sister Giulia", "sorella, Giulia", "brother named Luca"
ROLE_NAME = re.compile(rf"^(?:\s*,\s*|\s+(?:is\s+|was\s+)?(?:named|called|di nome|chiamat[oa]|(?:che\s+)?si chiama)"
                       rf"\s+|\s+)(?P<name>[{_UPPER}][{_LOWER}]+(?:[ \t]+[{_UPPER}][{_LOWER}]+)?)")
_ROLE_ONLY = re.compile(rf"(?:{ROLES})", re.IGNORECASE)
PERSON_BEFORE = re.compile(rf"(?:\b(?:named|called|di nome|chiamat[oa]|si chiama|with|con|insieme a|"
                           rf"signor[ae]?|dottor(?:essa)?|mr|mrs|ms|dr|{_ROLE_WORDS}|name(?:\s+is|\s+confirmed\s+as|"
                           rf"\s+confirmation)?|nome(?:\s+è)?|(?:developed|written|made|created|built|sent|told|said)"
                           rf"\s+by|(?:sviluppat|scritt|fatt|creat)[oa]\s+da)\.?)[\s,:]+$", re.IGNORECASE)
PERSON_AFTER = re.compile(rf"^(?:['’]s\b|,?\s+(?:(?:is|è|was|era)\s+)?(?:the\s+|la\s+|il\s+|lo\s+)?"
                          rf"{_ROLE_OWNER}\s+{_ROLE_WORDS}\b|\s+(?:said|says|told|asked|ha detto|dice|wrote|called))",
                          re.IGNORECASE)
CONCEPT_BEFORE = re.compile(r"(?:\b(?:interest(?:ed|s)?|passion(?:ate)?|expert|skilled|programs?|programming|coding|"
                            r"written|writes|scrive|esperto|esperta|interessat[oa]|appassionat[oa]|studies|studia|"
                            r"learning|impara|code|scripts?|files?|programs?|library|libraries|framework|projects?|"
                            r"developed|developing|used|uses|using|often)\s+(?:in|a|ad|on|of|di|con|about|with)\s+)$",
                            re.IGNORECASE)
# Languages and nationalities: concepts, never a place nor a person ("in Italian", "an Italian economist")
LANGUAGES = {"italian", "english", "french", "german", "spanish", "portuguese", "russian", "chinese", "japanese",
             "european", "american", "british", "italiano", "italiana", "inglese", "francese", "tedesco", "tedesca",
             "spagnolo", "spagnola", "portoghese", "russo", "russa", "cinese", "giapponese", "europeo", "europea",
             "latin", "latino", "greek", "greco", "arabic", "arabo"}
# "a" / "ad" only after an Italian verb of place (the English article "a" comes before any name: "a Linux laptop")
PLACE_BEFORE = re.compile(r"(?:\b(?:in|to|at|from|near|into|visit(?:s|ed|ing)?|verso|vicino a|presso|nel|nella|"
                          r"città di|city of|towards|around|(?:vive|abita|vivono|abito|vivo|va|vado|andrà|andare|"
                          r"torna|tornare|tornerà|arriva|arrivare|arriverà|trasferit[oa]|nat[oa]|resta|rimane)"
                          r"\s+(?:a|ad))\s+)$", re.IGNORECASE)
# The cues before a name, the first that fits wins (three patterns: one alternation of the three measured slower)
_CUES_BEFORE = (("person", PERSON_BEFORE, W_PERSON), ("concept", CONCEPT_BEFORE, W_CONCEPT),
                ("place", PLACE_BEFORE, W_PLACE))
_DIGIT = re.compile(r"\d")            # every written date has a digit: a text without one is not read for dates
_SENTENCE_GAP = " \t*-•"
_SENTENCE_END = ".!?:;\n("
_LEARNED_LINE = re.compile(rf"\(?{re.escape(LEARNED_MARK)}[^)\n]*\)?")

# The roles as one word each (the Italian forms and the English synonyms on the English one)
ROLE_CANON = {"fratello": "brother", "sorella": "sister", "madre": "mother", "mamma": "mother", "mum": "mother",
              "mom": "mother", "padre": "father", "papà": "father", "papa": "father", "dad": "father", "capo": "boss",
              "amico": "friend", "amica": "friend", "collega": "colleague", "figlio": "son", "figlia": "daughter",
              "marito": "husband", "moglie": "wife", "compagno": "partner", "compagna": "partner",
              "vicino": "neighbour", "vicina": "neighbour", "neighbor": "neighbour", "nonno": "grandfather",
              "nonna": "grandmother", "zio": "uncle", "zia": "aunt"}
# Multilingual data: the words of an event (canonical word -> the words as written)
EVENT_WORDS = {
    "trip": r"trip|travel|journey|viaggio|viaggi|voyage", "flight": r"flight|volo", "wedding": r"wedding|matrimonio|nozze",
    "birthday": r"birthday|compleanno", "meeting": r"meeting|riunione", "appointment": r"appointment|appuntamento",
    "exam": r"exams?|esame|esami", "concert": r"concert|concerto", "party": r"party|festa",
    "holiday": r"holiday|vacation|vacanz[ae]|ferie", "interview": r"interview|colloquio",
    "deadline": r"deadline|scadenza", "conference": r"conference|conferenza|congresso",
    "departure": r"departure|partenza", "return": r"return|ritorno|rientro", "move": r"moving house|trasloco",
    "visit": r"visit|visita", "surgery": r"surgery|operazione|intervento chirurgico",
}
# One alternation (a named group per word is three times slower); the word found is told by EVENT_OF
_PLURAL = r"(?:e?s)?"                   # "concerts", "birthdays", "matches"
EVENT = re.compile(r"\b(?:" + "|".join(EVENT_WORDS.values()) + rf"){_PLURAL}\b", re.IGNORECASE)
EVENT_OF = [(word, re.compile(f"(?:{words}){_PLURAL}", re.IGNORECASE)) for word, words in EVENT_WORDS.items()]


def _stems(alternatives: str) -> tuple[str, ...]:
    """The literal start of each alternative of a word pattern ("vacanz[ae]|exams?" -> "vacanz", "exam"): a text
    holding none of them cannot match it, so the pattern is never run on it (a substring test is C speed)."""
    stems = []
    for alternative in alternatives.split("|"):
        meta = re.search(r"[\[(?\\)]", alternative)
        cut = len(alternative) if meta is None else meta.start() - (meta.group(0) == "?")   # "exams?" -> "exam"
        stems.append(alternative[:cut].strip().lower())
    return tuple(dict.fromkeys(stem for stem in stems if stem))


EVENT_STEMS = _stems("|".join(EVENT_WORDS.values()))
ROLE_STEMS = _stems(ROLES) + ("utente",)
# Words of a memory's name that are never its subject (the extractor's prefixes, filler, dates)
SLUG_STOP = {"user", "users", "project", "projects", "feedback", "reference", "preference", "preferences", "prefers",
             "interest", "interests", "info", "information", "note", "notes", "plan", "plans", "updated", "update",
             "about", "with", "from", "that", "this", "uses", "likes", "like", "current", "name", "names", "other",
             "general", "details", "detail", "fact", "facts", "rule", "rules", "always", "never", "when", "work",
             "personal", "learned", "correction", "memory", "memories", "data", "item", "items", "list", "style",
             "utente", "della", "dello", "degli", "delle", "nella", "sono", "have", "wants", "favorite", "favourite",
             "location", "confirmed", "confirmation", "preferred", "status", "full", "specific", "areas", "improvement",
             "concepts", "case", "things", "type", "types", "request", "requests", "used", "using", "latest", "change",
             "changes", "added", "default", "settings", "setting", "help", "asked", "asks", "said", "told",
             *(month.casefold() for month in MONTHS), *(day.casefold() for day in WEEKDAYS), *IT_MONTHS, *IT_WEEKDAYS,
             *(month[:3].casefold() for month in MONTHS)}
SLUG_MIN_CHARS = 4
_TIE_ORDER = {"person": 2, "place": 1, "concept": 0}      # equal cues: a person rather than a place


@dataclass
class Mention:
    """One entity a memory names: its key (folded label), how it was found and the cues counted for its kind."""
    key: str
    label: str
    source: str                         # "name" (capitalised) | "role" | "event" | "slug"
    scores: dict[str, int] = field(default_factory=dict)
    role: str = ""                      # the relation the name was introduced with ("sister")
    word: str = ""                      # an event's word ("trip")
    day: str = ""                       # an event's date (ISO)


def fold(text: str) -> str:
    """The key of a label: case-folded, without accents, single spaces ("Gïulia" -> "giulia")."""
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(plain.casefold().split())


def memory_text(memory: dict, names: dict[str, str] | None = None) -> str:
    """What the rules read of a memory: its description and content, the learned-rule mark out, the corrected names."""
    text = f"{memory.get('description') or ''}\n{memory.get('content') or ''}"[:MAX_TEXT_CHARS]
    return corrected(_LEARNED_LINE.sub(" ", text), names or {})


def _starts_sentence(text: str, start: int) -> bool:
    """The word at `start` is the first of its sentence (or of a list item)."""
    while start > 0 and text[start - 1] in _SENTENCE_GAP:
        start -= 1
    return start == 0 or text[start - 1] in _SENTENCE_END


@lru_cache(maxsize=8192)
def _key(label: str) -> str:
    """fold() of a name (the same few names come back in every memory)."""
    return fold(label)


def _trimmed(span: str) -> str:
    """A capitalised span without its stop words at either end ("User Giulia" -> "Giulia")."""
    words = span.split()
    while words and words[0].casefold() in STOP_WORDS:
        words.pop(0)
    while words and words[-1].casefold() in STOP_WORDS:
        words.pop()
    return " ".join(words)


def _label_at(match: re.Match) -> tuple[str, int]:
    """(the name of a capitalised span without its stop words, where it starts); "" for none or a role word."""
    label = _trimmed(match.group(0))
    if len(label) < 2 or not any(ch.isalpha() for ch in label) or _ROLE_ONLY.fullmatch(label):
        return "", -1
    return label, match.start() + match.group(0).find(label)


def _name_at(text: str, match: re.Match, known: set[str] | None) -> tuple[str, int, bool]:
    """
    (label, start, starts a sentence) of a capitalised span. A span of several words that starts a sentence loses its
    first word unless that word is known as a name ("Met Giulia in Rome" -> "Giulia", not at a sentence's start).
    """
    label, start = _label_at(match)
    initial = bool(label) and _starts_sentence(text, start)
    if initial and " " in label:
        first, rest = label.split(" ", 1)
        if known is None or _key(first) not in known:
            rest = rest.lstrip()
            return (rest, start + len(label) - len(rest), False) if not _ROLE_ONLY.fullmatch(rest) else ("", -1, False)
    return label, start, initial


def _name_mentions(text: str, initial_known: set[str] | None) -> dict[str, Mention]:
    found: dict[str, Mention] = {}
    homes = {_key(match["place"]) for match in HOME.finditer(text)}
    for match in NAME.finditer(text):
        label, start, initial = _name_at(text, match, initial_known if initial_known is not None else set())
        if not label:
            continue
        key = _key(label)
        end = start + len(label)
        before, after = text[max(0, start - CUE_WINDOW):start], text[end:end + CUE_WINDOW]
        if initial and (initial_known is None or key not in initial_known) and not PERSON_AFTER.match(after):
            continue                    # a capitalised word that only starts a sentence ("Loves jazz.")
        mention = found.setdefault(key, Mention(key, label, "name"))
        scores = mention.scores
        if label.isupper() or key in LANGUAGES:
            continue                    # an acronym or a language: a concept (no cue counted)
        if PERSON_AFTER.match(after):
            scores["person"] = scores.get("person", 0) + W_PERSON
        else:
            for kind, pattern, weight in _CUES_BEFORE:
                if pattern.search(before):
                    scores[kind] = scores.get(kind, 0) + weight
                    break
        if key in homes:
            scores["place"] = scores.get("place", 0) + W_HOME
    return found


def _any(lowered: str, stems: tuple[str, ...]) -> bool:
    return any(stem in lowered for stem in stems)


def _role_mentions(text: str, found: dict[str, Mention], lowered: str) -> None:
    if not _any(lowered, ROLE_STEMS):
        return
    for match in ROLE.finditer(text):
        word = (match.group("role") or match.group("role2") or "").lower()
        role = ROLE_CANON.get(word, word)
        named = ROLE_NAME.match(text[match.end():match.end() + CUE_WINDOW])
        label = _trimmed(named.group("name")) if named else ""
        if label and _key(label) not in STOP_WORDS:
            mention = found.setdefault(_key(label), Mention(_key(label), label, "name"))
            mention.scores["person"] = mention.scores.get("person", 0) + W_ROLE_NAME
            mention.role = mention.role or role
        else:
            found.setdefault(f"role:{role}", Mention(f"role:{role}", role, "role", {"person": W_ROLE_NAME}, role=role))
    named_roles = {mention.role for mention in found.values() if mention.source == "name" and mention.role}
    for role in named_roles:                 # "the user's sister ... sister Giulia": Giulia, not also "a sister"
        found.pop(f"role:{role}", None)


def _event_word(written: str) -> str:
    return next((word for word, pattern in EVENT_OF if pattern.fullmatch(written)), "")


def _event_mentions(memory: dict, text: str, found: dict[str, Mention], lowered: str) -> None:
    words = [(match.start(), _event_word(match.group(0))) for match in EVENT.finditer(text)] \
        if _any(lowered, EVENT_STEMS) else []
    anchor: date = written_anchor(memory)
    dates = written_dates(text, anchor)[:MAX_DATES_PER_MEMORY] if _DIGIT.search(text) else []
    for when, where in dates:
        near = min(words, key=lambda item: abs(item[0] - where))[1] if words else ""
        key = f"day:{when.isoformat()}"
        found.setdefault(key, Mention(key, when.isoformat(), "event", word=near, day=when.isoformat()))
    if not dates:
        for _, word in words:
            found.setdefault(f"event:{word}", Mention(f"event:{word}", word, "event", word=word))


def slug_words(memory: dict) -> list[str]:
    """The words of a memory's name that may be its subject ("user-likes-jazz-music" -> ["jazz", "music"]; an event
    word is an event, never a concept)."""
    words = re.split(r"[-_\s]+", fold(memory.get("name") or ""))
    return list(dict.fromkeys(word for word in words if len(word) >= SLUG_MIN_CHARS and word.isalpha()
                              and word not in SLUG_STOP and not EVENT.fullmatch(word)))


def mentions(memory: dict, text: str | None = None, initial_known: set[str] | None = None) -> list[Mention]:
    """
    The entities one memory names (the slug words apart: index.py keeps those several memories share). `text`: its
    memory_text (with the corrected names), read here when not given; `initial_known`: the keys written somewhere
    NOT at a sentence's start (a capitalised word that starts a sentence counts only when it is known so; None:
    always).
    """
    text = memory_text(memory) if text is None else text
    found = _name_mentions(text, initial_known)
    lowered = text.lower()
    _role_mentions(text, found, lowered)
    _event_mentions(memory, text, found, lowered)
    return list(found.values())


def inner_names(text: str) -> set[str]:
    """The keys of the capitalised names written inside a sentence of a memory_text (not at its start)."""
    known = set()
    for match in NAME.finditer(text):
        label, _, initial = _name_at(text, match, None)
        if label and not initial:
            known.add(_key(label))
    return known


def kind_of(scores: dict[str, int]) -> str:
    """The kind of a capitalised name from its cues over every memory: the strongest; no cue at all -> a concept."""
    best = max(("person", "place", "concept"), key=lambda kind: (scores.get(kind, 0), _TIE_ORDER[kind]))
    return best if scores.get(best, 0) > 0 else "concept"


__all__ = ["KINDS", "Mention", "fold", "inner_names", "kind_of", "memory_text", "mentions", "slug_words"]
