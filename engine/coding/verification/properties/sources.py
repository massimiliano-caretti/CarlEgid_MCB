"""
The specs and issues a coding turn reads (LAB-3): their sentences are requirements too (applied only to the functions
they name, targets.py). Fed by the verification bookkeeping of every tool call (loop_hooks.observe): a read_file of a
file named like a spec (cues.SPEC_FILE: spec, requirements, requisiti, issue, task...) or a forge_issue result is kept
on the verification session (spec_texts: path -> text, capped), nothing else is looked at.
"""

from __future__ import annotations

import re

from engine.coding.verification.properties import cues

MAX_TEXT_CHARS = 20_000
MAX_SPECS = 6
LINE_NUMBER = re.compile(r"^\s*\d+\t", re.MULTILINE)       # read_file's numbered lines ("%6d\t")


def note_read(session, call: dict, result) -> None:
    """Keep the text of a spec / an issue the turn read successfully (never raises)."""
    if session is None or not getattr(result, "ok", False):
        return
    name = call.get("name")
    arguments = call.get("arguments") or {}
    if name == "read_file":
        path = str(arguments.get("path") or "")
        if not cues.SPEC_FILE.search(path):
            return
        key, text = path, LINE_NUMBER.sub("", str(getattr(result, "output", "") or ""))
    elif name == "forge_issue":
        key = f"issue {arguments.get('number') or arguments.get('id') or ''}".strip()
        text = str(getattr(result, "output", "") or "")
    else:
        return
    try:
        specs = session.__dict__.setdefault("spec_texts", {})
    except AttributeError:
        return
    if key in specs or len(specs) < MAX_SPECS:
        specs[key] = text[:MAX_TEXT_CHARS]
