"""
The Agent Skills standard (the open SKILL.md format of Claude Code, claude.ai, the Claude API, Codex, Copilot...):
one strict validator for everything CarlEgid writes or brings in, lenient for what it only reads.

    <name>/SKILL.md          YAML frontmatter between --- lines, then Markdown instructions
    <name>/scripts/...       optional: code the instructions tell the model to run (never run by CarlEgid itself)
    <name>/references/...    optional: details read only when needed (one level deep from SKILL.md)
    <name>/assets/...        optional: templates, images, data files

Frontmatter (the standard's keys):
  name            required, 1-64 characters, lowercase a-z, digits and single hyphens, no hyphen at the start or the
                  end, equal to the folder's name; Anthropic's platform also refuses the words "anthropic" and "claude"
  description     required, 1-1024 characters, what the skill does AND when to use it (third person), no XML tags
  license, compatibility (<= 500 characters), metadata (text -> text), allowed-tools (experimental)
Claude Code's extras (context, agent, user-invocable, disable-model-invocation, when_to_use, argument-hint, model,
hooks) are accepted as they are (engine/memory/agent_skills.py reads them).

Two modes, one rule set:
  strict=True    create, import, export: every rule of the standard is an error (the skill must load unchanged in
                 the other tools);
  strict=False   a skill found on disk (someone else's, read by the discovery): only what the discovery itself refuses
                 is an error; the rest of the standard comes as warnings, so existing skills keep loading and the
                 editor shows what to fix.
The authoring advice (body under ~500 lines / ~5000 tokens, details in references/, forward-slash relative paths,
referenced files present, scripts referenced rather than inlined) is a warning in both modes.

An issue is {"level", "code", "field", "text", "key", "params"}: the English text and its msg() template for the
interface's catalogue (the shape of skill_editor/checks.issue, with the level and a stable code for the tests).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Iterable

import yaml

from engine.core.i18n import Localizable, msg

SKILL_FILE = "SKILL.md"
MAX_NAME = 64
MAX_DESCRIPTION = 1024
MAX_COMPATIBILITY = 500
MAX_FILE_KB = 64                          # the discovery reads at most this much of a SKILL.md (agent_skills)
ADVISED_LINES = 500
ADVISED_TOKENS = 5000
MAX_INLINE_CODE_LINES = 40                # a longer fenced block belongs in scripts/
SHORT_DESCRIPTION = 40
RESERVED_WORDS = ("anthropic", "claude")
STANDARD_KEYS = ("name", "description", "license", "compatibility", "metadata", "allowed-tools")
CLAUDE_CODE_KEYS = ("context", "agent", "user-invocable", "disable-model-invocation", "when_to_use", "argument-hint",
                    "model", "hooks", "version")
RESOURCE_FOLDERS = ("scripts", "references", "assets")
ERROR, WARNING = "error", "warning"

NAME_RULE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
XML_TAG = re.compile(r"</?[A-Za-z][\w:.-]*(?:\s[^<>]*)?/?>")
FIRST_OR_SECOND_PERSON = re.compile(r"^(?:i|i'm|i'll|we|we'll|you|you'll|your|my|our)\b", re.IGNORECASE)
FRONTMATTER = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
FENCE = re.compile(r"^(```|~~~)")
# A path the instructions point at: a Markdown link target, or a `code span` that looks like a relative file path
LINK_TARGET = re.compile(r"\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
CODE_SPAN = re.compile(r"`([^`\n]+)`")


@dataclass
class Report:
    """The verdict on a SKILL.md (and its folder): errors block a create / import / export, warnings are advice."""

    errors: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)       # the frontmatter mapping ({} when unreadable)
    body: str = ""

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def name(self) -> str:
        value = self.data.get("name")
        return value if isinstance(value, str) else ""

    def add(self, level: str, code: str, text: Localizable, field_name: str = "") -> None:
        item = {"level": level, "code": code, "field": field_name, "text": str(text), "key": text.key,
                "params": text.params}
        (self.errors if level == ERROR else self.warnings).append(item)

    def codes(self) -> list[str]:
        return [item["code"] for item in self.errors + self.warnings]


# --------------------------------------------------------------------------- #
# Names
# --------------------------------------------------------------------------- #

def normalize_name(text: str) -> str:
    """The standard name closest to a typed one: "My PDF_Tools!" -> "my-pdf-tools" ("" when nothing is left)."""
    name = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")
    return name[:MAX_NAME].rstrip("-")


def portable_name(text: str, fallback: str = "skill") -> str:
    """normalize_name without the reserved words (an exported learned skill must load on Anthropic's platform)."""
    parts = [part for part in normalize_name(text).split("-") if part and part not in RESERVED_WORDS]
    name = "-".join(parts)
    for word in RESERVED_WORDS:
        name = name.replace(word, "")
    return normalize_name(name) or fallback


def name_problem(name: str) -> str:
    """The code of what makes a name non-standard ("" = a standard name); the folder name is not checked here."""
    if not name:
        return "name_missing"
    if len(name) > MAX_NAME:
        return "name_too_long"
    if not NAME_RULE.match(name):
        return "name_format"
    if any(word in name for word in RESERVED_WORDS):
        return "name_reserved"
    return ""


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #

def split(text: str) -> tuple[dict[str, Any] | None, str, str]:
    """(frontmatter mapping or None, body, problem code) of a SKILL.md text."""
    match = FRONTMATTER.match(text or "")
    if not match:
        return None, (text or "").strip(), "frontmatter_missing"
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        return None, text[match.end():].strip(), "yaml:" + str(exc).splitlines()[0]
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return None, text[match.end():].strip(), "frontmatter_mapping"
    return data, text[match.end():].replace("\r\n", "\n").strip(), ""


def validate_text(text: str, *, folder_name: str | None = None, files: Iterable[str] | None = None,
                  read_file=None, strict: bool = True) -> Report:
    """
    The report on a SKILL.md text. folder_name: the folder it lives (or will live) in, None = not checked. files: the
    relative paths of the other files of its folder (None = not known: referenced files are not checked). read_file:
    (relative path) -> text or None, to check that the referenced Markdown files do not chain further references.
    """
    from engine.security.guards.injection_guard import suspicious_phrases

    report = Report()
    level = ERROR if strict else WARNING
    if len((text or "").encode("utf-8", errors="replace")) > MAX_FILE_KB * 1024:
        report.add(ERROR, "file_too_large", msg("SKILL.md is larger than {limit} KB", limit=MAX_FILE_KB))
    data, body, problem = split(text)
    report.body = body
    if problem == "frontmatter_missing":
        report.add(ERROR, problem, msg("The file must start with a YAML frontmatter between --- lines"))
        return report
    if problem.startswith("yaml:"):
        report.add(ERROR, "yaml", msg("The frontmatter is not valid YAML: {error}", error=problem[5:]))
        return report
    if problem:
        report.add(ERROR, problem, msg("The frontmatter must be a mapping of keys and values"))
        return report
    report.data = data
    _check_name(report, data, folder_name, level)
    _check_description(report, data, level)
    _check_optional(report, data, level)
    _check_body(report, body, set(files) if files is not None else None, read_file)
    phrases = suspicious_phrases(f"{data.get('description') or ''}\n{body}")
    if phrases:
        report.add(ERROR, "injection", msg("This text looks like an instruction injection: {phrases}",
                                           phrases="; ".join(phrases[:2])))
    return report


def _check_name(report: Report, data: dict, folder_name: str | None, level: str) -> None:
    name = data.get("name")
    if name is None or (isinstance(name, str) and not name.strip()):
        report.add(ERROR, "name_missing", msg("The name is needed"), "name")
        return
    if not isinstance(name, str):
        report.add(ERROR, "name_type", msg("{key} must be text", key="name"), "name")
        return
    problem = name_problem(name)
    if problem == "name_too_long":
        report.add(level, problem, msg("{key}: at most {limit} characters", key="name", limit=MAX_NAME), "name")
    elif problem == "name_format":
        report.add(level, problem, msg("Name: only lowercase letters, digits and single hyphens, not at the start or "
                                       "the end (for example {example})",
                                       example=normalize_name(name) or "my-skill"), "name")
    elif problem == "name_reserved":
        report.add(level, problem, msg("Name: the words anthropic and claude are reserved"), "name")
    if folder_name is not None and folder_name != name:
        report.add(level, "name_folder", msg("The name {name} differs from its folder {folder}: they must be equal",
                                             name=name, folder=folder_name), "name")


def _check_description(report: Report, data: dict, level: str) -> None:
    description = data.get("description")
    if description is None or (isinstance(description, str) and not description.strip()):
        report.add(ERROR, "description_missing",
                   msg("The description is needed: it says what the skill does and when it applies"), "description")
        return
    if not isinstance(description, str):
        report.add(level, "description_type", msg("{key} must be text", key="description"), "description")
        description = str(description)
    if len(description) > MAX_DESCRIPTION:
        report.add(level, "description_too_long",
                   msg("{key}: at most {limit} characters", key="description", limit=MAX_DESCRIPTION), "description")
    if XML_TAG.search(description):
        report.add(level, "description_xml", msg("{key} must not contain XML tags", key="description"), "description")
    plain = " ".join(description.split())
    if FIRST_OR_SECOND_PERSON.match(plain):
        report.add(WARNING, "description_person", msg("Write the description in the third person (\"Extracts...\", "
                                                      "not \"I...\" or \"You...\")"), "description")
    if len(plain) < SHORT_DESCRIPTION:
        report.add(WARNING, "description_short",
                   msg("The description is very short: say what the skill does and when to use it"), "description")


def _check_optional(report: Report, data: dict, level: str) -> None:
    for key in ("license", "compatibility"):
        if key in data and data[key] is not None and not isinstance(data[key], str):
            report.add(level, f"{key}_type", msg("{key} must be text", key=key), key)
    compatibility = data.get("compatibility")
    if isinstance(compatibility, str) and len(compatibility) > MAX_COMPATIBILITY:
        report.add(level, "compatibility_too_long",
                   msg("{key}: at most {limit} characters", key="compatibility", limit=MAX_COMPATIBILITY),
                   "compatibility")
    metadata = data.get("metadata")
    if metadata is not None:
        if not isinstance(metadata, dict):
            report.add(level, "metadata_type", msg("metadata must map names to text values"), "metadata")
        elif not all(isinstance(key, str) and isinstance(value, str) for key, value in metadata.items()):
            report.add(WARNING, "metadata_values", msg("metadata must map names to text values"), "metadata")
    tools = data.get("allowed-tools")
    if tools is not None and not (isinstance(tools, str) or
                                  (isinstance(tools, list) and all(isinstance(item, str) for item in tools))):
        report.add(level, "allowed_tools_type", msg("allowed-tools must be a list or text of tool names"),
                   "allowed-tools")
    for key in data:
        if key not in STANDARD_KEYS and key not in CLAUDE_CODE_KEYS:
            report.add(WARNING, "key_unknown", msg("{key} is not a standard key: other tools may ignore it",
                                                   key=str(key)), str(key))


def referenced_paths(body: str) -> list[str]:
    """The files of the skill folder the instructions point at, in order, without duplicates: Markdown link targets
    (URLs and anchors left out) and `code spans` that start with scripts/, references/, assets/ or ./ (a span such as
    `/v1/models` or `~/.agents/skills` names something else, not a file of the skill)."""
    found: list[str] = []
    in_fence = False
    for line in (body or "").split("\n"):
        if FENCE.match(line.strip()):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        spans = [span.strip() for span in CODE_SPAN.findall(line)]
        spans = [span for span in spans if span.split()[0:1] == [span] and
                 (span.startswith("./") or span.replace("\\", "/").split("/")[0] in RESOURCE_FOLDERS)
                 and "<" not in span and span.rstrip("/\\") not in RESOURCE_FOLDERS]
        for candidate in LINK_TARGET.findall(line) + spans:
            candidate = candidate.split("#", 1)[0].strip()
            if not candidate or (re.match(r"^[a-z][a-z0-9+.-]*:", candidate, re.IGNORECASE)
                                 and not re.match(r"^[A-Za-z]:[\\/]", candidate)):
                continue                               # a URL (http:, mailto:...), not a Windows drive
            found.append(candidate)
    return list(dict.fromkeys(found))


def _check_body(report: Report, body: str, files: set[str] | None, read_file) -> None:
    from engine.llm.context.context_builder.tokens import estimate_text_tokens

    if not body.strip():
        report.add(WARNING, "body_empty", msg("The instructions are empty"), "body")
        return
    lines = body.count("\n") + 1
    if lines > ADVISED_LINES:
        report.add(WARNING, "body_lines", msg("The instructions have {count} lines: keep SKILL.md under {limit} and "
                                              "move details to references/", count=lines, limit=ADVISED_LINES), "body")
    tokens = estimate_text_tokens(body)
    if tokens > ADVISED_TOKENS:
        report.add(WARNING, "body_tokens", msg("The instructions are about {tokens} tokens: keep them under {limit} "
                                               "and move details to references/", tokens=tokens, limit=ADVISED_TOKENS),
                   "body")
    block = 0
    longest = 0
    for line in body.split("\n"):
        if FENCE.match(line.strip()):
            longest, block = (max(longest, block - 1), 0) if block else (longest, 1)
        elif block:
            block += 1
    if longest > MAX_INLINE_CODE_LINES:
        report.add(WARNING, "inline_code", msg("A code block of {count} lines is inlined: put the script in scripts/ "
                                               "and reference it", count=longest), "body")
    for path in referenced_paths(body):
        if "\\" in path:
            report.add(WARNING, "path_backslash", msg("Use forward slashes in paths: {path}", path=path), "body")
            continue
        if path.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", path):
            report.add(WARNING, "path_absolute", msg("Use a path relative to the skill folder: {path}", path=path),
                       "body")
            continue
        relative = PurePosixPath(path.removeprefix("./")).as_posix()
        if files is None or ".." in PurePosixPath(relative).parts:
            continue
        if relative not in files and not any(name.startswith(relative.rstrip("/") + "/") for name in files):
            report.add(WARNING, "reference_missing",
                       msg("Referenced file not found in the skill folder: {path}", path=relative), "body")
        elif read_file is not None and relative.endswith(".md"):
            nested = [item for item in referenced_paths(read_file(relative) or "")
                      if PurePosixPath(item.removeprefix("./")).as_posix() in files
                      or PurePosixPath(relative).parent.joinpath(item).as_posix() in files]
            if nested:
                report.add(WARNING, "reference_nested", msg("{path} refers to further files: keep references one "
                                                            "level deep from SKILL.md", path=relative), "body")


# --------------------------------------------------------------------------- #
# A whole skill package (the files of one folder, in memory)
# --------------------------------------------------------------------------- #

def validate_files(files: dict[str, bytes], folder_name: str, *, strict: bool = True) -> Report:
    """The report on the files of one skill folder ({relative posix path: bytes}, SKILL.md at the root)."""
    raw = files.get(SKILL_FILE)
    if raw is None:
        report = Report()
        report.add(ERROR, "skill_file_missing", msg("No skill found at {path}", path=f"{folder_name}/{SKILL_FILE}"))
        return report
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        report = Report()
        report.add(ERROR, "encoding", msg("{key} must be text", key=SKILL_FILE))
        return report
    others = [name for name in files if name != SKILL_FILE]

    def read(relative: str) -> str | None:
        try:
            return files[relative].decode("utf-8") if relative in files else None
        except UnicodeDecodeError:
            return None

    return validate_text(text, folder_name=folder_name, files=others, read_file=read, strict=strict)


def render_skill_file(name: str, description: str, body: str, extra: dict[str, Any] | None = None) -> str:
    """A new SKILL.md: the frontmatter (name, description, then the extra keys as given) and the body."""
    head = yaml.safe_dump({"name": name, "description": description, **(extra or {})}, sort_keys=False,
                          allow_unicode=True, width=1_000_000).rstrip("\n")
    body = str(body or "").replace("\r\n", "\n").strip("\n")
    return f"---\n{head}\n---\n\n{body}\n" if body else f"---\n{head}\n---\n"


TEMPLATE = """# {title}

## When to use this skill
- The requests it is for, in the user's words.
- What it is NOT for (so it is not picked by mistake).

## Instructions
1. The first step, as an imperative sentence.
2. The next step; say which tool or script to use and what to check.
3. How to report the result (format, where to save it).

## Examples
Input: a typical request.
Output: what a good answer looks like.

## Resources
- Details that are needed only sometimes go in `references/` (one file per topic, linked from here).
- Code that should run as it is goes in `scripts/`: tell the model to run it, not to read it.
"""


def template_body(name: str = "") -> str:
    """The starting instructions of a new skill (the structure of the standard's authoring advice)."""
    title = " ".join(part.capitalize() for part in normalize_name(name).split("-")) or "My skill"
    return TEMPLATE.format(title=title)


def main(argv: list[str] | None = None) -> int:
    """`python -m engine.memory.skill_spec <skill folder>...`: the strict report of each folder (exit 1 on errors)."""
    import sys
    from pathlib import Path

    failed = False
    for argument in (argv if argv is not None else sys.argv[1:]):
        folder = Path(argument).expanduser()
        if folder.name == SKILL_FILE:
            folder = folder.parent
        files = {}
        for path in sorted(folder.rglob("*")) if folder.is_dir() else []:
            if path.is_file() and not path.is_symlink() and len(files) < 500:
                files[path.relative_to(folder).as_posix()] = path.read_bytes()
        report = validate_files(files, folder.name, strict=True)
        print(f"{folder}: {'ok' if report.ok else 'NOT VALID'}")
        for item in report.errors:
            print(f"  error: {item['text']}")
        for item in report.warnings:
            print(f"  warning: {item['text']}")
        failed = failed or not report.ok
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
