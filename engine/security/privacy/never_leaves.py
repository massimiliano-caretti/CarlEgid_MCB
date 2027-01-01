"""
"This project never leaves this computer" (PC-2.1): one flag that wins over every path by which a chat's data could go
to a remote model. Checked by:

  - the cloud step of the escalation chain (engine/agents/strategy/cloud_step): skipped, and the turn says why;
  - the expert calls and their roles (engine/agents/strategy/expert_call): not sent, said once per turn;
  - every request to a remote main model (engine/agents/loop/remote_gate.py): refused before anything is sent.
A model server on this computer (colibrì, vLLM, Strata: remote_models.<name>, loopback only) is not covered: nothing
leaves the computer there.

Where the flag comes from (the first that says yes wins):
  agent.never_leaves          global, in config/settings.yaml or settings.local.yaml
  the chat's project          the project dialog's switch (column projects.never_leaves)
  CarlEgid.md                 `never_leaves: true` (or `local_only: true`) in the front matter of the CarlEgid.md of
                              the chat's code folder, or of its project's folder
LocalOnly.where names the source for the user in words that need no translation: the setting's key, the project's
name or the CarlEgid.md file (the home folder as "~"). A value that cannot be read (a broken database, an unreadable
file) is logged and read as not set for that source; the others still count. Nothing is cached: a switch turned on in
the middle of a turn holds from the next request.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

GLOBAL, PROJECT, NOTES = "settings", "project", "carlegid_md"
SETTING = "agent.never_leaves"
NOTES_FILE = "CarlEgid.md"
FRONT_KEYS = ("never_leaves", "local_only")
MAX_NOTES_BYTES = 20000
TRUE_WORDS = {"true", "yes", "on", "1"}


@dataclass(frozen=True)
class LocalOnly:
    """Whether a chat's data may leave this computer: `source` is "" (they may) or where the flag was found."""
    source: str = ""
    where: str = ""                       # the setting's key, the project's name or the CarlEgid.md file

    @property
    def flagged(self) -> bool:
        return bool(self.source)

    def as_dict(self) -> dict[str, Any]:
        return {"never_leaves": self.flagged, "source": self.source, "where": self.where}


def truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in TRUE_WORDS


def global_flag(settings: Any) -> bool:
    return truthy(getattr(getattr(settings, "agent", None), "never_leaves", False))


def _shown(path: Path) -> str:
    text, home = str(path), str(Path.home())
    return "~" + text[len(home):] if home and len(home) > 1 and text.startswith(home) else text


def notes_flag(folder: Any) -> str:
    """The CarlEgid.md of `folder` (as shown) when its front matter says never_leaves: true, else ""."""
    if not folder:
        return ""
    path = Path(str(folder)).expanduser() / NOTES_FILE
    try:
        if not path.is_file():
            return ""
        text = path.read_text(encoding="utf-8", errors="replace")[:MAX_NOTES_BYTES]
    except OSError as exc:
        logger.warning("%s not read for its never_leaves flag: %s", path, exc)
        return ""
    from engine.coding.workspace.project_hooks import _front_matter

    front = _front_matter(text)
    return _shown(path) if any(truthy(front.get(key)) for key in FRONT_KEYS) else ""


def _rows(services: ConversationStorage | None, conversation_id: str) -> tuple[dict, dict]:
    """(the chat's row, its project's row); {} when unknown or unreadable."""
    conversation, project = {}, {}
    try:
        store = getattr(services, "conversations", None)
        found = store.get_conversation(conversation_id) if store is not None and conversation_id else None
        conversation = found or {}
        projects = getattr(services, "projects", None)
        if conversation.get("project_id") and projects is not None:
            project = projects.get(conversation["project_id"]) or {}
    except Exception as exc:                            # a broken store: this source says nothing, the others count
        logger.warning("Project of chat %s not read for its never_leaves flag: %s", conversation_id, exc)
    return dict(conversation), dict(project)


def flag_of(services: ConversationStorage | None, conversation_id: str | None = None,
            folder: Any = None) -> LocalOnly:
    """The flag of a chat (see the module docstring); `folder` = the turn's code folder when known."""
    if global_flag(getattr(services, "settings", None)):
        return LocalOnly(GLOBAL, SETTING)
    conversation, project = _rows(services, str(conversation_id or ""))
    if truthy(project.get("never_leaves")):
        return LocalOnly(PROJECT, str(project.get("name") or project.get("id") or ""))
    seen: set[str] = set()
    for candidate in (folder, conversation.get("code_folder"), project.get("folder")):
        if not candidate or str(candidate) in seen:
            continue
        seen.add(str(candidate))
        found = notes_flag(candidate)
        if found:
            return LocalOnly(NOTES, found)
    return LocalOnly()


def flag_of_context(context: Any, settings: Any = None) -> LocalOnly:
    """The flag of a turn's ToolContext (or of anything with `services` and `conversation_id`); without a context,
    the global setting of `settings` only."""
    if context is None:
        return LocalOnly(GLOBAL, SETTING) if global_flag(settings) else LocalOnly()
    rule = getattr(context, "local_only_rule", "")      # a project worker's perimeter (agents/projects/perimeter.py)
    if isinstance(rule, str) and rule:
        return LocalOnly(PROJECT, rule)
    folder = getattr(context, "project_root", None) or getattr(context, "code_root", None)
    return flag_of(getattr(context, "services", None), getattr(context, "conversation_id", None), folder)


__all__ = ["GLOBAL", "LocalOnly", "NOTES", "PROJECT", "SETTING", "flag_of", "flag_of_context", "global_flag",
           "notes_flag", "truthy"]
