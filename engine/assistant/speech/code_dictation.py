"""
Dictation for coding: spoken punctuation and the code-symbol dictionary applied to a transcription (pure text).

    fix_dictation(text, vocabulary, language, code=True)

  1. spoken punctuation (code chats only): "open paren", "underscore", "apri parentesi", "trattino basso"... become
     the symbol, in the 8 interface languages. Unambiguous phrases always convert; a phrase that is also an everyday
     word ("dot", "punto", "comma", "virgola", "minus", "più"...) converts only between two symbol-looking words
     (the vocabulary's identifiers count), after a code word ("self punto name" -> "self.name") or before a file extension ("main dot py" -> "main.py"), so prose keeps it;
  2. the symbol dictionary: a word that LOOKS like a symbol (snake_case, camelCase, a dotted name, letters with
     digits, `backticks`) is fuzzy-matched to the project's identifiers and the user's custom words (difflib ratio >=
     SYMBOL_THRESHOLD), also joined with up to MAX_JOIN - 1 plain words around it ("speech to text.py" ->
     "speech_to_text.py"); plain prose words are never touched by project identifiers;
  3. the user's custom words (speech.custom_words) also fix plain words of at least CUSTOM_MIN_LENGTH letters with a
     stricter threshold (they are the user's own names: "olama" -> "Ollama").

Nothing to fix (no vocabulary, not a code chat) = the transcription unchanged, byte for byte.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field

SYMBOL_THRESHOLD = 0.84
CUSTOM_THRESHOLD = 0.86
CUSTOM_MIN_LENGTH = 4
MIN_FUZZY_LENGTH = 4                       # shorter normalised forms only match exactly
MAX_JOIN = 4                               # words joined into one symbol at most
JOIN_THRESHOLD = 0.92                      # a join of several words must be (almost) the identifier itself
UNSPACED = ("zh", "ja")

# --------------------------------------------------------------------------- #
# Spoken punctuation per interface language
# --------------------------------------------------------------------------- #

# Phrases that are never everyday words: converted wherever they are said (in a code chat)
STRONG = {
    "en": {"open paren": "(", "close paren": ")", "open parenthesis": "(", "close parenthesis": ")",
           "left paren": "(", "right paren": ")", "open bracket": "[", "close bracket": "]", "open brace": "{",
           "close brace": "}", "open curly": "{", "close curly": "}", "underscore": "_", "double underscore": "__",
           "semicolon": ";", "double equals": "==", "not equals": "!=", "backtick": "`", "backslash": "\\",
           "new line": "\n", "newline": "\n", "at sign": "@", "hash sign": "#", "asterisk": "*",
           "ampersand": "&", "greater than": ">", "less than": "<", "single quote": "'", "double quote": '"'},
    "it": {"apri parentesi": "(", "chiudi parentesi": ")", "parentesi aperta": "(", "parentesi chiusa": ")",
           "apri quadra": "[", "chiudi quadra": "]", "apri parentesi quadra": "[", "chiudi parentesi quadra": "]",
           "apri graffa": "{", "chiudi graffa": "}", "apri parentesi graffa": "{", "chiudi parentesi graffa": "}",
           "trattino basso": "_", "underscore": "_", "punto e virgola": ";", "doppio uguale": "==",
           "diverso da": "!=", "a capo": "\n", "nuova riga": "\n", "chiocciola": "@", "cancelletto": "#",
           "asterisco": "*", "barra rovesciata": "\\", "backslash": "\\", "apice": "'", "virgolette": '"',
           "parentesi": "("},
    "fr": {"ouvrir la parenthese": "(", "fermer la parenthese": ")", "parenthese ouvrante": "(",
           "parenthese fermante": ")", "crochet ouvrant": "[", "crochet fermant": "]", "accolade ouvrante": "{",
           "accolade fermante": "}", "tiret bas": "_", "underscore": "_", "point virgule": ";", "double egal": "==",
           "a la ligne": "\n", "arobase": "@", "diese": "#", "asterisque": "*", "antislash": "\\",
           "guillemets": '"', "apostrophe": "'"},
    "es": {"abrir parentesis": "(", "cerrar parentesis": ")", "abre parentesis": "(", "cierra parentesis": ")",
           "abrir corchete": "[", "cerrar corchete": "]", "abrir llave": "{", "cerrar llave": "}",
           "guion bajo": "_", "punto y coma": ";", "doble igual": "==", "nueva linea": "\n", "arroba": "@",
           "almohadilla": "#", "asterisco": "*", "barra invertida": "\\", "comillas": '"', "comilla simple": "'"},
    "de": {"klammer auf": "(", "klammer zu": ")", "eckige klammer auf": "[", "eckige klammer zu": "]",
           "geschweifte klammer auf": "{", "geschweifte klammer zu": "}", "unterstrich": "_", "semikolon": ";",
           "doppelgleich": "==", "neue zeile": "\n", "klammeraffe": "@", "raute": "#", "sternchen": "*",
           "backslash": "\\", "anfuhrungszeichen": '"', "hochkomma": "'"},
    "pt": {"abre parenteses": "(", "fecha parenteses": ")", "abrir parenteses": "(", "fechar parenteses": ")",
           "abre colchetes": "[", "fecha colchetes": "]", "abre chaves": "{", "fecha chaves": "}",
           "sublinhado": "_", "underline": "_", "ponto e virgula": ";", "igual igual": "==", "nova linha": "\n",
           "arroba": "@", "cerquilha": "#", "asterisco": "*", "barra invertida": "\\", "aspas": '"'},
    "ru": {"открыть скобку": "(", "закрыть скобку": ")", "открывающая скобка": "(", "закрывающая скобка": ")",
           "квадратная скобка": "[", "фигурная скобка": "{", "подчеркивание": "_", "нижнее подчеркивание": "_",
           "точка с запятой": ";", "новая строка": "\n", "собака": "@", "решетка": "#", "звездочка": "*",
           "кавычки": '"'},
    "zh": {"左括号": "(", "右括号": ")", "左方括号": "[", "右方括号": "]", "左花括号": "{", "右花括号": "}",
           "下划线": "_", "分号": ";", "换行": "\n", "井号": "#", "星号": "*", "双引号": '"', "单引号": "'"},
    "ja": {"かっこ開き": "(", "かっこ閉じ": ")", "開きかっこ": "(", "閉じかっこ": ")", "アンダースコア": "_",
           "アンダーバー": "_", "セミコロン": ";", "改行": "\n", "アットマーク": "@", "シャープ": "#",
           "アスタリスク": "*", "ダブルクォート": '"'},
}

# Everyday words that are punctuation only between symbol-looking words (or before a file extension)
WEAK = {
    "en": {"dot": ".", "point": ".", "comma": ",", "colon": ":", "equals": "=", "minus": "-", "dash": "-",
           "plus": "+", "slash": "/", "star": "*", "arrow": "->", "pipe": "|", "hash": "#", "at": "@",
           "double colon": "::"},
    "it": {"punto": ".", "virgola": ",", "due punti": ":", "uguale": "=", "meno": "-", "trattino": "-", "piu": "+",
           "barra": "/", "freccia": "->", "per": "*"},
    "fr": {"point": ".", "virgule": ",", "deux points": ":", "egal": "=", "moins": "-", "tiret": "-", "plus": "+",
           "slash": "/", "fleche": "->", "etoile": "*"},
    "es": {"punto": ".", "coma": ",", "dos puntos": ":", "igual": "=", "menos": "-", "guion": "-", "mas": "+",
           "barra": "/", "flecha": "->"},
    "de": {"punkt": ".", "komma": ",", "doppelpunkt": ":", "gleich": "=", "minus": "-", "bindestrich": "-",
           "plus": "+", "schragstrich": "/", "pfeil": "->"},
    "pt": {"ponto": ".", "virgula": ",", "dois pontos": ":", "igual": "=", "menos": "-", "hifen": "-", "mais": "+",
           "barra": "/", "seta": "->"},
    "ru": {"точка": ".", "запятая": ",", "двоеточие": ":", "равно": "=", "минус": "-", "плюс": "+", "слеш": "/"},
    "zh": {"点": ".", "逗号": ",", "冒号": ":", "等于": "=", "减号": "-", "加号": "+", "斜杠": "/"},
    "ja": {"ドット": ".", "カンマ": ",", "コロン": ":", "イコール": "=", "マイナス": "-", "プラス": "+", "スラッシュ": "/"},
}

FILE_EXTENSIONS = frozenset({"py", "js", "ts", "tsx", "jsx", "md", "json", "yaml", "yml", "toml", "html", "css",
                             "txt", "sh", "rs", "go", "java", "kt", "c", "h", "cpp", "hpp", "cs", "rb", "php", "sql",
                             "ini", "cfg", "lock", "xml", "vue", "swift"})
# No space between a symbol and its neighbours (the others keep one on each side: "a = b", "x -> y")
GLUE_BOTH = frozenset({"_", "__", ".", "::", "\n"})
GLUE_BEFORE = frozenset({"(", "[", ")", "]", "}", ",", ":", ";"})
# Words that are code wherever they are said: a weak phrase right after one converts ("self dot name")
CODE_WORDS = frozenset({"self", "cls", "os", "sys", "np", "pd", "kwargs", "args", "console", "json"})
GLUE_AFTER = frozenset({"(", "[", "{", "@"})
_SYMBOL_TOKEN = re.compile(r"^`[^`]+`$|[A-Za-z0-9]_[A-Za-z0-9_]|[A-Za-z0-9]\.[A-Za-z]|[a-z][A-Z]|[A-Za-z][0-9]|"
                           r"::|\(\)$")
_EDGE_PUNCTUATION = ".,;:!?\"'()[]{}«»“”"
_NOT_WORD = re.compile(r"[\W_]+", re.UNICODE)


def _fold(text: str) -> str:
    """Lower case without accents (the phrase tables are written that way)."""
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def normalized(word: str) -> str:
    """The comparable form of a word or an identifier: lower case letters and digits only."""
    return _NOT_WORD.sub("", _fold(word))


def looks_like_symbol(word: str) -> bool:
    """snake_case, camelCase, a dotted name, letters with digits, `code`, "name()": not a prose word."""
    return bool(_SYMBOL_TOKEN.search(word.strip(_EDGE_PUNCTUATION.replace("(", "").replace(")", ""))
                                     if not word.startswith("`") else word))


def _language(language: str | None) -> str:
    code = str(language or "en").lower().split("-")[0].split("_")[0]
    return code if code in STRONG else "en"


# --------------------------------------------------------------------------- #
# Spoken punctuation
# --------------------------------------------------------------------------- #

@dataclass
class _Token:
    text: str
    symbol: bool = False                   # a punctuation symbol produced from a spoken phrase


def _phrase_table(language: str) -> list[tuple[list[str], str, bool]]:
    """(folded words, symbol, strong) of the language and of English (said in every language), longest first."""
    entries = []
    for code in dict.fromkeys((language, "en")):
        entries += [(_fold(phrase).split(), symbol, True) for phrase, symbol in STRONG[code].items()]
        entries += [(_fold(phrase).split(), symbol, False) for phrase, symbol in WEAK[code].items()]
    return sorted(entries, key=lambda entry: -len(entry[0]))


def _segment(text: str, language: str) -> list[str]:
    """Words; Chinese and Japanese text (no spaces) is first split around their unambiguous phrases."""
    if language in UNSPACED:
        for phrase in sorted(STRONG[language], key=len, reverse=True):
            text = text.replace(phrase, f" {phrase} ")
    return text.split()


def spoken_punctuation(text: str, language: str | None = None, known: frozenset[str] = frozenset()) -> str:
    """The transcription with the spoken punctuation of a code chat turned into symbols (see the module docstring)."""
    language = _language(language)
    words = _segment(text, language)
    if not words:
        return text
    table = _phrase_table(language)
    folded = [_fold(word).strip(_EDGE_PUNCTUATION) for word in words]
    tokens: list[_Token] = []
    pending_weak: list[tuple[int, str, int]] = []          # (token index, symbol, words of the phrase)
    index = 0
    changed = False
    while index < len(words):
        for phrase, symbol, strong in table:
            if folded[index:index + len(phrase)] == phrase:
                if not strong:
                    pending_weak.append((len(tokens), symbol, len(phrase)))
                    tokens.append(_Token(" ".join(words[index:index + len(phrase)])))
                else:
                    tokens.append(_Token(symbol, True))
                    changed = True
                index += len(phrase)
                break
        else:
            tokens.append(_Token(words[index]))
            index += 1
    for position, symbol, _ in pending_weak:
        before = tokens[position - 1] if position > 0 else None
        after = tokens[position + 1] if position + 1 < len(tokens) else None
        if _weak_applies(symbol, before, after, known):
            tokens[position] = _Token(symbol, True)
            changed = True
    return _join(tokens) if changed else text


def _weak_applies(symbol: str, before: _Token | None, after: _Token | None, known: frozenset[str]) -> bool:
    if before is None or after is None:
        return False
    if symbol == "." and not before.symbol and after.text.lower().strip(_EDGE_PUNCTUATION) in FILE_EXTENSIONS:
        return True                                      # "main dot py"
    if normalized(before.text) in CODE_WORDS and not after.symbol:
        return True                                      # "self punto name", "os dot path"
    return _symbolic(before, known) and _symbolic(after, known)


def _symbolic(token: _Token, known: frozenset[str]) -> bool:
    """A symbol, a symbol-looking word or an identifier of the vocabulary (its normalised form)."""
    return token.symbol or looks_like_symbol(token.text) or normalized(token.text) in known


def _join(tokens: list[_Token]) -> str:
    out = ""
    previous: _Token | None = None
    for token in tokens:
        if previous is not None and not (
                (token.symbol and (token.text in GLUE_BOTH or token.text in GLUE_BEFORE))
                or (previous.symbol and (previous.text in GLUE_BOTH or previous.text in GLUE_AFTER))):
            out += " "
        out += token.text
        previous = token
    return out


# --------------------------------------------------------------------------- #
# Symbol dictionary
# --------------------------------------------------------------------------- #

@dataclass
class Vocabulary:
    """The identifiers a dictation is fixed to: the project's symbols and file names, and the user's own words."""
    symbols: list[str] = field(default_factory=list)
    custom: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.symbols or self.custom)

    def lookup(self) -> dict[str, str]:
        """normalised form -> identifier (custom words win over project symbols)."""
        table: dict[str, str] = {}
        for word in [*self.symbols, *self.custom]:
            key = normalized(word)
            if key:
                table[key] = word
        return table


def _best(key: str, table: dict[str, str], keys: list[str], threshold: float) -> str | None:
    if key in table:
        return table[key]
    if len(key) < MIN_FUZZY_LENGTH:
        return None
    found = difflib.get_close_matches(key, keys, n=1, cutoff=threshold)
    return table[found[0]] if found else None


def _strip_edges(word: str) -> tuple[str, str, str]:
    """(leading punctuation, core, trailing punctuation) of a word; backticks and "()" stay in the core."""
    match = re.match(r"^([\"'(\[{«“]*)(.*?)([\"'.,;:!?\]}»”]*)$", word, re.S)
    lead, core, trail = match.groups() if match else ("", word, "")
    if core.endswith("(") and trail.startswith(")"):
        core, trail = core + ")", trail[1:]
    return lead, core, trail


def fix_symbols(text: str, vocabulary: Vocabulary) -> str:
    """Symbol-looking words (alone or with up to MAX_JOIN - 1 words around them) fixed to the vocabulary."""
    if not vocabulary or not text.strip():
        return text
    table = vocabulary.lookup()
    keys = list(table)
    custom = {normalized(word): word for word in vocabulary.custom if normalized(word)}
    custom_keys = list(custom)
    words = text.split(" ")
    result: list[str] = []
    index = 0
    changed = False
    while index < len(words):
        replaced = _join_window(words, index, table, keys)
        if replaced is not None:
            consumed, word = replaced
            result.append(word)
            index += consumed
            changed = True
            continue
        word = words[index]
        lead, core, trail = _strip_edges(word)
        if core and looks_like_symbol(core):
            bare = core.strip("`")
            suffix = "()" if bare.endswith("()") else ""
            match = _best(normalized(bare), table, keys, SYMBOL_THRESHOLD)
            if match and match != bare.removesuffix("()"):
                word = f"{lead}{'`' if core.startswith('`') else ''}{match}{suffix}{'`' if core.endswith('`') else ''}{trail}"
                changed = True
        elif custom and len(normalized(core)) >= CUSTOM_MIN_LENGTH:
            match = _best(normalized(core), custom, custom_keys, CUSTOM_THRESHOLD)
            if match and match != core:
                word = f"{lead}{match}{trail}"
                changed = True
        result.append(word)
        index += 1
    return " ".join(result) if changed else text


def _join_window(words: list[str], index: int, table: dict[str, str], keys: list[str]) -> tuple[int, str] | None:
    """A run of 2..MAX_JOIN words starting at index, its first or last word symbol-looking, that IS an identifier."""
    for size in range(min(MAX_JOIN, len(words) - index), 1, -1):
        window = words[index:index + size]
        lead, first, _ = _strip_edges(window[0])
        _, last, trail = _strip_edges(window[-1])
        if not (looks_like_symbol(first) or looks_like_symbol(last)):
            continue
        call = "()" if last.endswith("()") else ""          # "user_name()": the call stays after the identifier
        cores = [first, *(_strip_edges(word)[1] for word in window[1:-1]), last.removesuffix("()")]
        key = "".join(normalized(core) for core in cores)
        match = _best(key, table, keys, JOIN_THRESHOLD)
        if match and normalized(match) and len(normalized(match)) >= len(normalized(first)) + 2:
            return size, f"{lead}{match}{call}{trail}"
    return None


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

def fix_dictation(text: str, vocabulary: Vocabulary | None, language: str | None = None, code: bool = False) -> str:
    """The transcription with spoken punctuation (code chats) and the symbol dictionary applied."""
    if not text:
        return text
    known = frozenset(vocabulary.lookup()) if vocabulary else frozenset()
    fixed = spoken_punctuation(text, language, known) if code else text
    return fix_symbols(fixed, vocabulary) if vocabulary else fixed
