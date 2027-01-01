"""
The skill under test: a SKILL.md the discovery itself found (the project's of the caller's chat, the home's, a
plugin's or a built-in one), located through the skills editor's own lookup (engine/memory/skill_editor/editor.py
locate_file), never an arbitrary path. Its cases and its improvement are written only when the folder is editable
(the project's or the home's): a plugin's or a built-in skill is evaluated read-only.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg
from engine.memory import agent_skills
from engine.memory.skill_evals import workspace

if TYPE_CHECKING:
    from engine.core.service_views import ChatMemory


@dataclass
class Target:
    entry: dict                       # the editor's entry: path, name, description, source, editable, error
    text: str                         # the SKILL.md as it is on disk now
    skill: agent_skills.AgentSkill | None
    project_root: Path | None

    @property
    def path(self) -> Path:
        return Path(self.entry["path"])

    @property
    def folder(self) -> Path:
        return self.path.parent

    @property
    def name(self) -> str:
        return self.skill.name if self.skill is not None else self.folder.name

    @property
    def editable(self) -> bool:
        return bool(self.entry.get("editable"))

    @property
    def base_hash(self) -> str:
        from engine.memory.skill_editor import skill_file
        return skill_file.text_hash(self.text)

    def root(self, settings: Any) -> Path:
        return workspace.root_of(settings.paths.data_dir, str(self.path), self.name)

    def describe(self) -> dict[str, Any]:
        skill = self.skill
        return {"path": str(self.path), "folder": str(self.folder), "name": self.name,
                "description": skill.description if skill else self.entry.get("description", ""),
                "trigger": skill.trigger if skill else "", "source": self.entry.get("source", ""),
                "editable": self.editable, "error": self.entry.get("error", ""), "base_hash": self.base_hash,
                "model_invocable": bool(skill.model_invocable) if skill else False,
                "forked": bool(skill.fork) if skill else False}


def parse(text: str, path: str, source: str) -> agent_skills.AgentSkill | None:
    """The discovery's own reading of a SKILL.md text (None when it cannot be used)."""
    try:
        return agent_skills.parse_skill_file(text, source=source, path=path, fallback_name=Path(path).parent.name)
    except agent_skills.SkillFileError:
        return None


def locate(services: ChatMemory, path: str, project_root: Path | None) -> Target:
    """The skill named by its SKILL.md path; the editor's EditorError (404) when the discovery did not find it."""
    from engine.memory.skill_editor import editor, skill_file

    entry = editor.locate_file(services, project_root, path)
    try:
        text = skill_file.read(Path(entry["path"]))
    except (OSError, ValueError) as exc:
        raise editor.EditorError(404, msg("Skill not found")) from exc
    skill = parse(text, entry["path"], entry["source"])
    if skill is not None:
        skill.files = agent_skills.bundled_files(Path(entry["path"]).parent)
    return Target(entry=entry, text=text, skill=skill, project_root=project_root)
