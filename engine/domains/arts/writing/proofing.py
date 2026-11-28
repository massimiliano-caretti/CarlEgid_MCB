"""
Grammar, spelling and style checks: LanguageTool and Hunspell when installed, plus CarlEgid's own rules (always).

LanguageTool (optional, free, LGPL-2.1+): the command-line checker, found as
  1. writing.languagetool_jar (a languagetool-commandline.jar the user set),
  2. ~/.local/opt/LanguageTool*/languagetool-commandline.jar, /opt/LanguageTool*/..., /usr/share/languagetool/...
     (the official zip unpacked: Linux / Windows), run with Java,
  3. a `languagetool` command on the PATH (Homebrew on macOS, Arch packages).
  It runs offline in the conversion sandbox (no network) with `--json`; its matches come back with line, message,
  rule and suggestions. Java 17+ is needed for the jar.
Hunspell (optional, free, LGPL/GPL/MPL): `hunspell -d <dictionary> -l` lists the unknown words; dictionaries
  (<lang>.dic + .aff, e.g. it_IT from hunspell-it) are looked for in the usual folders of the OS and in
  ~/.local/share/hunspell. Unknown words are not always mistakes (names, neologisms): reported as "unknown word".
Own rules (style_findings, no program needed): doubled words ("the the"), spaces before punctuation and missing after
  it, multiple spaces, very long sentences (over long_sentence_words), the same content word repeated close together
  (twice within REPEAT_WINDOW words), mixed quotation-mark styles; Italian: accents that are always wrong ("perchè"
  -> "perché", "pò" -> "po'", "qual'è" -> "qual è", "nè" -> "né"...) and the euphonic "ed" / "ad" before a word that
  does not start with the same vowel (the Accademia della Crusca's recommendation: a "check", not an error);
  English: "could of" -> "could have", "alot" -> "a lot".
Nothing is corrected automatically: the findings are a list for the writer.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from engine.domains.arts.writing.text import STOPWORDS_EN, STOPWORDS_IT, sentences, words

LONG_SENTENCE_WORDS = 40
REPEAT_WINDOW = 12
MAX_FINDINGS = 300
LT_JAR = "languagetool-commandline.jar"
LT_DIRS = ("~/.local/opt", "/opt", "/usr/share/languagetool", "/usr/local/share/languagetool",
           "C:/Program Files/LanguageTool", "~/LanguageTool")
HUNSPELL_DIRS = ("/usr/share/hunspell", "/usr/share/myspell", "/usr/share/myspell/dicts", "/usr/local/share/hunspell",
                 "/opt/homebrew/share/hunspell", "~/Library/Spelling", "~/.local/share/hunspell",
                 "C:/Hunspell")
ITALIAN_ACCENTS = {"perchè": "perché", "poichè": "poiché", "affinchè": "affinché", "finchè": "finché",
                   "benchè": "benché", "giacchè": "giacché", "sicchè": "sicché", "nè": "né", "sè": "sé",
                   "ventitrè": "ventitré", "trentatrè": "trentatré", "pò": "po'", "qual'è": "qual è",
                   "qual'era": "qual era", "sù": "su", "quì": "qui", "quà": "qua",
                   "fà": "fa", "stà": "sta", "và": "va"}
ENGLISH_ERRORS = {"could of": "could have", "should of": "should have", "would of": "would have", "alot": "a lot",
                  "must of": "must have"}


@dataclass
class Finding:
    source: str          # languagetool | hunspell | style
    kind: str
    line: int
    message: str
    excerpt: str = ""
    suggestion: str = ""

    def to_dict(self) -> dict:
        return {key: value for key, value in self.__dict__.items() if value != ""}


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _excerpt(text: str, start: int, end: int, margin: int = 25) -> str:
    return " ".join(text[max(0, start - margin):min(len(text), end + margin)].split())


# --------------------------------------------------------------------------- #
# Own rules
# --------------------------------------------------------------------------- #

def style_findings(text: str, language: str = "", long_sentence_words: int = LONG_SENTENCE_WORDS) -> list[Finding]:
    found: list[Finding] = []

    def add(kind, start, end, message, suggestion=""):
        found.append(Finding("style", kind, _line_of(text, start), message, _excerpt(text, start, end), suggestion))

    for match in re.finditer(r"\b([^\W\d_]+)\s+\1\b", text, re.IGNORECASE):
        if match.group(1).lower() not in ("very", "molto", "ha", "pian", "so", "che", "had", "that"):
            add("doubled_word", match.start(), match.end(), f'"{match.group(1)}" written twice', match.group(1))
    for match in re.finditer(r"(?<=\w)[^\S\n]+([,;:.!?])(?![.\w])", text):          # "ciao ," (not " ...")
        add("space_before_punctuation", match.start(), match.end(), "space before punctuation", match.group(1))
    for match in re.finditer(r"[a-zà-ÿ]{2,}[,;][^\s\d\"'»”)\]]", text):
        add("missing_space", match.start(), match.end(), "no space after the punctuation")
    for match in re.finditer(r"(?<=\S)[^\S\n]{2,}(?=\S)", text):
        add("multiple_spaces", match.start(), match.end(), "several spaces in a row", " ")
    offset = 0
    for sentence in sentences(text):
        start = text.find(sentence[:30], offset)
        start = start if start >= 0 else offset
        count = len(words(sentence))
        if count > long_sentence_words:
            add("long_sentence", start, start + min(len(sentence), 60),
                f"sentence of {count} words (over {long_sentence_words}): consider splitting it")
        offset = start + len(sentence) if start >= 0 else offset
    stop = STOPWORDS_IT | STOPWORDS_EN
    tokens = [(m.group(0).lower(), m.start(), m.end()) for m in re.finditer(r"[^\W\d_]+", text)]
    last_seen: dict[str, int] = {}
    for index, (token, start, end) in enumerate(tokens):
        if len(token) >= 5 and token not in stop:
            if token in last_seen and index - last_seen[token] <= REPEAT_WINDOW:
                add("repetition", start, end, f'"{token}" repeated within {index - last_seen[token]} words')
            last_seen[token] = index
    styles = [name for name, pattern in (("«»", "«"), ("“”", "“"), ('""', '"')) if pattern in text]
    if len(styles) > 1:
        found.append(Finding("style", "mixed_quotes", 1, "mixed quotation marks: " + ", ".join(styles) +
                             " (a house style normally uses one kind)"))
    if language in ("it", ""):
        for wrong, right in ITALIAN_ACCENTS.items():
            for match in re.finditer(rf"(?<![\w']){re.escape(wrong)}(?![\w'])", text, re.IGNORECASE):
                add("accent", match.start(), match.end(), f'"{match.group(0)}" is always written "{right}"', right)
        for match in re.finditer(r"\b([Ee]d|[Aa]d)\s+([^\W\d_]+)", text):
            vowel = match.group(1)[0].lower()
            following = match.group(2)
            if following[0].lower() != vowel and following.lower() not in ("esempio", "eccezione", "hoc", "oggi",
                                                                             "esso", "essa", "altri"):
                add("euphonic_d", match.start(), match.end(),
                    f'"{match.group(1)} {following}": the Crusca recommends the euphonic d only before the same '
                    "vowel", match.group(1)[0])
    if language in ("en", ""):
        for wrong, right in ENGLISH_ERRORS.items():
            for match in re.finditer(rf"\b{re.escape(wrong)}\b", text, re.IGNORECASE):
                add("grammar", match.start(), match.end(), f'"{match.group(0)}" should be "{right}"', right)
    found.sort(key=lambda finding: finding.line)
    return found[:MAX_FINDINGS]


# --------------------------------------------------------------------------- #
# LanguageTool
# --------------------------------------------------------------------------- #

def find_languagetool(configured: str = "") -> list[str]:
    """The command prefix that runs LanguageTool's command line ([] when it is not installed)."""
    from engine.core.platform.program_paths import which

    java = which("java")
    candidates = [Path(os.path.expanduser(configured))] if configured else []
    for folder in LT_DIRS:
        base = Path(os.path.expanduser(folder))
        candidates.append(base / LT_JAR)
        if base.is_dir():
            try:
                candidates += sorted(base.glob(f"LanguageTool*/{LT_JAR}"), reverse=True)
            except OSError:
                pass
    for jar in candidates:
        if jar.is_file() and java:
            return [str(java), "-jar", str(jar)]
    program = which("languagetool")
    return [str(program)] if program else []


def parse_languagetool(output: str, text: str) -> list[Finding]:
    start, end = output.find("{"), output.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("LanguageTool gave no JSON result: " + output.strip()[-300:])
    data = json.loads(output[start:end + 1])
    found = []
    for match in data.get("matches") or []:
        offset = int(match.get("offset", 0))
        length = int(match.get("length", 0))
        rule = match.get("rule") or {}
        replacements = [r.get("value", "") for r in (match.get("replacements") or [])[:3]]
        category = (rule.get("category") or {}).get("name", "")
        found.append(Finding("languagetool", f"{category or 'grammar'} ({rule.get('id', '')})".strip(),
                             _line_of(text, offset), str(match.get("message", "")),
                             _excerpt(text, offset, offset + length), " | ".join(r for r in replacements if r)))
    return found[:MAX_FINDINGS]


def languagetool_check(text: str, language: str, command: list[str]) -> list[Finding]:
    from engine.formats.common.programs import run_program

    code = {"it": "it", "en": "en-US", "": "auto"}.get(language, language)
    with tempfile.TemporaryDirectory(prefix="carlegid-lt-") as folder:
        work = Path(folder)
        source = work / "text.txt"
        source.write_text(text, encoding="utf-8")
        output = run_program([*command, "-l", code, "--json", str(source)], work,
                             timeout_s=120 + len(text) / 2000, readable=[Path(command[-1]).parent])
    return parse_languagetool(output, text)


# --------------------------------------------------------------------------- #
# Hunspell
# --------------------------------------------------------------------------- #

def find_dictionary(language: str) -> Path | None:
    """<lang>.dic (with its .aff) for 'it' / 'en' / 'it_IT'..., None when no dictionary is installed."""
    wanted = {"it": ["it_IT", "it"], "en": ["en_US", "en_GB", "en"]}.get(language, [language])
    for folder in HUNSPELL_DIRS:
        base = Path(os.path.expanduser(folder))
        for name in wanted:
            dic = base / f"{name}.dic"
            if dic.is_file() and dic.with_suffix(".aff").is_file():
                return dic
    return None


def hunspell_check(text: str, dictionary: Path, program: str) -> list[Finding]:
    from engine.formats.common.programs import run_program

    with tempfile.TemporaryDirectory(prefix="carlegid-hunspell-") as folder:
        work = Path(folder)
        source = work / "text.txt"
        source.write_text(text, encoding="utf-8")
        output = run_program([program, "-i", "utf-8", "-d", str(dictionary.with_suffix("")), "-l", str(source)], work,
                             timeout_s=60 + len(text) / 5000, readable=[dictionary.parent])
    found, seen = [], set()
    for word in (line.strip() for line in output.splitlines()):
        if not word or word in seen or not re.fullmatch(r"[^\W\d_][\w'’-]*", word):
            continue
        seen.add(word)
        position = text.find(word)
        found.append(Finding("hunspell", "unknown word", _line_of(text, max(position, 0)),
                             f'"{word}" is not in the {dictionary.stem} dictionary (a typo, or a name / rare word)',
                             _excerpt(text, max(position, 0), max(position, 0) + len(word))))
    return found[:MAX_FINDINGS]
