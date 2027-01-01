"""
The text of a recording's notes and transcript (engine/assistant/speech/recording.py): the action items read back from
the notes, the transcript as Markdown with one section per chunk, and the speaker transcript. Pure functions, no I/O.
"""

from __future__ import annotations

import re

ACTION_HEADING = re.compile(r"action|azion|to.?do|compit|t[aâ]che|aufgab|tarea|a[cç][aã]o|задач|待办|行动", re.IGNORECASE)
NONE_ITEM = re.compile(r"^(none|nessun[oa]?|nothing|niente|aucune?|ninguna?|keine|nenhum[a]?|нет|无|-)\W*$", re.IGNORECASE)
MAX_ACTION_ITEMS = 30


def action_items(notes: str) -> list[str]:
    """Bullets of the "Action items" section of the notes (the third "## " section when its title is translated)."""
    sections: list[tuple[str, list[str]]] = []
    for line in notes.splitlines():
        heading = re.match(r"^\s*#{1,4}\s+(.*)$", line)
        if heading:
            sections.append((heading.group(1).strip(), []))
        elif sections:
            sections[-1][1].append(line)
    chosen = next((body for title, body in sections if ACTION_HEADING.search(title)), None)
    if chosen is None and len(sections) >= 4:
        chosen = sections[2][1]
    items = []
    for line in chosen or []:
        bullet = re.match(r"^\s*(?:[-*•]|\d+[.)])\s+(?:\[[ xX]\]\s*)?(.*\S)\s*$", line)
        if bullet and not NONE_ITEM.match(bullet.group(1).strip()):
            items.append(bullet.group(1).strip()[:300])
    return items[:MAX_ACTION_ITEMS]


def transcript_markdown(chunks: list[dict], chunk_s: float) -> str:
    """The transcript as Markdown, one "## mm:ss" section per chunk (the reader cites the positions)."""
    parts = []
    for chunk in chunks:
        text = (chunk.get("text") or "").strip()
        if not text:
            continue
        start = int(chunk["index"] * chunk_s)
        parts.append(f"## {start // 3600:02d}:{start // 60 % 60:02d}:{start % 60:02d}\n\n{text}")
    return "\n\n".join(parts)


def speaker_transcript_markdown(transcript, chunk_starts: list[float]) -> str:
    """The speaker transcript as Markdown: one "## hh:mm:ss" section per chunk, "**Name** [hh:mm:ss]: text" paragraphs."""
    from engine.assistant.speech.diarization.exports import clock

    sections: dict[int, list[list]] = {}             # chunk position -> [[start, speaker id, texts]]
    for utterance in transcript.utterances:
        position = max((i for i, begin in enumerate(chunk_starts) if begin <= utterance.start + 1e-6), default=0)
        paragraphs = sections.setdefault(position, [])
        if paragraphs and paragraphs[-1][1] == utterance.speaker:
            paragraphs[-1][2].append(utterance.text)
        else:
            paragraphs.append([utterance.start, utterance.speaker, [utterance.text]])
    return "\n\n".join(
        f"## {clock(chunk_starts[i] if i < len(chunk_starts) else 0)}\n\n" + "\n\n".join(
            f"**{transcript.shown(speaker)}** [{clock(start)}]: {' '.join(texts)}" for start, speaker, texts in paragraphs)
        for i, paragraphs in sorted(sections.items()))
