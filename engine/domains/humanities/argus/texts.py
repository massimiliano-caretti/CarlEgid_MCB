"""
The text of a file to analyse: .txt / .md as written, .html / .htm without markup (CarlEgid's HTML-to-text when
available), .docx paragraphs (python-docx), .pdf pages (pypdf), .srt / .vtt cues (engine/formats/subtitles).
"""

from __future__ import annotations

import html
import re
from pathlib import Path

FORMATS = (".txt", ".md", ".markdown", ".html", ".htm", ".docx", ".pdf", ".srt", ".vtt")
MAX_BYTES = 40 * 1024 * 1024
TAGS = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.DOTALL | re.IGNORECASE)


class TextFileError(ValueError):
    pass


def _html(raw: str) -> str:
    text = TAGS.sub(" ", raw)
    text = re.sub(r"[ \t]+", " ", html.unescape(text))
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def read(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix not in FORMATS:
        raise TextFileError(f"{path.name}: Argus reads text from {', '.join(FORMATS)} (audio: analyze_audio)")
    if path.stat().st_size > MAX_BYTES:
        raise TextFileError(f"{path.name} is larger than {MAX_BYTES // 1024 // 1024} MB")
    if suffix == ".docx":
        from docx import Document

        return "\n\n".join(p.text for p in Document(str(path)).paragraphs if p.text.strip())
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise TextFileError("reading PDF needs pypdf, which is not installed") from exc
        return "\n\n".join((page.extract_text() or "").strip() for page in PdfReader(str(path)).pages).strip()
    raw = path.read_text(encoding="utf-8", errors="replace")
    if suffix in (".html", ".htm"):
        return _html(raw)
    if suffix in (".srt", ".vtt"):
        from engine.formats.subtitles.cues import TAG, parse_subtitles

        return "\n".join(" ".join(TAG.sub("", cue.text).split()) for cue in parse_subtitles(raw, suffix[1:]).cues)
    return raw
