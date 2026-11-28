"""
Session transcripts as speaker turns, from the formats a session is kept in.

  .txt / .md    "Name: words" lines (the diarized transcripts CarlEgid writes have this shape)
  .srt / .vtt   subtitle cues (engine/formats/subtitles/cues.py); a VTT voice tag <v Name> or a "Name:" prefix is the speaker
  .eaf          ELAN (engine/domains/humanities/social_science/formats.py read_eaf): one tier per speaker, annotations in time order
  .docx         the paragraphs of a Word document (python-docx)

Turns come from engine/domains/humanities/social_science/corpus.py speaker_turns, so the social-science agent and this one read a
transcript the same way. Text without speaker labels becomes one turn of an unnamed speaker.
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.domains.humanities.social_science.corpus import speaker_turns

FORMATS = (".txt", ".md", ".srt", ".vtt", ".eaf", ".docx")
VOICE_TAG = re.compile(r"<v(?:\.[^ >]*)?\s+([^>]+)>")
MAX_CHARS = 2_000_000


def text_of(path: Path) -> str:
    """The transcript as "Name: words" lines."""
    suffix = path.suffix.lower()
    if suffix not in FORMATS:
        raise ValueError(f"{path.name}: transcripts are read from {', '.join(FORMATS)}")
    if suffix == ".eaf":
        from engine.domains.humanities.social_science.formats import read_eaf

        data = read_eaf(path)
        rows = [(item.get("start_ms") or 0, tier, item.get("text") or "")
                for tier, items in data["tiers"].items() for item in items if (item.get("text") or "").strip()]
        return "\n".join(f"{tier}: {text}" for _start, tier, text in sorted(rows, key=lambda r: r[0]))
    if suffix == ".docx":
        from docx import Document

        return "\n".join(p.text for p in Document(str(path)).paragraphs if p.text.strip())
    text = path.read_text(encoding="utf-8", errors="replace")
    if len(text) > MAX_CHARS:
        raise ValueError(f"{path.name} is too long for one session ({len(text):,} characters)")
    if suffix in (".srt", ".vtt"):
        from engine.formats.subtitles.cues import TAG, parse_subtitles

        lines = []
        for cue in parse_subtitles(text, suffix[1:]).cues:
            raw = cue.text.replace("\n", " ")
            voice = VOICE_TAG.search(raw)
            words = " ".join(TAG.sub("", raw).split())
            lines.append(f"{voice.group(1).strip()}: {words}" if voice and ":" not in words[:40] else words)
        return "\n".join(lines)
    return text


def turns_of(text: str) -> list[tuple[str, str]]:
    turns = speaker_turns(text or "")
    if not turns and (text or "").strip():
        turns = [("", " ".join(text.split()))]
    return turns


def load(path: Path) -> tuple[str, list[tuple[str, str]]]:
    text = text_of(Path(path))
    return text, turns_of(text)


def speakers(turns: list[tuple[str, str]]) -> dict[str, int]:
    """Words spoken by each speaker (who talks how much: a measurable observation of the session)."""
    counts: dict[str, int] = {}
    for speaker, words in turns:
        counts[speaker] = counts.get(speaker, 0) + len(words.split())
    return counts
