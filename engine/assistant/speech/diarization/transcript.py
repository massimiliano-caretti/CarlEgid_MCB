"""
The speaker transcript: speech segments (faster-whisper) joined with diarization turns, then named.

Assignment (assign_speakers): every recognised word (or the whole segment when the engine gave no word times) goes to
the diarization turn it overlaps most (the nearest turn when it overlaps none); consecutive words of the same speaker
inside one segment form an utterance, so a segment where the speaker changes is split there. Speakers are numbered in
order of first appearance: "Speaker 1", "Speaker 2"...

Names, three ways (the item's rule: never applied silently unless the user said it):
  (a) the user says it: rename({"Speaker 1": "Interviewer"}) - the key may be the label, the id (S1), the number or
      the current name;
  (b) voice enrollment: the speaker's mean embedding is compared (cosine) with the voices the user enrolled; the best
      one-to-one matches above the threshold name the speaker, marked name_source "voice" and listed in the result;
  (c) the context: "thanks Marco" / "grazie Marco" names the previous other speaker, "hi Marco" / "Marco, what do
      you think" the next one, "my name is Marco" / "mi chiamo Marco" the speaker; these are only SUGGESTIONS stored
      in the transcript and shown to the user, applied through (a) after the user confirms.

Anonymisation: every real name (speaker names and extra names) -> a pseudonym ("Person A"...), in the speaker list
and in the text (whole words, any case); the map is returned so it can be kept apart from the anonymised file.
"""

from __future__ import annotations

import bisect
import json
import re
import string
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

import numpy as np

FORMAT_ID = "carlegid-speakers"
VERSION = 1
NEAREST_TURN_MAX_S = 2.0          # a word outside every turn joins the nearest one only when it is this close
MAX_SUGGESTIONS = 20


@dataclass
class Speaker:
    id: str                       # "S1"
    label: str                    # "Speaker 1"
    name: str = ""                # given by the user or by a voice match
    name_source: str = ""         # "" | "user" | "voice"
    voice_score: float | None = None

    @property
    def shown(self) -> str:
        return self.name or self.label


@dataclass
class Utterance:
    start: float
    end: float
    speaker: str                  # Speaker.id ("" = no speaker could be assigned)
    text: str


@dataclass
class SpeakerTranscript:
    source: str = ""
    backend: str = ""
    duration_s: float = 0.0
    speakers: list[Speaker] = field(default_factory=list)
    utterances: list[Utterance] = field(default_factory=list)
    suggestions: list[dict[str, Any]] = field(default_factory=list)
    anonymized: bool = False

    # -- access -----------------------------------------------------------------------------------------------------

    def speaker(self, speaker_id: str) -> Speaker | None:
        return next((s for s in self.speakers if s.id == speaker_id), None)

    def shown(self, speaker_id: str) -> str:
        speaker = self.speaker(speaker_id)
        return speaker.shown if speaker else "Unknown speaker"

    def find(self, key: str) -> Speaker | None:
        """A speaker by label ("Speaker 1"), id ("S1"), number ("1") or current name, case-insensitive."""
        wanted = " ".join(str(key).split()).casefold()
        if not wanted:                                # an empty key is no speaker (it matched Speaker 1's empty name)
            return None
        for speaker in self.speakers:
            number = speaker.id[1:]
            if wanted in (speaker.label.casefold(), speaker.id.casefold(), number, speaker.name.casefold()):
                return speaker
        return None

    # -- JSON -------------------------------------------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {"format": FORMAT_ID, "version": VERSION, "source": self.source, "backend": self.backend,
                "duration_s": round(self.duration_s, 3), "anonymized": self.anonymized,
                "speakers": [asdict(s) for s in self.speakers],
                "utterances": [{"start": round(u.start, 3), "end": round(u.end, 3), "speaker": u.speaker,
                                "text": u.text} for u in self.utterances],
                "suggestions": self.suggestions}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=1)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SpeakerTranscript":
        if not isinstance(data, dict) or data.get("format") != FORMAT_ID:
            raise ValueError("not a CarlEgid speaker transcript (the .json written by the speakers tool)")
        try:
            speakers = [Speaker(id=str(s["id"]), label=str(s.get("label") or s["id"]), name=str(s.get("name") or ""),
                                name_source=str(s.get("name_source") or ""), voice_score=s.get("voice_score"))
                        for s in data.get("speakers") or []]
            utterances = [Utterance(float(u["start"]), float(u["end"]), str(u.get("speaker") or ""),
                                    str(u.get("text") or "")) for u in data.get("utterances") or []]
            return cls(source=str(data.get("source") or ""), backend=str(data.get("backend") or ""),
                       duration_s=float(data.get("duration_s") or 0), speakers=speakers, utterances=utterances,
                       suggestions=list(data.get("suggestions") or []), anonymized=bool(data.get("anonymized")))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:        # an edited file: one clear error
            raise ValueError(f"the speaker transcript is damaged ({type(exc).__name__}: {exc})") from exc

    @classmethod
    def from_json(cls, text: str) -> "SpeakerTranscript":
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"the speaker transcript is not valid JSON: {exc}") from exc
        return cls.from_dict(data)

    def turns(self) -> list[tuple[float, float, str]]:
        """Consecutive utterances of one speaker joined: (start, end, speaker id) - the RTTM / tier view."""
        joined: list[list] = []
        for utterance in self.utterances:
            if joined and joined[-1][2] == utterance.speaker and utterance.start - joined[-1][1] < 1.0:
                joined[-1][1] = max(joined[-1][1], utterance.end)
            else:
                joined.append([utterance.start, utterance.end, utterance.speaker])
        return [(start, end, speaker) for start, end, speaker in joined]


# --------------------------------------------------------------------------- #
# Assignment
# --------------------------------------------------------------------------- #

def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


class _TurnIndex:
    """
    The sorted turns with their starts and the running maximum of their ends: the turns a time range can touch are
    found by bisection instead of a scan of every turn (a three-hour meeting has tens of thousands of words and
    thousands of turns). Same answers as a full scan, ties included (the lowest index wins).
    """

    def __init__(self, turns: list[tuple[float, float, int]]):
        self.turns = turns
        self.starts = [t0 for t0, _t1, _s in turns]
        self.max_end: list[float] = []
        running = float("-inf")
        for _t0, t1, _s in turns:
            running = max(running, t1)
            self.max_end.append(running)

    def _touching(self, low: float, high: float, closed: bool) -> list[int]:
        """Indexes (ascending) of the turns with start < high (<= when closed) and end > low (>= when closed)."""
        top = bisect.bisect_right(self.starts, high) if closed else bisect.bisect_left(self.starts, high)
        found = []
        index = top - 1
        while index >= 0 and (self.max_end[index] >= low if closed else self.max_end[index] > low):
            t1 = self.turns[index][1]
            if t1 >= low if closed else t1 > low:
                found.append(index)
            index -= 1
        return found[::-1]

    def speaker_at(self, start: float, end: float) -> int | None:
        best, best_overlap = None, 0.0
        for index in self._touching(start, end, closed=False):
            t0, t1, speaker = self.turns[index]
            overlap = _overlap(start, end, t0, t1)
            if overlap > best_overlap:
                best, best_overlap = speaker, overlap
        if best is not None:
            return best
        middle = (start + end) / 2
        nearest, distance = None, None
        for index in self._near(middle):
            t0, t1, speaker = self.turns[index]
            gap = min(abs(middle - t0), abs(middle - t1))
            if distance is None or gap < distance:
                nearest, distance = speaker, gap
        if nearest is None or distance > NEAREST_TURN_MAX_S:
            return None
        return nearest

    def _near(self, middle: float) -> list[int]:
        """Indexes (ascending) of every turn with an edge within NEAREST_TURN_MAX_S of middle (or containing it)."""
        low, high = middle - NEAREST_TURN_MAX_S, middle + NEAREST_TURN_MAX_S
        return self._touching(low, high, closed=True)


def _pieces(segment) -> list[tuple[float, float, str]]:
    """The timed pieces of one segment: its words when the engine gave them, else the whole segment."""
    if isinstance(segment, dict):
        start, end, text, words = segment["start"], segment["end"], segment["text"], segment.get("words")
    else:
        start, end, text = segment[0], segment[1], segment[2]
        words = segment[3] if len(segment) > 3 else None
    if words:
        return [(float(w[0]), float(w[1]), str(w[2])) for w in words if str(w[2]).strip()]
    return [(float(start), float(end), str(text))]


def assign_speakers(segments: Iterable, turns: Iterable[tuple[float, float, int]], source: str = "",
                    backend: str = "") -> SpeakerTranscript:
    """
    Speech segments [(start, end, text[, words])] or dicts with the same keys (words = [(start, end, word)]) and
    diarization turns [(start, end, raw speaker)] -> a SpeakerTranscript (speakers numbered by first appearance).
    """
    turns = sorted((float(t0), float(t1), int(s)) for t0, t1, s in turns)
    index = _TurnIndex(turns)
    utterances: list[tuple[float, float, int | None, list[str]]] = []
    for segment in segments:
        current = None
        for start, end, word in _pieces(segment):
            speaker = index.speaker_at(start, end)
            if current is not None and current[2] == speaker:
                current[1] = end
                current[3].append(word)
            else:
                current = [start, end, speaker, [word]]
                utterances.append(current)
    numbering: dict[int, str] = {}
    result = SpeakerTranscript(source=source, backend=backend)
    for start, end, raw, words in utterances:
        text = " ".join("".join(words).split()) if any(w[:1].isspace() for w in words) else " ".join(
            " ".join(words).split())
        if not text:
            continue
        if raw is not None and raw not in numbering:
            numbering[raw] = f"S{len(numbering) + 1}"
            result.speakers.append(Speaker(numbering[raw], f"Speaker {len(numbering)}"))
        result.utterances.append(Utterance(start, end, numbering.get(raw, ""), text))
    ends = [u.end for u in result.utterances] + [t[1] for t in turns]
    result.duration_s = max(ends, default=0.0)
    return result


def raw_speaker_map(transcript: SpeakerTranscript, turns: Iterable[tuple[float, float, int]]) -> dict[int, str]:
    """Raw diarization speaker -> transcript id (by the overlap of their time), for the voice matching."""
    votes: dict[tuple[int, str], float] = {}
    for t0, t1, raw in turns:
        for utterance in transcript.utterances:
            if utterance.speaker:
                overlap = _overlap(t0, t1, utterance.start, utterance.end)
                if overlap:
                    votes[(int(raw), utterance.speaker)] = votes.get((int(raw), utterance.speaker), 0.0) + overlap
    mapping: dict[int, str] = {}
    for (raw, speaker_id), _ in sorted(votes.items(), key=lambda item: -item[1]):
        if raw not in mapping and speaker_id not in mapping.values():
            mapping[raw] = speaker_id
    return mapping


# --------------------------------------------------------------------------- #
# Names: the user, voice enrollment, suggestions from the context
# --------------------------------------------------------------------------- #

def rename(transcript: SpeakerTranscript, names: dict[str, str]) -> list[str]:
    """Applies the user's names {label / id / number / old name: new name}; returns the keys that matched nothing."""
    unknown = []
    for key, name in (names or {}).items():
        speaker = transcript.find(key)
        if speaker is None:
            unknown.append(str(key))
            continue
        speaker.name = " ".join(str(name or "").split())
        speaker.name_source = "user" if speaker.name else ""
        speaker.voice_score = None
    if not unknown:
        named = {s.name.casefold() for s in transcript.speakers if s.name}
        transcript.suggestions = [s for s in transcript.suggestions if str(s.get("name", "")).casefold() not in named]
    return unknown


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    a, b = np.asarray(a, dtype=np.float64).ravel(), np.asarray(b, dtype=np.float64).ravel()
    if a.shape != b.shape or not a.size:
        return -1.0
    norm = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b / norm) if norm else -1.0


def match_voices(centroids: dict[str, np.ndarray], voices: dict[str, np.ndarray], threshold: float) -> dict[str, tuple[str, float]]:
    """
    Speaker id -> (enrolled name, similarity): the best one-to-one pairs (greedy on the cosine similarity) at or above
    the threshold. A name is given to one speaker at most and a speaker gets one name at most.
    """
    pairs = sorted(((cosine(vector, print_), speaker, name) for speaker, vector in centroids.items()
                    for name, print_ in voices.items()), reverse=True)
    matches: dict[str, tuple[str, float]] = {}
    used: set[str] = set()
    for score, speaker, name in pairs:
        if score < threshold:
            break
        if speaker in matches or name in used:
            continue
        matches[speaker] = (name, round(score, 3))
        used.add(name)
    return matches


def apply_voice_matches(transcript: SpeakerTranscript, matches: dict[str, tuple[str, float]]) -> None:
    for speaker_id, (name, score) in matches.items():
        speaker = transcript.speaker(speaker_id)
        if speaker is not None and speaker.name_source != "user":
            speaker.name, speaker.name_source, speaker.voice_score = name, "voice", score


NAME = r"([A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ'’]+(?: [A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ'’]+)?)"
# Words that start a sentence with a capital and are not names
NOT_NAMES = frozenset("""
i you we he she they it this that the a an and but so ok okay yes no well now then here there everyone everybody all
io tu lui lei noi voi loro questo questa quello quella il lo la gli le un una e ma allora ok sì si no bene ora poi
qui qua tutti tutte ragazzi signori signore dottore professore professoressa
je tu il elle nous vous ils elles le la les et mais oui non bien
yo tú él ella nosotros vosotros ellos el los las y pero sí bueno
ich du er sie wir ihr der die das und aber ja nein gut
""".split())
# (pattern, which speaker the name belongs to: "self" = the one talking, "previous" / "next" = the other one before /
# after). Multilingual user speech: keep every form and add other languages to the same patterns
CONTEXT_PATTERNS = (
    (re.compile(r"(?i:\b(?:my name is|i'm called|mi chiamo|il mio nome è|sono|je m'appelle|me llamo|ich heiße)),?\s+"
                + NAME), "self"),
    (re.compile(r"(?i:\b(?:thanks|thank you|grazie|merci|gracias|danke)(?: (?:a|to|mille|so much|very much))?),?\s+"
                + NAME), "previous"),
    (re.compile(r"(?i:\b(?:hi|hello|welcome|ciao|buongiorno|buonasera|benvenut[oa]|salve|bonjour|hola|hallo)"
                r"(?: (?:to|a))?),?\s+" + NAME), "next"),
    (re.compile(r"(?:^|[.?!]\s+)" + NAME + r",\s+(?i:what|how|why|do|can|could|would|tell|cosa|come|perché|puoi|"
                r"potresti|che ne|dicci|raccontaci)\b"), "next"),
)


def _other(transcript: SpeakerTranscript, index: int, step: int) -> str:
    speaker = transcript.utterances[index].speaker
    position = index + step
    while 0 <= position < len(transcript.utterances):
        other = transcript.utterances[position].speaker
        if other and other != speaker:
            return other
        position += step
    return ""


def suggest_names(transcript: SpeakerTranscript) -> list[dict[str, Any]]:
    """
    Name suggestions read from what is said (never applied: the user confirms them). Each one: speaker id, label, name,
    votes, the first evidence (time and quoted words). Names already given and speakers already named are skipped.
    """
    named = {s.name.casefold() for s in transcript.speakers if s.name}
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for index, utterance in enumerate(transcript.utterances):
        for pattern, whose in CONTEXT_PATTERNS:
            for match in pattern.finditer(utterance.text):
                name = match.group(1).strip(string.punctuation + " ’")
                if name.split()[0].casefold() in NOT_NAMES or name.casefold() in named:
                    continue
                speaker_id = utterance.speaker if whose == "self" else _other(transcript, index,
                                                                               -1 if whose == "previous" else 1)
                speaker = transcript.speaker(speaker_id)
                if speaker is None or speaker.name:
                    continue
                entry = found.setdefault((speaker_id, name), {"speaker": speaker_id, "label": speaker.label,
                                                              "name": name, "votes": 0, "time": round(utterance.start, 1),
                                                              "evidence": match.group(0).strip()[:120]})
                entry["votes"] += 1
    ranked = sorted(found.values(), key=lambda s: (-s["votes"], s["time"]))
    return ranked[:MAX_SUGGESTIONS]


# --------------------------------------------------------------------------- #
# Anonymisation
# --------------------------------------------------------------------------- #

def pseudonym(index: int) -> str:
    letters = string.ascii_uppercase
    tag = letters[index % 26] + (str(index // 26) if index >= 26 else "")
    return f"Person {tag}"


def anonymize(transcript: SpeakerTranscript, pseudonyms: dict[str, str] | None = None,
              extra_names: Iterable[str] = ()) -> dict[str, str]:
    """
    Replaces the real names with pseudonyms in the speakers and in the text (in place); returns {real: pseudonym}.
    Unnamed speakers become pseudonyms too, so the file shows no "Speaker N" next to "Person A".
    """
    mapping: dict[str, str] = {str(k).strip(): str(v).strip() for k, v in (pseudonyms or {}).items()
                               if str(k).strip() and str(v).strip()}
    taken = set(mapping.values())
    counter = 0

    def fresh() -> str:
        nonlocal counter
        while pseudonym(counter) in taken:
            counter += 1
        taken.add(pseudonym(counter))
        return pseudonym(counter)

    for speaker in transcript.speakers:
        real = speaker.name
        if real:
            mapping.setdefault(real, fresh())
            speaker.name = mapping[real]
        else:
            speaker.name = fresh()
            mapping[speaker.label] = speaker.name
        speaker.name_source, speaker.voice_score = "pseudonym", None
    for name in extra_names or ():
        name = " ".join(str(name).split())
        if name and name not in mapping:
            mapping[name] = fresh()
    real_names = sorted((k for k in mapping if not re.fullmatch(r"Speaker \d+", k)), key=len, reverse=True)
    if real_names:
        pattern = re.compile(r"(?<!\w)(" + "|".join(re.escape(n) for n in real_names) + r")(?!\w)", re.IGNORECASE)
        folded = {k.casefold(): v for k, v in mapping.items()}
        for utterance in transcript.utterances:
            utterance.text = pattern.sub(lambda m: folded.get(m.group(1).casefold(), m.group(1)), utterance.text)
    transcript.suggestions = []
    transcript.anonymized = True
    return mapping
