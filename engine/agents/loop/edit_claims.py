"""Keep rejected edits out of completion claims, including narration accompanying the next tool call.

Only explicit claims about an unresolved failed edit are corrected. Reads and edits of other files do not apply
that change. A successful edit of the same path clears it. Correction preserves the next tool call and costs no
extra model round; it uses the existing coding_claim_rewrite switch and streamed-message replacement protocol.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from engine.agents.loop.answer_rewrite import replace_streamed
from engine.agents.loop.claim_rewrite import enabled
from engine.agents.modes.edits import PATH_EDIT_TOOLS, changed_paths
from engine.core.i18n import localized, msg

ACTION = re.compile(
    r"\b(?:ho|abbiamo)\s+(?:(?:già|appena)\s+)?(?:scritto|creato|modificato|aggiornato|corretto|sistemato|"
    r"implementato|completato|finito|terminato)\b"
    r"|\b(?:i|we)\s+(?:have\s+)?(?:already\s+|just\s+)?(?:written|wrote|created|modified|updated|fixed|"
    r"implemented|completed|finished)\b"
    r"|\bho\s+(?:già\s+)?una\s+versione\s+(?:funzionante|corretta|pronta)\b", re.I)
COMPLETE = re.compile(
    r"\b(?:codice|file|modulo|versione|implementazione|sistema|detector|code|module|version|implementation|system)"
    r"\b.{0,45}?\b(?:è|sono|is|are)\s+(?:già\s+|ora\s+|now\s+|already\s+)?"
    r"(?:complet[oaie]|completat[oaie]|pront[oaie]|complete|completed|ready|finished)\b", re.I)
CODE_OBJECT = re.compile(
    r"\b(?:codice|file|modulo|versione|implementazione|sistema|detector|code|module|version|implementation|system)\b",
    re.I)
FILE = re.compile(r"[\w./\\-]+\.(?:pyi?|[cm]?js|jsx|tsx?|json|ya?ml|toml|html|css|md|txt|rs|go|java|cpp|h)\b", re.I)
NEGATED = re.compile(r"\b(?:non|not|never)\s+(?:\w+\s+){0,2}$", re.I)
QUOTED = re.compile(r"^\s*(?:>|[\"“])|\b(?:user (?:said|wrote)|utente (?:ha detto|ha scritto))\s*:", re.I)
SEPARATOR = re.compile(r"((?<=[.!?;])\s+|\n+)")
FENCES = re.compile(r"(```[\s\S]*?```)")
ERROR_CHARS = 180
MAX_FAILURES = 100


def _active(loop: Any) -> bool:
    return bool(getattr(getattr(loop, "_config", None), "coding", False)) and enabled(
        getattr(getattr(loop, "_services", None), "settings", None))


def _path(loop: Any, raw: Any) -> str:
    path = Path(str(raw))
    root = getattr(getattr(loop, "_ctx", None), "code_root", None)
    return os.path.realpath(Path(root) / path if root and not path.is_absolute() else path)


def observe(loop: Any, call: dict, result: Any, denied: bool = False) -> None:
    """Record failed mutations by path; only an applied change of that path resolves them."""
    if not _active(loop) or denied:
        return
    name, arguments = call.get("name"), call.get("arguments") or {}
    failed = getattr(loop, "_failed_edit_claims", None)
    if result.ok:
        if failed:
            for path in changed_paths(name, arguments, result):
                failed.pop(_path(loop, path), None)
        return
    if name not in PATH_EDIT_TOOLS or not isinstance(arguments, dict) or not arguments.get("path"):
        return
    if failed is None:
        failed = loop._failed_edit_claims = {}
    path = _path(loop, arguments["path"])
    error = " ".join(str(result.output or "edit rejected").split())[:ERROR_CHARS]
    failed[path] = error.removeprefix("ERROR: ")
    while len(failed) > MAX_FAILURES:
        failed.pop(next(iter(failed)))


def _contradicts(loop: Any, sentence: str, failed: dict[str, str]) -> list[str]:
    plain = sentence.replace("`", "")
    if QUOTED.search(plain):
        return []
    claim = ACTION.search(plain) or COMPLETE.search(plain)
    if not claim or NEGATED.search(plain[:claim.start()]):
        return []
    names = FILE.findall(plain)
    if names:
        explicit = {_path(loop, name) for name in names if "/" in name or "\\" in name}
        bare = {name for name in names if "/" not in name and "\\" not in name}
        return [path for path in failed if path in explicit or Path(path).name in bare]
    return list(failed) if CODE_OBJECT.search(plain) else []


async def review(loop: Any, turn: Any, message_id: str) -> str:
    """Replace contradicted prose before it is saved; keep every tool call and every other sentence."""
    failed = getattr(loop, "_failed_edit_claims", None)
    if not _active(loop) or not failed or not (turn.content or "").strip():
        return message_id
    chunks, corrected = FENCES.split(turn.content), []
    for index in range(0, len(chunks), 2):
        pieces = SEPARATOR.split(chunks[index])
        for part in range(0, len(pieces), 2):
            paths = _contradicts(loop, pieces[part], failed)
            if not paths:
                continue
            corrected.extend(path for path in paths if path not in corrected)
            pieces[part] = " ".join(str(localized(msg(
                "Attempt not applied: {error}", error=f"{Path(path).name}: {failed[path]}"),
                getattr(loop._ctx, "language", "") or "")) for path in paths[:3])
        chunks[index] = "".join(pieces)
    if not corrected:
        return message_id
    text = "".join(chunks)
    seen = getattr(loop, "_edit_claim_notes", set())
    fresh = {(path, failed[path]) for path in corrected} - seen
    if fresh:
        loop.add_note("[System note] These edits were rejected and have not been applied: "
                      + "; ".join(f"{Path(path).name}: {failed[path]}" for path in corrected[:3])
                      + ". Reading a file or writing a different one does not apply them. Continue from the actual "
                        "tool results; do not describe the attempted changes as completed.")
        loop._edit_claim_notes = seen | fresh
    loop._trace.event("edit_claim", "Rejected edit reported as completed; prose corrected, tool calls preserved",
                      problem=True)
    if loop._config.stream_to_user:
        return await replace_streamed(loop, turn, message_id, text)
    turn.content = text
    return message_id
