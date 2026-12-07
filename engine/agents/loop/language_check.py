"""
A final answer in another language than the person's message (agent.answer_language_check, part of the final
rewrites: final_rewrites.py).

Live 2026-10-25 00:08 (chat 00000000, lfm2.5:8b): to an Italian request the answer after show_to_user was "The
self-portrait of CarlEgid has been shown to you in the panel on the right." A small model drifts to English after a
tool result written in English; the person reads it as CarlEgid not speaking their language.

note(loop, text) -> the step note, or "" when:
  - the turn is not a conversation turn at the window (delivery_check.applies: never coding, plan, delegated,
    network-user turns), or the check is off;
  - the answer is too short to tell (MIN_WORDS words), or no language stands out in it (OWN_WORDS: function words
    of ONE language only, CLEAR of them and twice any other's); a request too short to tell ("rigenera") or where
    no language stands out ("quella sei tu") counts as the interface language; a request that is a system message
    ("[Callback ...]", "[Camera] ...") is never judged;
  - the answer's language is the request's, or the answer has at least half as many of the request language's own
    words (a quotation, a title or a term in English inside an Italian answer is fine);
  - the request asks for a translation, or names the answer's language ("una mail in inglese": NAMED_LANGUAGE).
The request's language is read outside the passages it quotes when four words or more are left.
One note per turn (final_rewrites); the answer it replaces is never saved.
"""

from __future__ import annotations

import re
from typing import Any

MIN_WORDS = 4
WORD = re.compile(r"[\wÀ-ÿ']+")
NAMES = {"en": "English", "it": "Italian", "es": "Spanish", "fr": "French", "de": "German", "pt": "Portuguese"}
# Multilingual model-input data: function words that belong to ONE of these languages only (no "la", "le", "de",
# "no", "con", "una", "es", "a", "e": shared words made "Le ore sono le 21:27" French and "no hai fatto" Spanish)
OWN_WORDS = {
    "en": {"the", "and", "is", "you", "your", "have", "has", "been", "with", "this", "that", "are", "was", "for", "my",
           "can", "will", "not", "what", "how", "here", "there", "it's", "i'm", "of", "to", "be", "now", "shown"},
    "it": {"il", "lo", "gli", "che", "è", "di", "del", "della", "per", "sono", "come", "mi", "ho", "hai", "ciao",
           "cosa", "non", "questo", "questa", "anche", "ma", "più", "molto", "sei", "ti", "ci", "perché", "ora", "dove",
           "quando", "tu", "io", "mio", "tuo", "ecco", "fammi", "dimmi", "grazie", "nel", "alla", "delle", "sto"},
    "es": {"el", "los", "las", "está", "estoy", "por", "cómo", "qué", "y", "hola", "pero", "muy", "tengo", "tiene",
           "esto", "ya", "para", "usted", "gracias", "puedes", "hoy"},
    "fr": {"les", "est", "des", "pas", "pour", "je", "et", "bonjour", "suis", "vous", "nous", "avec", "dans", "cette",
           "qui", "mais", "très", "être", "avoir", "merci", "c'est", "j'ai",
           # a short question (F009 corpus 2026-12-01: "Quel temps fera-t-il demain à Londres ? Réponds en deux
           # phrases." had only the "il" of "fera-t-il", Italian, and its French answer was taken for a wrong one)
           "quel", "quelle", "quels", "quelles", "où", "pourquoi", "combien", "demain", "aujourd'hui", "réponds", "moi"},
    "de": {"der", "die", "das", "und", "ist", "nicht", "ich", "du", "ein", "eine", "mit", "für", "auf", "wie", "was",
           "auch", "sie", "zu", "danke", "bitte"},
    "pt": {"os", "não", "você", "estou", "muito", "obrigado", "obrigada", "também", "isso", "está", "olá", "tudo"},
}
CLEAR = 3                        # an answer's language needs this many of its own words, twice the person's
INTERJECTION = "[Message sent while you were working]"     # the person's words follow it
# What may be in another language inside a right answer: fenced blocks, quote lines, quoted passages, a poem's short
# lines (her English poem asked "in the original" in an Italian chat)
QUOTED = re.compile(r"```.*?(?:```|$)|~~~.*?(?:~~~|$)|^\s*>.*$|\"[^\"\n]{0,400}\"|“[^”\n]{0,400}”|«[^»\n]{0,400}»",
                    re.DOTALL | re.MULTILINE)
VERSE_LINE = 60
# Multilingual user-input data: a language the person names for the answer ("in inglese", "auf Englisch"): an answer
# in it is what was asked, and so is any language of a translation the person asks for
NAMED = {
    "en": r"inglese|english|anglais|englisch|ingl[ée]s|ingl[êe]s",
    "it": r"italiano|italian|italien|italienisch",
    "fr": r"francese|french|fran[çc]ais|franz[öo]sisch|franc[ée]s|franc[êe]s",
    "de": r"tedesco|german|allemand|deutsch|alem[áa]n|alem[ãa]o",
    "es": r"spagnolo|spanish|espagnol|spanisch|espa[ñn]ol|espanhol",
    "pt": r"portoghese|portuguese|portugais|portugiesisch|portugu[ée]s|portugu[êe]s",
}
NAMED_LANGUAGE = {code: re.compile(rf"(?<!\w)(?:in|en|em|auf|into|to|ins)\s+(?:{names})(?!\w)", re.IGNORECASE)
                  for code, names in NAMED.items()}
TRANSLATION = re.compile(r"(?<!\w)(?:tradu\w*|translat\w*|[üu]bersetz\w*)(?!\w)", re.IGNORECASE)
NOTE = ("[System note] The person wrote in {asked}; your answer is in {answered}. Write the same answer again, "
        "entirely in {asked} (names, titles and quotations may stay as they are).")
# in the person's own language, asking the question again (measured 2026-11-05 on lfm2.5:8b, 5 runs each, the
# English answer of the live chat in its history: the English NOTE 4/5 Italian, the same note in Italian 5/5 but
# copied as the answer itself, this one 5/5 Italian and natural); "the same answer" made the model copy its own
NOTE_AGAIN = {
    "it": "[Nota di sistema] Rispondi di nuovo alla domanda della persona, in italiano: \"{request}\"",
    "es": "[Nota del sistema] Responde de nuevo a la pregunta de la persona, en español: \"{request}\"",
    "fr": "[Note du système] Réponds de nouveau à la question de la personne, en français : « {request} »",
    "de": "[Systemhinweis] Beantworte die Frage der Person noch einmal, auf Deutsch: „{request}“",
    "pt": "[Nota do sistema] Responde de novo à pergunta da pessoa, em português: \"{request}\"",
}
REQUEST_CHARS = 300
# the last resort once the reminders are spent and the answer is still in another language (live 2026-11-05 15:04:
# two reminders, the English answer delivered): the answer translated by a call of its own, with no chat history
# (measured on lfm2.5:8b: 8 of 10 faithful, 2 empty; a second try and a language check cover those)
TRANSLATE = ("You are a translator. Translate the text you receive into {language}, faithfully, keeping its person "
             "(I stays I, you stays you), its names and its Markdown. Write only the translation.")
TRANSLATE_TRIES = 2


async def translated(loop: Any, text: str) -> str:
    """The answer in the person's language ("" when it is in it already, or no try gives a clean translation)."""
    import re as _re

    request = str(getattr(loop, "echo_request", "") or "")
    interface = str(getattr(getattr(loop, "_ctx", None), "language", "") or "").lower()[:2]
    found = wrong_language(request, text, interface)
    if found is None:
        return ""
    system = TRANSLATE.format(language=NAMES.get(found[0], found[0]))
    for attempt in range(TRANSLATE_TRIES):
        try:
            reply = await loop._services.ollama.chat(
                loop._config.model.name, [{"role": "system", "content": system}, {"role": "user", "content": text}],
                think=False, options={"temperature": 0.2, "seed": attempt, "num_predict": max(400, len(text))})
        except Exception:                                # a help: the answer stays as it is
            return ""
        out = _re.sub(r"<think>.*?</think>", "", str((reply or {}).get("content") or ""), flags=_re.DOTALL).strip()
        if out and "<think>" not in out and wrong_language(request, out, interface) is None:
            return out
    return ""


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "answer_language_check", False))


def _scores(text: str) -> dict[str, int]:
    tokens = [token.lower() for token in WORD.findall(text or "")]
    return {language: sum(token in words for token in tokens) for language, words in OWN_WORDS.items()}


def _own_words(answer: str) -> str:
    """The answer without what may rightly be in another language (QUOTED, and runs of two or more short lines)."""
    lines = QUOTED.sub(" ", answer or "").split("\n")
    short = [0 < len(line.strip()) <= VERSE_LINE for line in lines]
    kept = [line for i, line in enumerate(lines)
            if not (short[i] and ((i and short[i - 1]) or (i + 1 < len(lines) and short[i + 1])))]
    return "\n".join(kept)


def _clear(scores: dict[str, int], least: int) -> str:
    """The language with at least `least` own words and twice any other's ("" when none stands out)."""
    best = max(scores, key=scores.get)
    second = max((v for k, v in scores.items() if k != best), default=0)
    return best if scores[best] >= least and scores[best] >= 2 * second else ""


def wrong_language(request: str, answer: str, interface: str = "") -> tuple[str, str] | None:
    """(asked, answered) language codes when the answer is in another language than the request (the interface
    language when the request is too short or has no common word: "rigenera", "quella sei tu"); else None."""
    request = (request or "").strip()
    if request.startswith(INTERJECTION):
        request = request[len(INTERJECTION):].strip()
    if len(WORD.findall(answer or "")) < MIN_WORDS or request.startswith("["):
        return None                                   # a callback / camera frame: no words of the person's
    # the person's own words, without a passage they quote (F009 corpus 2026-12-01: "Riassumi in italiano questo
    # testo: "The Rialto Bridge is..."" counted as English, so an English summary passed), when enough are left
    own = QUOTED.sub(" ", request)
    if len(WORD.findall(own)) >= MIN_WORDS:
        request = own
    if TRANSLATION.search(request):
        return None                                   # a translation asked: its language is the person's choice
    said = _scores(request)
    # one own word and none of another language is enough: "quali sono i tuoi hobby ?" (live 2026-10-27, seq 10409)
    told = _clear(said, 1) if len(WORD.findall(request)) >= MIN_WORDS else ""
    if not told and len(WORD.findall(request)) >= MIN_WORDS and any(said.values()):
        return None                                   # a long request whose language does not stand out
    asked = told or (interface if interface in NAMES else "")
    scores = _scores(_own_words(answer))
    answered = _clear(scores, CLEAR)
    if not asked or not answered or asked == answered or 2 * scores.get(asked, 0) > scores[answered]:
        return None
    if answered in NAMED_LANGUAGE and NAMED_LANGUAGE[answered].search(request):
        return None                                   # "scrivimi una mail in inglese": the language asked for
    return asked, answered


def spoken(text: str, interface: str = "") -> str:
    """The language of the person's message, the interface language when it is too short to tell."""
    words = len(WORD.findall(text or ""))
    told = _clear(_scores(text), 2) if words >= MIN_WORDS and not (text or "").startswith("[") else ""
    return told or str(interface or "").lower()[:2]


def _asked(loop: Any) -> bool:
    """A question about the work in a coding chat (work_question.py): answered as a conversation, so checked too."""
    context = getattr(loop, "_ctx", None)
    return bool(getattr(loop, "work_question", False) and getattr(getattr(loop, "_config", None), "stream_to_user", False)
                and context is not None and not getattr(context, "restricted", False)
                and not getattr(context, "delegation_depth", 0))


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies

    if not enabled(getattr(getattr(loop, "_services", None), "settings", None)) or not (applies(loop) or _asked(loop)):
        return ""
    found = wrong_language(str(getattr(loop, "echo_request", "") or ""), text,
                           str(getattr(getattr(loop, "_ctx", None), "language", "") or "").lower()[:2])
    if found is None:
        return ""
    asked, answered = found
    request = " ".join(str(getattr(loop, "echo_request", "") or "").split())[:REQUEST_CHARS]
    if asked in NOTE_AGAIN and request:
        return NOTE_AGAIN[asked].format(request=request)
    return NOTE.format(asked=NAMES.get(asked, asked), answered=NAMES.get(answered, answered))


__all__ = ["MIN_WORDS", "NOTE", "NOTE_AGAIN", "TRANSLATE", "enabled", "translated", "note", "spoken", "wrong_language"]
