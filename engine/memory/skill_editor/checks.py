"""
The checks of a skill draft and the model's view of it.

  check_learned  a learned skill's fields: errors block the save, warnings are shown (an injection-like text, a script
                 that does not parse, a body longer than what the prompt carries)
  check_file     a SKILL.md draft rendered and parsed by the discovery's own parser (agent_skills.parse_skill_file):
                 what it refuses (no description, too big, an instruction injection...) the editor refuses too; the
                 rest of the Agent Skills standard (engine/memory/skill_spec.py, lenient: someone else's skill keeps
                 loading) comes as warnings
  view           the "## Skills" section the turn would write with this skill as its best match, by the same
                 functions (skill_library.skills_prompt_section): the list line, the inlined body (a skill folder's
                 labelled with SKILL_GUARD), its estimated tokens

An issue is {"text", "key", "params"}: the English text and its msg() template for the interface's catalogue.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from engine.core.i18n import Localizable, msg
from engine.llm.context.context_builder.tokens import estimate_text_tokens
from engine.memory import agent_skills, skill_spec
from engine.memory.skill_library import (
    MAX_CODE_IN_PROMPT, PROCEDURE_LANGUAGE, skill_code_block, skill_line, skills_prompt_section,
)
from engine.security.guards.injection_guard import suspicious_phrases

LEARNED_NAME = re.compile(r"^[a-z0-9][a-z0-9_]{0,49}$")
MAX_LEARNED_BODY = 200_000
MAX_TRIGGER = agent_skills.MAX_TRIGGER_CHARS
MAX_DESCRIPTION = agent_skills.MAX_DESCRIPTION_CHARS
AGENT_INLINE_CHARS = 2 * MAX_CODE_IN_PROMPT        # skill_library.skill_code_block's cut for a skill folder


def issue(text: Localizable) -> dict[str, Any]:
    return {"text": str(text), "key": text.key, "params": text.params}


def normalised(fields: dict[str, Any]) -> dict[str, str]:
    """The fields as they are saved: name trimmed, description and trigger on one line, body without trailing space."""
    return {"name": str(fields.get("name") or "").strip(),
            "description": " ".join(str(fields.get("description") or "").split()),
            "trigger": " ".join(str(fields.get("trigger") or "").split()),
            "body": str(fields.get("body") or "").rstrip()}


def _common(fields: dict[str, str]) -> list[dict]:
    errors = []
    if not fields["name"]:
        errors.append(issue(msg("The name is needed")))
    if not fields["description"]:
        errors.append(issue(msg("The description is needed: it says what the skill does and when it applies")))
    elif len(fields["description"]) > MAX_DESCRIPTION:
        errors.append(issue(msg("The description is longer than {limit} characters", limit=MAX_DESCRIPTION)))
    if len(fields["trigger"]) > MAX_TRIGGER:
        errors.append(issue(msg("The trigger is longer than {limit} characters", limit=MAX_TRIGGER)))
    return errors


def check_learned(fields: dict[str, str], language: str) -> tuple[list[dict], list[dict]]:
    """(errors, warnings) of a learned skill's normalised fields."""
    errors, warnings = _common(fields), []
    if fields["name"] and not LEARNED_NAME.match(fields["name"]):
        example = re.sub(r"[^a-z0-9]+", "_", fields["name"].lower()).strip("_")[:50] or "my_skill"
        errors.append(issue(msg("Name: lowercase letters, digits and _ only, at most 50 (for example {example})",
                                example=example)))
    body = fields["body"]
    if not body.strip():
        errors.append(issue(msg("The content is empty")))
    elif len(body) > MAX_LEARNED_BODY:
        errors.append(issue(msg("The content is longer than {limit} characters", limit=MAX_LEARNED_BODY)))
    phrases = suspicious_phrases(f"{fields['description']}\n{fields['trigger']}\n{body}")
    if phrases:
        warnings.append(issue(msg("This text looks like an instruction injection: {phrases}",
                                  phrases="; ".join(phrases[:2]))))
    if language != PROCEDURE_LANGUAGE and body.strip():
        try:
            ast.parse(body)
        except SyntaxError as exc:
            warnings.append(issue(msg("The script does not parse as Python (line {line}): {error}",
                                      line=exc.lineno or 0, error=exc.msg or "")))
    if len(body) > MAX_CODE_IN_PROMPT:
        warnings.append(issue(msg("Only the first {limit} characters go in the prompt; the model reads the rest from "
                                  "the file", limit=MAX_CODE_IN_PROMPT)))
    return errors, warnings


def check_file(fields: dict[str, str], text: str, path: str, source: str
               ) -> tuple[list[dict], list[dict], agent_skills.AgentSkill | None]:
    """(errors, warnings, the parsed skill) of a rendered SKILL.md draft."""
    errors, warnings = _common(fields), []
    if fields["name"] and not agent_skills.NAME_PATTERN.match(fields["name"]):
        errors.append(issue(msg("Name: lowercase letters, digits, - and _ only, at most 64 (for example {example})",
                                example=agent_skills.skill_name(fields["name"]) or "my-skill")))
    skill = None
    try:
        skill = agent_skills.parse_skill_file(text, source=source, path=path, fallback_name=Path(path).parent.name)
    except agent_skills.SkillFileError as exc:
        errors.append(issue(msg("The skill file cannot be used: {error}", error=str(exc))))
    if not fields["body"].strip():
        warnings.append(issue(msg("The instructions are empty")))
    elif len(fields["body"]) > AGENT_INLINE_CHARS:
        warnings.append(issue(msg("Only the first {limit} characters go in the prompt; the model reads the rest from "
                                  "the file", limit=AGENT_INLINE_CHARS)))
    warnings += standard_warnings(text, path, name_refused=bool(fields["name"]) and not
                                  agent_skills.NAME_PATTERN.match(fields["name"]))
    return errors, warnings, skill


# What the editor's own checks above already say (an error or the same warning): not repeated from the standard's
COVERED_CODES = {"name_missing", "description_missing", "description_too_long", "injection", "frontmatter_missing",
                 "yaml", "frontmatter_mapping", "file_too_large", "body_empty"}


def standard_warnings(text: str, path: str, name_refused: bool = False) -> list[dict]:
    """The Agent Skills standard's advice on a SKILL.md draft of the folder `path` lives in (lenient: warnings only;
    the files next to it are checked when they are referenced)."""
    folder = Path(path).parent
    files = agent_skills.bundled_files(folder) if folder.is_dir() else None

    def read(relative: str) -> str | None:
        try:
            return (folder / relative).read_text(encoding="utf-8", errors="replace")[:skill_spec.MAX_FILE_KB * 1024]
        except OSError:
            return None

    report = skill_spec.validate_text(text, folder_name=folder.name if path else None, files=files,
                                      read_file=read if files is not None else None, strict=False)
    skipped = COVERED_CODES | ({"name_format", "name_too_long"} if name_refused else set())
    return [{key: item[key] for key in ("text", "key", "params")} for item in report.warnings
            if item["code"] not in skipped]


def learned_view_dict(fields: dict[str, str], language: str, file_path: str) -> dict[str, Any]:
    """A learned skill draft in the shape of the skill library's search results."""
    suffix = ".md" if language == PROCEDURE_LANGUAGE else ".py"
    path = str(Path(file_path).with_name(f"{fields['name']}{suffix}")) if file_path and fields["name"] else file_path
    return {"name": fields["name"], "description": fields["description"], "language": language,
            "code": fields["body"], "file_path": path, "score": 1.0}


def view(skill: dict[str, Any]) -> dict[str, Any]:
    """The model's view of a skill as the best match of a turn (a forked skill folder: its line only)."""
    section = skills_prompt_section([skill], inline=None if skill.get("fork") else skill)
    return {"line": skill_line(skill), "block": "" if skill.get("fork") else skill_code_block(skill),
            "section": section, "tokens": estimate_text_tokens(section)}
