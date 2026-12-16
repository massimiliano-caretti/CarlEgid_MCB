"""
The Skill Creator (SKC-1): a NEW skill folder in the Agent Skills standard, and the shared parts of import and export.

  locations(project_root, home)   where a skill can be written: the home's ~/.agents/skills (the default, read by
                                  every agent tool), ~/.claude/skills (Claude Code's), and the open project's
                                  .agents/skills and .claude/skills when a chat with a project is open
  draft_package(fields)           the files of a draft: SKILL.md rendered from name, description and body, plus the
                                  optional extra files (references/, scripts/, assets/)
  check_draft(...)                the strict report, the model's view of it as the best match (checks.view), the
                                  target folder and whether it exists
  create(...)                     writes the folder atomically through portable.install: never over an existing skill
  spec_status(path)               the strict verdict on a skill folder found on disk (the Skills page's badge)

The owner's only (the routes check it): every location is a folder of his home or of his open project.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import ChatMemory
from engine.memory import agent_skills, skill_spec
from engine.memory.skill_editor import checks, portable
from engine.memory.skill_editor.editor import EditorError

DEFAULT_LOCATION = "home_agents"
LOCATIONS = (("home_agents", agent_skills.SOURCE_HOME, ".agents/skills"),
             ("home_claude", agent_skills.SOURCE_HOME, ".claude/skills"),
             ("project_agents", agent_skills.SOURCE_PROJECT, ".agents/skills"),
             ("project_claude", agent_skills.SOURCE_PROJECT, ".claude/skills"))
MAX_EXTRA_FILES = 20
MAX_EXTRA_BYTES = 256 * 1024


def _home() -> Path:
    return Path.home()


def locations(project_root: Path | None, home: Path | None = None) -> list[dict[str, Any]]:
    """The folders a new skill can be written to (the project's only with an open project)."""
    home = home or _home()
    found = []
    for location, source, relative in LOCATIONS:
        root = home if source == agent_skills.SOURCE_HOME else project_root
        if root is None:
            continue
        path = Path(root) / relative
        found.append({"id": location, "source": source, "path": str(path), "exists": path.is_dir(),
                      "default": location == DEFAULT_LOCATION})
    return found


def location_root(location: str, project_root: Path | None, home: Path | None = None) -> tuple[Path, str]:
    """(skills folder, source) of a location id; EditorError 400 for an unknown one (or a project's without one)."""
    entry = next((item for item in locations(project_root, home) if item["id"] == (location or DEFAULT_LOCATION)), None)
    if entry is None:
        raise EditorError(400, msg("Unknown location: {location}", location=str(location)[:60]))
    return Path(entry["path"]), entry["source"]


def draft_package(fields: dict[str, Any]) -> tuple[portable.Package, list[dict]]:
    """(the package of a draft, the problems of its extra files as issues)."""
    name = str(fields.get("name") or "").strip()
    description = " ".join(str(fields.get("description") or "").split())
    text = skill_spec.render_skill_file(name, description, str(fields.get("body") or ""))
    files = {skill_spec.SKILL_FILE: text.encode("utf-8")}
    problems: list[dict] = []
    extra = fields.get("files") or {}
    if len(extra) > MAX_EXTRA_FILES:
        problems.append(checks.issue(msg("The skill is too large: at most {count} files and {limit} MB",
                                         count=MAX_EXTRA_FILES, limit=1)))
    for relative, content in list(extra.items())[:MAX_EXTRA_FILES]:
        relative = str(relative or "").strip()
        data = str(content or "").encode("utf-8")
        if not portable.safe_relative(relative) or relative == skill_spec.SKILL_FILE:
            problems.append(checks.issue(msg("Unsafe path in the skill: {path}", path=relative[:200])))
        elif len(data) > MAX_EXTRA_BYTES:
            problems.append(checks.issue(msg("The skill is too large: at most {count} files and {limit} MB",
                                             count=MAX_EXTRA_FILES, limit=1)))
        else:
            files[relative] = data
    return portable.Package(folder=name, files=files), problems


def _view(text: str, path: Path, source: str, forked: bool, files: list[str]) -> dict[str, Any]:
    try:
        parsed = agent_skills.parse_skill_file(text, source=source, path=str(path), fallback_name=path.parent.name)
    except agent_skills.SkillFileError:
        return {"line": "", "block": "", "section": "", "tokens": 0}
    parsed.files = sorted(files)[:agent_skills.MAX_BUNDLED_FILES]
    return checks.view(agent_skills.skill_dict(parsed, 1.0, forked))


def taken_elsewhere(services: ChatMemory, project_root: Path | None, name: str, target: Path) -> bool:
    """Another skill the discovery finds (any folder, a plugin or a built-in one) already has this name."""
    skills, _ = agent_skills.library_of(services).discover(project_root)
    return any(skill.name == name and Path(skill.folder) != target for skill in skills)


def check_draft(services: ChatMemory, fields: dict[str, Any], project_root: Path | None,
                home: Path | None = None) -> dict[str, Any]:
    """The strict report on a draft, the model's view of it, its target folder."""
    root, source = location_root(str(fields.get("location") or ""), project_root, home)
    package, problems = draft_package(fields)
    report = package.report(strict=True)
    name = package.folder
    target = root / (name or "_")
    exists = bool(name) and (target.exists() or target.is_symlink())
    errors = problems + report.errors
    warnings = list(report.warnings)
    if exists:
        errors.append(checks.issue(msg("A skill named {name} already exists here: choose another name", name=name)))
    elif skill_spec.NAME_RULE.match(name or "") and taken_elsewhere(services, project_root, name, target):
        warnings.append(checks.issue(msg("Another skill folder is named {name}: only the first one found is used",
                                         name=name)))
    text = package.files[skill_spec.SKILL_FILE].decode("utf-8")
    view = _view(text, target / skill_spec.SKILL_FILE, source, agent_skills.forked_enabled(services.settings),
                 [path for path in package.files if path != skill_spec.SKILL_FILE])
    return {"errors": errors, "warnings": warnings, "name": name, "suggested_name": skill_spec.normalize_name(name),
            "path": str(target), "exists": exists, "text": text, "files": package.listing(), **view}


def create(services: ChatMemory, fields: dict[str, Any], project_root: Path | None,
           home: Path | None = None) -> dict[str, Any]:
    """Writes the draft as a new skill folder; EditorError 400 (not standard), 409 (the name is taken)."""
    found = check_draft(services, fields, project_root, home)
    if found["exists"]:
        raise EditorError(409, msg("A skill named {name} already exists here: choose another name", name=found["name"]))
    if found["errors"]:
        raise EditorError(400, msg("The skill was not saved: {error}", error=found["errors"][0]["text"]),
                          found["errors"])
    root, _ = location_root(str(fields.get("location") or ""), project_root, home)
    package, _ = draft_package(fields)
    try:
        path = portable.install(package, root)
    except portable.PackageProblem as problem:
        raise EditorError(problem.status, problem.message) from problem
    return {"path": str(path / skill_spec.SKILL_FILE), "folder": str(path), "name": package.folder,
            "files": package.listing(), "warnings": found["warnings"]}


def spec_status(skill_md: str) -> dict[str, Any]:
    """The strict verdict on a skill folder on disk: {"standard": no error, "errors": n, "warnings": n, "first": text}
    (a folder that cannot be read: not standard, its problem as the first)."""
    try:
        report = portable.read_folder(Path(skill_md).parent).report(strict=True)
    except portable.PackageProblem as problem:
        return {"standard": False, "errors": 1, "warnings": 0, "first": str(problem.message)}
    first = (report.errors or report.warnings or [{"text": ""}])[0]["text"]
    return {"standard": report.ok, "errors": len(report.errors), "warnings": len(report.warnings), "first": first}


def _folder_named_as_skill(package: portable.Package) -> portable.Package:
    """
    The package in a folder named as its SKILL.md says, when only the folder differs (a repository may keep a skill
    named template-skill in a folder template/): the standard wants them equal, and the name is what the skill is
    known by. Nothing of the files changes; an unusable name keeps the folder (the strict report then says why).
    """
    data, _, _ = skill_spec.split(package.files.get(skill_spec.SKILL_FILE, b"").decode("utf-8", errors="replace"))
    declared = str((data or {}).get("name") or "").strip()
    if declared and declared != package.folder and not skill_spec.name_problem(declared):
        return portable.Package(folder=declared, files=package.files)
    return package


def bring_in(services: ChatMemory, package: portable.Package, *, location: str, name: str, dry_run: bool,
             project_root: Path | None, home: Path | None = None, accept_review: str = "") -> dict[str, Any]:
    """
    Import of an untrusted skill package (a local folder or archive, an official catalog's skill): renamed when the
    user chose a new name, validated strictly, reviewed for safety (install_review: injected text, hidden characters,
    risky code; never run), written as a new folder unless dry_run. The answer describes it either way, the review
    included. When asked to write: EditorError 400 (not standard), 409 (the name is taken), 428 (the review found
    something and the user has not accepted this exact package: accept_review must be the review's digest).
    """
    from engine.memory.skill_editor import install_review

    root, _ = location_root(location, project_root, home)
    wanted = str(name or "").strip()
    if wanted and wanted != package.folder:
        package = portable.renamed(package, wanted)
    elif not wanted:
        package = _folder_named_as_skill(package)
    report = package.report(strict=True)
    # injected text is the review's to show, line by line, and the user's to accept or refuse: not a plain refusal
    errors = [item for item in report.errors if item.get("code") != "injection"]
    review = install_review.review(package.files)
    target = root / package.folder
    exists = target.exists() or target.is_symlink()
    warnings = list(report.warnings)
    if not exists and not errors and taken_elsewhere(services, project_root, package.folder, target):
        warnings.append(checks.issue(msg("Another skill folder is named {name}: only the first one found is used",
                                         name=package.folder)))
    data = report.data
    found = {"name": package.folder, "description": str(data.get("description") or ""),
             "license": str(data.get("license") or ""), "files": package.listing(), "total_bytes": package.total_bytes,
             "errors": errors, "warnings": warnings, "target": str(target), "exists": exists,
             "imported": False, "path": "", "review": review}
    if dry_run:
        return found
    if exists:
        raise EditorError(409, msg("A skill named {name} already exists here: choose another name",
                                   name=package.folder))
    if errors:
        raise EditorError(400, msg("The skill was not saved: {error}", error=errors[0]["text"]), errors)
    if review["findings"] and accept_review != review["digest"]:
        raise EditorError(428, msg("The safety check found {count} points to read before installing: read them, then "
                                   "accept or refuse", count=review["high"] + review["medium"]))
    try:
        path = portable.install(package, root)
    except portable.PackageProblem as problem:
        raise EditorError(problem.status, problem.message) from problem
    return {**found, "imported": True, "path": str(path / skill_spec.SKILL_FILE)}


EVALS_DIR = "evals"                                   # a skill's test cases (SKC-2), never in its archive


def export_archive(skill_md: str) -> tuple[str, bytes]:
    """(folder name, standard archive) of a skill folder on disk, its text files' secrets redacted; EditorError 400
    when it does not follow the standard (it would not load unchanged elsewhere: fix it in the editor first)."""
    from engine.coding.verification.security.secret_scan import redact_secrets

    try:
        package = portable.read_folder(Path(skill_md).parent)
    except portable.PackageProblem as problem:
        raise EditorError(problem.status, problem.message) from problem
    package.files = {relative: data for relative, data in package.files.items()       # its test cases stay home, as
                     if not relative.startswith(EVALS_DIR + "/")            # other packagers do, and hidden files
                     and not any(part.startswith(".") for part in relative.split("/"))}  # (.env...) never travel
    report = package.report(strict=True)
    if not report.ok:
        raise EditorError(400, msg("The skill cannot be exported until it follows the standard: {error}",
                                   error=report.errors[0]["text"]), report.errors)
    for relative, data in list(package.files.items()):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue                                     # a binary asset travels as it is
        clean, _ = redact_secrets(text)
        if clean != text:
            package.files[relative] = clean.encode("utf-8")
    return package.folder, portable.archive_bytes(package)
