"""
The audio summary kind's script and its timing: what the model writes, and what CarlEgid's speech step records.

  audiosummary.md  '# Title', 'source: <what it summarises>' lines (several; 'fonte:', 'sources:' too), an optional
                   'language: it', then the text: '## Chapter' headings and plain paragraphs. Forgiven: 'chapter:'
                   lines, '**bold**', links (their words stay, the address goes), list bullets (each item read as
                   text). One narrator only: speaker labels ('Host:', 'Speaker 2:', 'Narratore:', '**Name:**') are
                   removed when the script reads as a dialogue, so the voice never plays invented people
  parse(text)      {"title", "sources": [...], "language", "chapters": [{"title", "sentences": [...], "paragraphs":
                   [sentences in each]}],
                   "dialogue": True when speaker labels were removed}
  sentences(data)  every sentence in reading order (the speech step speaks them one by one: the page lights each)
  pauses(data)     the silence after each one (longer at a paragraph's and a chapter's end)
  signature(data)  a short hash of those sentences: the audio is in step with the script when its timing has it
  to_markdown(d)   the script written back
  timing(value)    audiosummary.json checked: {"sig", "audio", "duration", "cues": [[start, end]...], "peaks": [...]}
MAX_CHARS is the longest script spoken (about seven minutes).
"""

from __future__ import annotations

import hashlib
import re

from engine.assistant.artifacts.kinds.lenient import strip_fences

MAX_CHARS = 6000
MAX_SENTENCES = 400
MAX_TITLE = 160
MAX_SOURCES = 20
PEAKS = 160
SENTENCE_PAUSE, PARAGRAPH_PAUSE, CHAPTER_PAUSE = 0.3, 0.6, 1.0
_HEADING = re.compile(r"^(#{1,6})\s*(.+?)\s*#*$")
_CHAPTER = re.compile(r"^(?:chapter|capitolo|chapitre|cap[ií]tulo|kapitel|hoofdstuk|rozdział|глава)\s*\d*\s*[:.]\s*(.+)$",
                      re.I)
_SOURCE = re.compile(r"^(?:[-*]\s*)?(?:sources?|fonti|fonte|quellen?|fuentes?|fontes?|bronnen?|źródła|источник\w*)\s*:"
                     r"\s*(.*)$", re.I)
_LANGUAGE = re.compile(r"^(?:language|lingua|langue|idioma|sprache|язык)\s*:\s*([a-z]{2})\b", re.I)
_BULLET = re.compile(r"^(?:[-*+•·]|\d{1,3}[.)])\s+")
_LINK = re.compile(r"\[([^\]]+)\]\((?:[^)]*)\)")
_LINK_ONLY = re.compile(r"\s*\(\s*\[[^\]]*\]\([^)]*\)\s*\)")
_URL = re.compile(r"\(?https?://\S+\)?")
_MARKS = re.compile(r"\*\*|__|`|~~|(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w)")
_SPEAKER = re.compile(r"^\**([A-ZÀ-ÖØ-ÞА-ЯΑ-Ω][\w .'’-]{0,23}?)\**\s*[:：]\**\s+(\S.*)$")
_NARRATOR = re.compile(r"^(?:host|co-?host|speaker|narrator|presenter|voice|voce|narratore|narratrice|conduttore|"
                       r"conduttrice|presentatore|presentatrice|narrateur|présentateur|sprecher|moderator|"
                       r"locutor|narrador|presentador)\b", re.I)
_SPLIT = re.compile(r"(?<=[.!?…])[\"”’»)\]]*\s+(?=[\"“‘«(\[]?[^\s\da-zà-ÿ])|(?<=[。！？])")


def _clean(text: str) -> str:
    text = _LINK_ONLY.sub("", text)                 # "([link](...))", as faithful_news writes a headline's address
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("", text)
    return " ".join(_MARKS.sub("", text).split())


def _source(text: str) -> str:
    """A source as written (its address kept: the page links it), without Markdown marks."""
    return " ".join(_MARKS.sub("", _LINK.sub(r"\1", text)).split())[:300]


def _speakers(lines: list[str]) -> set[int]:
    """The lines whose speaker label goes: all labelled lines when two or more labels make a dialogue, else the
    lines labelled as a host or narrator."""
    labelled = {index: match.group(1).strip().lower() for index, line in enumerate(lines)
                if (match := _SPEAKER.match(line.strip())) and not any(
                    pattern.match(line.strip()) for pattern in (_SOURCE, _LANGUAGE, _CHAPTER))}
    names = list(labelled.values())
    if sum(1 for name in set(names) if names.count(name) >= 2) >= 2:      # two voices taking turns: a dialogue
        return set(labelled)
    return {index for index, name in labelled.items() if _NARRATOR.match(name)}


def split(paragraph: str) -> list[str]:
    return [part.strip() for part in _SPLIT.split(paragraph) if part and part.strip()]


def parse(text: str) -> dict:
    data = {"title": "", "sources": [], "language": "", "chapters": [], "dialogue": False}
    lines = strip_fences(str(text or "").strip()).splitlines()
    unlabel = _speakers(lines)
    data["dialogue"] = bool(unlabel)
    chapter = {"title": "", "sentences": [], "paragraphs": []}
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            found = split(_clean(" ".join(paragraph)))
            chapter["sentences"] += found
            chapter["paragraphs"] += [len(found)] if found else []
            paragraph.clear()

    for index, raw in enumerate(lines):
        line = raw.strip()
        if index in unlabel:                       # a turn of the dialogue: its words, as a paragraph of their own
            flush()
            paragraph.append(_SPEAKER.match(line).group(2))
            flush()
            continue
        if not line or line.startswith("<!--") or re.fullmatch(r"[-*_=]{3,}", line):
            flush()
            continue
        heading = _HEADING.match(line)
        if heading and len(heading.group(1)) == 1 and not data["title"]:
            data["title"] = _clean(heading.group(2))[:MAX_TITLE]
        elif heading or (named := _CHAPTER.match(line)):
            flush()
            if chapter["sentences"] or chapter["title"]:
                data["chapters"].append(chapter)
            chapter = {"title": _clean(heading.group(2) if heading else named.group(1))[:MAX_TITLE], "sentences": [],
                       "paragraphs": []}
        elif (source := _SOURCE.match(line)):
            data["sources"] += [_source(item) for item in re.split(r"\s*;\s*", source.group(1)) if _source(item)]
        elif (language := _LANGUAGE.match(line)) and not data["language"]:
            data["language"] = language.group(1).lower()
        elif _BULLET.match(line):
            flush()
            paragraph.append(_BULLET.sub("", line))
            flush()
        else:
            paragraph.append(line)
    flush()
    if chapter["sentences"] or chapter["title"]:
        data["chapters"].append(chapter)
    data["chapters"] = [item for item in data["chapters"] if item["sentences"]]
    data["sources"] = list(dict.fromkeys(data["sources"]))[:MAX_SOURCES]
    return data


def sentences(data: dict) -> list[str]:
    return [sentence for chapter in data["chapters"] for sentence in chapter["sentences"]]


def pauses(data: dict) -> list[float]:
    """The pause after each sentence: short in a paragraph, longer after one, longest after a chapter."""
    found: list[float] = []
    for chapter in data["chapters"]:
        for size in chapter["paragraphs"]:
            found += [SENTENCE_PAUSE] * (size - 1) + [PARAGRAPH_PAUSE]
        if found:
            found[-1] = CHAPTER_PAUSE
    return found


def signature(data: dict) -> str:
    return hashlib.sha256("\n".join(sentences(data)).encode("utf-8")).hexdigest()[:16]


def to_markdown(data: dict) -> str:
    lines = [f"# {data['title']}"] if data.get("title") else []
    lines += [f"source: {source}" for source in data.get("sources") or []]
    lines += [f"language: {data['language']}"] if data.get("language") else []
    for chapter in data.get("chapters") or []:
        lines += ["", f"## {chapter['title']}"] if chapter["title"] else [""]
        at = 0
        for size in chapter["paragraphs"]:
            lines += [" ".join(chapter["sentences"][at:at + size]), ""]
            at += size
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n") + "\n"


def _number(value, low: float = 0.0) -> float:
    try:
        return max(low, float(value))
    except (TypeError, ValueError):
        return low


def timing(value) -> dict | None:
    """The speech step's record, checked; None when it is not one."""
    if not isinstance(value, dict) or not isinstance(value.get("cues"), list):
        return None
    cues = []
    for cue in value["cues"][:MAX_SENTENCES]:
        start, end = (_number(cue[0]), _number(cue[1])) if isinstance(cue, list) and len(cue) == 2 else (0.0, 0.0)
        cues.append([round(start, 3), round(max(start, end), 3)])
    peaks = [min(1.0, _number(item)) for item in value.get("peaks") or []][:PEAKS] \
        if isinstance(value.get("peaks"), list) else []
    audio = str(value.get("audio") or "")
    return {"sig": str(value.get("sig") or "")[:32], "audio": audio if re.fullmatch(r"[\w.-]{1,60}", audio) else "",
            "duration": round(_number(value.get("duration")), 3), "cues": cues, "peaks": peaks}


__all__ = ["MAX_CHARS", "parse", "pauses", "sentences", "signature", "split", "timing", "to_markdown"]
