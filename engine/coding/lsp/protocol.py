"""
LSP wire format and conversions (no I/O here).

  encode_message(obj) / read_message(reader)   JSON-RPC with Content-Length framing
  path_to_uri / uri_to_path                    file:// URIs
  to_lsp_position / from_lsp_position          1-based (line, column in characters) <-> LSP 0-based
                                               (line, column in the negotiated encoding: utf-16 by default)
  Location, SymbolInfo, Diagnostic, CallItem   results with 1-based lines and columns
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse

UTF16, UTF8, UTF32 = "utf-16", "utf-8", "utf-32"
MAX_MESSAGE_BYTES = 64 * 1024 * 1024

SYMBOL_KINDS = {
    1: "file", 2: "module", 3: "namespace", 4: "package", 5: "class", 6: "method", 7: "property", 8: "field",
    9: "constructor", 10: "enum", 11: "interface", 12: "function", 13: "variable", 14: "constant", 15: "string",
    16: "number", 17: "boolean", 18: "array", 19: "object", 20: "key", 21: "null", 22: "enum member", 23: "struct",
    24: "event", 25: "operator", 26: "type parameter",
}
SEVERITIES = {1: "error", 2: "warning", 3: "info", 4: "hint"}


class LspError(Exception):
    """A language server request failed (error answer, timeout, server not running)."""


class LspTimeout(LspError):
    pass


# --------------------------------------------------------------------------- #
# Framing
# --------------------------------------------------------------------------- #

def encode_message(payload: dict[str, Any]) -> bytes:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body


async def read_message(reader: asyncio.StreamReader) -> dict[str, Any] | None:
    """Next message (None at end of stream). Headers other than Content-Length are ignored."""
    length = None
    while True:
        line = await reader.readline()
        if not line:
            return None
        text = line.decode("ascii", errors="replace").strip()
        if not text:
            if length is None:
                continue                       # stray blank line between messages
            break
        name, _, value = text.partition(":")
        if name.strip().lower() == "content-length":
            try:
                length = int(value.strip())
            except ValueError:
                length = None
    if length is None or length < 0 or length > MAX_MESSAGE_BYTES:
        raise LspError(f"invalid Content-Length from the server: {length}")
    body = await reader.readexactly(length)
    return json.loads(body.decode("utf-8", errors="replace"))


# --------------------------------------------------------------------------- #
# URIs
# --------------------------------------------------------------------------- #

def path_to_uri(path: Path | str) -> str:
    return Path(os.path.abspath(path)).as_uri()


def uri_to_path(uri: str) -> Path:
    parsed = urlparse(uri)
    if parsed.scheme and parsed.scheme != "file":
        return Path(uri)
    path = unquote(parsed.path)
    if os.name == "nt" and path.startswith("/") and len(path) > 2 and path[2] == ":":
        path = path[1:]
    elif os.name == "nt" and parsed.netloc and parsed.netloc.lower() != "localhost":
        path = f"//{parsed.netloc}{path}"                 # file://server/share/x -> the UNC path \\server\share\x
    return Path(path)


def quote_path(path: str) -> str:
    return quote(path)


# --------------------------------------------------------------------------- #
# Positions
# --------------------------------------------------------------------------- #

def _units(char: str, encoding: str) -> int:
    if encoding == UTF8:
        return len(char.encode("utf-8"))
    if encoding == UTF32:
        return 1
    return 2 if ord(char) > 0xFFFF else 1


def char_to_units(line_text: str, column: int, encoding: str = UTF16) -> int:
    """0-based character column -> 0-based column in code units of the encoding."""
    if encoding == UTF32:
        return column
    return sum(_units(c, encoding) for c in line_text[:column])


def units_to_char(line_text: str, units: int, encoding: str = UTF16) -> int:
    """0-based column in code units -> 0-based character column (clamped to the line)."""
    if encoding == UTF32:
        return min(units, len(line_text))
    count = 0
    for index, char in enumerate(line_text):
        if count >= units:
            return index
        count += _units(char, encoding)
    return len(line_text)


def lines_of(text: str) -> list[str]:
    """Lines as LSP sees them (\\r\\n, \\n and \\r all end a line)."""
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def to_lsp_position(lines: list[str], line: int, column: int, encoding: str = UTF16) -> dict[str, int]:
    """1-based line and character column -> LSP Position."""
    index = max(line - 1, 0)
    text = lines[index] if index < len(lines) else ""
    return {"line": index, "character": char_to_units(text, max(column - 1, 0), encoding)}


def from_lsp_position(lines: list[str] | None, position: dict[str, Any], encoding: str = UTF16) -> tuple[int, int]:
    """LSP Position -> 1-based (line, character column)."""
    line = int(position.get("line", 0))
    units = int(position.get("character", 0))
    if lines is not None and 0 <= line < len(lines):
        return line + 1, units_to_char(lines[line], units, encoding) + 1
    return line + 1, units + 1


def offset_of(text: str, line: int, column: int) -> int:
    """1-based line / character column -> offset in `text` (with \\n line ends)."""
    lines = text.split("\n")
    index = min(max(line - 1, 0), len(lines))
    return sum(len(item) + 1 for item in lines[:index]) + min(max(column - 1, 0), len(lines[index]) if index < len(lines) else 0)


# --------------------------------------------------------------------------- #
# Results (1-based lines and columns, absolute paths)
# --------------------------------------------------------------------------- #

@dataclass
class Location:
    path: Path
    line: int
    column: int
    end_line: int = 0
    end_column: int = 0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["path"] = str(self.path)
        return data


@dataclass
class SymbolInfo:
    name: str
    kind: str
    path: Path
    line: int
    column: int
    end_line: int = 0
    container: str = ""
    detail: str = ""
    depth: int = 0
    selection_line: int = 0
    selection_column: int = 0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["path"] = str(self.path)
        return data


@dataclass
class Diagnostic:
    path: Path
    line: int
    column: int
    severity: str
    message: str
    code: str = ""
    source: str = ""
    end_line: int = 0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["path"] = str(self.path)
        return data


@dataclass
class CallItem:
    """One caller (incoming) or callee (outgoing) of a call hierarchy item."""
    name: str
    kind: str
    path: Path
    line: int
    column: int
    detail: str = ""
    call_lines: list[int] = field(default_factory=list)      # lines of the calls themselves

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["path"] = str(self.path)
        return data
