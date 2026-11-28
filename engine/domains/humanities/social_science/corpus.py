"""
IRaMuTeQ corpora: the plain-text format IRaMuTeQ (and ALCESTE before it) reads.

    **** *sex_f *age_30-39 *group_a
    The text of the first interview, on as many lines as needed.
    -*family
    A thematic line ("-*theme") starts a part of the text about that theme.
    **** *sex_m *age_40-49 *group_b
    The second text...

Each text starts with a line beginning with "****" followed by its starred variables ("*name_modality": the name
before the FIRST underscore, the modality after it). The body runs until the next "****" line. The asterisk is
reserved: a "*" inside a body breaks IRaMuTeQ's reading, so check() reports it and clean_body() removes it.

Everything here is deterministic text processing: parse / check / write a corpus, build one from table rows, from
documents or from a transcript with speakers (one text per turn or per speaker, with a *speaker_ variable), and
anonymise it with a mapping kept apart (the caller writes the mapping in a file only the user can read).
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, OrderedDict
from dataclasses import dataclass, field

HEADER = "****"
VARIABLE = re.compile(r"^\*([A-Za-z0-9]+)_([A-Za-z0-9-]+)$")
THEME = re.compile(r"^-\*(\S+)\s*$")
WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*|\d+(?:[.,]\d+)?", re.UNICODE)
SHORT_TEXT_WORDS = 10                 # check(): a text shorter than this is pointed out (a warning, not an error)
MAX_ISSUES = 200


@dataclass
class Text:
    variables: "OrderedDict[str, str]" = field(default_factory=OrderedDict)
    body: str = ""
    line: int = 0                                  # 1-based line of its "****" header (0 = built, not read)
    themes: list[str] = field(default_factory=list)

    def header(self) -> str:
        return " ".join([HEADER] + [f"*{name}_{value}" for name, value in self.variables.items()])


@dataclass
class Issue:
    line: int
    level: str                                     # error | warning
    message: str

    def to_dict(self) -> dict:
        return {"line": self.line, "level": self.level, "message": self.message}


@dataclass
class Corpus:
    texts: list[Text] = field(default_factory=list)

    def variables(self) -> dict[str, Counter]:
        """name -> Counter of modalities (texts per modality)."""
        result: dict[str, Counter] = OrderedDict()
        for text in self.texts:
            for name, value in text.variables.items():
                result.setdefault(name, Counter())[value] += 1
        return result


# --------------------------------------------------------------------------- #
# Reading and checking
# --------------------------------------------------------------------------- #

def parse(source: str) -> tuple[Corpus, list[Issue]]:
    """The texts of a corpus and the problems found while reading it (see check() for the report)."""
    corpus, issues = Corpus(), []
    current: Text | None = None
    body: list[str] = []
    orphan_lines = 0

    def close():
        if current is not None:
            current.body = "\n".join(body).strip()

    for number, raw in enumerate(source.replace("\r\n", "\n").replace("\r", "\n").split("\n"), start=1):
        line = raw.lstrip("﻿")
        if line.startswith(HEADER):
            close()
            current, body = Text(line=number), []
            corpus.texts.append(current)
            for token in line[len(HEADER):].split():
                match = VARIABLE.match(token)
                if not match:
                    issues.append(Issue(number, "error", f"malformed variable {token!r}: write *name_modality "
                                                         "(letters / digits; '-' allowed in the modality)"))
                    continue
                name, value = match.groups()
                if name in current.variables:
                    issues.append(Issue(number, "error", f"variable {name!r} given twice in the same text"))
                    continue
                current.variables[name] = value
            continue
        if current is None:
            if line.strip():
                orphan_lines += 1
                if orphan_lines == 1:
                    issues.append(Issue(number, "error", "text before the first '****' line (IRaMuTeQ ignores it)"))
            continue
        theme = THEME.match(line.strip())
        if theme:
            current.themes.append(theme.group(1))
            body.append(line.strip())
            continue
        if "*" in line:
            issues.append(Issue(number, "error", "'*' inside a text: the asterisk is reserved to the variables "
                                                 "(remove it or use clean_body)"))
        body.append(line)
    close()
    return corpus, issues


def words(text: str) -> list[str]:
    """
    The word forms of a text (lower case; apostrophes split as IRaMuTeQ does: "l'uomo" -> "l'", "uomo"); thematic
    lines ("-*theme") are markers, not words.
    """
    if "-*" in text:
        text = "\n".join(line for line in text.split("\n") if not THEME.match(line.strip()))
    result = []
    for token in WORD.findall(text.lower()):
        parts = re.split(r"['’]", token)
        result += [part + "'" for part in parts[:-1] if part] + ([parts[-1]] if parts[-1] else [])
    return result


def check(source: str) -> dict:
    """The corpus check: texts, words, variables and modalities, and every problem with its line."""
    corpus, issues = parse(source)
    if not corpus.texts:
        issues.append(Issue(1, "error", "no '****' line: this is not an IRaMuTeQ corpus"))
    names = corpus.variables()
    for text in corpus.texts:
        if not text.body.strip():
            issues.append(Issue(text.line, "error", "empty text"))
        elif len(words(text.body)) < SHORT_TEXT_WORDS:
            issues.append(Issue(text.line, "warning", f"very short text ({len(words(text.body))} words)"))
        absent = [name for name in names if name not in text.variables]
        if absent:
            issues.append(Issue(text.line, "warning", "variables missing in this text: " + ", ".join(absent)))
    total = sum(len(words(text.body)) for text in corpus.texts)
    errors = sum(1 for issue in issues if issue.level == "error")
    return {"texts": len(corpus.texts), "words": total,
            "variables": {name: dict(counter.most_common()) for name, counter in names.items()},
            "themes": dict(Counter(theme for text in corpus.texts for theme in text.themes).most_common()),
            "errors": errors, "warnings": len(issues) - errors,
            "issues": [issue.to_dict() for issue in issues[:MAX_ISSUES]],
            "valid": errors == 0 and bool(corpus.texts)}


# --------------------------------------------------------------------------- #
# Writing and building
# --------------------------------------------------------------------------- #

def safe_name(value: object, *, modality: bool = False) -> str:
    """A variable name / modality IRaMuTeQ accepts: accents removed, other characters dropped ('-' in modalities)."""
    text = unicodedata.normalize("NFKD", str(value if value is not None else "")).encode("ascii", "ignore").decode()
    if modality:
        text = re.sub(r"[^A-Za-z0-9]+", "-", text.strip()).strip("-")
        return text or "NA"
    return re.sub(r"[^A-Za-z0-9]+", "", text) or "var"


def clean_body(text: str) -> str:
    """A body IRaMuTeQ reads safely: no '*', typographic apostrophes and quotes made plain, no '****' lines."""
    text = text.replace("*", " ").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.replace("\r", "\n").split("\n")]
    return "\n".join(line for line in lines if line).strip()


def write(corpus: Corpus) -> str:
    """The corpus as IRaMuTeQ text (UTF-8 is what IRaMuTeQ expects when reading)."""
    return "\n".join(f"{text.header()}\n{text.body}" for text in corpus.texts) + "\n"


def text_with(variables: dict, body: str) -> Text:
    clean = OrderedDict()
    for name, value in variables.items():
        key = safe_name(name)
        while key in clean:
            key += "x"
        clean[key] = safe_name(value, modality=True)
    return Text(clean, clean_body(body))


def from_rows(rows: list[dict], text_column: str, variable_columns: list[str]) -> Corpus:
    """One text per row of a table (questionnaire open answers, interviews...): the text column + its variables."""
    corpus = Corpus()
    for row in rows:
        body = str(row.get(text_column) or "").strip()
        if body:
            corpus.texts.append(text_with({name: row.get(name) for name in variable_columns}, body))
    return corpus


def from_documents(documents: list[tuple[str, str]], variable: str = "doc") -> Corpus:
    """One text per document; the document's name becomes the modality of `variable`."""
    return Corpus([text_with({variable: name}, body) for name, body in documents if body.strip()])


SPEAKER_LINE = re.compile(r"^\s*(?:\[?\(?\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\)?\]?\s*[-–]?\s*)?"
                          r"([A-Za-zÀ-ÿ][\wÀ-ÿ .'-]{0,40}?)\s*:\s+(.+)$")
SRT_TIMING = re.compile(r"^\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*")


def speaker_turns(transcript: str) -> list[tuple[str, str]]:
    """(speaker, words) turns of a transcript written "Name: words" (time codes and SRT / VTT numbering ignored)."""
    turns: list[tuple[str, str]] = []
    for raw in transcript.replace("\r", "").split("\n"):
        line = raw.strip()
        if not line or line.isdigit() or SRT_TIMING.match(line) or line.upper() == "WEBVTT":
            continue
        match = SPEAKER_LINE.match(line)
        if match:
            speaker, said = match.group(1).strip(), match.group(2).strip()
            if turns and turns[-1][0] == speaker:
                turns[-1] = (speaker, f"{turns[-1][1]} {said}")
            else:
                turns.append((speaker, said))
        elif turns:
            turns[-1] = (turns[-1][0], f"{turns[-1][1]} {line}")
    return turns


def from_transcript(transcript: str, *, per: str = "turn", extra: dict | None = None,
                    skip_speakers: list[str] | None = None) -> Corpus:
    """
    A transcript with speakers as a corpus: per="turn" one text per turn, per="speaker" one text per speaker (all
    their turns); each text has *speaker_<name> (+ the `extra` variables, e.g. the interview's id). skip_speakers
    leaves out e.g. the interviewer.
    """
    skip = {name.strip().lower() for name in skip_speakers or []}
    turns = [(speaker, said) for speaker, said in speaker_turns(transcript) if speaker.lower() not in skip]
    if per == "speaker":
        grouped: "OrderedDict[str, list[str]]" = OrderedDict()
        for speaker, said in turns:
            grouped.setdefault(speaker, []).append(said)
        turns = [(speaker, "\n".join(parts)) for speaker, parts in grouped.items()]
    elif per != "turn":
        raise ValueError("per must be 'turn' or 'speaker'")
    return Corpus([text_with({**(extra or {}), "speaker": speaker}, said) for speaker, said in turns])


# --------------------------------------------------------------------------- #
# Anonymisation
# --------------------------------------------------------------------------- #

EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
PHONE = re.compile(r"(?<![\w+])(?:\+\d{1,3}[\s.-]?)?(?:\d[\s.-]?){8,12}\d(?!\w)")


def anonymise(source: str, names: list[str], *, prefix: str = "Person", emails: bool = True,
              phones: bool = True) -> tuple[str, dict[str, str]]:
    """
    The text with every given name replaced by a stable pseudonym (whole words, any case, longest names first),
    e-mail addresses and phone numbers masked; and the mapping pseudonym -> real name. Variables in "****" lines
    are treated like the text (a name used as a modality is replaced too).
    """
    mapping: dict[str, str] = {}
    result = source
    def masked(pattern: re.Pattern, label: str, text: str) -> str:
        # each MATCH is replaced where it was found (a plain replace would also cut the same characters out of a
        # longer address or number: "b@x.it" inside "ab@x.it")
        tokens: dict[str, str] = {}

        def token(match: re.Match) -> str:
            found = match.group(0)
            if found not in tokens:
                tokens[found] = f"{label}{len(tokens) + 1:02d}"
                mapping[tokens[found]] = found
            return tokens[found]
        return pattern.sub(token, text)

    if emails:                                   # first: an address can contain a name
        result = masked(EMAIL, "EMAIL", result)
    if phones:
        result = masked(PHONE, "PHONE", result)
    pseudonyms: dict[str, str] = {}
    for name in sorted({n.strip() for n in names if n and n.strip()}, key=len, reverse=True):
        key = name.lower()
        if key not in pseudonyms:
            pseudonyms[key] = f"{safe_name(prefix)}{len(pseudonyms) + 1:02d}"
            mapping[pseudonyms[key]] = name
        # "_" counts as a boundary: "*interviewee_Anna" in a "****" line is replaced too
        result = re.sub(rf"(?<![^\W_]){re.escape(name)}(?![^\W_])", pseudonyms[key], result, flags=re.IGNORECASE)
    return result, mapping
