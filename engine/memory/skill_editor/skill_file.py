"""
A SKILL.md file as the skills editor reads and writes it: the RAW text (never the discovery's cut body), split into
the frontmatter mapping and the body; a minimal render that changes only the edited keys (`name`, `description`,
`when_to_use`) and the body, leaving every other key, comment and the layout as they were; its hash (a save is refused
when the file changed since it was opened); an atomic write (a temporary file beside it, then a rename).
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path
from typing import Any

import yaml

from engine.core.ids import new_id
from engine.memory.agent_skills import FRONTMATTER

MAX_EDIT_BYTES = 512 * 1024              # a larger file is not opened (the discovery itself stops at 64 KB)
FIELD_KEYS = {"name": "name", "description": "description", "trigger": "when_to_use"}   # editor field -> YAML key
_TOP_KEY = re.compile(r"^([A-Za-z0-9_-]+)\s*:")


class SkillFileTooLarge(ValueError):
    """The file is larger than MAX_EDIT_BYTES."""


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()


def read(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError(str(path))
    if path.stat().st_size > MAX_EDIT_BYTES:
        raise SkillFileTooLarge(f"file larger than {MAX_EDIT_BYTES // 1024} KB")
    return path.read_text(encoding="utf-8", errors="replace")


def split(text: str) -> tuple[dict[str, Any], str]:
    """(frontmatter mapping, body with "\n" line ends) of a SKILL.md text; ({}, the whole text) without a readable
    frontmatter."""
    match = FRONTMATTER.match(text or "")
    if not match:
        return {}, (text or "").replace("\r\n", "\n").strip("\n")
    try:
        data = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError:
        data = {}
    return (data if isinstance(data, dict) else {}), text[match.end():].replace("\r\n", "\n").strip("\n")


def fields_of(text: str) -> dict[str, str]:
    """The editor's fields of a SKILL.md text (missing keys as ""), on one line each as the discovery reads them."""
    data, body = split(text)
    found = {field: " ".join(("" if data.get(key) is None else str(data.get(key))).split())
             for field, key in FIELD_KEYS.items()}
    return {**found, "body": body}


def _scalar(key: str, value: str) -> str:
    """`key: value` as one YAML line (quoted when YAML needs it)."""
    return yaml.safe_dump({key: value}, allow_unicode=True, width=1_000_000, default_flow_style=False).rstrip("\n")


def _key_block(lines: list[str], key: str) -> tuple[int, int] | None:
    """[start, end) of a top-level key and its continuation lines (indented or blank ones inside the block)."""
    for start, line in enumerate(lines):
        found = _TOP_KEY.match(line)
        if found and found.group(1) == key:
            end = start + 1
            while end < len(lines) and (lines[end][:1] in (" ", "\t") or not lines[end].strip()):
                end += 1
            while end > start + 1 and not lines[end - 1].strip():
                end -= 1                          # trailing blank lines belong to the layout, not to the value
            return start, end
    return None


def _render_head(lines: list[str], data: dict[str, Any], changes: dict[str, str]) -> list[str]:
    """The frontmatter lines with only the changed keys rewritten; the whole mapping dumped again when the minimal
    edit would not read back as intended (an unusual layout)."""
    lines = list(lines)
    for key, value in changes.items():
        block = _key_block(lines, key)
        new = [_scalar(key, value)] if value else []
        if block:
            lines[block[0]:block[1]] = new
        elif new:
            lines.extend(new)
    wanted = {**data, **{key: value for key, value in changes.items() if value}}
    for key, value in changes.items():
        if not value:
            wanted.pop(key, None)
    try:
        if (yaml.safe_load("\n".join(lines)) or {}) == wanted:
            return lines
    except yaml.YAMLError:
        pass
    return yaml.safe_dump(wanted, sort_keys=False, allow_unicode=True, width=1_000_000).rstrip("\n").split("\n")


def render(original: str, fields: dict[str, str]) -> str:
    """The SKILL.md text with the editor's fields: an unchanged key or body is kept exactly as it was written."""
    newline = "\r\n" if "\r\n" in (original or "") else "\n"
    match = FRONTMATTER.match(original or "")
    data, old_body = split(original)
    before = fields_of(original)
    changes = {FIELD_KEYS[field]: str(fields.get(field) or "") for field in FIELD_KEYS
               if str(fields.get(field) or "") != before[field]}
    if match and not changes:
        head_text = original[:match.end()]
    else:
        lines = match.group(1).replace("\r\n", "\n").split("\n") if match else []
        lines = _render_head(lines, data if match else {}, changes)
        bom = "﻿" if (original or "").startswith("﻿") and match else ""
        head_text = bom + newline.join(["---", *lines, "---"]) + newline
    body = str(fields.get("body") or "").replace("\r\n", "\n").strip("\n")
    if match and body == old_body:
        rest = original[match.end():]
    else:
        rest = newline + body.replace("\n", newline) + newline if body else ""
    return head_text + rest


def write(path: Path, text: str) -> None:
    """Writes the file atomically (a temporary file in the same folder renamed over it; its mode kept)."""
    if path.is_symlink():
        raise PermissionError(str(path))
    temporary = path.with_name(f".{path.name}.{new_id()[:8]}.tmp")
    with temporary.open("x", encoding="utf-8", newline="") as handle:
        handle.write(text)
    try:
        if path.exists():
            shutil.copymode(path, temporary)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
