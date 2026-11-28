"""
read_file on a word-processing document (owner 2026-11-11: CarlEgid opens and reads Pages files): the TEXT of a Pages,
Word or OpenDocument file (and the measured summary of a Sweet Home 3D home), extracted by the knowledge loaders (engine/knowledge/loaders: the iWork
XML or preview, else LibreOffice), instead of the "binary file" refusal. A read-only view with numbered lines; changes
go through edit_document (a new copy), never edit_file / write_file on the original.
"""

from __future__ import annotations

import asyncio
import zipfile
from pathlib import Path

from engine.tools.framework.base import ToolResult

# Zip packages (a ".pages" that is not a zip, a ".docx" written as text...: read as before); the binary Word / WordPerfect
# / Works files by their suffix. Keynote / Numbers stay with inspect_file (".key" is a private key file just as often)
ZIP_DOCUMENTS = frozenset({".pages", ".docx", ".docm", ".dotx", ".odt", ".ott", ".sxw"})
BINARY_DOCUMENTS = frozenset({".doc", ".wpd", ".wps"})
# Zips read as their summary: a Sweet Home 3D home (levels, rooms, areas, furniture; inspect_file adds the plan)
SUMMARY_DOCUMENTS = frozenset({".sh3d"})
DOCUMENT_SUFFIXES = ZIP_DOCUMENTS | BINARY_DOCUMENTS | SUMMARY_DOCUMENTS


def is_document(path: Path) -> bool:
    suffix = path.suffix.lower()
    return suffix in BINARY_DOCUMENTS or (suffix in ZIP_DOCUMENTS | SUMMARY_DOCUMENTS and zipfile.is_zipfile(path))


def numbered(lines: list[str], start: int, count: int, cap: int) -> tuple[str, int]:
    """Lines start..start+count-1 numbered, at most `cap` bytes; (the text, the last line shown)."""
    shown, size, last = [], 0, start - 1
    for number in range(start, min(len(lines), start + count - 1) + 1):
        row = f"{number:6d}\t{lines[number - 1]}"
        size += len(row.encode("utf-8")) + 1
        if shown and size > cap:
            break
        shown.append(row)
        last = number
    return "\n".join(shown), last


async def read_document(path: Path, arguments: dict, default_lines: int, max_lines: int, cap: int) -> ToolResult:
    """The document's text from read_file's start_line, max_lines lines (a read-only view)."""
    from engine.knowledge.loaders.documents.registry import load_document_full

    try:
        start = max(int(arguments.get("start_line") or 1), 1)
        count = min(max(int(arguments.get("max_lines") or default_lines), 1), max_lines)
    except (TypeError, ValueError):
        return ToolResult.failure("start_line and max_lines must be integers")
    try:
        document = await asyncio.to_thread(load_document_full, path)
    except Exception as exc:                 # noqa: BLE001 - any loader failure is told, never a crash of the turn
        return ToolResult.failure(f"cannot read the text of {path.name}: {exc}")
    lines = "\n".join(section.text for section in document.sections).splitlines()
    if not lines:
        return ToolResult.failure(f"{path.name} has no readable text")
    if start > len(lines):
        return ToolResult.failure(f"start_line {start} is past the end: the text has {len(lines)} lines")
    text, last = numbered(lines, start, count, cap)
    if path.suffix.lower() in SUMMARY_DOCUMENTS:
        header = (f"[Summary of {path.name} measured by CarlEgid's reader (read-only); inspect_file also draws the "
                  "floor plan as PNG / SVG]\n")
    else:
        header = (f"[Text of {path.name} (read through {document.extractor or 'its reader'}): a read-only view; to "
                  "change it use edit_document, which writes a new copy]\n")
    footer = f"\n[lines {start}-{last} of {len(lines)}]" + (f"\n[Continue with start_line={last + 1}]"
                                                            if last < len(lines) else "")
    return ToolResult(header + text + footer)


__all__ = ["DOCUMENT_SUFFIXES", "is_document", "read_document"]
