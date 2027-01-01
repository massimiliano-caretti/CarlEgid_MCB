"""
Saved prompts with variables (a prompt library like Open WebUI's), invoked with /name in the message box.

A prompt is a text with {{variables}}: "Review {{file}} for {{focus|security}}" has the variable `file` (required)
and `focus` (default "security"). The interface shows a form with one field per variable and inserts the filled
text in the message box (nothing is sent before the user presses Send).

Every save that changes the text or the title adds a VERSION; earlier versions are kept (the newest MAX_VERSIONS)
and can be restored (the restored text becomes a new version: history is never rewritten).

Prompts are PERSONAL: every operation takes the user id (None = the guest of this computer), and a user never sees,
changes or restores another user's prompts. Stored in data/saved_prompts.json (atomic writes).
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso

logger = logging.getLogger(__name__)

VARIABLE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]{0,39})\s*(?:\|([^{}]*))?\}\}")
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MAX_TEXT_CHARS = 20_000
MAX_TITLE_CHARS = 120
MAX_VERSIONS = 50
MAX_PROMPTS_PER_USER = 200
MAX_VARIABLES = 20


class PromptError(ValueError):
    """Invalid prompt (name, text, unknown version, a value missing for a required variable)."""


def variables(text: str, limit: int | None = MAX_VARIABLES) -> list[dict[str, Any]]:
    """[{name, default, required}] of the {{variables}} of a text, in order of first appearance (the first `limit`)."""
    found: dict[str, dict[str, Any]] = {}
    for match in VARIABLE.finditer(text or ""):
        name = match.group(1)
        if name in found:
            continue
        default = match.group(2)
        found[name] = {"name": name, "default": (default or "").strip(), "required": default is None}
        if limit is not None and len(found) >= limit:
            break
    return list(found.values())


def render(text: str, values: dict[str, Any]) -> str:
    """The text with the variables filled (defaults for the missing ones); PromptError when a required one is empty."""
    # Every variable, not the form's first MAX_VARIABLES: a required 21st one was silently blanked (review 2026-10-29)
    missing = [v["name"] for v in variables(text, limit=None) if v["required"] and not str(values.get(v["name"]) or "").strip()]
    if missing:
        raise PromptError(msg("Missing values: {names}", names=", ".join(missing)))

    def fill(match: re.Match) -> str:
        value = str(values.get(match.group(1)) or "").strip()
        return value if value else (match.group(2) or "").strip()
    return VARIABLE.sub(fill, text)


def prompt_name(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:40]


class SavedPromptStore:
    def __init__(self, file_path: Path):
        self._file = file_path
        self._lock = threading.Lock()
        self._prompts: dict[str, dict[str, Any]] = self._load()

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self._file.exists():
            return {}
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("Saved prompts not read: %s", exc)
            return {}
        items = raw if isinstance(raw, list) else []
        # A damaged entry (no name, no version, a version without text) is skipped: one bad item must not break the
        # list of every prompt of its user
        return {item["id"]: item for item in items
                if isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("name"), str)
                and isinstance(item.get("versions"), list) and item["versions"]
                and all(isinstance(v, dict) and isinstance(v.get("text"), str) and isinstance(v.get("version"), int)
                        for v in item["versions"])}

    def _save(self) -> None:
        from engine.core.atomic_write import atomic_write

        self._file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self._file, json.dumps(list(self._prompts.values()), ensure_ascii=False, indent=2))

    # ------------------------------------------------------------------ #
    # Views
    # ------------------------------------------------------------------ #

    @staticmethod
    def _public(item: dict[str, Any], with_versions: bool = False) -> dict[str, Any]:
        current = item["versions"][-1]
        view = {"id": item["id"], "name": item["name"], "title": current.get("title") or item["name"],
                "description": item.get("description") or "", "text": current["text"],
                "variables": variables(current["text"]), "version": current["version"],
                "versions_count": len(item["versions"]), "created_at": item.get("created_at"),
                "updated_at": current.get("created_at")}
        if with_versions:
            view["versions"] = [{"version": v["version"], "title": v.get("title") or "", "text": v["text"],
                                 "created_at": v.get("created_at")} for v in reversed(item["versions"])]
        return view

    def list(self, user_id: str | None) -> list[dict[str, Any]]:
        with self._lock:
            mine = [item for item in self._prompts.values() if item.get("user_id") == user_id]
        return sorted((self._public(item) for item in mine), key=lambda p: p["name"])

    def _owned(self, prompt_id: str, user_id: str | None) -> dict[str, Any]:
        item = self._prompts.get(prompt_id)
        if not item or item.get("user_id") != user_id:
            raise KeyError(prompt_id)
        return item

    def get(self, prompt_id: str, user_id: str | None, with_versions: bool = True) -> dict[str, Any] | None:
        with self._lock:
            try:
                return self._public(self._owned(prompt_id, user_id), with_versions)
            except KeyError:
                return None

    # ------------------------------------------------------------------ #
    # Changes
    # ------------------------------------------------------------------ #

    def save(self, user_id: str | None, name: str, text: str, title: str = "", description: str = "",
             prompt_id: str | None = None) -> dict[str, Any]:
        """Creates a prompt or adds a version to the user's prompt `prompt_id` (KeyError when not theirs)."""
        name = prompt_name(name or title)
        text = str(text or "").strip()
        if not NAME_PATTERN.match(name):
            raise PromptError(msg("Invalid name: use letters, digits and dashes"))
        if not text:
            raise PromptError(msg("The text of the prompt is empty"))
        if len(text) > MAX_TEXT_CHARS:
            raise PromptError(msg("The prompt is too long (at most {count} characters)", count=MAX_TEXT_CHARS))
        title = str(title or "").strip()[:MAX_TITLE_CHARS]
        with self._lock:
            mine = [item for item in self._prompts.values() if item.get("user_id") == user_id]
            if any(item["name"] == name and item["id"] != prompt_id for item in mine):
                raise PromptError(msg("A prompt named /{name} already exists", name=name))
            now = utc_now_iso()
            if prompt_id:
                item = self._owned(prompt_id, user_id)
                item["name"], item["description"] = name, str(description or "")[:300]
                current = item["versions"][-1]
                if current["text"] != text or (current.get("title") or "") != title:
                    item["versions"].append({"version": current["version"] + 1, "text": text, "title": title,
                                             "created_at": now})
                    del item["versions"][:-MAX_VERSIONS]
            else:
                if len(mine) >= MAX_PROMPTS_PER_USER:
                    raise PromptError(msg("Too many saved prompts (at most {count})", count=MAX_PROMPTS_PER_USER))
                item = {"id": new_id(), "user_id": user_id, "name": name, "description": str(description or "")[:300],
                        "created_at": now, "versions": [{"version": 1, "text": text, "title": title, "created_at": now}]}
                self._prompts[item["id"]] = item
            self._save()
            return self._public(item, with_versions=True)

    def restore(self, prompt_id: str, user_id: str | None, version: int) -> dict[str, Any]:
        """The text of an earlier version becomes the newest version (KeyError / PromptError)."""
        with self._lock:
            item = self._owned(prompt_id, user_id)
            old = next((v for v in item["versions"] if v["version"] == version), None)
            if old is None:
                raise PromptError(msg("Version {version} not found", version=version))
            current = item["versions"][-1]
            if old is not current:
                item["versions"].append({"version": current["version"] + 1, "text": old["text"],
                                         "title": old.get("title") or "", "created_at": utc_now_iso(),
                                         "restored_from": version})
                del item["versions"][:-MAX_VERSIONS]
                self._save()
            return self._public(item, with_versions=True)

    def delete(self, prompt_id: str, user_id: str | None) -> bool:
        with self._lock:
            try:
                self._owned(prompt_id, user_id)
            except KeyError:
                return False
            del self._prompts[prompt_id]
            self._save()
            return True

    def delete_user(self, user_id: str) -> int:
        """Removes a deleted account's prompts."""
        with self._lock:
            doomed = [key for key, item in self._prompts.items() if item.get("user_id") == user_id]
            for key in doomed:
                del self._prompts[key]
            if doomed:
                self._save()
            return len(doomed)
