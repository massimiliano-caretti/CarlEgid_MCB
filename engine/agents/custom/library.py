"""
Library of the custom agents: where they come from and how a name is found.

Sources, in order of precedence when two have the same name:
  1. the custom assistants of the web UI (data/behavior_profiles.json, written by the owner: trusted);
  2. the agent files of the open project: .agents/agents/, .claude/agents/, .goose/agents/ (in this order);
  3. the agent files of the home folder: ~/.agents/agents/, ~/.claude/agents/, ~/.goose/agents/ (in this order);
  4. the agent files of the enabled plugins (engine/storage/plugins/): <plugin>/agents/, named <plugin>:<agent>;
  5. CarlEgid's callable roles (engine/agents/roles: planner, tester, reviewer...), found by NAME only (get): they
     are not in available(), so they never join a turn's delegation list, and a user's agent of the same name wins.
A network user (restricted) never sees the agent files (they live in the owner's home and projects): only the
assistants, as the profile list they already read.

Files are read again only when the folder or a file changes (mtime), at most MAX_FILES per folder, non-recursive.
A file that cannot be read is listed with its error (the library page shows it) and is never used.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Callable

from engine.agents.custom.definition import (
    SOURCE_ASSISTANT, SOURCE_HOME, SOURCE_PLUGIN, SOURCE_PROJECT, AgentDefinition, AgentFileError, parse_agent_file,
    slug,
)

logger = logging.getLogger(__name__)

AGENT_DIRS = (".agents/agents", ".claude/agents", ".goose/agents")
MAX_FILES = 100
# "@name ..." at the start of the message (web UI), or "@agent:name" anywhere (VS Code mention token); a plugin's
# agent is "<plugin>:<name>"
LEADING_MENTION = re.compile(r"^\s*@(?:agent:)?([A-Za-z0-9][\w-]{0,39}(?::[A-Za-z0-9][\w-]{0,39})?)(?=\s|$)")
AGENT_MENTION = re.compile(r"(?:^|\s)@agent:([A-Za-z0-9][\w-]{0,39}(?::[A-Za-z0-9][\w-]{0,39})?)(?=\s|$|[.,;:!?)])")


def mention_name(text: str) -> str:
    """The agent name a message invokes ("" when none): a leading "@name" or an "@agent:name" token."""
    match = LEADING_MENTION.match(text or "") or AGENT_MENTION.search(text or "")
    return match.group(1).lower() if match else ""


def agent_key(name: str) -> str:
    """The name to look up: slug() of each part, so "<plugin>:<agent>" keeps its colon."""
    return ":".join(part for part in (slug(piece) for piece in str(name or "").split(":")[:2]) if part)


def assistant_definition(profile) -> AgentDefinition:
    """A custom assistant (engine/assistant/style/behavior_profiles.BehaviorProfile) as an agent definition."""
    return AgentDefinition(
        name=slug(profile.id) or "assistant", description=profile.description or "", instructions=profile.directives or "",
        model=profile.model or "", tools=tuple(profile.tools) if profile.tools else None,
        verification=getattr(profile, "verification", "") or "", source=SOURCE_ASSISTANT, label=profile.label,
        emoji=profile.emoji or "", starters=tuple(profile.starters or ()), collection=getattr(profile, "collection", "") or "",
        options=dict(profile.options or {}),
    )


class _FolderCache:
    """Definitions of one folder, read again when the folder or one of its files changes."""

    def __init__(self):
        self.signature: tuple = ()
        self.items: list[AgentDefinition] = []
        self.errors: list[dict] = []


class AgentLibrary:
    def __init__(self, profiles=None, home: Callable[[], Path] = Path.home,
                 plugins: Callable[[], list[tuple[str, Path]]] | None = None,
                 roles: Callable[[], list[AgentDefinition]] | None = None):
        self._profiles = profiles            # BehaviorProfileStore (None in tests of the files alone)
        self._home = home
        self._plugins = plugins              # () -> [(plugin name, agents folder)]; None = the installed plugins
        self._roles = roles                  # () -> the roles' definitions; None = engine/agents/roles
        self._folders: dict[str, _FolderCache] = {}

    # ------------------------------------------------------------------ #
    # Agent files
    # ------------------------------------------------------------------ #

    def _read_folder(self, folder: Path, source: str, namespace: str = "") -> _FolderCache:
        key = str(folder)
        cache = self._folders.setdefault(key, _FolderCache())
        try:
            files = sorted(folder.glob("*.md"))[:MAX_FILES] if folder.is_dir() else []
            signature = tuple((f.name, f.stat().st_mtime_ns, f.stat().st_size) for f in files if f.is_file())
        except OSError:
            files, signature = [], ()
        if signature == cache.signature and (signature or not cache.items):
            return cache
        cache.signature, cache.items, cache.errors = signature, [], []
        for file in files:
            try:
                if not file.is_file():
                    continue
                text = file.read_text(encoding="utf-8", errors="replace")
                definition = parse_agent_file(text, source=source, path=str(file), fallback_name=file.stem)
                if namespace:
                    definition.name = f"{namespace}:{definition.name}"
                cache.items.append(definition)
            except (AgentFileError, OSError) as exc:
                cache.errors.append({"path": str(file), "error": str(exc)})
                logger.info("Agent file not used: %s (%s)", file, exc)
        return cache

    def _roots(self, project_root: Path | None, include_home: bool) -> list[tuple[Path, str]]:
        roots: list[tuple[Path, str]] = []
        if project_root is not None:
            roots.append((Path(project_root), SOURCE_PROJECT))
        if include_home:
            try:
                home = Path(self._home())
            except RuntimeError:                 # no home folder (service account)
                home = None
            if home is not None and (project_root is None or Path(project_root).resolve() != home.resolve()):
                roots.append((home, SOURCE_HOME))
        return roots

    def file_agents(self, project_root: Path | None, include_home: bool = True) -> tuple[list[AgentDefinition], list[dict]]:
        """(definitions in precedence order without duplicate names, unreadable files with their error)."""
        found: dict[str, AgentDefinition] = {}
        errors: list[dict] = []
        for root, source in self._roots(project_root, include_home):
            for relative in AGENT_DIRS:
                cache = self._read_folder(root / relative, source)
                errors += cache.errors
                for definition in cache.items:
                    found.setdefault(definition.name, definition)
        if include_home:                     # the plugins are the owner's, like the home folder
            for namespace, folder in self._plugin_folders():
                cache = self._read_folder(Path(folder), SOURCE_PLUGIN, namespace)
                errors += cache.errors
                for definition in cache.items:
                    found.setdefault(definition.name, definition)
        return list(found.values()), errors

    def _plugin_folders(self) -> list[tuple[str, Path]]:
        if self._plugins is not None:
            return list(self._plugins())
        from engine.storage.plugins.registry import component_sources
        return [(name, path) for name, path in component_sources("agents") if path.is_dir()]

    # ------------------------------------------------------------------ #
    # Everything the user can use
    # ------------------------------------------------------------------ #

    def assistants(self) -> list[AgentDefinition]:
        if self._profiles is None:
            return []
        return [assistant_definition(p) for p in self._profiles.list() if not p.builtin]

    def available(self, project_root: Path | None = None, include_files: bool = True) -> list[AgentDefinition]:
        """Assistants first, then the agent files (project, home); one definition per name."""
        found: dict[str, AgentDefinition] = {}
        for definition in self.assistants():
            found.setdefault(definition.name, definition)
        if include_files:
            for definition in self.file_agents(project_root)[0]:
                found.setdefault(definition.name, definition)
        return list(found.values())

    def roles(self) -> list[AgentDefinition]:
        """CarlEgid's callable roles (source "role"), last in precedence."""
        if self._roles is not None:
            return list(self._roles())
        from engine.agents.roles.registry import definitions
        return definitions()

    def get(self, name: str, project_root: Path | None = None, include_files: bool = True) -> AgentDefinition | None:
        """The agent of that name: the user's own first, then (the owner only, like the files) a role of CarlEgid."""
        wanted = agent_key(name)
        if not wanted:
            return None
        found = next((d for d in self.available(project_root, include_files) if d.name == wanted), None)
        if found is None and include_files:
            found = next((d for d in self.roles() if d.name == wanted), None)
        return found
