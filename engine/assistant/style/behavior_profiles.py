"""
Behaviour profiles ("steering") that can be selected for each chat.

A profile steers the model through two levers:
  - directives : instructions added to the system prompt (tone, role, style)
  - options    : Ollama sampling parameters (temperature, top_p, ...)

Profiles are saved in data/behavior_profiles.json and can be created or
edited from the interface; the built-in ones are recreated if they are missing.

A custom profile is a custom ASSISTANT and the same object as a portable agent definition
(engine/agents/custom/definition.py): directives = instructions, plus model, tools, starters, emoji, a document
collection and a verification level. It can be exported as an agent file and an agent file can be imported as an
assistant. Files written before the collection / verification fields existed are read unchanged (missing fields get
their defaults) and kept once as behavior_profiles.v1.json before the first save in the new format (no data loss).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from engine.core.atomic_write import keep_unreadable  # noqa: F401  (moved to engine/core: the stores below use it)
from engine.core.i18n import mark, msg

logger = logging.getLogger(__name__)

DEFAULT_PROFILE_ID = "balanced"
# Ids the built-in profiles had in earlier versions: existing chats and interface preferences may still hold them
LEGACY_PROFILE_IDS = {"bilanciato": "balanced", "preciso": "precise", "creativo": "creative", "conciso": "concise",
                      "sviluppatore": "developer"}
ALLOWED_OPTIONS = {"temperature", "top_p", "top_k", "repeat_penalty", "min_p", "seed", "num_predict"}
MAX_ASSISTANT_TOOLS = 40
MAX_STARTERS = 6
# Fields added with the agent definitions: a stored file without them is from the previous format
AGENT_FIELDS = ("collection", "verification")
LEGACY_BACKUP_NAME = "behavior_profiles.v1.json"


@dataclass
class BehaviorProfile:
    id: str
    label: str
    description: str = ""
    directives: str = ""
    options: dict[str, Any] = field(default_factory=dict)
    builtin: bool = False
    # Custom assistant (like a "GPT"): besides style and sampling it can fix the model, limit the tools
    # and offer conversation starters on the welcome screen
    model: str = ""                                             # "" = the model chosen in the interface
    tools: list[str] = field(default_factory=list)             # tool or group names allowed; empty = all
    starters: list[str] = field(default_factory=list)          # example requests shown when a chat starts
    emoji: str = ""
    collection: str = ""                                        # document collection searched on its turns ("" = chat's)
    verification: str = ""                                      # coding verification it asks for (can only raise it)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Labels and descriptions are shown (and translated) by the interface; the directives are text for the model
BUILTIN_PROFILES = [
    BehaviorProfile("balanced", mark("Balanced"), mark("Default behaviour"), "", {}, True),
    BehaviorProfile(
        "precise", mark("Precise"), mark("Rigorous, verified answers, little creativity"),
        "Be rigorous and precise. Verify facts with the tools when in doubt. State clearly what you do not know.",
        {"temperature": 0.2, "top_p": 0.8}, True,
    ),
    BehaviorProfile(
        "creative", mark("Creative"), mark("Original ideas, writing and brainstorming"),
        "Be creative, propose original ideas and alternatives, use a lively style.",
        {"temperature": 1.0, "top_p": 0.95}, True,
    ),
    BehaviorProfile(
        "concise", mark("Concise"), mark("Short, direct answers"),
        "Answer as briefly as possible: no preambles, no final recaps.",
        {"temperature": 0.5}, True,
    ),
    BehaviorProfile(
        "developer", mark("Developer"), mark("Maintainable code and best practices"),
        "Act as a senior software engineer. Write maintainable, modular, commented code with self-explanatory "
        "names; one script per feature. Test the code by running it before delivering it.",
        {"temperature": 0.3}, True,
    ),
]


def _level(value) -> str:
    """A verification level ("" = none)."""
    from engine.agents.review.levels import normalize_level

    return (normalize_level(value) or "") if value not in (None, "") else ""


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "profile"


class BehaviorProfileStore:
    def __init__(self, file_path: Path):
        self._file = file_path
        self._profiles: dict[str, BehaviorProfile] = {}
        self._load()

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #

    def _load(self) -> None:
        stored = []
        if self._file.exists():
            try:
                stored = json.loads(self._file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
                # The save below would replace the file with the built-in profiles only: the user's assistants are
                # kept aside first (never lost to a damaged or hand-edited file)
                keep_unreadable(self._file, exc)
                stored = []
        self._profiles = {p.id: p for p in BUILTIN_PROFILES}
        for raw in stored if isinstance(stored, list) else []:
            if not isinstance(raw, dict) or raw.get("builtin"):
                continue
            try:
                profile = BehaviorProfile(**{k: raw.get(k) for k in BehaviorProfile.__dataclass_fields__ if k in raw})
            except TypeError:                       # missing id/label (file edited by hand): skipped, not a start-up crash
                logger.warning("Behaviour profile skipped (malformed): %s", str(raw)[:200])
                continue
            if not isinstance(profile.id, str) or not profile.id:
                logger.warning("Behaviour profile skipped (no id): %s", str(raw)[:200])
                continue
            self._profiles[profile.id] = profile
        self._keep_legacy_copy(stored)
        self._save()

    def _keep_legacy_copy(self, stored) -> None:
        """Before the first save in the new format, the old file is kept once next to it (nothing can be lost)."""
        custom = [raw for raw in stored if isinstance(raw, dict) and not raw.get("builtin")] if isinstance(stored, list) else []
        if not custom or all(all(key in raw for key in AGENT_FIELDS) for raw in custom):
            return
        backup = self._file.with_name(LEGACY_BACKUP_NAME)
        if backup.exists():
            return
        try:
            import shutil
            shutil.copy2(self._file, backup)
        except OSError as exc:
            logger.warning("Copy of the behaviour profiles in the previous format not written: %s", exc)

    def _save(self) -> None:
        from engine.core.atomic_write import atomic_write

        self._file.parent.mkdir(parents=True, exist_ok=True)
        # Atomic: a crash mid-write must not leave a truncated file (all custom profiles lost at the next start)
        atomic_write(self._file, json.dumps([p.to_dict() for p in self._profiles.values()], ensure_ascii=False, indent=2))

    # ------------------------------------------------------------------ #
    # API
    # ------------------------------------------------------------------ #

    def list(self) -> list[BehaviorProfile]:
        return list(self._profiles.values())

    def get(self, profile_id: str | None) -> BehaviorProfile:
        """The profile with that id (a legacy id of a built-in profile is mapped to the current one); the default if unknown."""
        profile_id = profile_id or DEFAULT_PROFILE_ID
        profile = self._profiles.get(profile_id) or self._profiles.get(LEGACY_PROFILE_IDS.get(profile_id, ""))
        return profile or self._profiles[DEFAULT_PROFILE_ID]

    def upsert(self, label: str, description: str, directives: str, options: dict[str, Any], profile_id: str | None = None,
               model: str = "", tools: list[str] | None = None, starters: list[str] | None = None, emoji: str = "",
               collection: str = "", verification: str = "") -> BehaviorProfile:
        if not profile_id:
            # A new assistant never takes the place of another one whose name gives the same id ("My bot" / "my bot!")
            profile_id = base = slugify(label)
            number = 2
            while profile_id in self._profiles and not self._profiles[profile_id].builtin:
                profile_id, number = f"{base}-{number}", number + 1
        existing = self._profiles.get(profile_id)
        if existing and existing.builtin:
            raise ValueError(msg("Built-in profiles cannot be changed: create a new one"))
        clean_options = {k: v for k, v in (options or {}).items() if k in ALLOWED_OPTIONS and v is not None}
        profile = BehaviorProfile(
            profile_id, label, description, directives, clean_options, False, model=(model or "").strip(),
            tools=[str(t).strip() for t in (tools or []) if str(t).strip()][:MAX_ASSISTANT_TOOLS],
            starters=[str(s).strip()[:200] for s in (starters or []) if str(s).strip()][:MAX_STARTERS], emoji=(emoji or "")[:8],
            collection=str(collection or "").strip()[:80], verification=_level(verification))
        self._profiles[profile_id] = profile
        self._save()
        return profile

    def delete(self, profile_id: str) -> bool:
        profile = self._profiles.get(profile_id)
        if not profile or profile.builtin:
            return False
        del self._profiles[profile_id]
        self._save()
        return True
