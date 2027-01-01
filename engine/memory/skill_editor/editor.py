"""
Load, check, save and restore of a skill in the editor (both kinds; the access rules are the routes', see
engine/api/routes/knowledge/skill_editor.py). Every save and every restore first keeps the state it replaces
(versions.py); an unchanged draft saves nothing. A skill folder is located only among the SKILL.md files the
discovery itself found (a usable skill or one listed with its error), never by an arbitrary path.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.core.i18n import Localizable, msg
from engine.core.service_views import ChatMemory
from engine.memory import agent_skills
from engine.memory.skill_editor import checks, skill_file
from engine.memory.skill_editor.versions import (
    KIND_FILE, KIND_LEARNED, REASON_EDIT, REASON_RESTORE, SkillVersions, file_key, learned_key,
)

EDITABLE_SOURCES = (agent_skills.SOURCE_PROJECT, agent_skills.SOURCE_HOME)


class EditorError(Exception):
    """A refusal with its HTTP status: 400 invalid (issues), 403, 404, 409 stale file, 428 confirmation needed."""

    def __init__(self, status: int, message: Localizable, issues: list[dict] | None = None):
        super().__init__(str(message))
        self.status, self.message, self.issues = status, message, issues or []


def _not_found() -> EditorError:
    return EditorError(404, msg("Skill not found"))


# --------------------------------------------------------------------------- #
# Learned skills (CarlEgid's store)
# --------------------------------------------------------------------------- #

def learned_draft(skill: dict[str, Any]) -> dict[str, Any]:
    return {"kind": KIND_LEARNED, "id": skill["id"], "path": skill["file_path"], "source": "carlegid",
            "name": skill["name"], "description": skill["description"], "trigger": skill.get("trigger") or "",
            "body": skill["code"], "language": skill["language"], "editable": True, "in_place": False,
            "base_hash": skill_file.text_hash(f"{skill['name']}\n{skill['description']}\n{skill.get('trigger') or ''}"
                                              f"\n{skill['code']}"),
            "forked": False, "model_invocable": True, "error": "", "updated_at": skill.get("updated_at") or ""}


def own_learned(services: ChatMemory, skill_id: str, user_id: str | None) -> dict[str, Any]:
    skill = services.skills.get(skill_id) if services.skills and skill_id else None
    if not skill or skill["user_id"] != user_id:
        raise _not_found()                        # another user's skill: as if it did not exist
    return skill


def check_learned_fields(services: ChatMemory, skill: dict[str, Any], fields: dict[str, str]) -> tuple[list, list]:
    errors, warnings = checks.check_learned(fields, skill["language"])
    if fields["name"] != skill["name"] and services.database.query(
            "SELECT 1 FROM skills WHERE name = ? AND id != ?", (fields["name"], skill["id"])):
        errors.append(checks.issue(msg("Another skill already has this name")))
    return errors, warnings


async def save_learned(services: ChatMemory, skill_id: str, user_id: str | None, fields: dict[str, Any], *, actor: str,
                       reason: str = REASON_EDIT, base_hash: str = "") -> dict[str, Any]:
    """base_hash: the draft's when it was opened ("" = not checked, a restore): a skill CarlEgid changed meanwhile
    (a task saved it again) is not overwritten unseen."""
    skill = own_learned(services, skill_id, user_id)
    fields = checks.normalised(fields)
    errors, _ = check_learned_fields(services, skill, fields)
    if errors:
        raise EditorError(400, msg("The skill was not saved: {error}", error=errors[0]["text"]), errors)
    current = learned_draft(skill)
    if base_hash and base_hash != current["base_hash"]:
        raise EditorError(409, msg("The skill changed since you opened it: open it again"))
    if all(current[key] == fields[key] for key in ("name", "description", "trigger", "body")):
        return current
    SkillVersions(services.database).record(learned_key(skill_id), {**current, "path": skill["file_path"]},
                                            user_id=user_id, reason=reason, actor=actor)
    try:
        saved = await services.skills.edit(skill_id, user_id, name=fields["name"], description=fields["description"],
                                           trigger=fields["trigger"], code=fields["body"])
    except ValueError as exc:
        raise EditorError(400, msg("The skill was not saved: {error}", error=str(exc))) from exc
    return learned_draft(saved)


async def restore_learned(services: ChatMemory, skill_id: str, user_id: str | None, version_id: str, *,
                          actor: str) -> dict:
    own_learned(services, skill_id, user_id)
    version = SkillVersions(services.database).get(learned_key(skill_id), version_id)
    if version is None:
        raise EditorError(404, msg("Version not found"))
    return await save_learned(services, skill_id, user_id, version, actor=actor, reason=REASON_RESTORE)


# --------------------------------------------------------------------------- #
# Skill folders (SKILL.md on disk, the owner's)
# --------------------------------------------------------------------------- #

def _source_of(library: agent_skills.AgentSkillLibrary, project_root: Path | None, path: str) -> str:
    for folder, source in library.skill_folders(project_root):
        if Path(path).is_relative_to(folder):
            return source
    return agent_skills.SOURCE_PLUGIN


def file_entries(services: ChatMemory, project_root: Path | None) -> list[dict[str, Any]]:
    """Every SKILL.md the discovery found: the usable ones (in precedence order) and those listed with their error."""
    library = agent_skills.library_of(services)
    skills, errors = library.discover(project_root)
    rows = [{"path": skill.path, "name": skill.name, "description": skill.description, "source": skill.source,
             "editable": skill.source in EDITABLE_SOURCES, "error": "", "forked": skill.fork} for skill in skills]
    for error in errors:
        source = _source_of(library, project_root, error["path"])
        rows.append({"path": error["path"], "name": Path(error["path"]).parent.name, "description": "",
                     "source": source, "editable": source in EDITABLE_SOURCES, "error": error["error"],
                     "forked": False})
    return rows


def locate_file(services: ChatMemory, project_root: Path | None, path: str) -> dict[str, Any]:
    entry = next((row for row in file_entries(services, project_root) if row["path"] == path), None)
    if entry is None:
        raise _not_found()
    return entry


def file_draft(services: ChatMemory, entry: dict[str, Any]) -> dict[str, Any]:
    path = Path(entry["path"])
    try:
        text = skill_file.read(path)
    except skill_file.SkillFileTooLarge as exc:
        raise EditorError(400, msg("The skill file cannot be used: {error}", error=str(exc))) from exc
    except OSError as exc:
        raise _not_found() from exc
    fields = skill_file.fields_of(text)
    try:
        parsed = agent_skills.parse_skill_file(text, source=entry["source"], path=str(path),
                                               fallback_name=path.parent.name)
    except agent_skills.SkillFileError:
        parsed = None
    return {"kind": KIND_FILE, "id": "", "path": str(path), "source": entry["source"], **fields,
            "language": agent_skills.AGENT_SKILL_LANGUAGE, "editable": entry["editable"], "in_place": True,
            "base_hash": skill_file.text_hash(text),
            "forked": bool(parsed and parsed.fork and agent_skills.forked_enabled(services.settings)),
            "model_invocable": bool(parsed.model_invocable) if parsed else True, "error": entry["error"],
            "updated_at": ""}


def check_file_fields(services: ChatMemory, entry: dict[str, Any], fields: dict[str, str], text: str,
                      project_root: Path | None) -> tuple[list, list, str, agent_skills.AgentSkill | None]:
    """(errors, warnings, rendered text, parsed skill) of a draft of a skill folder."""
    rendered = skill_file.render(text, fields)
    errors, warnings, skill = checks.check_file(fields, rendered, entry["path"], entry["source"])
    if skill is not None and any(row["name"] == skill.name and row["path"] != entry["path"] and not row["error"]
                                 for row in file_entries(services, project_root)):
        warnings.append(checks.issue(msg("Another skill folder is named {name}: only the first one found is used",
                                         name=skill.name)))
    return errors, warnings, rendered, skill


def _writable(entry: dict[str, Any], text: str, base_hash: str, confirm: bool) -> None:
    if not entry["editable"]:
        raise EditorError(403, msg("A plugin's skill is read-only: its plugin owns the file"))
    if base_hash != skill_file.text_hash(text):
        raise EditorError(409, msg("The file changed on disk since you opened it: open it again"))
    if not confirm:
        raise EditorError(428, msg("Editing the file in place needs your confirmation: {path}", path=entry["path"]))


def _keep(services: ChatMemory, entry: dict[str, Any], text: str, user_id: str | None, reason: str, actor: str) -> None:
    fields = skill_file.fields_of(text)
    SkillVersions(services.database).record(file_key(str(Path(entry["path"]).resolve())),
                                            {**fields, "text": text, "path": entry["path"],
                                             "language": agent_skills.AGENT_SKILL_LANGUAGE},
                                            user_id=user_id, reason=reason, actor=actor)


def save_file(services: ChatMemory, entry: dict[str, Any], fields: dict[str, Any], *, base_hash: str, confirm: bool,
              user_id: str | None, actor: str, project_root: Path | None) -> dict[str, Any]:
    path = Path(entry["path"])
    text = skill_file.read(path)
    fields = checks.normalised(fields)
    errors, _, rendered, _ = check_file_fields(services, entry, fields, text, project_root)
    if errors:
        raise EditorError(400, msg("The skill was not saved: {error}", error=errors[0]["text"]), errors)
    if rendered == text:
        return file_draft(services, entry)
    _writable(entry, text, base_hash, confirm)
    _keep(services, entry, text, user_id, REASON_EDIT, actor)
    skill_file.write(path, rendered)
    return file_draft(services, entry)


def restore_file(services: ChatMemory, entry: dict[str, Any], version_id: str, *, base_hash: str, confirm: bool,
                 user_id: str | None, actor: str) -> dict[str, Any]:
    path = Path(entry["path"])
    version = SkillVersions(services.database).get(file_key(str(path.resolve())), version_id)
    if version is None:
        raise EditorError(404, msg("Version not found"))
    text = skill_file.read(path)
    if version["text"] == text:
        return file_draft(services, entry)
    _writable(entry, text, base_hash, confirm)
    _keep(services, entry, text, user_id, REASON_RESTORE, actor)
    skill_file.write(path, version["text"])
    return file_draft(services, entry)
