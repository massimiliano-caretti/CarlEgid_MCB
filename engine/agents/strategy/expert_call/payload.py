"""Scrubbing of secrets and the payload sent to the expert (turn excerpts, plan request, project outline)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.agents.strategy.expert_call.config import (
    MAX_FIELD_CHARS, MAX_OUTLINE_FILES, MAX_PAYLOAD_CHARS, OUTLINE_SKIP, TRIGGER_TEXT,
)
from engine.core import foreign_dirs


# --------------------------------------------------------------------------- #
# Scrubbing and payload
# --------------------------------------------------------------------------- #

class Scrubber:
    """Secrets masked and the home folder replaced by "~" in every string (counted)."""

    def __init__(self, extra_secrets: tuple[str, ...] = (), home: str | None = None):
        self.home = home if home is not None else str(Path.home())
        self.extra = tuple(s for s in extra_secrets if s and len(s) >= 6)
        self.hits = 0

    def text(self, value: str) -> str:
        from engine.coding.verification.security.secret_scan import mask_secrets

        masked, hits = mask_secrets(str(value or ""))
        self.hits += len(hits)
        for secret in self.extra:
            if secret in masked:
                self.hits += masked.count(secret)
                masked = masked.replace(secret, "[MASKED]")
        if self.home and len(self.home) > 1:
            masked = masked.replace(self.home, "~")
        return masked


def _cut(text: str, limit: int = MAX_FIELD_CHARS) -> str:
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    return "[...]\n" + text[-limit:]


def turn_payload(loop: Any, request_text: str, trigger: str, detail: str) -> str:
    """What the expert needs to know about the turn (before scrubbing)."""
    sections = [f"Task of the user:\n{_cut(request_text, 3000)}", f"Why you are asked: {TRIGGER_TEXT.get(trigger, trigger)}"
                + (f" ({detail})" if detail else "")]
    if getattr(loop, "requirements", None):
        sections.append(f"Requirements:\n{_cut(loop.requirements.numbered())}")
    attempts = getattr(loop, "attempts", None)
    if attempts is not None:
        tried = attempts.attempts_text()
        if tried.strip():
            sections.append(f"What the agent tried:\n{_cut(tried)}")
    errors = [str(e) for e in (getattr(loop, "recent_errors", None) or [])[-4:]]
    if errors:
        sections.append("Recent errors:\n" + _cut("\n".join(errors)))
    outputs = [str(o) for o in (getattr(loop, "tool_outputs", None) or [])[-2:] if o]
    if outputs:
        sections.append("Last tool outputs:\n" + _cut("\n---\n".join(outputs), 3000))
    files = [str(p) for p in (getattr(loop, "modified_files", None) or [])[:20]]
    if files:
        sections.append("Files changed so far: " + ", ".join(files))
    text = "\n\n".join(sections)
    return text[:MAX_PAYLOAD_CHARS]


def project_outline(root: Any, limit: int = MAX_OUTLINE_FILES) -> list[str]:
    """Relative paths of the project's files (hidden and build folders skipped, sorted, at most `limit`)."""
    if root is None:
        return []
    base = Path(root)
    if not base.is_dir():
        return []
    found: list[str] = []
    for current, folders, files in foreign_dirs.walk(base):
        folders[:] = sorted(f for f in folders if f not in OUTLINE_SKIP and not f.startswith("."))
        for name in sorted(files):
            if name.startswith("."):
                continue
            found.append(str((Path(current) / name).relative_to(base)))
            if len(found) >= limit:
                return found
    return found


def plan_payload(loop: Any, request_text: str, project_root: Any) -> str:
    """What the remote planner sees: the request, the requirements, the file list (before scrubbing)."""
    sections = [f"Task of the user:\n{_cut(request_text, 3000)}"]
    if getattr(loop, "requirements", None):
        sections.append(f"Requirements:\n{_cut(loop.requirements.numbered())}")
    files = project_outline(project_root)
    if files:
        more = " (first files only)" if len(files) >= MAX_OUTLINE_FILES else ""
        sections.append(f"Files of the project{more}:\n" + "\n".join(files))
    return "\n\n".join(sections)[:MAX_PAYLOAD_CHARS]
