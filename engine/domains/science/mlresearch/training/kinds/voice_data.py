"""
The recordings of a voice run (standard library only: scripts/training/voice_worker.py imports it in the training
Python). A dataset is a folder with either

  metadata.csv   one clip per line, "|"-separated: <clip id>|<transcript> (or <clip id>|<speaker>|<transcript>),
                 the audio in wavs/ (or wav/, or beside the file) as <clip id> or <clip id>.wav (the LJSpeech layout
                 the Piper trainer reads)
  train.jsonl    {"audio" | "path" | "file": <WAV path, absolute or relative to the folder>,
                  "text" | "transcript" | "sentence": <what is said>}

Only WAV files are read (their length from the header, the audio is never loaded); every clip without audio, without
a transcript, outside the dataset folder (the sandboxed run reads only that folder), not a WAV, or outside
MIN_CLIP_S..MAX_CLIP_S is counted with its reason and left out.
"""

from __future__ import annotations

import csv
import json
import wave
from collections import Counter
from pathlib import Path

METADATA, JSONL = "metadata.csv", "train.jsonl"
AUDIO_FOLDERS = ("wavs", "wav", "audio")
AUDIO_KEYS, TEXT_KEYS = ("audio", "path", "file"), ("text", "transcript", "sentence")
MIN_CLIP_S, MAX_CLIP_S = 0.5, 20.0
MIN_CLIPS, MIN_TOTAL_S = 20, 60.0
GOOD_TOTAL_S = 30 * 60.0               # under half an hour of speech the voice keeps much of its base


def audio_folder(folder: Path) -> Path:
    return next((folder / name for name in AUDIO_FOLDERS if (folder / name).is_dir()), folder)


def _clip_path(audio_dir: Path, clip: str) -> Path:
    path = audio_dir / clip
    return path if path.suffix.lower() == ".wav" or path.is_file() else audio_dir / f"{clip}.wav"


def clips(folder: Path) -> list[dict]:
    """Every clip the dataset names: {"audio": path, "text": transcript} (not checked yet)."""
    folder = Path(folder)
    if (folder / METADATA).is_file():
        audio_dir = audio_folder(folder)
        with (folder / METADATA).open(encoding="utf-8", newline="") as handle:
            return [{"audio": str(_clip_path(audio_dir, row[0].strip())), "text": row[-1].strip()}
                    for row in csv.reader(handle, delimiter="|") if len(row) >= 2 and row[0].strip()]
    found = []
    if (folder / JSONL).is_file():
        for line in (folder / JSONL).read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(line) if line.strip() else None
            except ValueError:
                record = None
            if not isinstance(record, dict):
                continue
            audio = next((str(record[key]) for key in AUDIO_KEYS if record.get(key)), "")
            text = next((str(record[key]).strip() for key in TEXT_KEYS if record.get(key)), "")
            if audio:
                path = Path(audio).expanduser()
                found.append({"audio": str(path if path.is_absolute() else folder / path), "text": text})
    return found


def seconds(path: Path) -> tuple[float, int]:
    """(length in seconds, sample rate) from a WAV header; ValueError when it is not a readable WAV."""
    try:
        with wave.open(str(path), "rb") as audio:
            rate = audio.getframerate()
            return audio.getnframes() / float(rate or 1), rate
    except (wave.Error, EOFError) as exc:
        raise ValueError(f"not a WAV file ({exc})") from None


def checked(folder: Path) -> tuple[list[dict], Counter, Counter]:
    """(the usable clips with their seconds, the reasons of the others, the sample rates seen)."""
    usable, dropped, rates = [], Counter(), Counter()
    root = Path(folder).resolve()
    for clip in clips(folder):
        path = Path(clip["audio"])
        if not path.resolve().is_relative_to(root):
            dropped["outside the dataset folder (the run reads only that folder)"] += 1
            continue
        if not clip["text"]:
            dropped["no transcript"] += 1
            continue
        if not path.is_file():
            dropped["audio file missing"] += 1
            continue
        try:
            length, rate = seconds(path)
        except (OSError, ValueError):
            dropped["not a WAV file (convert it to WAV first)"] += 1
            continue
        if not MIN_CLIP_S <= length <= MAX_CLIP_S:
            dropped[f"shorter than {MIN_CLIP_S} s or longer than {MAX_CLIP_S:.0f} s"] += 1
            continue
        rates[rate] += 1
        usable.append({**clip, "seconds": round(length, 3), "rate": rate})
    return usable, dropped, rates


def facts(folder: Path) -> dict:
    """What the plan needs of the recordings: clips, total length, sample rates, the drops."""
    usable, dropped, rates = checked(folder)
    total = sum(clip["seconds"] for clip in usable)
    return {"clips": len(usable), "total_s": round(total, 1), "rates": {str(rate): n for rate, n in rates.items()},
            "dropped": dict(dropped), "layout": METADATA if (Path(folder) / METADATA).is_file() else JSONL}


def write_metadata(usable: list[dict], path: Path) -> Path:
    """The usable clips as the Piper trainer's metadata.csv (absolute audio paths: any audio folder works)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="|", quoting=csv.QUOTE_NONE, escapechar="\\")
        for clip in usable:
            writer.writerow([clip["audio"], clip["text"].replace("|", " ").replace("\n", " ")])
    return path
