"""
Automatic rough cut: transcribed takes matched to the script's dialogue, the best take chosen for every line, the
chosen pieces laid end to end in script order as a Timeline (engine/domains/arts/film/timeline.py) to export or render.

Takes come as transcripts with times: the speakers tool's .json (who speaks when, diarized), or subtitle files
(.srt / .vtt from transcribe_audio / subtitles), each tied to its media file. For every script line the matcher looks
at windows of 1-3 consecutive transcript segments of every take and scores the word overlap (difflib ratio on
normalised words); the speaker name, when the transcript has names, must agree with the script's character or the
candidate loses points. The best score above the threshold wins; ties go to the take the user circled, then to the
later take (the usual habit of printing the last good take). Consecutive lines won by the same take with continuous
times are merged into one clip, so the actors' timing inside a take is kept. Lines no take covers are listed.
"""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from engine.domains.arts.film import FilmError
from engine.domains.arts.film.timeline import Clip, Timeline

MAX_TAKES = 200
MAX_WINDOW = 3


@dataclass
class Segment:
    start: float
    end: float
    text: str
    speaker: str = ""


@dataclass
class Take:
    media: str
    segments: list[Segment]
    label: str = ""
    circled: bool = False


def words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9']+", text)


def load_transcript(path: Path) -> tuple[list[Segment], str]:
    """Segments of a speakers .json or an .srt / .vtt; the media the transcript names ("" when unknown)."""
    if not path.is_file():
        raise FilmError(f"{path} does not exist")
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".json":
        from engine.assistant.speech.diarization.transcript import SpeakerTranscript

        try:
            transcript = SpeakerTranscript.from_json(text)
        except ValueError as exc:
            raise FilmError(f"{path.name}: {exc}") from exc
        names = {s.id: (s.name or s.label or s.id) for s in transcript.speakers}
        return ([Segment(u.start, u.end, u.text, names.get(u.speaker, u.speaker)) for u in transcript.utterances],
                transcript.source)
    from engine.formats.subtitles.cues import SubtitleError, parse_subtitles

    try:
        parsed = parse_subtitles(text)
    except SubtitleError as exc:
        raise FilmError(f"{path.name}: {exc}") from exc
    segments = []
    for cue in parsed.cues:
        body = " ".join(cue.text.split())
        speaker = ""
        match = re.match(r"^(?:<v\s+([^>]+)>|([A-Z][\w .'-]{0,30}):\s)", body)
        if match:
            speaker = (match.group(1) or match.group(2) or "").strip()
            body = body[match.end():].strip()
        segments.append(Segment(cue.start / 1000.0, cue.end / 1000.0, re.sub(r"<[^>]+>", "", body), speaker))
    return segments, ""


def _score(line_words: list[str], window_words: list[str]) -> float:
    if not line_words or not window_words:
        return 0.0
    matcher = difflib.SequenceMatcher(a=line_words, b=window_words, autojunk=False)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    recall = matched / len(line_words)
    precision = matched / len(window_words)
    return 0.7 * recall + 0.3 * precision


def _speaker_agrees(character: str, speaker: str) -> bool | None:
    if not speaker or re.fullmatch(r"(?i)(speaker|spk|speaker_)\s*_?\d+", speaker.strip()):
        return None                                        # anonymous diarization label: no evidence
    a, b = words(character), words(speaker)
    return bool(set(a) & set(b)) if a and b else None


def match_lines(lines: list[dict], takes: list[Take], threshold: float = 0.6) -> list[dict]:
    if not takes:
        raise FilmError("give at least one take with its transcript")
    if len(takes) > MAX_TAKES:
        raise FilmError(f"at most {MAX_TAKES} takes")
    results = []
    for line in lines:
        target = words(line["text"])
        candidates = []
        for take_index, take in enumerate(takes):
            for first in range(len(take.segments)):
                for size in range(1, MAX_WINDOW + 1):
                    window = take.segments[first:first + size]
                    if len(window) < size:
                        break
                    score = _score(target, words(" ".join(s.text for s in window)))
                    agreement = _speaker_agrees(line.get("character", ""), window[0].speaker)
                    if agreement is False:
                        score -= 0.25
                    if score >= threshold:
                        candidates.append((round(score, 4), 1 if take.circled else 0, take_index, first, size))
        if not candidates:
            results.append({**line, "take": None, "score": 0.0})
            continue
        score, _circled, take_index, first, size = max(candidates)
        window = takes[take_index].segments[first:first + size]
        alternatives = sorted({(round(c[0], 3), takes[c[2]].label or Path(takes[c[2]].media).name)
                               for c in candidates if c[2] != take_index}, reverse=True)[:3]
        results.append({**line, "take": take_index, "score": score, "start_s": window[0].start,
                        "end_s": window[-1].end, "heard": " ".join(s.text for s in window),
                        "alternatives": [{"take": name, "score": s} for s, name in alternatives]})
    return results


def build_cut(matches: list[dict], takes: list[Take], rate, pre_roll_s: float = 0.25, post_roll_s: float = 0.4,
              merge_gap_s: float = 1.5, name: str = "Rough cut") -> Timeline:
    from engine.domains.arts.film.timecode import parse_rate, seconds_to_frames

    rate = parse_rate(rate)
    timeline = Timeline(name=name, rate=rate)
    pieces: list[list] = []                                # [take, start_s, end_s]
    for match in matches:
        if match.get("take") is None:
            continue
        start = max(0.0, float(match["start_s"]) - pre_roll_s)
        end = float(match["end_s"]) + post_roll_s
        if pieces and pieces[-1][0] == match["take"] and 0 <= start - pieces[-1][2] <= merge_gap_s:
            pieces[-1][2] = max(pieces[-1][2], end)
        elif pieces and pieces[-1][0] == match["take"] and start < pieces[-1][2] and end > pieces[-1][1]:
            pieces[-1][2] = max(pieces[-1][2], end)        # overlapping handles of the same take
        else:
            pieces.append([match["take"], start, end])
    position = 0
    for take_index, start, end in pieces:
        take = takes[take_index]
        src_in, src_out = seconds_to_frames(start, rate), seconds_to_frames(end, rate)
        if src_out <= src_in:
            continue
        clip = Clip(take.media, src_in, src_out, position, "V1", take.label or Path(take.media).stem)
        timeline.clips.append(clip)
        position = clip.record_out
    if not timeline.clips:
        raise FilmError("no script line was found in the takes: check the transcripts, or lower the threshold")
    return timeline


def report(matches: list[dict], takes: list[Take], timeline: Timeline) -> dict:
    found = [m for m in matches if m.get("take") is not None]
    return {
        "lines": len(matches), "matched": len(found),
        "missing": [{"line": m["line"], "character": m.get("character"), "text": m["text"][:120]}
                    for m in matches if m.get("take") is None],
        "choices": [{"line": m["line"], "character": m.get("character"),
                     "take": takes[m["take"]].label or Path(takes[m["take"]].media).name,
                     "score": m["score"], "in_s": round(m["start_s"], 2), "out_s": round(m["end_s"], 2),
                     "alternatives": m.get("alternatives", [])} for m in found][:400],
        "timeline": timeline.summary(),
        "method": "word overlap of 1-3 transcript segments per line (difflib), speaker names checked when present; "
                  "ties: circled take, then the later take; same-take neighbours merged",
    }


def takes_from_arguments(raw: list, resolve) -> list[Take]:
    """[{media, transcript, label?, circled?}] -> Takes (resolve: text -> Path)."""
    takes = []
    for index, item in enumerate(raw or [], 1):
        if not isinstance(item, dict) or not item.get("transcript"):
            raise FilmError(f"take {index}: give its transcript (.json from speakers, .srt or .vtt)")
        segments, named_media = load_transcript(resolve(str(item["transcript"])))
        media = str(item.get("media") or named_media or "")
        if not media:
            raise FilmError(f"take {index}: give the media file of the take")
        media_path = resolve(media)
        takes.append(Take(str(media_path), segments, str(item.get("label") or media_path.stem),
                          bool(item.get("circled"))))
    return takes


def matches_json(matches: list[dict]) -> str:
    return json.dumps(matches, ensure_ascii=False, indent=1)
