"""
Recognition of coding requests.

Decides when to turn on coding mode: dedicated prompt (CODING_MODE),
more precise sampling, more steps available, code tools.
One strong clue is enough: an open project, a code block or a traceback
in the message, source-file extensions, words typical of working on code.
"""

from __future__ import annotations

import re

# Multilingual user-input data: words users type in Italian and in English (keep both when editing).
# STRONG words are about programming in practice: one is enough.
STRONG_CODE_WORDS = re.compile(
    r"\b(refactor\w*|debug\w*|traceback|stack ?trace|pytest|unittest|unit test|syntax error|errore di sintassi|"
    r"programm(?:are|azione|ing|ato|ata|atore|atori)|coding|endpoint|repository|"
    # compiling software: the compiler, a build tool, "it does not compile", or compiling a code object (the verb
    # alone is AMBIGUOUS below: "compila una schedina / un modulo / a list" is filling in, live 2026-11-14)
    r"compilator[ei]|compilers?|gcc|g\+\+|clang|cmake|rustc|javac|msbuild|gradle|maven|cython|"
    r"(?:non|not|doesn'?t|won'?t|does\s+not|will\s+not|can'?t|cannot)\s+(?:si\s+)?compil\w*|"
    r"compil\w*\s+(?:(?:il|lo|la|i|gli|le|l'|the|my|this|questo|questa|tutto\s+il|il\s+mio|la\s+mia)\s*)?"
    r"(?:progett\w*|codice|sorgent\w*|programm\w*|project|code|sources?|binar\w*|kernel|build|eseguibil\w*|"
    r"executables?|librer\w*|librar\w*)|"
    r"javascript|typescript|c\+\+|golang|django|flask|fastapi|numpy|pandas|react|node\.?js|"
    r"eccezion\w+|exceptions?|dipendenz\w+|dependenc\w+|"
    r"(?:scriv\w*|crea|implementa\w*|correggi\w*|sistema|write|create|implement|fix|add)\s+(?:un[oa']?\s+|una\s+|the\s+|a\s+|an\s+|this\s+|questa?\s+|il\s+|la\s+|lo\s+)?"
    r"(?:funzion[ei]|function|metodo|method|classe|class|script|programma|program|test|modulo|module|api|query))\b",
    re.IGNORECASE,
)
# AMBIGUOUS words also have everyday meanings (code word, a school class, a test at school, python the snake,
# java the coffee, a bash = a party): two of them, or one together with a strong clue, are needed
CODE_WORDS = re.compile(
    r"\b(codice|code|programm\w*|script|scripts|funzion[ei]|function|functions|classe|classi|class|classes|"
    r"metodo|method|methods|variabil\w+|variables?|bug|bugs|implement\w*|test(?:s|are|a|ing)?|"
    r"repo|commit|branch|libreria|librar(?:y|ies)|api|modulo|modules?|package|packages|import\w*|"
    r"python|java|rust|bash|sql|html|css|json|yaml|regex|compil\w*|interpreter)\b",
    re.IGNORECASE,
)
SOURCE_FILE = re.compile(r"\b[\w./-]+\.(py|js|mjs|ts|tsx|jsx|java|c|cpp|h|hpp|rs|go|rb|php|cs|kt|swift|sh|sql|r|m|ipynb|toml|yaml|yml)\b",
                         re.IGNORECASE)
# Inline code that looks like code: `module.func`, `func()`, `snake_case_name`, `obj->x`, `a::b`
INLINE_CODE = re.compile(r"`[^`\n]*(?:\w\.\w|\w\(|\w_\w|->|::)[^`\n]*`")
TRACEBACK = re.compile(r"Traceback \(most recent call last\)|^[ \t]+File \".+\", line \d+|Error: |at .+:\d+:\d+", re.MULTILINE)
# Requests that mention "code" but are not programming (tax code, discount code...): Italian and English forms
FALSE_FRIENDS = re.compile(
    r"codice (fiscale|sconto|postale|promozional\w*|iban|cliente|segreto|di accesso|pin)|codice della strada|"
    r"parol[ae] in codice|codice d'abbigliamento|"
    r"(?:tax|fiscal|discount|postal|zip|promo(?:tional)?|iban|customer|highway|secret|access|dress|country|area|"
    r"pin|security|verification|confirmation|qr|bar) ?codes?|code ?words?|codename|"
    r"(?:driving|blood|pregnancy|covid|school|eye) tests?|test (?:di|del) (?:gravidanza|guida|sangue)|"
    # filling in paperwork, gathering a list (live 2026-10-24: "la documentazione da compilare e inviare
    # all'università", a message about moving house, became a code task with a JSON plan)
    r"compil\w*\s+(?:\w+'?\s*){0,3}?(?:modul[oi] (?:di|del|della|per)|form\b|documentazion\w*|document[oi]|"
    r"domand[ae]|questionari\w*|sched[ae]|dichiarazion\w*|certificat\w*|curriculum|cv\b|elench?\w*|list[ae]?\b|"
    r"lists\b|dossier|tabell\w*|registr[oi]|fattur\w*|pratic\w*|bibliograph\w*|bibliografi\w*)|"
    r"(?:modul[oi]|documentazion\w*|document[oi]|domand[ae]|questionari\w*|sched[ae]|dichiarazion\w*|pratic\w*|"
    r"forms?|scartoffie)\s+(?:\w+\s+){0,2}?(?:da|to)\s+(?:compil\w*|fill)",
    re.IGNORECASE)


# Requests to CREATE media (image, photo, drawing, video, music...): not coding even in a chat with a project open,
# unless the message also carries a code clue (e.g. "generate the PNG icons with a Python script")
MEDIA_NOUNS = (r"(?:immagin\w*|foto\w*|fotografi\w*|disegn\w*|illustrazion\w*|ritratt\w*|quadr[oi]|dipint\w*|"
               r"sfondo|wallpaper|logo|video|filmat\w*|animazion\w*|canzon\w*|music\w*|bran[oi]|melodi\w*|"
               r"images?|pictures?|photos?|photographs?|drawings?|illustrations?|portraits?|paintings?|"
               r"clips?|movies?|animations?|songs?|melod(?:y|ies)|tunes?)")
MEDIA_VERBS = (r"(?:genera\w*|crea\w*|cre[io]|fa(?:mmi|i|re)|disegna\w*|realizza\w*|produc\w*|produr\w*|dipingi\w*|"
               r"componi\w*|voglio|vorrei|mostrami|generate|create|make|draw|paint|render|compose|produce|"
               r"i want|i'd like|give me|show me)")
MEDIA_REQUEST = re.compile(rf"\b{MEDIA_VERBS}\b.{{0,60}}\b{MEDIA_NOUNS}\b|\b{MEDIA_NOUNS}\b.{{0,15}}\b(?:di|del|della|dello|con|of|with)\b",
                           re.IGNORECASE)


def has_code_clue(text: str) -> bool:
    """A concrete code signal in the message (code block, traceback, source file, inline code, strong code word)."""
    if "```" in text or TRACEBACK.search(text) or SOURCE_FILE.search(text) or INLINE_CODE.search(text):
        return True
    return bool(STRONG_CODE_WORDS.search(FALSE_FRIENDS.sub(" ", text)))


def is_media_request(text: str) -> bool:
    """The user asks to create an image / video / music, with no code clue in the message."""
    return bool(text) and bool(MEDIA_REQUEST.search(text)) and not has_code_clue(text)


def is_coding_request(text: str, project_open: bool = False) -> bool:
    if project_open:
        # An open project makes every request a coding one, except an explicit request to create media
        return not is_media_request(text or "")
    if not text:
        return False
    if "```" in text or TRACEBACK.search(text) or SOURCE_FILE.search(text) or INLINE_CODE.search(text):
        return True
    cleaned = FALSE_FRIENDS.sub(" ", text)
    if STRONG_CODE_WORDS.search(cleaned):
        return True
    # Ambiguous words: two different ones are needed ("the python class" yes, "secret code word" no)
    words = {"compil" if w.lower().startswith("compil") else w.lower() for w in CODE_WORDS.findall(cleaned)}  # one stem
    return len(words) >= 2
