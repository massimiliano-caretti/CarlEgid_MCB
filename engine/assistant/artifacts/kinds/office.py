"""
LibreOffice for the office kinds (document, spreadsheet, slides): conversions through CarlEgid's one sandboxed path,
engine/formats/common/programs.libreoffice_convert (bubblewrap without network, a throw-away profile with every macro
disabled, time and output limits). Nothing is installed: without LibreOffice an export answers what is missing.

  missing_office()                        None, or the message an absent LibreOffice gives
  convert(data, suffix, *targets)         the bytes converted step by step (".html" -> "odt" -> "docx"), each
                                          step one LibreOffice run in a private temporary folder; OfficeFailed
  export(data, suffix, targets, name, media_type)   the same as an ExportResult (ok False with the reason)
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from engine.assistant.artifacts.kinds.base import ExportResult

MEDIA_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "odt": "application/vnd.oasis.opendocument.text",
    "rtf": "application/rtf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "odp": "application/vnd.oasis.opendocument.presentation",
    "pdf": "application/pdf",
}


class OfficeFailed(ValueError):
    """LibreOffice is missing or could not convert the file (the text says which)."""


def missing_office() -> str | None:
    from engine.formats.common.programs import find_program, missing_message

    if find_program("libreoffice"):
        return None
    return (missing_message(("libreoffice",), "office").replace("reading office files", "this export")
            + "; CarlEgid never installs it by itself")


def convert(data: bytes, suffix: str, *targets: str) -> bytes:
    """`data` (a file with this suffix) converted by LibreOffice to each target in turn; the last one's bytes."""
    from engine.formats.common.programs import libreoffice_convert
    from engine.formats.common.safety import FormatUnavailable, UnsafeDocument

    missing = missing_office()
    if missing:
        raise OfficeFailed(missing)
    with tempfile.TemporaryDirectory(prefix="carlegid-artifact-office-") as folder:
        current = Path(folder) / f"source{suffix}"
        current.write_bytes(data)
        for step, target in enumerate(targets):
            work = Path(folder) / f"step{step}"
            work.mkdir()
            try:
                current = libreoffice_convert(current, target, work)
            except (FormatUnavailable, UnsafeDocument, ValueError, OSError) as error:
                raise OfficeFailed(f"LibreOffice could not make the .{target}: {str(error)[:300]}") from None
        return current.read_bytes()


def export(data: bytes, suffix: str, targets: tuple[str, ...], filename: str) -> ExportResult:
    try:
        content = convert(data, suffix, *targets)
    except OfficeFailed as error:
        return ExportResult(False, message=str(error))
    return ExportResult(True, filename, MEDIA_TYPES.get(targets[-1], "application/octet-stream"), content)
