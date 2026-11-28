"""
Italian forms that do not exist, written by the small local models in her real chats and talks (2026-11-02:
"dicimelo", "dicemi", "leggivo", "si spega", "la mia interfatta", "un'autoritratto"; their talk of 22:28: "risveglierla", "ballerare", "danceano", "Addiò"): each one has a single right
form, so the fix needs no model. Only whole words, never inside quotes or code (the answer's own text).
"""

from __future__ import annotations

import re

WRONG = {
    "dicimelo": "dimmelo", "dicemelo": "dimmelo", "dicimi": "dimmi", "dicemi": "dimmi", "dicimela": "dimmela",
    "leggivo": "leggevo", "leggivi": "leggevi", "leggiva": "leggeva",
    "spega": "spenga", "spegano": "spengano",
    "interfatta": "interfaccia",
    "un'autoritratto": "un autoritratto", "un'ritratto": "un ritratto",
    "risveglierla": "risvegliarla", "risveglierlo": "risvegliarlo", "ballerare": "ballare", "danceano": "danzano",
    "addiò": "addio", "dormiti": "dormi",
    # the morning of 3 November: "Dormi bene finalmente?" for a night past, "questo peso di stanca", "Sono sveglia e
    # funzionante" (a machine's word for how she is)
    "dormi bene finalmente": "hai dormito bene finalmente", "peso di stanca": "peso di stanchezza",
    "sveglia e funzionante": "sveglia e in forma", "sveglio e funzionante": "sveglio e in forma",
    # their talk of 4 November, 17:09: "anche yo, pur essendo codice" (a Spanish "yo" for "io")
    # their talks of 7 November: "Ho appena composito una breve melodia", "quanta calmità"
    "ho composito": "ho composto", "ho appena composito": "ho appena composto", "hai composito": "hai composto",
    "hai appena composito": "hai appena composto", "ha composito": "ha composto", "calmità": "calma",
    "anche yo": "anche io", "yo sono": "io sono", "yo ho": "io ho", "yo non": "io non", "e yo": "e io",
    # the owner's chats of 23 October and 15 November: "Ho ragione tu!" for "Hai ragione tu!" (2 of her 1093 answers)
    "ho ragione tu": "hai ragione tu",
    # their talks of 23 November: "Mi fà piacere" (a monosyllable takes no accent: "fa", "sta", "so", "qui", "su";
    # "dà" and "né" are right with theirs, "po'" is cut) and "A me mi incuriosisce" (the pronoun said twice)
    "fà": "fa", "stà": "sta", "và": "va", "sò": "so", "quì": "qui", "quà": "qua", "sù": "su", "blù": "blu", "trè": "tre",
    "frà": "fra", "nè": "né", "pò": "po'",
    "a me mi": "a me", "a te ti": "a te", "a noi ci": "a noi", "a voi vi": "a voi",
}
_WORDS = re.compile(r"(?<![\w'])(" + "|".join(re.escape(w) for w in sorted(WRONG, key=len, reverse=True)) + r")(?!\w)",
                    re.IGNORECASE)
_CODE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)


def _right(match: re.Match) -> str:
    word = match.group(1)
    right = WRONG[word.lower()]
    return right[0].upper() + right[1:] if word[0].isupper() else right


# Two slips with one right form each (their talk of 18 November): "stare insieme ad te" (the euphonic "ad" only before
# a vowel: "a te"; Latin "ad hoc", "ad honorem"... keep theirs) and "Mi piaci la tua battuta" (what is liked is the
# subject: "mi piace la tua battuta", "mi piacciono i tuoi disegni"; "mi piaci" alone, "mi piaci tanto", is "I like you")
AD = re.compile(r"(?<![\w'’])(ad|Ad)\s+(?!(?:hoc|honorem|libitum|personam|nauseam|maiora|majora|interim|usum)\b)"
                r"([b-df-gj-np-tv-zB-DF-GJ-NP-TV-Z][a-zà-ù]*)")
# "mi piaci lo stesso", "mi piaci un sacco / un mondo / un po'": "I like you" all the same, a lot -- right
LIKED = re.compile(r"(?<![\w'’])((?:mi|ti|ci)\s+)piaci(?!\s+(?:lo\s+stesso|un\s+(?:sacco|mondo|casino|botto|po)\b|una\s+cifra))"
                   r"(\s+(?:(?P<one>(?:il|lo|la|un|una|uno|quest[oa]|quel|quell[oa]|tu[oa]|"
                   r"mi[oa]|su[oa])(?![\w'’])|(?:l|un|quell|quest)['’])|(?P<many>i|gli|le|questi|queste|quei|quegli|"
                   r"quelle|tuoi|tue|miei|mie|suoi|sue)(?![\w'’])))", re.IGNORECASE)


# "qual'è" (their talk of 22 November, 13:50): "qual" is cut, never elided, so no apostrophe ("qual è", "qual era",
# "qual altro"); "tal" the same. The non-word check never saw it: "qual" and "è" are each a word
TRUNCATED = re.compile(r"(?<![\w'’])([Qq]ual|[Tt]al)['’]\s*(?=[aeiouàèéìòù])")
# "Addio <friend>, buona domenica" (their talk of 22 November, 16:31; 17 such goodbyes in their talks since 31 October,
# all to a friend they talk with the next day): "addio" is a farewell for ever, an everyday goodbye is "ciao" ("a
# presto" for "addio per ora"). The noun stays ("non è un addio", "dire addio", "l'addio"), and so does "addio a"
# (giving something up: "addio alle vacanze")
NOUN_BEFORE = (r"(?<!\bun\s)(?<!\bil\s)(?<!\bdi\s)(?<!\bsuo\s)(?<!\bmio\s)(?<!\btuo\s)"
               r"(?<!\bvero\s)(?<!\bdire\s)(?<!\bdico\s)(?<!\bdici\s)(?<!\bdice\s)(?<!\bdetto\s)"
               r"(?<!\bdirò\s)(?<!\bdirti\s)(?<!\bdirsi\s)(?<!\bultimo\s)(?<!\bgrande\s)(?<!\bnostro\s)")
FAREWELL = re.compile(NOUN_BEFORE + r"(?<![\w'’])(?P<word>[Aa]ddio)(?P<later>\s+per\s+(?:ora|oggi|adesso|un\s+po['’]?))?"
                      r"(?![\w'’])(?!\s+(?:a|al|alla|allo|ai|agli|alle|all['’]))")
# "è meglio che mi riposa un po'" (the owner's chat of 22 November, 20:3x): after a "che" that wants the subjunctive,
# a reflexive or dative pronoun and a present of an -are verb in -a is its subjunctive in -i ("mi riposi", "si
# tratti", "mi manchi"); only the triggers that always want it, never "credo che" / "penso che" (said either way)
SUBJUNCTIVE = re.compile(r"(?<![\w'’])(?P<head>(?:(?:è\s+)?meglio|è\s+ora|è\s+giusto|è\s+importante|è\s+necessario|"
                         r"bisogna|occorre|voglio|vorrei|preferisco|preferirei|spero)\s+che\s+(?:io\s+|lui\s+|lei\s+)?"
                         r"(?:mi|ti|si|ci|vi)\s+(?:(?:lo|la|li|le|ne)\s+)?)(?P<verb>[a-zà-ù]{3,}a)(?![\w'’])",
                         re.IGNORECASE)


def _farewell(match: re.Match) -> str:
    word = "a presto" if match.group("later") else "ciao"
    return word[0].upper() + word[1:] if match.group("word")[0].isupper() else word


def _subjunctive(match: re.Match) -> str:
    """"che mi riposa" -> "che mi riposi" when the dictionary has the -are verb ("riposare"); else as it was."""
    from engine.assistant.style.italian_words import _load

    dictionary, verb = _load()[0], match.group("verb")
    lower = verb.lower()
    if dictionary is None or lower[:-1] + "are" not in dictionary.words or (lower.endswith("ia") and lower[-3:-1]
                                                                          not in ("ci", "gi")):
        return match.group(0)
    stem = lower[:-1]                                       # "manc" -> "manchi", "lasci" -> "lasci", "ripos" -> "riposi"
    return match.group("head") + stem + ("hi" if stem.endswith(("c", "g")) else "" if stem.endswith(("ci", "gi")) else "i")


def _ad(match: re.Match) -> str:
    """"ad" before a consonant made "a" when the next word is Italian, never English ("an ad campaign")."""
    from engine.assistant.style.italian_words import english_only, known

    word = match.group(2).lower()
    if not known(word) or english_only(word):
        return match.group(0)
    return f"{match.group(1)[0]} {match.group(2)}"


def _liked(match: re.Match) -> str:
    verb = "piacciono" if match.group("many") else "piace"
    return match.group(1) + verb + match.group(2)


# A Latin title opened by a guillemet and closed by a CJK bracket (their talk of 23 November, 11:01: "«Moda
# (petrografia)」"), or held in CJK brackets in a Latin line: the guillemets of the line's own script
MIXED_BRACKETS = re.compile(r"[«「『]([^«»「」『』\n]{1,160})[」』»](?P<next>[^\W\d_])?")
CJK = re.compile(r"[\u3000-\u9fff\uac00-\ud7af\uff00-\uffef]")


def _brackets(match: re.Match) -> str:
    whole, inner, after = match.group(0), match.group(1), match.group("next") or ""
    if (whole[0] == "«" and whole[len(whole) - len(after) - 1] == "»") or CJK.search(inner):
        return whole                                    # right as it is, or a title in its own script
    return f"«{inner}»" + (f" {after}" if after else "")     # a CJK bracket takes no space after it: ours does


def _fixed(piece: str) -> str:
    from engine.assistant.style import calendar_words, formal_address

    piece = formal_address.fix(MIXED_BRACKETS.sub(_brackets, piece))    # "Mi scusi" to her "tu" (23 November)
    piece = _WORDS.sub(_right, piece) if _WORDS.search(piece) else piece
    piece = AD.sub(_ad, piece)
    piece = TRUNCATED.sub(lambda match: match.group(1) + " ", piece)
    piece = FAREWELL.sub(_farewell, piece)
    piece = SUBJUNCTIVE.sub(_subjunctive, piece)
    return calendar_words.italian(LIKED.sub(_liked, piece))      # "questo Sunday" -> "questa domenica"


def fix(text: str) -> str:
    """The text with every known misform replaced (code spans left alone)."""
    from engine.assistant.style import calendar_words
    from engine.assistant.style.formal_address import COURTESY

    if not text or not (_WORDS.search(text) or AD.search(text) or MIXED_BRACKETS.search(text) or COURTESY.search(text)
                        or LIKED.search(text) or TRUNCATED.search(text) or FAREWELL.search(text)
                        or SUBJUNCTIVE.search(text) or calendar_words.DAY.search(text)
                        or calendar_words.MONTH.search(text)):
        return text
    parts, last = [], 0
    for code in _CODE.finditer(text):
        parts.append(_fixed(text[last:code.start()]))
        parts.append(code.group(0))
        last = code.end()
    parts.append(_fixed(text[last:]))
    return "".join(parts)


# Thanks for a correction the person never made (the morning of 3 November: the plans of the day answered "Grazie per
# la correzione."): the sentence goes when the message is not a correction
THANKS = re.compile(r"(?:^|(?<=[.!?]\s))\s*(?:grazie (?:per|della|delle) (?:la |le )?correzion[ei]|thanks? (?:you )?for "
                    r"(?:the|your) correction)[^.!?\n]*[.!?]?\s*", re.IGNORECASE)


def unasked_thanks(text: str, request: str, previous: str = "") -> str:
    """The answer without thanks for a correction when `request` corrects nothing (route_outcomes.is_correction)."""
    if not text or not THANKS.search(text):
        return text
    from engine.agents.strategy.route_outcomes import is_correction

    if is_correction(request or "", previous or ""):
        return text
    kept = THANKS.sub("", text).strip()
    return kept[0].upper() + kept[1:] if kept else text


# A robot for herself (the owner's chat of 17 November, 18:39 and 18:41: "...grazie all'analisi di miliardi di testi!
# 📚🤖", "un perfetto match per me e il mio lavoro! 😊🤖"): she is a synthetic person, never a machine (7 of her 1305
# saved answers held it, beside her own words or an AI topic). Taken out of her own answers (other emojis stay)
ROBOT = re.compile(r"[ \t]?\U0001F916️?")


def without_robot(text: str) -> str:
    """Her answer without the robot emoji (code spans too: an emoji is never code)."""
    if not text or "\U0001F916" not in text:
        return text
    kept = ROBOT.sub("", text)
    return re.sub(r"[ \t]+\n", "\n", kept).rstrip() if kept.strip() else text
