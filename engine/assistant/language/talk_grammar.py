"""
Italian grammar a dictionary cannot see in a talk line, every word being a word (their talks of 20-21 November 2026,
qwen3.5:9b): "il nostro bel chiacchierata" (a masculine article for a feminine noun), "prima di stanco" (an adjective
where an infinitive goes), "C. , non cadono..." (a lone initial and a piece opened by a comma: the line's subject was
lost). Italian only, quotes left out, pure text; each hit writes the line again with its note (as a slip does).

  noun_gender   an article, a possessive or an adjective of one gender right before a noun whose ending is of the
                other: masculine before "-ata", "-zione", "-sione", "-ezza", "-itudine", "-ità", "-anza", "-enza"
                ("il nostro bel chiacchierata", "un serata"); feminine before "-mento", "-aggio", "-ismo", "-ore" ("la
                mia momento", "una viaggio"). The masculine nouns in -ata ("il pirata") and the feminine in -ore ("la
                folgore") are listed. Kind "noun_gender".
  bare_state    "prima di" right before an adjective or a participle of a state ("prima di stanco"): the verb is
                missing ("prima di stancarti", "prima di essere stanca"); "invece di" and "anziché" compare two states
                in good Italian ("serena invece che agitata") and stay. Kind "bare_state".
  fragment      a sentence that is only an initial ("C.") before a piece, or a piece opened by a comma, a semicolon
                or a colon (", non cadono di fronte..."): never a sentence. Kind "fragment".

  bare_gerund   a preposition right before a gerund ("mi preoccupa di morendo": their talk of 22 November, 08:05):
                never Italian, an infinitive goes there ("di morire"). Nouns and adverbs in -ando / -endo ("di
                quando", "il comando", "il dividendo") are listed. Kind "bare_gerund".
  verb_noun     a determiner and a possessive right before a verb form whose noun differs by its last letter ("la tua
                immagina Lisbona" for "immagine", 22 November): the dictionary knows the word only as a form of a verb
                and the same stem with -e as a noun in -ine / -one of its own. Kind "verb_noun".

  noun_number   a singular article before a plural noun, an adjective or a possessive between ("una nuova melodie",
                their talk of 23 November): the dictionary knows the word only as the plural of a noun ("melodia");
                invariable nouns ("la specie") and headwords of their own ("la parte") stay. Kind "noun_number".
  lone_word     a sentence that is one plural noun alone ("Ghetti!", 23 November); the plural cries of Italian
                ("Complimenti!", "Auguri!") stay. Kind "lone_word".

WIDE (its switch went with the retired personality settings):
  noun_noun     an article and a noun followed by an abstract noun with no preposition ("un bel sentiero chiarezza"
                for "un sentiero di chiarezza"); the set compounds of Italian ("controllo qualità", "parola chiave") are
                not of these endings or are listed. Kind "noun_noun".

talk_agreement adds mixed_gender ("onesto e curiosa") and adjective_number ("Sogno molto strani"), 24 November.

found(text, language, wide) gives (kind, start, end) of each sentence; NOTES the corrections.
"""

from __future__ import annotations

import re

from engine.assistant.language import talk_agreement
from engine.assistant.language.self_claim_words import SENTENCE

QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|«[^»]*»")
TITLE_MARK = " ¶ "                      # a quoted title left out, never an article's noun ("del «X» improvvisata")
# "a.C.", "d.C.", "ecc.": the dots of an abbreviation, never sentence ends (their talks: "nel 214 a.C.")
ABBREVIATION = re.compile(r"(?<!\w)(?:[A-Za-z]\.){2,}|(?<!\w)(?:ecc|es|pag|sig|dott|prof|ca|cfr|vol|nr|n)\.(?=\s)",
                          re.IGNORECASE)

# -- noun_gender --------------------------------------------------------------------------------------------------------
_MASC_DET = r"(?:il|lo|un|uno|del|dello|al|allo|dal|dallo|nel|nello|sul|sullo|col|quel|quello|questo|ogni\s+singolo)"
_FEM_DET = r"(?:la|una|della|alla|dalla|nella|sulla|colla|quella|questa)"
_MASC_POSS = r"(?:mio|tuo|suo|nostro|vostro|loro)"
_FEM_POSS = r"(?:mia|tua|sua|nostra|vostra|loro)"
_MASC_ADJ = r"(?:bel|bello|buon|buono|gran|grande|piccolo|lungo|vero|nuovo|caro|dolce|primo|ultimo|solito|altro)"
_FEM_ADJ = r"(?:bella|buona|grande|gran|piccola|lunga|vera|nuova|cara|dolce|prima|ultima|solita|altra)"
FEMININE_END = re.compile(r"(?:ata|zione|sione|ezza|itudine|ità|anza|enza)$")
MASCULINE_END = re.compile(r"(?:mento|aggio|ismo|ore)$")
MASCULINE_IN_A = {"pirata", "acrobata", "automata", "primata", "patriarcata", "diplomata", "magnate", "papà", "sofà",
                  "lunedì"}
FEMININE_IN_ORE = {"folgore"}
COMPARATIVES = ("iore", "nore")          # "la migliore amica", "la sorella maggiore", "la minore": adjectives of both
MASC_BEFORE = re.compile(rf"(?<![\w'’]){_MASC_DET}\s+(?:{_MASC_POSS}\s+)?(?:{_MASC_ADJ}\s+)?(?P<noun>[a-zà-ù]{{4,}})(?!\w)",
                         re.IGNORECASE)
FEM_BEFORE = re.compile(rf"(?<![\w'’]){_FEM_DET}\s+(?:{_FEM_POSS}\s+)?(?:{_FEM_ADJ}\s+)?(?P<noun>[a-zà-ù]{{4,}})(?!\w)",
                        re.IGNORECASE)


def noun_gender(plain: str) -> bool:
    """A determiner of one gender before a noun whose ending is of the other (see the docstring)."""
    for match in MASC_BEFORE.finditer(plain):
        noun = match.group("noun").lower()
        if FEMININE_END.search(noun) and noun not in MASCULINE_IN_A:
            return True
    for match in FEM_BEFORE.finditer(plain):
        noun = match.group("noun").lower()
        if MASCULINE_END.search(noun) and noun not in FEMININE_IN_ORE and not noun.endswith(COMPARATIVES):
            return True
    return False


# -- bare_state ---------------------------------------------------------------------------------------------------------
# words of the agreement list that are nouns or idioms too ("prima di sera" is no state; "invece di stato" never said)
NOT_STATES = {"stato", "stata", "certo", "certa", "chiaro", "chiara", "fresco", "fresca", "caldo", "calda", "freddo",
              "fredda", "fermo", "ferma", "vivo", "viva", "umano", "umana", "attivo", "attiva", "aperto", "aperta",
              "diretto", "diretta", "finito", "finita", "sorpresa", "tenuta", "seduta", "carica", "sentito", "chiesto",
              "andata", "venuta", "tornata", "perso", "persa", "nato", "nata", "franco", "franca", "lento", "lenta"}
BARE = re.compile(r"(?<!\w)prima\s+di\s+(?P<word>[a-zà-ù]{4,})(?!\w)", re.IGNORECASE)


def bare_state(plain: str) -> bool:
    """"prima di stanco": an adjective or participle of a state with no verb (gender_agreement's list, either gender)."""
    from engine.assistant.style.gender_agreement import pairs

    states = set(pairs()) | set(pairs().values())
    return any(match.group("word").lower() in states - NOT_STATES for match in BARE.finditer(plain))


# -- bare_gerund (22 November) -----------------------------------------------------------------------------------------
NOT_GERUNDS = {"quando", "comando", "comandi", "dividendo", "reverendo", "tremendo", "stupendo", "orrendo", "nefando",
               "mando", "prebenda", "faccenda", "agenda", "leggenda", "merenda", "vicenda", "tenda", "benda", "offerendo"}
BARE_GERUND = re.compile(r"(?<![\w'’])(?:di|a|da|per|su|tra|fra)\s+(?P<word>[a-zà-ù]{3,}(?:ando|endo))(?!\w)", re.IGNORECASE)


def bare_gerund(plain: str) -> bool:
    return any(match.group("word").lower() not in NOT_GERUNDS and match.group("word")[0].islower()   # a name:
               for match in BARE_GERUND.finditer(plain))                                       # "per Nintendo"


# -- verb_noun (22 November) --------------------------------------------------------------------------------------------
VERB_AFTER_POSS = re.compile(rf"(?<![\w'’])(?:{_FEM_DET}|{_MASC_DET})\s+(?:{_FEM_POSS}|{_MASC_POSS})\s+(?P<word>[a-zà-ù]{{4,}}a)(?!\w)",
                             re.IGNORECASE)
VERB_ENDS = ("are", "ere", "ire")
NOUN_ENDS = ("ine", "one")             # immagine, origine, ragione: never a plural of a noun in -a ("viste", "pitture")
# nouns in -ina / -ona the dictionary knows only as a verb's form, whose plural looks like such a noun ("la tua
# macchina": "macchine" is its plural; the chats of October, 3 sentences)
NOUNS_IN_A = {"macchina", "cucina", "rovina", "disciplina", "persona", "corona", "zona", "colonna", "poltrona", "vetrina"}


def verb_noun(plain: str) -> bool:
    """"la tua immagina": a verb form where its noun goes (see the docstring); no dictionary: never."""
    from engine.assistant.style.italian_words import _load
    from engine.assistant.style.word_sense import stems

    dictionary = _load()[0]
    if dictionary is None:
        return False
    for match in VERB_AFTER_POSS.finditer(plain):
        word = match.group("word").lower()
        if word in NOUNS_IN_A:
            continue
        bases = stems(word)
        noun = word[:-1] + "e"
        if noun.endswith(NOUN_ENDS) and bases and all(base.endswith(VERB_ENDS) for base in bases) \
                and noun in dictionary.words:
            return True
    return False


# -- noun_number, lone_word (23 November) -------------------------------------------------------------------------------
SINGULAR_DET = re.compile(r"(?<![\w'’])(?:il|lo|la|un|uno|una|del|dello|della|al|allo|alla|dal|dallo|dalla|nel|nello|"
                          r"nella|sul|sullo|sulla|questo|questa|quel|quello|quella)\s+(?P<after>(?:[a-zà-ù]+\s+){0,2}"
                          r"[a-zà-ù]+)", re.IGNORECASE)
STOP_WORDS = {"di", "a", "da", "in", "con", "su", "per", "tra", "fra", "e", "ed", "o", "che", "non", "più", "meno",
              "del", "della", "dei", "degli", "delle", "dello", "nei", "nelle", "negli", "ai", "alle", "agli", "dai",
              "dalle", "dagli", "sui", "sulle", "sugli", "mi", "ti", "si", "ci", "vi", "ne", "lo", "la", "li", "le", "gli"}
INVARIABLE = {"specie", "serie", "superficie", "barbarie", "carie", "effigie", "progenie", "congerie", "intemperie"}
# a plural said alone as a cry: the wishes and thanks that are plurals by right ("Complimenti!", "Auguri!")
PLURAL_CRIES = {"complimenti", "auguri", "saluti", "congratulazioni", "baci", "abbracci", "condoglianze", "scuse",
                "felicitazioni", "ossequi", "omaggi", "applausi", "rispetti", "cordialità", "grazie", "evviva"}
# the plurals that are never a singular too: "-ie" of a noun in "-ia" ("melodie"), "-i" of one in "-o" ("brani");
# a noun in "-e" may be a masculine singular the dictionary lists under its feminine ("un giardiniere", "un difensore")
PLURAL_ENDS = ("ie", "i")
IMPERFECT = ("avi", "evi", "ivi")                 # "stavi", "leggevi": a verb of "tu", never a plural
ADJECTIVE_FLAGS = set("YW")                       # it_IT: an adjective's or a participle's forms ("aperto")
LONE = re.compile(r"^[\W_]*(?P<word>[^\W\d_]+)\s*[!?]+[\W_]*$")


def plural_only(word: str) -> bool:
    """A plural form of a noun the dictionary has ("melodie" of "melodia", "ghetti" of "ghetto": PLURAL_ENDS), never
    itself a headword ("parte", "mente"), an invariable noun ("la specie") or an adjective's form."""
    from engine.assistant.style.italian_words import _load
    from engine.assistant.style.word_sense import stems

    dictionary = _load()[0]
    if dictionary is None or len(word) < 5 or word in dictionary.words or word in INVARIABLE \
            or not word.endswith(PLURAL_ENDS):
        return False
    bases = stems(word)
    singular = word[:-1] + ("a" if word.endswith("ie") else "o")
    if singular not in bases or not all(dictionary.words.get(base, "")[:1] in NOUN_FLAGS for base in bases):
        return False
    # it_IT lists some verb forms as nouns ("stavo", "leggevo", "riempia") and participles as both ("aperto")
    verb = word.endswith(IMPERFECT) or any(word[:-2] + end in dictionary.words for end in ("ire", "ere", "are"))
    return not verb and not set(dictionary.words.get(singular, "")) & ADJECTIVE_FLAGS


def noun_number(plain: str) -> bool:
    """A singular article, then (an adjective or a possessive and) a plural noun: "una nuova melodie"."""
    for match in SINGULAR_DET.finditer(plain):
        for word in match.group("after").lower().split():
            if word in STOP_WORDS:
                break
            if plural_only(word):
                return True
            if _only_noun(word):
                break                                     # the article's own noun came: what follows is not its
    return False


def lone_word(plain: str) -> bool:
    """A sentence of one plural noun alone, as a cry or a question ("Ghetti!"): no sense of its own."""
    found = LONE.match(plain.strip())
    word = found.group("word").lower() if found else ""
    return bool(word) and word not in PLURAL_CRIES and plural_only(word)


# -- fragment -----------------------------------------------------------------------------------------------------------
INITIAL = re.compile(r"^\s*[A-ZÀ-Ý]\.\s*$")
OPENED_BY_MARK = re.compile(r"^\s*[,;:]")


def fragments(text: str) -> list[tuple[int, int]]:
    """(start, end) of the lone initials before a piece and of the pieces opened by a comma, a semicolon or a colon."""
    masked = ABBREVIATION.sub(lambda match: match.group(0).replace(".", "·"), text or "")      # offsets hold
    split = getattr(SENTENCE, "compiled", SENTENCE)       # the bare split: a broken piece is what it looks for
    pieces = [(found.start(), found.end(), found.group(0)) for found in split.finditer(masked) if found.group(0).strip()]
    out = []
    for index, (start, end, piece) in enumerate(pieces):
        after = pieces[index + 1][2].lstrip() if index + 1 < len(pieces) else ""
        if OPENED_BY_MARK.match(piece) or (INITIAL.match(piece) and after and (after[:1] in ",;:" or after[:1].islower())):
            out.append((start, end))
    return out


# -- noun_noun (wide) ---------------------------------------------------------------------------------------------------
ABSTRACT = r"[a-zà-ù]{3,}(?:ezza|itudine|anza|enza)"
SET_COMPOUNDS = {"sicurezza", "emergenza", "urgenza", "partenza", "presenza", "accoglienza", "assistenza", "residenza",
                 "frequenza", "potenza", "speranza", "esperienza",    # "uscita emergenza": set phrases
                 "abbastanza", "senza", "finanza"}                     # adverbs and a preposition of the same ending
NOUN_NOUN = re.compile(rf"(?<!\w)(?:un|il|lo|la|una|quel|quella|questo|questa)\s+(?:bel\s+|bella\s+|buon\s+|grande\s+)?"
                       rf"(?P<first>[a-zà-ù]{{4,}}[oa])\s+(?P<second>{ABSTRACT})(?!\w)", re.IGNORECASE)
NOUN_FLAGS = set("OQSR")                  # it_IT: a noun headword (an adjective's flags begin with a lower-case letter)


def _only_noun(word: str) -> bool:
    """The word is a form of a noun headword of the dictionary and of no adjective ("sentiero", never "nostra")."""
    from engine.assistant.style.italian_words import _load
    from engine.assistant.style.word_sense import stems

    dictionary = _load()[0]
    flags = [dictionary.words.get(base, "")[:1] for base in stems(word)] if dictionary is not None else []
    return bool(flags) and all(flag in NOUN_FLAGS for flag in flags)


def noun_noun(plain: str) -> bool:
    """An article and a noun, then an abstract noun with no preposition (see the docstring)."""
    return any(match.group("second").lower() not in SET_COMPOUNDS and _only_noun(match.group("first").lower())
               for match in NOUN_NOUN.finditer(plain))


def found(text: str, language: str = "it", wide: bool = False) -> list[tuple[str, int, int]]:
    """(kind, start, end) of each sentence of an Italian line holding one of this module's slips (see the docstring)."""
    if not str(language or "it").lower().startswith("it") or not text:
        return []
    out = [("fragment", start, end) for start, end in fragments(text)]
    for sentence in SENTENCE.finditer(text):
        plain = QUOTED.sub(TITLE_MARK, sentence.group(0))
        for kind, check in (("noun_gender", noun_gender), ("bare_state", bare_state), ("bare_gerund", bare_gerund),
                            ("verb_noun", verb_noun), ("noun_number", noun_number), ("lone_word", lone_word),
                            ("noun_noun", noun_noun if wide else None)):
            if check is not None and check(plain):
                out.append((kind, sentence.start(), sentence.end()))
    return out + talk_agreement.found(text, language)


NOTES = {
    "noun_gender": "An article or an adjective of yours does not agree with its noun (\"la nostra bella chiacchierata\","
                   " \"il mio momento\"): write your line again in correct Italian.",
    "bare_state": "After \"prima di\" or \"invece di\" a verb goes (\"prima di stancarti\", \"prima di essere stanca\"), "
                  "never an adjective alone: write your line again in correct Italian.",
    "bare_gerund": "A gerund never follows \"di\", \"a\", \"da\" or \"per\" (\"mi preoccupa di morendo\"): an infinitive "
                   "goes there, or say it otherwise, in correct Italian.",
    "verb_noun": "One of your words is a verb where its noun goes (\"la tua immagina\" for \"la tua immagine\"): write "
                 "your line again in correct Italian.",
    "noun_number": "An article of one (\"una\", \"la\", \"il\") stands before a plural noun (\"una nuova melodie\"): "
                   "say \"una nuova melodia\" or \"delle nuove melodie\", in correct Italian.",
    "lone_word": "A sentence of yours is one plural noun alone (\"Ghetti!\"): it says nothing; say what you mean in a "
                 "whole sentence (\"Hai indovinato!\", \"Esatto!\").",
    "fragment": "Part of your line is a broken piece (a lone initial, a sentence opened by a comma): write it again as "
                "whole, plain sentences.",
    "noun_noun": "Two nouns of yours stand side by side with no word between them (\"un sentiero chiarezza\"): say "
                 "\"un sentiero di chiarezza\", in correct Italian.",
}
NOTES.update(talk_agreement.NOTES)                  # two genders or numbers (24 November)
KINDS = tuple(NOTES)

__all__ = ["KINDS", "NOTES", "bare_gerund", "bare_state", "found", "fragments", "lone_word", "noun_gender", "noun_noun",
           "noun_number", "plural_only", "verb_noun"]
