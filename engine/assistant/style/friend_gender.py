"""
The listener a line speaks TO, and the two of them, in their own grammatical gender (talk lines of 20 November
2026, qwen3.5:9b: a feminine speaker asked a feminine listener if she wanted "restare sveglio" together, and
called her "come amico"). gender_agreement.between_women made "tu" and "noi" feminine only when both speakers are
women, from a short list of frames; a man spoken to by a woman, or two speakers of whom one is a man, got nothing, and an infinitive whose
subject is "tu" ("hai voglia di restare", "te la senti di restare") was no frame at all.

  to_friend(text, own, friend, names)
      `own` the speaker's gender, `friend` the addressed friend's (person.json: "feminine" / "masculine" / "neutral"):
        "tu"    agrees with the friend: gender_agreement.YOU_FRAMES and YOU_INFINITIVES made feminine for a woman,
                masculine for a man (own_gender's inverse list); "te stessa" / "te stesso"; "ti ... come amico" and
                "caro <name>" called follow the friend
        "noi"   feminine only when both are women (between_women), masculine plural when either is a man
                ("siamo stanche" -> "stanchi", "entrambe" -> "entrambi"); a neutral speaker or friend leaves "noi"
      A neutral friend leaves the line as it is. Quotes and code never change (gender_agreement._protected).

22 November 2026: "Bravo! Hai indovinato" to a woman (a talk line, 13:50) and "Dormi tranquilla" to the owner,
a man (his chat, 21:39): a word praising or calling the one spoken to (VOCATIVE: "Bravo!", "Brava,", "..., caro.") and
the state an imperative wishes them ("dormi tranquillo", "riposati sereno", "stai calmo": YOU_IMPERATIVES) agree
with them too. The same call serves the owner's chat: `friend` is then the account's gender (users.gender).
"""

from __future__ import annotations

import re
from functools import lru_cache

from engine.assistant.style import gender_agreement as agreement, noun_phrases

# "tu" as the subject of an infinitive (a wish or a capacity of the friend followed by a verb of state and an
# adjective): the state after it is the friend's
_YOU_WANT = ("hai voglia di", "te la senti di", "ti va di", "vuoi", "puoi", "riesci a", "preferisci", "potresti",
             "dovresti", "devi", "provi a", "cerchi di", "ti senti di")
YOU_INFINITIVES = tuple(f"{want} {verb}" for want in _YOU_WANT for verb in ("restare", "rimanere", "stare"))
# a state wished to the one spoken to: "dormi tranquilla", "riposati sereno", "stai calmo"
YOU_IMPERATIVES = ("dormi", "riposa", "riposati", "rilassati", "stai", "sta'", "resta", "rimani", "sii", "torna")
YOU_FRAMES = agreement.YOU_FRAMES + YOU_INFINITIVES + YOU_IMPERATIVES
# praising or calling the one spoken to, alone between the marks of a sentence: "Bravo!", "Brava, hai ragione",
# "Grazie, caro." -- never "è bravo", "un caro amico" (a word before it in its clause)
VOCATIVE = re.compile(r"(?:(?<=^)|(?<=[.!?:;]\s)|(?<=[.!?:;]\s\s)|(?<=\n)|(?<=,\s))(?P<word>[Bb]rav(?:issim)?[oa]|"
                      r"[Cc]ar(?:issim)?[oa])(?=\s*(?:[!.,;?]|$))")
VOCATIVE_WORDS = {"feminine": {"bravo": "brava", "bravissimo": "bravissima", "caro": "cara", "carissimo": "carissima"}}
VOCATIVE_WORDS["masculine"] = {feminine: masculine for masculine, feminine in VOCATIVE_WORDS["feminine"].items()}
# the friend named by what she or he is to the speaker: "ti chiamo come amico", "ti considero un'amica"
AS_FRIEND = re.compile(r"(?<!\w)(?P<head>(?:ti|te)\s+(?:\w+\s+){1,3}?(?:come|un|una|un['’])\s*)"
                       r"(?P<word>amico|amica|compagno|compagna)(?!\w)", re.IGNORECASE)
AS_WORDS = {"feminine": {"amico": "amica", "compagno": "compagna"}, "masculine": {"amica": "amico", "compagna": "compagno"}}
WE_NOT_PARTICIPLES = {word[:-1] + "e" for word in agreement.NOT_PARTICIPLES} | {"giornate", "serate", "nottate",
                                                                               "passeggiate", "risate", "date", "vite"}
FEMININE_PLURAL_PARTICIPLE = re.compile(r"^[a-zà-ù]{2,}(?:at|ut|it)e$")
# the friend called ("caro amico" -> "cara amica") follows the friend, never "noi"; both are noun phrases
# (noun_phrases.py: only where they name them, the article agreeing)
CALLED_FRIEND = agreement.CALLED_PHRASES
WE_ONLY = agreement.WE_SELF
YOU_ONLY = {masculine: feminine for masculine, feminine in agreement.YOU_PRONOUNS.items() if masculine.startswith(("te", "tu"))}


@lru_cache(maxsize=1)
def _masculine_tables() -> tuple[dict, dict, dict, dict, dict]:
    """feminine -> masculine: the singular list, the plural list, "tu"'s and "noi"'s pronouns, the names called."""
    from engine.assistant.style.own_gender import table

    plural = {feminine: masculine for masculine, feminine in agreement.plural_pairs().items()}
    you = {feminine: masculine for masculine, feminine in YOU_ONLY.items()}
    we = {feminine: masculine for masculine, feminine in WE_ONLY.items()}
    called = {feminine: masculine for masculine, feminine in agreement.CALLED.items()}
    return table(), plural, you, we, called


def _inverse(table: dict) -> dict:
    return {feminine: masculine for masculine, feminine in table.items()}


def _called(text: str, names: tuple, words: dict) -> str:
    """"cara <name>" -> "caro <name>" (or back) for the names given."""
    named = [name for name in names if name]
    if not named:
        return text
    called = re.compile(rf"(?<!\w)({agreement._alternatives(words)})(\s+(?:{agreement._alternatives(named)})(?!\w))",
                        re.IGNORECASE)
    return called.sub(lambda m: agreement._cased(m.group(1), words[" ".join(m.group(1).lower().split())]) + m.group(2),
                      text)


def _as_friend(text: str, friend: str) -> str:
    words, spans = AS_WORDS[friend], agreement._protected(text)

    def agreed(match: re.Match) -> str:
        word = match.group("word")
        if word.lower() not in words or any(a <= match.start() < b for a, b in spans):
            return match.group(0)
        return match.group("head") + agreement._cased(word, words[word.lower()])

    return AS_FRIEND.sub(agreed, text)


def _you_feminine(text: str, names: tuple) -> str:
    text = noun_phrases.called(_called(text, names, agreement.CALLED), CALLED_FRIEND, "feminine")
    return agreement._agree(text, YOU_FRAMES, YOU_ONLY, agreement.pairs(), agreement.PARTICIPLE, "a",
                            agreement.NOT_PARTICIPLES, agreement.DIRECT)


def _you_masculine(text: str, names: tuple) -> str:
    from engine.assistant.style.own_gender import FEMININE_PARTICIPLE, NOT_PARTICIPLES

    singular, _, you, _, called = _masculine_tables()
    direct = tuple(word[:-1] + "a" for word in agreement.DIRECT)
    text = noun_phrases.called(_called(text, names, called), _inverse(CALLED_FRIEND), "masculine")
    return agreement._agree(text, YOU_FRAMES, you, singular, FEMININE_PARTICIPLE, "o", NOT_PARTICIPLES, direct)


def _we_masculine(text: str) -> str:
    _, plural, _, we, _ = _masculine_tables()
    direct = tuple(word[:-1] + "e" for word in agreement.DIRECT_PLURAL)
    text = noun_phrases.ours(text, _inverse(agreement.OUR_PHRASES), "masculine", _inverse(agreement.OUR_AMONG))
    return agreement._agree(text, agreement.WE_FRAMES, we, plural, FEMININE_PLURAL_PARTICIPLE, "i",
                            WE_NOT_PARTICIPLES, direct)


def _vocatives(text: str, friend: str) -> str:
    """"Bravo!" -> "Brava!" to a woman, "Cara," -> "Caro," to a man (VOCATIVE; quotes and code left alone)."""
    words, spans = VOCATIVE_WORDS[friend], agreement._protected(text)

    def agreed(match: re.Match) -> str:
        word = match.group("word")
        if word.lower() not in words or any(a <= match.start() < b for a, b in spans):
            return word
        return agreement._cased(word, words[word.lower()])

    return VOCATIVE.sub(agreed, text)


def to_friend(text: str, own: str, friend: str, names: tuple = ()) -> str:
    """The line with "tu" agreeing with the friend spoken to and "noi" with both (see the module docstring)."""
    if not text or friend not in ("feminine", "masculine"):
        return text
    if friend == "feminine" and own == "feminine":
        text = agreement.between_women(text, names)          # "tu" and "noi" feminine, the names called
        text = agreement._agree(text, YOU_INFINITIVES + YOU_IMPERATIVES, {}, agreement.pairs(), agreement.PARTICIPLE,
                                "a", agreement.NOT_PARTICIPLES, agreement.DIRECT)
    elif friend == "feminine":
        text = _you_feminine(text, names)
    else:
        text = _you_masculine(text, names)
    if friend == "masculine" or own == "masculine":
        text = _we_masculine(text)                           # one of them a man: "noi" masculine plural
    return _vocatives(_as_friend(text, friend), friend)


__all__ = ["VOCATIVE", "YOU_FRAMES", "YOU_IMPERATIVES", "YOU_INFINITIVES", "to_friend"]
