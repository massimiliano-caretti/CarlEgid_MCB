"""
Interview transcripts edited into Q&A or a script, never rewritten: the words stay the speakers' own.

Input (parse_transcript):
  - SRT / WebVTT (engine/formats/subtitles: the transcripts of the subtitles tool, of transcribe_audio with timestamps, of a
    diarization run): the speaker comes from a VTT voice tag "<v Anna>", a leading "SPEAKER_01:" / "Anna:" label or
    "[Anna]" / "- Anna:"; a cue without a speaker continues the previous one;
  - plain text: lines "Anna: ...", "[00:01:02] Anna: ...", "**Anna:** ..."; other lines continue the previous turn.
Edits (edit_transcript), each one counted in the report:
  rename           speaker labels mapped to names ({"SPEAKER_00": "Interviewer"})
  merge            consecutive turns of the same speaker joined
  clean            hesitations removed ("ehm", "uhm", "eh", "mm", "um", "uh", "er") and stutters ("I I think" -> "I
                   think"); OFF by default: a verbatim transcript is the safe default for journalism
Output (render): "qa" (the interviewer's turns as Q, the others as A with the name), "script" (NAME: text), with
the start time of every turn when known ([00:01:02]) so each quote can be checked against the recording.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

VOICE_TAG = re.compile(r"^<v(?:\.[\w.-]+)?\s+([^>]+)>\s*", re.IGNORECASE)
LABEL = re.compile(r"^\s*(?:[-–—]\s*)?(?:\*\*)?\[?((?:SPEAKER|Speaker|SPK)[ _-]?\d+|[A-ZÀ-Ý][\w.'’ -]{0,40}?)\]?"
                   r"(?:\*\*)?\s*:\s*(?:\*\*)?\s*(.*)$")
BRACKET = re.compile(r"^\s*\[([^\]\d][^\]]{0,40})\]\s*(.+)$")
STAMP = re.compile(r"^\s*\[?(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?)\]?\s*")
FILLERS = re.compile(r"(?:,\s*|\s+|^)(?:ehm+|uhm+|eh+|mm+|um+|uh+|er+)(?![\w'])[,.]?", re.IGNORECASE)
STUTTER = re.compile(r"\b([^\W\d_]+)(\s+\1\b)+", re.IGNORECASE)


@dataclass
class Turn:
    speaker: str
    text: str
    start_ms: int | None = None


@dataclass
class EditReport:
    turns_in: int = 0
    turns_out: int = 0
    merged: int = 0
    fillers_removed: int = 0
    stutters_removed: int = 0
    renamed: dict[str, str] = field(default_factory=dict)
    speakers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _stamp_ms(text: str) -> int:
    clock_text, _sep, fraction = text.replace(",", ".").partition(".")
    millis = int((fraction + "000")[:3]) if fraction else 0        # "02.5" = 2.5 s, not 2 min 5 s
    seconds = 0
    for value in (int(part) for part in clock_text.split(":")):
        seconds = seconds * 60 + value
    return seconds * 1000 + millis


NAME_PARTICLES = {"de", "di", "da", "del", "della", "van", "von", "der", "le", "la", "du", "dos", "y"}


def _is_name(label: str, seen: set[str]) -> bool:
    """A speaker label: SPEAKER_nn, a name already seen, or at most 3 capitalised words ("Mio padre disse: vieni"
    is a sentence, not a speaker) (review 2026-10-29)."""
    words = label.split()
    if label in seen or re.fullmatch(r"(?:SPEAKER|Speaker|SPK)[ _-]?\d+", label):
        return True
    return 0 < len(words) <= 3 and all(w[0].isupper() or w in NAME_PARTICLES for w in words) and words[0][0].isupper()


def _split_label(line: str, seen: set[str] | None = None) -> tuple[str, str]:
    voice = VOICE_TAG.match(line)
    if voice:
        return voice.group(1).strip(), re.sub(r"</v>", "", line[voice.end():]).strip()
    label = LABEL.match(line)
    if label and _is_name(label.group(1).strip(), seen or set()):
        return label.group(1).strip(), label.group(2).strip()
    bracket = BRACKET.match(line)
    if bracket:
        return bracket.group(1).strip(), bracket.group(2).strip()
    return "", line.strip()


def parse_transcript(text: str) -> list[Turn]:
    """Turns of an SRT / VTT / plain-text transcript (speaker '' when none is written anywhere)."""
    turns: list[Turn] = []
    seen: set[str] = set()                          # speakers met so far: their labels are kept as written
    if "-->" in text:
        from engine.formats.subtitles import parse_subtitles

        for cue in parse_subtitles(text).cues:
            for line in cue.text.splitlines():
                speaker, said = _split_label(line, seen)
                seen.add(speaker)
                if not said:
                    continue
                if speaker or not turns:
                    turns.append(Turn(speaker or (turns[-1].speaker if turns else ""), said, cue.start))
                else:
                    turns.append(Turn(turns[-1].speaker, said, cue.start))
        return turns
    for raw in text.splitlines():
        if not raw.strip():
            continue
        stamp = STAMP.match(raw)
        start = _stamp_ms(stamp.group(1)) if stamp else None
        line = raw[stamp.end():] if stamp else raw
        speaker, said = _split_label(line, seen)
        if speaker:
            seen.add(speaker)
            turns.append(Turn(speaker, said, start))
        elif turns:
            turns[-1].text = (turns[-1].text + " " + said).strip()
        else:
            turns.append(Turn("", said, start))
    return turns


def edit_transcript(turns: list[Turn], rename: dict[str, str] | None = None, merge: bool = True,
                    clean: bool = False) -> tuple[list[Turn], EditReport]:
    report = EditReport(turns_in=len(turns))
    rename = {str(k): str(v) for k, v in (rename or {}).items()}
    result: list[Turn] = []
    for turn in turns:
        speaker = rename.get(turn.speaker, turn.speaker)
        if speaker != turn.speaker:
            report.renamed[turn.speaker] = speaker
        text = turn.text
        if clean:
            text, fillers = FILLERS.subn("", text)
            text, stutters = STUTTER.subn(r"\1", text)
            report.fillers_removed += fillers
            report.stutters_removed += stutters
            text = re.sub(r"\s{2,}", " ", text).strip()
            if text[:1].islower() and turn.text[:1].isupper():          # "Ehm, so..." -> "So..."
                text = text[:1].upper() + text[1:]
        if not text:
            continue
        if merge and result and result[-1].speaker == speaker:
            result[-1].text = f"{result[-1].text} {text}"
            report.merged += 1
            continue
        result.append(Turn(speaker, text, turn.start_ms))
    report.turns_out = len(result)
    report.speakers = list(dict.fromkeys(turn.speaker for turn in result))
    return result, report


def _clock(ms: int | None) -> str:
    if ms is None:
        return ""
    seconds = ms // 1000
    return f"[{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}] "


def render(turns: list[Turn], style: str = "qa", interviewer: str = "", title: str = "",
           timestamps: bool = True) -> str:
    """Q&A Markdown or a NAME: script. interviewer: the speaker whose turns are the questions (default: the first)."""
    interviewer = interviewer or (turns[0].speaker if turns else "")
    lines = [f"# {title}", ""] if title else []
    for turn in turns:
        stamp = _clock(turn.start_ms) if timestamps else ""
        if style == "qa":
            if turn.speaker == interviewer:
                lines.append(f"**Q:** {stamp}{turn.text}")
            else:
                name = f" ({turn.speaker})" if turn.speaker else ""
                lines.append(f"**A{name}:** {stamp}{turn.text}")
        else:
            lines.append(f"{(turn.speaker or 'UNKNOWN').upper()}: {stamp}{turn.text}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
