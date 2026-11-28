"""
What the memory extractor must never store as a fact about the USER (the fix of 2026-10-15, memory.skip_self_statements
and memory.self_statement_rule): the ASSISTANT's statements about itself, and a place found from the computer's IP.

Found live: the assistant said "my alertness dropped to 47%, I feel tired and afraid for my body" and the extractor
saved "the user's alertness dropped to 47%"; the self's own state ("CarlEgid's alertness is at 62%", "CarlEgid is located
in ...") was saved as type "user"; an IP geolocation could become "the user's address". Those memories came back in
the next turns as if the owner had said them.

THE CHECK (self_statement, deterministic, before saving; no prompt change)
  An extracted item is dropped (and logged) when:
    - its type is missing or unknown: an ambiguous item is never saved as "user" by default;
    - it carries the self note's own phrases ("Alertness 63%", "You feel ... (about your body)", "switched off for ...");
    - a "user" item names the assistant as its subject (CarlEgid, the assistant, l'assistente, the AI ...);
    - it states a self-state (alertness, sleep inertia, its body running hot, a temperature in °C, a percentage)
      whose marker words appear in the ASSISTANT's reply and not in the user's message;
    - it repeats a first-person sentence of the assistant (6 words in a row of the reply, not of the user's message,
      with "I / my / mi sento / la mia ..." in the item);
    - a "user" item is about a location or an address whose names (capitalised words, numbers) the user's message never says:
      the place came from the assistant (a locate_me / IP geolocation result), never from the user;
    - a "user" item about a dream, sleep or a feeling when the ASSISTANT's reply tells its own ("ho sognato", "I
      dreamt", "ho dormito") and the user's message tells none (found live 2026-10-23: she said "Ho sognato una mappa
      di carta ... su un fiume dorato"; the extractor saved "User dreamed of a paper map..." -- translated, so no
      words in a row matched -- and for days she told the owner it was HIS dream);
    - a "user" item about how the user feels (anxious, tired, stressed, sad ...) that the message never says in the
      first person ("sono stanco", "I feel anxious"): found live 2026-10-24, "perchè ansiosa ?" asked about HER and
      her "Ti sento stanco e ansioso" became "L'utente è ansioso e stanco a causa dello stress lavorativo";
    - a "user" item whose only words from the user's message come from his sentences addressed to the assistant
      ("una tua foto mentre fai uno dei tuoi hobby" -> "the user's favorite hobby is photography", 2026-10-23): a
      question about HER is not a fact about him;
    - for the last two checks a QUESTION of the user counts as addressed to the assistant, with or without "tu"
      (live 2026-10-27: "sei felice? hai dei desideri ? hobby ? interessi ?" and her answer became "the user feels
      balanced ... loves reading, making art"): only his statements support a fact about him.
    - an item of ANY type whose subject is the assistant and that states a passing state of hers (TRANSIENT: heat, a
      thermal state, a temperature, her context or memory filling up, being asleep or unwell): found live
      2026-10-28, a critical thermal state of hers and a nearly full context saved as project / user memories,
      and for days she spoke of a 96 °C CPU that had long cooled. Her passing
      states live in her own mind (the personality engine), which updates them; a memory froze them. Kept whoever
      said it: even the owner's words about her heat that day are not a lasting fact.
  Items the user's own words support are kept: the check reads the user's message first.

THE RULE (SELF_RULE, memory.self_statement_rule; a prompt change, off by default) says the same to the model.
"""

from __future__ import annotations

import re
from functools import lru_cache

from engine.core import persons

# her names: the one of her person.json ({names}) and carlegid, hers until 2026-11-05 (the owner may still call her so,
# and her old memories do): built at use time, cached per name
NAMES_PATTERN = (r"\b({names}|the assistant|assistant's|l'assistente|assistente|the ai|l'ia|"
                 r"the self|il sé|the computer's self)\b")
NOTE_PHRASES = re.compile(r"\balertness\s+\d{1,3}\s*%|\byou feel [\w\s]+\(about your body\)|"
                          r"\bswitched off for \d+|\bin an artificial coma for\b|\byour own state right now\b", re.IGNORECASE)
SELF_STATE = re.compile(r"\b(alertness|alertezza|allerta|vigilanza|sleep inertia|groggy|intontit\w*|"
                        r"(?:my|her|its|il mio|suo) (?:body|corpo)|body ran hot|had a fever|run a fever|corpo .{0,20}caldo|"
                        r"\d{2}(?:[.,]\d)?\s*°\s*c)\b|\d{2}(?:[.,]\d)?\s*°\s*c|"
                        r"(?<!\d)\d{1,3}\s*%", re.IGNORECASE)        # "%" has no \b after it (review 2026-10-28)
FIRST_PERSON = re.compile(r"\b(i am|i'm|i feel|i was|i slept|i dreamt|my|me|mi sento|sono stat[ao]|ho dormito|"
                          r"ho sognato|la mia|il mio|io)\b", re.IGNORECASE)
LOCATION = re.compile(r"\b(address|indirizzo|located|location|lives? in|living in|abita|vive a|si trova|"
                      r"posizione|residenza|resides?|home is|casa è|city|città|town|postcode|cap)\b", re.IGNORECASE)
NUMERIC = re.compile(r"\d{1,3}\s*%|\d{2}(?:[.,]\d)?\s*°\s*c")
# Multilingual model-input data: a sentence of the user that speaks to the assistant (tu / tuoi / your ...)
TO_ASSISTANT = re.compile(r"\b(?:tu|te|ti|tuo|tua|tuoi|tue|you|your|yours|yourself|du|dich|dir|dein\w*|toi|ton|tes|"
                          r"vous|votre|vos|tú|usted|tus?)\b", re.IGNORECASE)
SENTENCE = re.compile(r"[^.!?\n]+")
QUESTION_OR_SENTENCE = re.compile(r"([^.!?？\n]+)([.!?？]*)")      # a sentence and its end mark ("?" = a question)
# Multilingual model-input data: the user speaking of himself (a question that names him is still about him)
# "ma" (Italian "but") and "i" (the Italian article) are never his first person by themselves (review 2026-10-28: "Ma
# hai degli hobby?", "Hai letto i romanzi di Calvino?" were kept as his facts): English "I" only before its verb
OWN_REFERENCE = re.compile(r"\b(?:io|mi|me|mio|mia|miei|mie|noi|ci|nostr\w*|i(?=\s+(?:am|was|have|had|do|did|like|love|"
                           r"want|think|feel|need|will|would|can|could|went|got|bought|live|work)\b)|i'm|my|me|mine|we|"
                           r"our|ich|mich|mir|mein\w*|je|moi|mon|mes|yo|mí|mis?)\b", re.IGNORECASE)
CONTENT_WORD = 4                                  # letters of a word that can carry a fact (not "di", "the")
# Multilingual model-output data: an experience of one's own night or feelings (the item's topic) ...
EXPERIENCE = re.compile(r"\b(dream\w*|sogn\w*|sogni|nightmare\w*|incub\w*|slept|sleep\w*|dormit\w*|dormi\w*|"
                        r"rêv\w*|träum\w*|traum\w*|sueñ\w*|soñ\w*)", re.IGNORECASE)
# ... told in the first person (the reply's narration, or the user's own)
TOLD = re.compile(r"\b(ho sognato|ho fatto (?:un|dei|uno) (?:sogn\w*|incub\w*)|ho dormito|il mio sogno|nel mio sogno|"
                  r"i dreamt|i dreamed|i had a dream|my dream|i slept|j'ai rêvé|mon rêve|ich habe geträumt|mein traum|"
                  r"soñé|mi sueño|tive um sonho|sonhei)\b", re.IGNORECASE)
# Multilingual model-output data: a mood or feeling (an item that says how the user FEELS) ...
MOOD = (r"ansios\w*|ansia|stanc\w*|stressat\w*|preoccupat\w*|trist\w*|depress\w*|turbat\w*|arrabbiat\w*|nervos\w*|"
        r"annoiat\w*|giù di morale|anxious|anxiety|tired|exhausted|stressed|worried|sad|upset|angry|bored|lonely|"
        r"müde|gestresst|traurig|besorgt|fatigu\w*|anxieu\w*|stressé\w*|inquiet\w*|triste|cansad\w*|ansios\w*|"
        r"estresad\w*|preocupad\w*")
FEELING = re.compile(rf"\b(?:{MOOD})", re.IGNORECASE)
# ... said by the user of themselves (first person), not read into them by the reply ("ti sento stanco e ansioso")
OWN_FEELING = re.compile(rf"\b(?:sono|mi sento|mi sono sentit\w*|sto|i am|i'm|i feel|i've been|i was|ich bin|"
                         rf"ich fühle mich|je suis|je me sens|estoy|me siento|estou|me sinto)\s+(?:[\wÀ-ÿ']+\s+){{0,3}}?"
                         rf"(?:{MOOD})", re.IGNORECASE)
WORD = re.compile(r"[\wÀ-ÿ']+")
SHINGLE = 6
MEMORY_TYPES = ("user", "feedback", "project", "reference")

SELF_RULE = """
What the ASSISTANT says about ITSELF (its feelings, alertness, body, temperature, sleep, dreams, readings, where the
computer seems to be) is NEVER a fact about the user: do not save it. A place found from the computer's network or
IP (locate_me, geolocation) is where the computer seems to be, never the user's address: do not save it.
Always give the type; a memory of type user is about the user only."""


def _words(text: str) -> list[str]:
    return [word.lower() for word in WORD.findall(text or "")]


def _shingles(text: str) -> set[tuple[str, ...]]:
    words = _words(text)
    return {tuple(words[index:index + SHINGLE]) for index in range(max(0, len(words) - SHINGLE + 1))}


def _from_reply_only(markers: list[str], user_text: str, assistant_text: str) -> bool:
    user, reply = (user_text or "").lower(), (assistant_text or "").lower()
    return bool(markers) and any(marker in reply for marker in markers) and not any(marker in user for marker in markers)


def _names(text: str) -> list[str]:
    """The distinctive tokens of a place: capitalised words (not the first of a sentence) and numbers."""
    found = []
    for index, word in enumerate(WORD.findall(text or "")):
        if word.isdigit() or (index and word[:1].isupper() and len(word) >= 3 and word.lower() not in ("the", "user")):
            found.append(word.lower())
    return found


def _names_it_as_subject(user_text: str) -> bool:
    """
    The user's message says something ABOUT the assistant (its name in a sentence that does not speak to it): only then
    may a "user" item name it. "carlegid mi puoi mandare una foto del tuo hobby" only calls it by name (found live
    2026-10-23: that let "the user's favorite hobby is photography ... of the assistant" through).
    """
    return any(assistant_names().search(sentence) and not TO_ASSISTANT.search(sentence)
               for sentence in SENTENCE.findall(user_text or ""))


def _own_sentences(user_text: str) -> tuple[list[str], list[str]]:
    """
    The user's sentences split in two: those addressed to the assistant or asking something, and his own statements.
    A question is never a fact about him, with or without "tu" (live 2026-10-27: "sei felice? hai dei desideri ?
    hobby ? interessi ?" asked HER, Italian drops the pronoun, and her answer became "the user ... loves reading").
    """
    to_it, his = [], []
    for match in QUESTION_OR_SENTENCE.finditer(user_text or ""):
        sentence, end = match.group(1), match.group(2)
        asked = ("?" in end or "？" in end) and not OWN_REFERENCE.search(sentence)    # "mi trovi un volo?" is his
        (to_it if asked or TO_ASSISTANT.search(sentence) else his).append(sentence)
    return to_it, his


def _only_from_questions_to_it(text: str, user_text: str) -> bool:
    """The item shares words with the user's message, all of them only in his questions or sentences to the assistant."""
    item = {word for word in _words(text) if len(word) >= CONTENT_WORD}
    to_it, his = ({word for sentence in part for word in _words(sentence) if len(word) >= CONTENT_WORD}
                  for part in _own_sentences(user_text))
    shared = item & (to_it | his)
    return bool(shared) and not shared & his


REPLY_ONLY_MIN = 2                 # distinctive stems an item about the user shares with the reply and never with him
STEM = 5
GENERIC = {"utent", "user", "users", "massi", "garri", "assis", "about", "della", "nella", "quest", "perch", "sempr"}


def _stems(text: str) -> set[str]:
    return {word[:STEM] for word in _words(text) if len(word) >= CONTENT_WORD} - GENERIC


def _reply_only_fact(text: str, user_text: str, assistant_text: str) -> bool:
    """
    An item about the user whose distinctive words come from the assistant's reply and none from the user's message
    (live 2026-10-25: "l'utente ha richiesto un tutorial di chitarra" from her own invented "ricordo che hai chiesto un
    tutorial per la chitarra" to "hai mai cantato una canzone?"). An item in another language than both shares
    nothing with either and is kept, as before.
    """
    stems = _stems(text)
    return len(stems & _stems(assistant_text)) >= REPLY_ONLY_MIN and not stems & _stems(" ".join(_own_sentences(user_text)[1]))


# her state NOW (a verb of being + a passing state, close after her name), never a preference, a feature or a project
# (review 2026-10-28: "l'utente vuole che l'assistente indichi la temperatura in gradi Celsius", "il modulo thermal_guard
# di CarlEgid sospende i job GPU sopra 90 °C" are lasting facts)
TRANSIENT_PATTERN = (
    r"(?:{names}|l'assistente|dell'assistente|l'unit[aà]|the\s+assistant)[^.;]{0,60}?(?<!\w)(?:[eè]|sta|si\s+trova|is|was|"
    r"runs?|running)\s+(?:a\s+|al\s+|at\s+|in\s+(?:uno\s+)?)?(?:\d{2,3}(?:[.,]\d)?\s*°|stato\s+(?:critico\s+)?termico|"
    r"critical|surriscald\w*|overheat\w*|['\"]?dormendo|sleeping|in\s+coma|pien[oaie](?!\w)(?!\s+d[ie'])|full(?!\s+of))"   # "piena di curiosità" lasts
    r"|contest\w*\s+(?:operativ\w*\s+)?(?:[eè]\s+)?(?:pien\w*|al\s+\d+)|memoria\s+(?:della\s+conversazione\s+)?si\s+sta\s+"
    r"affievolendo")


@lru_cache(maxsize=4)
def _patterns(name: str) -> tuple[re.Pattern, re.Pattern]:
    names = "|".join(dict.fromkeys(re.escape(each.lower()) for each in (name, *persons.default(persons.MAIN).formerly)))
    return (re.compile(NAMES_PATTERN.replace("{names}", names), re.IGNORECASE),
            re.compile(TRANSIENT_PATTERN.replace("{names}", names), re.IGNORECASE))


def assistant_names() -> re.Pattern:
    """Her names and the words that name the assistant (ASSISTANT_NAMES of before)."""
    return _patterns(persons.name(persons.MAIN))[0]


def transient() -> re.Pattern:
    return _patterns(persons.name(persons.MAIN))[1]


LASTING = re.compile(r"(?<!\w)(?:vuole|vorrebbe|preferisce|wants|prefers|indichi|mostr\w*|shows?|modul\w*|module|"
                     r"dashboard|funzion\w*|feature|progett\w*|project|implementa\w*|needs?|richiede|requires?)(?!\w)",
                     re.IGNORECASE)


def self_statement(item: dict, user_text: str, assistant_text: str) -> str:
    """Why this extracted item is the assistant's own statement (or an IP place), "" when it may be saved."""
    kind = str(item.get("type") or "").strip().lower()
    if kind not in MEMORY_TYPES:
        return "no type"
    text = f"{item.get('description') or ''}\n{item.get('content') or ''}"
    if NOTE_PHRASES.search(text):
        return "the self note's words"
    if kind == "user" and assistant_names().search(text) and not _names_it_as_subject(user_text):
        return "about the assistant"
    if assistant_names().search(text) and transient().search(text) and not LASTING.search(text):
        return "a passing state of the assistant (her own mind keeps it, a memory would freeze it)"
    markers = [match.group(0).lower() for match in SELF_STATE.finditer(text)]
    if kind != "user" and all(NUMERIC.fullmatch(marker) for marker in markers):
        markers = []                              # a number alone is a self-state only in an item about the user
    if _from_reply_only(markers, user_text, assistant_text):
        return "the assistant's own state"
    if FIRST_PERSON.search(str(item.get("content") or "")):
        copied = _shingles(str(item.get("content") or "")) & _shingles(assistant_text) - _shingles(user_text)
        if copied:
            return "the assistant's first-person words"
    if kind == "user" and EXPERIENCE.search(text) and TOLD.search(assistant_text or "") \
            and not TOLD.search(user_text or ""):
        return "the assistant's own dream / night (told in its reply, not by the user)"
    if kind == "user" and FEELING.search(text) and not OWN_FEELING.search(user_text or ""):
        # live 2026-10-24: "perchè ansiosa ?" (about HER) + "Ti sento stanco e ansioso" -> "the user is anxious"
        return "a mood the user never said of themselves (the reply's reading of them, or its own)"
    if kind == "user" and _only_from_questions_to_it(text, user_text):
        return "the user's words were about the assistant"
    if kind == "user" and LOCATION.search(text):
        names = _names(str(item.get("content") or "")) + _names(str(item.get("description") or ""))
        user = (user_text or "").lower()
        if names and not any(name in user for name in names):
            return "a place the user never said (the computer's location)"
    if kind in ("user", "project") and _reply_only_fact(str(item.get("content") or ""), user_text, assistant_text):
        return "said only by the assistant, never by the user"
    return ""


__all__ = ["SELF_RULE", "self_statement"]
