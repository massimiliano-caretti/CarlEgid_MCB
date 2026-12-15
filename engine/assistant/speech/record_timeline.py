"""
The timeline of a recording (GRK-15, the transcript in step with the player): for each chunk of Record mode
(recording.py) its timed segments, and their timed words when the chunk was transcribed with them (speaker labels on),
so the interface lights the word (or the segment) being played and a click seeks there. Pure: no I/O.

  timeline(chunks, chunk_s)  [{index, status, segments: [{start, end, text, words: [[start, end, word]]}]}]
                             times in seconds from the start of the CHUNK (each chunk is its own audio file); a
                             chunk transcribed before the times were kept is one segment over the whole chunk
"""

from __future__ import annotations

from typing import Any

MAX_WORDS = 4000                          # per chunk: a 30 s chunk has a few hundred


def _segment(start: Any, end: Any, text: Any, words: Any = ()) -> dict[str, Any]:
    timed = [[round(float(w[0]), 2), round(float(w[1]), 2), str(w[2])] for w in list(words or [])[:MAX_WORDS]
             if isinstance(w, (list, tuple)) and len(w) >= 3]
    return {"start": round(float(start), 2), "end": round(float(end), 2), "text": str(text or "").strip(),
            "words": timed}


def timeline(chunks: list[dict], chunk_s: float) -> list[dict[str, Any]]:
    out = []
    for chunk in chunks:
        status, text = chunk.get("status", "pending"), str(chunk.get("text") or "").strip()
        if chunk.get("segments"):                         # with words (speaker labels on)
            segments = [_segment(*s[:3], s[3] if len(s) > 3 else ()) for s in chunk["segments"]]
        elif chunk.get("timed"):
            segments = [_segment(*s[:3]) for s in chunk["timed"]]
        elif text:
            segments = [_segment(0.0, chunk_s, text)]
        else:
            segments = []
        out.append({"index": chunk["index"], "status": status, "audio": bool(chunk.get("file")),
                    "segments": [s for s in segments if s["text"]]})
    return out
