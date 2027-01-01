"""
Audio helpers of the `speech` capability (runtime/speech.py): the pieces of a long text, joining their WAV files,
the waveform the studio page draws, MP3 through ffmpeg, and the checks of a sample a cloned voice is made from.

  pieces(text)                 [(piece, pause_after_s)]: paragraphs kept (a longer pause), each split by sentence
                               (engine/sandbox/helpers/voice_clone.split_text, the splitting the saved voices use)
  marked_pieces(text)          [(piece, pause_after_s, ends_paragraph)]: the same, with the script's pause markers
                               honoured: '[pause 1s]', '[pause 500ms]', '[pause 1.5]', '[pause]' (PAUSE_S), also
                               '[pausa 1s]'; the marker is never read aloud, the silence is added when the pieces are
                               joined (at most MAX_PAUSE_S; a marker at the very start of the text is dropped)
  join(wavs, pauses)           one 16-bit mono WAV (pieces of another rate or width are converted)
  info(wav)                    (duration_s, sample_rate)
  spans(wavs, pauses, ends)    [[start_s, end_s]] of each paragraph in join(wavs, pauses) (its pauses left out): the
                               page regenerates one paragraph with them (ends: marked_pieces' paragraph ends; without
                               them a pause of PARAGRAPH_PAUSE_S closes a paragraph)
  splice(base, start, end, new)  base with start..end replaced by new (at base's rate): one paragraph said again
  placed(wav, parts, seconds)  a silent track `seconds` long with the wav's [start, end] parts laid at their times
                               (the animated explanation's narration under its video, kinds/explainer.py)
  peaks(wav, count)            `count` loudness values 0..1 (the page's waveform: the page cannot read the audio file
                               itself, its policy allows no fetch)
  to_mp3(wav)                  MP3 bytes, None when ffmpeg is missing or fails
  check_sample(name, type, data)   the sample as a 24 kHz mono WAV of at most SAVED_SECONDS (the format of the
                               save_voice tool), else RuntimeRefused: type and signature, 5-60 s of sound
ffmpeg runs in the conversion sandbox of engine/formats/common/programs.py (no network, a throw-away folder, limits):
a sample is a file the viewer gave.
"""

from __future__ import annotations

import io
import re
import tempfile
import wave
from pathlib import Path

import numpy as np

from engine.assistant.artifacts.runtime.access import RuntimeRefused
from engine.core.i18n import msg

SENTENCE_PAUSE_S = 0.25
PARAGRAPH_PAUSE_S = 0.6
PAUSE_S = 1.0                         # '[pause]' with no length
MAX_PAUSE_S = 10.0
PEAKS = 160
MIN_SAMPLE_S, MAX_SAMPLE_S = 5.0, 60.0
SAVED_SECONDS = 30                    # what save_voice keeps of a sample (Chatterbox needs a few seconds)
SAVED_RATE = 24000
MAX_SAMPLE_BYTES = 15 * 1024 * 1024
CONVERT_TIMEOUT_S = 120
SAMPLE_TYPES = {
    "audio/wav": (b"RIFF",), "audio/x-wav": (b"RIFF",), "audio/wave": (b"RIFF",),
    "audio/mpeg": (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"), "audio/mp3": (b"ID3", b"\xff\xfb", b"\xff\xf3"),
    "audio/ogg": (b"OggS",), "audio/webm": (b"\x1a\x45\xdf\xa3",), "video/webm": (b"\x1a\x45\xdf\xa3",),
    "audio/flac": (b"fLaC",), "audio/x-flac": (b"fLaC",), "audio/mp4": (), "audio/x-m4a": (), "audio/aac": (),
}
_PARAGRAPH = re.compile(r"\n\s*\n+")
# a pause marker of the script: [pause 1s], [pause 500ms], [pause 1.5], [pause], [pausa 2 s] (assets/voice_words.js)
PAUSE_MARK = re.compile(r"\[\s*(?:pause|pausa)(?:\s*[:=]?\s*(\d{1,3}(?:[.,]\d{1,3})?)\s*(ms|s|sec|secs|seconds|secondi)?)?\s*\]",
                        re.I)


# ----- splitting and joining --------------------------------------------------------------------------------------

def _short(piece: str, limit: int) -> list[str]:
    """A piece longer than `limit` (one long sentence) cut at commas, else at spaces."""
    if len(piece) <= limit:
        return [piece]
    out, current = [], ""
    for word in re.split(r"(?<=[,;])\s+|\s+", piece):
        if current and len(current) + len(word) + 1 > limit:
            out.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    return out + ([current] if current else [])


def pause_seconds(match: re.Match) -> float:
    """The silence a pause marker asks for, in seconds (0..MAX_PAUSE_S)."""
    if not match.group(1):
        return PAUSE_S
    value = float(match.group(1).replace(",", "."))
    if (match.group(2) or "").lower() == "ms":
        value /= 1000
    return round(min(MAX_PAUSE_S, max(0.0, value)), 3)


def _sentences(text: str, limit: int) -> list[str]:
    from engine.sandbox.helpers.voice_clone import split_text

    parts = [part for part in split_text(" ".join(text.split())) if part.strip()]
    if limit:
        parts = [short for part in parts for sentence in re.split(r"(?<=[.!?;:])\s+", part)
                 for short in _short(sentence, limit)]
    return parts


def marked_pieces(text: str, limit: int = 0) -> list[tuple[str, float, bool]]:
    """(piece, pause after it, whether it ends its paragraph): paragraphs, then sentence groups
    (voice_clone.split_text); limit > 0 cuts longer pieces again (a saved voice on the CPU must say each piece within
    its worker's time limit). A pause marker ends the piece before it and sets the silence after it."""
    found: list[list] = []
    for paragraph in _PARAGRAPH.split(str(text or "")):
        start, at, ends_spoken = len(found), 0, False
        for match in [*PAUSE_MARK.finditer(paragraph), None]:
            parts = _sentences(paragraph[at:match.start() if match else len(paragraph)], limit)
            found += [[part, SENTENCE_PAUSE_S, False] for part in parts]
            if match is None:
                ends_spoken = bool(parts)
                break
            at = match.end()
            if not found:                     # a marker first in the text: no silence before the first word
                continue
            seconds = pause_seconds(match)
            # after a piece the marker's silence replaces the sentence pause; after another pause it is added
            found[-1][1] = seconds if parts else round(min(MAX_PAUSE_S, found[-1][1] + seconds), 3)
        if len(found) > start:
            found[-1][2] = True
            found[-1][1] = PARAGRAPH_PAUSE_S if ends_spoken else max(found[-1][1], PARAGRAPH_PAUSE_S)
    return [(piece, pause, end) for piece, pause, end in found]


def pieces(text: str, limit: int = 0) -> list[tuple[str, float]]:
    """(piece, pause after it): marked_pieces without the paragraph ends."""
    return [(piece, pause) for piece, pause, _ in marked_pieces(text, limit)]


def _chunks(wav: bytes) -> tuple[dict, bytes]:
    """The fmt fields and the data of a RIFF / WAVE file (the wave module reads integer PCM only; Chatterbox writes
    32-bit float: format 3, or WAVE_FORMAT_EXTENSIBLE carrying it)."""
    if len(wav) < 12 or wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
        raise ValueError("not a WAV file")
    view, position, fmt, data = memoryview(wav), 12, None, None
    while position + 8 <= len(wav):
        name, size = bytes(view[position:position + 4]), int.from_bytes(view[position + 4:position + 8], "little")
        body = bytes(view[position + 8:position + 8 + size])
        if name == b"fmt " and size >= 16:
            tag = int.from_bytes(body[0:2], "little")
            if tag == 0xFFFE and size >= 26:
                tag = int.from_bytes(body[24:26], "little")          # the sub-format's first two bytes
            fmt = {"tag": tag, "channels": int.from_bytes(body[2:4], "little"),
                   "rate": int.from_bytes(body[4:8], "little"), "bits": int.from_bytes(body[14:16], "little")}
        elif name == b"data":
            data = body
        position += 8 + size + (size & 1)
    if fmt is None or data is None or not fmt["rate"] or not fmt["channels"]:
        raise ValueError("a WAV file without its format or data")
    return fmt, data


DTYPES = {(1, 8): (np.uint8, 128.0, 128.0), (1, 16): ("<i2", 0.0, 32768.0), (1, 32): ("<i4", 0.0, 2147483648.0),
          (3, 32): ("<f4", 0.0, 1.0), (3, 64): ("<f8", 0.0, 1.0)}


def _samples(wav: bytes) -> tuple[np.ndarray, int]:
    """Mono float samples -1..1 and the rate of a WAV (integer PCM 8 / 16 / 24 / 32 bits, float 32 / 64)."""
    fmt, frames = _chunks(wav)
    key, channels = (fmt["tag"], fmt["bits"]), fmt["channels"]
    if key == (1, 24):
        raw = np.frombuffer(frames[: len(frames) // 3 * 3], dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        data = ((raw[:, 0] | (raw[:, 1] << 8) | (raw[:, 2] << 16)) << 8 >> 8).astype(np.float32) / 8388608
    elif key in DTYPES:
        dtype, offset, scale = DTYPES[key]
        width = np.dtype(dtype).itemsize
        data = (np.frombuffer(frames[: len(frames) // width * width], dtype=dtype).astype(np.float32) - offset) / scale
    else:
        raise ValueError(f"unsupported WAV format {fmt['tag']} with {fmt['bits']} bits")
    if channels > 1:
        data = data[: len(data) // channels * channels].reshape(-1, channels).mean(axis=1)
    return np.nan_to_num(data), fmt["rate"]


def _resample(data: np.ndarray, rate: int, target: int) -> np.ndarray:
    if rate == target or not len(data):
        return data
    count = max(1, int(round(len(data) * target / rate)))
    return np.interp(np.linspace(0, len(data) - 1, count), np.arange(len(data)), data).astype(np.float32)


def encode(data: np.ndarray, rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(int(rate))
        target.writeframes((np.clip(data, -1, 1) * 32767).astype("<i2").tobytes())
    return buffer.getvalue()


def join(wavs: list[bytes], pauses: list[float] | None = None) -> bytes:
    """One WAV at the rate of the first piece, a pause after each piece but the last."""
    if not wavs:
        raise ValueError("nothing to join")
    first, rate = _samples(wavs[0])
    parts: list[np.ndarray] = []
    for index, wav in enumerate(wavs):
        data, own = (first, rate) if index == 0 else _samples(wav)
        parts.append(_resample(data, own, rate))
        if index < len(wavs) - 1:
            pause = (pauses or [])[index] if pauses and index < len(pauses) else SENTENCE_PAUSE_S
            parts.append(np.zeros(int(rate * max(0.0, pause)), dtype=np.float32))
    return encode(np.concatenate(parts), rate)


def spans(wavs: list[bytes], pauses: list[float], ends: list[bool] | None = None) -> list[list[float]]:
    """Each paragraph's [start, end] in seconds in join(wavs, pauses): a piece that ends its paragraph (`ends`, else a
    piece followed by a paragraph pause), or the last one, closes it; the pauses inside a paragraph stay in it."""
    found: list[list[float]] = []
    at, start = 0.0, None
    for index, wav in enumerate(wavs):
        start = at if start is None else start
        at += info(wav)[0]
        pause = pauses[index] if index < len(pauses) else PARAGRAPH_PAUSE_S
        closes = ends[index] if ends is not None and index < len(ends) else pause >= PARAGRAPH_PAUSE_S
        if closes or index == len(wavs) - 1:
            found.append([round(start, 3), round(at, 3)])
            start = None
        at += pause if index < len(wavs) - 1 else 0.0
    return found


def splice(base: bytes, start: float, end: float, new: bytes) -> tuple[bytes, float]:
    """(base with its start..end seconds replaced by `new`, how long `new` lasts in seconds). The 16-bit mono base
    join() writes is cut as bytes, so the rest of the audio stays exactly as it was."""
    fmt, frames = _chunks(base)
    data, rate = _samples(base)
    piece, own = _samples(new)
    piece = _resample(piece, own, rate)
    first, last = (max(0, min(len(data), int(round(second * rate)))) for second in (start, end))
    if last <= first:
        raise ValueError("an empty span")
    if (fmt["tag"], fmt["bits"], fmt["channels"]) != (1, 16, 1):
        return encode(np.concatenate([data[:first], piece, data[last:]]), rate), len(piece) / rate
    body = (np.clip(piece, -1, 1) * 32767).astype("<i2").tobytes()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(int(rate))
        target.writeframes(frames[:first * 2] + body + frames[last * 2:])
    return buffer.getvalue(), len(piece) / rate


def placed(wav: bytes, parts: list[tuple[float, float, float]], seconds: float) -> bytes:
    """A 16-bit mono WAV `seconds` long, silent but for each (at, start, end): wav's start..end seconds laid at `at`
    (cut where the track ends)."""
    data, rate = _samples(wav)
    track = np.zeros(max(1, int(round(seconds * rate))), dtype=np.float32)
    for at, start, end in parts:
        piece = data[max(0, int(round(start * rate))):max(0, int(round(end * rate)))]
        first = max(0, int(round(at * rate)))
        room = max(0, min(len(piece), len(track) - first))
        track[first:first + room] = piece[:room]
    return encode(track, rate)


def info(wav: bytes) -> tuple[float, int]:
    fmt, frames = _chunks(wav)
    frame_bytes = max(1, fmt["channels"] * max(1, fmt["bits"] // 8))
    return len(frames) / frame_bytes / fmt["rate"], fmt["rate"]


def peaks(wav: bytes, count: int = PEAKS) -> list[float]:
    data, _ = _samples(wav)
    if not len(data):
        return [0.0] * count
    edges = np.linspace(0, len(data), count + 1).astype(int)
    values = [float(np.abs(data[a:b]).max()) if b > a else 0.0 for a, b in zip(edges[:-1], edges[1:])]
    top = max(values) or 1.0
    return [round(value / top, 3) for value in values]


# ----- ffmpeg ------------------------------------------------------------------------------------------------------

def ffmpeg() -> str | None:
    from engine.core.platform import os_support
    return os_support.find_program("ffmpeg")


def convert(data: bytes, suffix: str, arguments: list[str], output_suffix: str) -> bytes | None:
    """ffmpeg on `data` in the conversion sandbox; the output's bytes, None when it failed."""
    program = ffmpeg()
    if not program:
        return None
    from engine.formats.common.programs import ConversionFailed, run_program
    from engine.formats.common.safety import UnsafeDocument

    with tempfile.TemporaryDirectory(prefix="carlegid_speech_") as folder:
        work = Path(folder)
        source, target = work / f"input{suffix}", work / f"output{output_suffix}"
        source.write_bytes(data)
        try:
            run_program([program, "-nostdin", "-y", "-loglevel", "error", "-i", source.name, *arguments, target.name],
                        work, timeout_s=CONVERT_TIMEOUT_S)
        except (ConversionFailed, UnsafeDocument, OSError):
            return None
        return target.read_bytes() if target.is_file() and target.stat().st_size else None


def to_mp3(wav: bytes) -> bytes | None:
    return convert(wav, ".wav", ["-codec:a", "libmp3lame", "-q:a", "3"], ".mp3")


# ----- a sample for a cloned voice ----------------------------------------------------------------------------------

def _media(value: object) -> str:
    return str(value or "").split(";", 1)[0].strip().lower()


def check_sample(name: object, content_type: object, data: bytes) -> tuple[bytes, float]:
    """(the sample as save_voice keeps it: a 24 kHz mono WAV of at most SAVED_SECONDS, its full duration)."""
    kind = _media(content_type)
    if kind not in SAMPLE_TYPES:
        raise RuntimeRefused(415, msg("The sample must be an audio file (wav, mp3, ogg, webm, flac, m4a)"))
    if not data:
        raise RuntimeRefused(400, msg("The file is empty"))
    if len(data) > MAX_SAMPLE_BYTES:
        raise RuntimeRefused(413, msg("File too large"))
    signatures = SAMPLE_TYPES[kind]
    if signatures and not data.startswith(signatures):
        raise RuntimeRefused(415, msg("The file's content is not what its type says"))
    if kind in ("audio/mp4", "audio/x-m4a", "audio/aac") and data[4:8] != b"ftyp" and not data.startswith(b"\xff\xf1"):
        raise RuntimeRefused(415, msg("The file's content is not what its type says"))
    is_wav = signatures == (b"RIFF",)
    if is_wav and data[8:12] != b"WAVE":
        raise RuntimeRefused(415, msg("The file's content is not what its type says"))
    converted = convert(data, ".wav" if is_wav else ".audio", ["-ac", "1", "-ar", str(SAVED_RATE)], ".wav")
    if converted is None and is_wav:
        try:                                        # without ffmpeg a plain PCM WAV is converted here
            samples, rate = _samples(data)
            converted = encode(_resample(samples, rate, SAVED_RATE), SAVED_RATE)
        except (ValueError, EOFError):
            converted = None
    if converted is None:
        raise RuntimeRefused(415, msg("The sample could not be read (ffmpeg is needed for audio files other than WAV)"))
    try:
        samples, rate = _samples(converted)
    except (ValueError, EOFError) as exc:
        raise RuntimeRefused(415, msg("The sample could not be read (ffmpeg is needed for audio files other than WAV)")) \
            from exc
    duration = len(samples) / rate if rate else 0.0
    if duration < MIN_SAMPLE_S or duration > MAX_SAMPLE_S:
        raise RuntimeRefused(400, msg("The sample must last between {low} and {high} seconds (it lasts {seconds})",
                                      low=int(MIN_SAMPLE_S), high=int(MAX_SAMPLE_S), seconds=round(duration, 1)))
    if float(np.abs(samples).max()) < 0.01:
        raise RuntimeRefused(400, msg("The sample is silent"))
    return encode(samples[: rate * SAVED_SECONDS], rate), round(duration, 2)


def tempo(wav: bytes, speed: float) -> bytes:
    """The same voice faster or slower without changing its pitch (ffmpeg's atempo, 0.5-2); unchanged without ffmpeg."""
    if abs(speed - 1.0) < 0.01:
        return wav
    changed = convert(wav, ".wav", ["-filter:a", f"atempo={min(2.0, max(0.5, speed)):.3f}"], ".wav")
    return changed or wav
