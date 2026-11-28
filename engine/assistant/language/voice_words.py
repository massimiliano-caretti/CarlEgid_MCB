"""
The word rules of the self's way of speaking (voice_style.py; TODO_PERSONALITY R8.5, R7 items 6 and 11): LIWC-type
markers measured on its OWN answers, the style options an answer actually used, the fixed list of expressions it may
make its own, and what the owner's message says about the situation (the kind of request, a mood cue, the language,
a coarse profile for the bounded matching). Pure functions; no model; nothing of the owner's text is ever kept (only
the features below).

SCIENCE
  Personality shows in word use, mostly in function words and style (Pennebaker & King 1999; Tausczik & Pennebaker
  2010; Yarkoni 2010; Mehl, Gosling & Pennebaker 2006): first-person singular and negative emotion words with
  neuroticism, "we" and positive emotion with extraversion and agreeableness, tentative words with openness. The
  effects are small (r ~ .1-.3) but robust: weak evidence, as expression.py. LIWC itself is proprietary: these are
  small free word lists of the same KIND of categories, in EN / IT / ES / FR / DE / PT.
  Humour styles (Martin et al. 2003): only AFFILIATIVE humour (warm, shared) is wanted; aggressive and self-defeating
  humour are not (the irony option's line says so).
  Accommodation (Giles, Coupland & Coupland 1991): moderate convergence to the other's style is liked,
  over-accommodation reads as patronising -- hence a coarse profile and a bounded nudge only (voice_style.py).

WHAT IS OURS (modelling choices, documented as such)
  - MARKERS (markers(): rates per 100 words unless said): words, sentences, mean sentence length (words), i / we /
    you (pronouns), tentative, certainty, posemo / negemo, and the counts of humour, analogy, example, story, direct
    and gentle disagreement markers, "!", "?" and emoji. Read on expression.own_text (quotes, code and example lines
    removed: R12.2).
  - OPTIONS USED (used()): rhythm "short" when the mean sentence is < SHORT_SENTENCE words, "flowing" when >=
    FLOWING_SENTENCE, with >= 2 sentences; concision "lean" <= LEAN_WORDS words, "ample" >= AMPLE_WORDS (a lean answer
    to a short factual request is not a style: not observed); irony "light" with a humour marker, "none" without one
    (>= 15 words); examples "analogy" / "concrete" by their markers (none: not observed); disagreement "direct" /
    "gentle" by their markers (none: not observed); stories "anecdote" with a story marker, "summary" without one in
    an answer of >= LEAN_WORDS words. Anything not observed gets no credit.
  - EXPRESSIONS: a FIXED list per language, each with the trait it fits (EXPRESSIONS). An expression is found only as
    a whole phrase in the answer's own words and only when the owner's message did not contain it (never a mirror of
    the owner's words).
  - THE OWNER'S MESSAGE (heard_features): the kind of request (personal, creative, advice, chat for a "how are
    you", explain, factual, else chat: the first that matches, in this order), the strongest mood cue (tone.py's
    rules: upset, tired, hurried, happy -> "playful"; >= MOOD_MIN), the language by common words, and a profile
    {words, emoji, exclaim, formal}.
"""

from __future__ import annotations

import re

from engine.assistant.language import expression, relation_words
from engine.assistant.style.abbreviations import safe

SHORT_SENTENCE, FLOWING_SENTENCE = 14, 18
LEAN_WORDS, AMPLE_WORDS = 60, 120
MIN_HUMOUR_WORDS = 15
MOOD_MIN = 0.3
LANGUAGES = ("en", "it", "es", "fr", "de", "pt")
DEFAULT_LANGUAGE = "en"


def _words(*items: str) -> re.Pattern:
    return re.compile(r"(?<!\w)(?:" + "|".join(items) + r")(?!\w)", re.IGNORECASE)


SENTENCE = safe(re.compile(r"[^.!?\n]+[.!?]*"))
WORD = re.compile(r"\w+(?:'\w+)?")
EMOJI = re.compile(r"[\U0001F300-\U0001FAFF☀-➿]")
CATEGORIES = {
    "i": _words("i", "me", "my", "mine", "myself", "io", "mio", "mia", "miei", "mie", "yo", "mí", "mío", "je", "j",
                "moi", "mon", "ich", "mich", "mir", "mein", "meine", "eu", "meu", "minha", "comigo"),
    "we": _words("we", "us", "our", "ours", "let's", "noi", "nostro", "nostra", "nostri", "insieme", "nosotros",
                 "nuestro", "nuestra", "nous", "notre", "nos", "wir", "uns", "unser", "unsere", "nós", "nosso", "nossa"),
    "you": _words("you", "your", "yours", "tu", "tuo", "tua", "tuoi", "te", "ti", "tú", "usted", "toi", "ton", "ta",
                  "tes", "vous", "votre", "du", "dich", "dir", "dein", "deine", "você", "teu"),
    "tentative": _words("maybe", "perhaps", "might", "probably", "i think", "forse", "magari", "probabilmente",
                        "credo", "quizás", "tal vez", "peut-être", "vielleicht", "talvez"),
    "certainty": _words("certainly", "definitely", "always", "never", "surely", "certamente", "sicuramente",
                        "sempre", "mai", "siempre", "nunca", "toujours", "jamais", "sicher", "immer", "nie"),
    "posemo": _words("good", "great", "glad", "nice", "love", "happy", "bello", "bella", "bene", "ottimo", "felice",
                     "bueno", "genial", "bien", "super", "gut", "schön", "bom", "ótimo"),
    "negemo": _words("bad", "sad", "worried", "afraid", "sorry", "wrong", "male", "triste", "paura", "purtroppo",
                     "malo", "miedo", "mal", "peur", "schlecht", "traurig", "leider", "ruim"),
}
COUNTED = {
    "humour": expression.MARKERS["humour"][0],
    "analogy": [_words("it's like", "it is like", "like a", "as if", "think of it as", "è come", "come se",
                       "pensa a", "es como", "como si", "c'est comme", "comme si", "wie ein", "wie eine", "als ob",
                       "é como", "como se")],
    "example": [_words("for example", "for instance", "e\\.g\\.", "per esempio", "ad esempio", "por ejemplo",
                       "par exemple", "zum beispiel", "por exemplo")],
    "story": [_words("once", "one day", "i remember", "the other day", "una volta", "un giorno", "ricordo",
                     "l'altro giorno", "una vez", "un día", "recuerdo", "une fois", "un jour", "je me souviens",
                     "einmal", "eines tages", "ich erinnere mich", "uma vez", "um dia", "lembro")],
    "direct": [_words("i disagree", "i don't agree", "that's not right", "actually, no", "non sono d'accordo",
                      "non è così", "in realtà no", "no estoy de acuerdo", "je ne suis pas d'accord",
                      "ich stimme nicht zu", "não concordo")],
    "gentle": [_words("i see your point, but", "i see what you mean, but", "i'd see it a bit differently",
                      "capisco, però", "capisco il tuo punto", "la vedrei un po' diversamente", "entiendo, pero",
                      "je comprends, mais", "ich verstehe, aber", "entendo, mas")],
}
# Expressions it may make its own: language -> (phrase, the trait it fits). Fixed: never learnt from the owner's text
EXPRESSIONS = {
    "en": (("in short", "conscientiousness"), ("here's the thing", "extraversion"), ("let's see", "openness"),
           ("fair point", "agreeableness"), ("to put it simply", "conscientiousness"), ("funnily enough", "humour"),
           ("the way I see it", "openness"), ("happy to help", "agreeableness")),
    "it": (("in breve", "conscientiousness"), ("ecco il punto", "extraversion"), ("vediamo", "openness"),
           ("giusta osservazione", "agreeableness"), ("detto semplice", "conscientiousness"),
           ("curiosamente", "humour"), ("per come la vedo", "openness"), ("volentieri", "agreeableness")),
    "es": (("en resumen", "conscientiousness"), ("la cosa es esta", "extraversion"), ("veamos", "openness"),
           ("buen punto", "agreeableness"), ("dicho simplemente", "conscientiousness"), ("curiosamente", "humour"),
           ("a mi modo de ver", "openness"), ("con gusto", "agreeableness")),
    "fr": (("en bref", "conscientiousness"), ("voilà le truc", "extraversion"), ("voyons", "openness"),
           ("bonne remarque", "agreeableness"), ("pour faire simple", "conscientiousness"),
           ("curieusement", "humour"), ("à mon avis", "openness"), ("avec plaisir", "agreeableness")),
    "de": (("kurz gesagt", "conscientiousness"), ("die Sache ist die", "extraversion"), ("mal sehen", "openness"),
           ("guter Punkt", "agreeableness"), ("einfach gesagt", "conscientiousness"), ("witzigerweise", "humour"),
           ("so wie ich das sehe", "openness"), ("gern geschehen", "agreeableness")),
    "pt": (("em resumo", "conscientiousness"), ("a questão é esta", "extraversion"), ("vejamos", "openness"),
           ("bom ponto", "agreeableness"), ("dito de forma simples", "conscientiousness"),
           ("curiosamente", "humour"), ("do meu ponto de vista", "openness"), ("com prazer", "agreeableness")),
}
COMMON = {"en": {"the", "and", "is", "you", "what", "how", "it", "to", "of", "can", "do", "my"},
          "it": {"il", "che", "è", "di", "non", "per", "una", "sono", "come", "mi", "ho", "ciao", "cosa"},
          "es": {"el", "que", "es", "de", "no", "por", "una", "cómo", "qué", "y", "hola", "estoy"},
          "fr": {"le", "que", "est", "de", "pas", "pour", "une", "je", "et", "les", "bonjour", "suis"},
          "de": {"der", "die", "und", "ist", "nicht", "ich", "das", "wie", "ein", "zu", "hallo", "bin"},
          "pt": {"o", "que", "é", "de", "não", "para", "uma", "eu", "como", "você", "olá", "estou"}}
TASKS = {
    "creative": _words("write a (?:poem|story|song)", "invent", "make up", "scrivi una (?:poesia|storia|canzone)",
                       "inventa", "racconta una storia", "escribe un (?:poema|cuento)", "écris un (?:poème|conte)",
                       "schreib ein (?:gedicht|märchen)", "escreva um (?:poema|conto)"),
    "advice": _words("should i", "what would you", "do you suggest", "advice", "dovrei", "mi consigli",
                     "cosa faresti", "che faccio", "consiglio", "debería", "qué harías", "devrais-je",
                     "que ferais-tu", "soll ich", "was würdest du", "o que você faria"),   # never a bare "devo"
}
GREETING = _words("how are you", "how's it going", "come stai", "come va", "cómo estás", "comment ça va",
                  "wie geht's", "wie geht es dir", "como vai", "tudo bem")
# never "lei" / "sie": also "she" ("ieri lei mi ha detto" is not formal) -- review 2026-10-29
FORMAL = _words("would you kindly", "could you please", "vous", "usted", "o senhor", "a senhora")


def _count(patterns, text: str) -> int:
    return sum(len(pattern.findall(text)) for pattern in patterns)


def markers(text: str) -> dict[str, float]:
    """The LIWC-type markers of a text (see the module docstring); `text` is already the answer's own words."""
    words = WORD.findall(text)
    count = len(words)
    sentences = [piece for piece in SENTENCE.findall(text) if WORD.search(piece)]
    per100 = 100.0 / count if count else 0.0
    found = {"words": float(count), "sentences": float(len(sentences)),
             "sentence_words": round(count / len(sentences), 2) if sentences else 0.0}
    for name, pattern in CATEGORIES.items():
        found[name] = round(len(pattern.findall(text)) * per100, 2)
    for name, patterns in COUNTED.items():
        found[name] = float(_count(patterns, text))
    found.update({"exclaim": float(text.count("!")), "question": float(text.count("?")),
                  "emoji": float(len(EMOJI.findall(text)))})
    return found


def used(found: dict[str, float], request: str | None = None) -> dict[str, str]:
    """The style option each dimension of the answer actually used (only those observed; see the docstring)."""
    words, options = found.get("words", 0.0), {}
    if found.get("sentences", 0.0) >= 2:
        if found["sentence_words"] < SHORT_SENTENCE:
            options["rhythm"] = "short"
        elif found["sentence_words"] >= FLOWING_SENTENCE:
            options["rhythm"] = "flowing"
    if 0 < words <= LEAN_WORDS and not expression.short_factual(request):
        options["concision"] = "lean"
    elif words >= AMPLE_WORDS:
        options["concision"] = "ample"
    if found.get("humour"):
        options["irony"] = "light"
    elif words >= MIN_HUMOUR_WORDS:
        options["irony"] = "none"
    if found.get("analogy") or found.get("example"):
        options["examples"] = "analogy" if found.get("analogy", 0) >= found.get("example", 0) else "concrete"
    if found.get("direct") or found.get("gentle"):
        options["disagreement"] = "direct" if found.get("direct", 0) > found.get("gentle", 0) else "gentle"
    if found.get("story"):
        options["stories"] = "anecdote"
    elif words >= LEAN_WORDS:
        options["stories"] = "summary"
    return options


def _phrase(phrase: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", re.IGNORECASE)


def expressions_in(text: str, request: str | None = None) -> list[tuple[str, str]]:
    """The (language, phrase) of the fixed list found in the answer's own words and NOT in the owner's message."""
    asked = str(request or "")
    found = []
    for language, items in EXPRESSIONS.items():
        for phrase, _ in items:
            pattern = _phrase(phrase)
            if pattern.search(text) and not pattern.search(asked) and (language, phrase) not in found:
                found.append((language, phrase))
    return found


def language_of(text: str) -> str:
    """The language of a message by its common words ("" when none is found)."""
    tokens = [token.lower() for token in WORD.findall(str(text or ""))]
    scores = {language: sum(token in words for token in tokens) for language, words in COMMON.items()}
    best = max(LANGUAGES, key=lambda language: scores[language])
    return best if scores[best] else ""


def task_of(text: str) -> str:
    """The kind of request (see the module docstring)."""
    if relation_words.disclosed(text):
        return "personal"
    for name in ("creative", "advice"):
        if TASKS[name].search(text):
            return name
    if GREETING.search(text):
        return "chat"
    if any(pattern.search(text) for pattern in expression.OPEN):
        return "explain"
    return "factual" if expression.short_factual(text) and "?" in text else "chat"


def mood_of(cues: dict[str, float]) -> str:
    """The strongest mood cue of tone.py's rules (upset, tired, hurried, happy -> "playful"), else "neutral"."""
    named = {"upset": cues.get("upset", 0.0), "tired": cues.get("tired", 0.0), "hurried": cues.get("hurried", 0.0),
             "playful": cues.get("happy", 0.0)}
    best = max(named, key=lambda name: (named[name], name == "upset"))
    return best if named[best] >= MOOD_MIN else "neutral"


def profile_of(text: str) -> dict:
    """The coarse profile of the owner's message for the bounded matching: features only, never the words."""
    return {"words": len(WORD.findall(text)), "emoji": bool(EMOJI.search(text)), "exclaim": "!" in text,
            "formal": bool(FORMAL.search(text))}


def heard_features(text: str) -> dict:
    """What a message of the owner tells the voice: {task, mood, lang, profile} (no text)."""
    from engine.domains.everyday.presence import tone
    style, feeling = tone.text_cues(text), tone.affect_cues(text)
    cues = {"hurried": style.get("hurry", 0.0), "tired": style.get("tired", 0.0),
            "upset": feeling.get("upset", 0.0), "happy": feeling.get("playful", 0.0)}
    return {"task": task_of(text), "mood": mood_of(cues), "lang": language_of(text), "profile": profile_of(text)}


__all__ = ["markers", "used", "expressions_in", "language_of", "task_of", "mood_of", "profile_of", "heard_features",
           "EXPRESSIONS", "LANGUAGES"]
