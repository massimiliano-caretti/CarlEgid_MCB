"""One handler per kind of item (folders, saved prompts, skills, skill folders, MCP servers)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from engine.coding.verification.security.secret_scan import redact_secrets
from engine.core.i18n import msg
from engine.integrations.mcp_catalog import NAME_PATTERN as MCP_NAME_PATTERN
from engine.integrations.mcp_catalog import build_config, catalog_entry
from engine.security.guards.url_guard import static_problem

from engine.integrations.packages.common import (
    ITEM_NAME,
    MAX_ITEM_BYTES,
    PackageError,
    _data_dir,
    _empty_requires,
    _frontmatter,
    _requires_of_text,
    _safe_member_name,
)
from engine.core.service_views import UserExtensions


KINDS = ("agent", "recipe", "prompt", "skill", "mcp", "skill_folder", "command", "hook")


# --------------------------------------------------------------------------- #
# Kind handlers
# --------------------------------------------------------------------------- #

class KindHandler:
    kind = ""
    suffix = ""

    def available(self, services: UserExtensions) -> bool:
        return True

    def list(self, services: UserExtensions, user_id: str | None) -> list[dict[str, str]]:
        """Exportable items: [{"name", "description"}]."""
        return []

    def export(self, services: UserExtensions, user_id: str | None, name: str) -> tuple[str, str]:
        """(content, description) of an item, secrets already removed."""
        raise PackageError(msg("Item not found: {item}", item=f"{self.kind}/{name}"))

    def requires(self, content: str) -> dict[str, set[str]]:
        return {key: set(value) for key, value in _requires_of_text(content).items()}

    def target(self, services: UserExtensions, user_id: str | None, name: str) -> str:
        return ""

    def exists(self, services: UserExtensions, user_id: str | None, name: str) -> bool:
        return False

    def validate(self, content: str) -> None:
        """Refuses content this kind cannot install (checked at review time)."""

    async def install(self, services: UserExtensions, user_id: str | None, name: str, content: str, description: str,
                      package: str) -> str:
        raise PackageError(msg("This kind of item cannot be installed here: {kind}", kind=self.kind))


class FolderHandler(KindHandler):
    """Items that are plain files in a folder (agents, recipes, prompts): installed as new files, never overwritten."""

    def __init__(self, kind: str, suffix: str, folder):
        self.kind, self.suffix = kind, suffix
        self._folder = folder                    # callable(services) -> Path

    def folder(self, services: UserExtensions) -> Path:
        return Path(self._folder(services))

    def list(self, services: UserExtensions, user_id):
        folder = self.folder(services)
        if not folder.is_dir():
            return []
        items = []
        for path in sorted(folder.glob(f"*{self.suffix}")):
            if path.is_file() and not path.is_symlink() and ITEM_NAME.match(path.stem):
                meta = _frontmatter(path.read_text(encoding="utf-8", errors="replace"))
                items.append({"name": path.stem, "description": str(meta.get("description") or meta.get("title") or "")[:300]})
        return items

    def export(self, services: UserExtensions, user_id, name):
        path = self.folder(services) / f"{name}{self.suffix}"
        if not ITEM_NAME.match(name) or not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_ITEM_BYTES:
            raise PackageError(msg("Item not found: {item}", item=f"{self.kind}/{name}"))
        text, _ = redact_secrets(path.read_text(encoding="utf-8", errors="replace"))
        meta = _frontmatter(text)
        return text, str(meta.get("description") or meta.get("title") or "")[:300]

    def target(self, services: UserExtensions, user_id, name):
        return str(self.folder(services) / f"{name}{self.suffix}")

    def exists(self, services: UserExtensions, user_id, name):
        return (self.folder(services) / f"{name}{self.suffix}").exists()

    async def install(self, services: UserExtensions, user_id, name, content, description, package):
        folder = self.folder(services)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{name}{self.suffix}"
        try:
            with target.open("x", encoding="utf-8") as handle:     # never replaces an existing file
                handle.write(content)
        except FileExistsError as exc:
            raise PackageError(msg("Already exists: {item}", item=str(target))) from exc
        return str(target)


class SavedPromptHandler(KindHandler):
    """Saved prompts of the library (per user, versioned, engine/agents/custom/saved_prompts.py).

    A prompt travels as Markdown: a frontmatter with name / title / description, then the text with its {{variables}}.
    Installed as a new prompt of the installing user (never replaces one with the same name)."""

    kind, suffix = "prompt", ".md"

    def available(self, services: UserExtensions) -> bool:
        return getattr(services, "saved_prompts", None) is not None

    @staticmethod
    def _find(services: UserExtensions, user_id, name):
        return next((p for p in services.saved_prompts.list(user_id) if p["name"] == name), None)

    def list(self, services: UserExtensions, user_id):
        return [{"name": p["name"], "description": (p.get("description") or p.get("title") or "")[:300]}
                for p in services.saved_prompts.list(user_id) if ITEM_NAME.match(p["name"])]

    def export(self, services: UserExtensions, user_id, name):
        prompt = self._find(services, user_id, name)
        if prompt is None:
            raise PackageError(msg("Item not found: {item}", item=f"{self.kind}/{name}"))
        import yaml
        head = yaml.safe_dump({"name": prompt["name"], "title": prompt.get("title") or "",
                               "description": prompt.get("description") or ""}, allow_unicode=True, sort_keys=False)
        text, _ = redact_secrets(f"---\n{head}---\n{prompt['text']}\n")
        return text, (prompt.get("description") or "")[:300]

    @staticmethod
    def _body(content: str) -> str:
        return re.sub(r"^---\s*\n.*?\n---\s*(?:\n|$)", "", content or "", count=1, flags=re.S).strip()

    def validate(self, content):
        if not self._body(content):
            raise PackageError(msg("The text of the prompt is empty"))

    def target(self, services: UserExtensions, user_id, name):
        return f"/{name}"

    def exists(self, services: UserExtensions, user_id, name):
        return self._find(services, user_id, name) is not None

    async def install(self, services: UserExtensions, user_id, name, content, description, package):
        from engine.agents.custom.saved_prompts import PromptError
        meta = _frontmatter(content)
        try:
            services.saved_prompts.save(user_id, name, self._body(content), title=str(meta.get("title") or ""),
                                        description=str(meta.get("description") or description or ""))
        except PromptError as exc:
            raise PackageError(exc.args[0] if exc.args else str(exc)) from exc
        return f"/{name}"


class SkillHandler(KindHandler):
    """Skills of the skill library (per user): the code or procedure is stored, never run at install."""

    kind, suffix = "skill", ".json"

    def available(self, services: UserExtensions) -> bool:
        return getattr(services, "skills", None) is not None

    def list(self, services: UserExtensions, user_id):
        return [{"name": skill["name"], "description": skill["description"][:300]} for skill in services.skills.list(user_id)]

    def export(self, services: UserExtensions, user_id, name):
        skill = next((s for s in services.skills.list(user_id) if s["name"] == name), None)
        if skill is None:
            raise PackageError(msg("Item not found: {item}", item=f"skill/{name}"))
        code, _ = redact_secrets(skill["code"])
        description, _ = redact_secrets(skill["description"])
        content = json.dumps({"name": skill["name"], "description": description, "language": skill["language"],
                              "code": code}, ensure_ascii=False, indent=1)
        return content, description[:300]

    def validate(self, content):
        data = _json_object(content)
        if not isinstance(data.get("code"), str) or not data["code"].strip():
            raise PackageError(msg("Invalid item: {item}", item="skill"))

    def requires(self, content):
        data = _json_object(content)
        return {key: set(value) for key, value in _requires_of_text(str(data.get("code", ""))).items()}

    def target(self, services: UserExtensions, user_id, name):
        return msg("skill library of your account")

    def exists(self, services: UserExtensions, user_id, name):
        return any(s["name"] == name for s in services.skills.list(user_id))

    async def install(self, services: UserExtensions, user_id, name, content, description, package):
        data = _json_object(content)
        language = str(data.get("language") or "python")
        saved = await services.skills.save(name, str(data.get("description") or description), str(data["code"]), user_id,
                                           language=language if re.fullmatch(r"[a-z0-9_+-]{1,20}", language) else "python",
                                           deduplicate=False)
        return saved["name"] if saved else name


class SkillFolderHandler(KindHandler):
    """
    Portable SKILL.md folders (engine/memory/agent_skills.py) of the home's ~/.agents/skills (and the other home skills
    folders when exporting). One item = one JSON object {"name", "description", "files": {relative path: text}}:
    the folder's text files (binary files are left out). Installed as a NEW folder under ~/.agents/skills/<name>/
    (never overwritten); its scripts are written, never run.
    """

    kind, suffix = "skill_folder", ".json"
    MAX_FILES = 50

    @staticmethod
    def install_root() -> Path:
        return Path.home() / ".agents" / "skills"

    @staticmethod
    def _home_skills(services: UserExtensions):
        from engine.memory.agent_skills import SOURCE_BUILTIN, library_of
        # no project: the home folders only; the built-in skills ship with every CarlEgid, they never travel
        return [skill for skill in library_of(services).discover(None)[0] if skill.source != SOURCE_BUILTIN]

    def list(self, services: UserExtensions, user_id):
        return [{"name": skill.name, "description": skill.description[:300]} for skill in self._home_skills(services)
                if ITEM_NAME.match(skill.name)]

    def export(self, services: UserExtensions, user_id, name):
        skill = next((s for s in self._home_skills(services) if s.name == name), None)
        if skill is None:
            raise PackageError(msg("Item not found: {item}", item=f"{self.kind}/{name}"))
        folder = Path(skill.folder)
        files: dict[str, str] = {}
        for relative in ["SKILL.md", *skill.files][:self.MAX_FILES]:
            path = folder / relative
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_ITEM_BYTES:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue                                         # binary assets do not travel
            files[relative] = redact_secrets(text)[0]
        description, _ = redact_secrets(skill.description)
        content = json.dumps({"name": skill.name, "description": description, "files": files}, ensure_ascii=False, indent=1)
        return content, description[:300]

    def _files(self, content: str) -> dict[str, str]:
        from engine.memory.agent_skills import SkillFileError, parse_skill_file

        data = _json_object(content)
        files = data.get("files")
        if not isinstance(files, dict) or not isinstance(files.get("SKILL.md"), str) or len(files) > self.MAX_FILES:
            raise PackageError(msg("Invalid item: {item}", item=self.kind))
        for relative, text in files.items():
            if not isinstance(relative, str) or not isinstance(text, str) or not _safe_member_name(relative):
                raise PackageError(msg("Invalid item: {item}", item=self.kind))
        try:
            parse_skill_file(files["SKILL.md"])
        except SkillFileError as exc:
            raise PackageError(msg("Invalid item: {item}", item=f"{self.kind} ({exc})")) from exc
        return files

    def validate(self, content):
        self._files(content)

    def requires(self, content):
        data = _json_object(content)
        files = data.get("files") if isinstance(data.get("files"), dict) else {}
        needs = _empty_requires()
        for text in files.values():
            for key, values in _requires_of_text(str(text)).items():
                needs.setdefault(key, set()).update(values)
        return needs

    def target(self, services: UserExtensions, user_id, name):
        return str(self.install_root() / name)

    def exists(self, services: UserExtensions, user_id, name):
        return (self.install_root() / name).exists()

    async def install(self, services: UserExtensions, user_id, name, content, description, package):
        from engine.memory.agent_skills import write_skill_folder

        try:
            return str(write_skill_folder(self._files(content), self.install_root() / name))
        except FileExistsError as exc:
            raise PackageError(msg("Already exists: {item}", item=str(self.install_root() / name))) from exc


class McpHandler(KindHandler):
    """
    MCP connectors added from the interface. Exported as their catalog template plus the values that are NOT secret;
    installed disabled, permission "ask", waiting for the owner to type the secrets and enable them.
    """

    kind, suffix = "mcp", ".json"

    def available(self, services: UserExtensions) -> bool:
        return getattr(services, "mcp_config", None) is not None

    def list(self, services: UserExtensions, user_id):
        return [{"name": name, "description": str(config.get("template") or "")}
                for name, config in sorted(services.mcp_config.load().items())
                if isinstance(config, dict) and catalog_entry(str(config.get("template") or ""))]

    def export(self, services: UserExtensions, user_id, name):
        config = services.mcp_config.load().get(name)
        entry = catalog_entry(str((config or {}).get("template") or ""))
        if not isinstance(config, dict) or entry is None:
            raise PackageError(msg("Item not found: {item}", item=f"mcp/{name}"))
        values = dict(config.get("values") or {}) if not config.get("enabled", True) else _template_values(entry, config)
        public = {field["key"]: values[field["key"]] for field in entry["fields"]
                  if field.get("kind") != "secret" and field["key"] in values and values[field["key"]]}
        secrets_needed = [field["key"] for field in entry["fields"] if field.get("kind") == "secret" and not field.get("optional")]
        content = json.dumps({"template": entry["id"], "values": public, "secrets_needed": secrets_needed},
                             ensure_ascii=False, indent=1)
        return content, str(entry["id"])

    def validate(self, content):
        data = _json_object(content)
        entry = catalog_entry(str(data.get("template") or ""))
        if entry is None:
            raise PackageError(msg("Unknown connector: {connector}", connector=str(data.get("template"))))
        public_keys = {field["key"] for field in entry["fields"] if field.get("kind") != "secret"}
        values = data.get("values") or {}
        if not isinstance(values, dict) or set(values) - public_keys or not all(isinstance(v, str) for v in values.values()):
            raise PackageError(msg("Invalid item: {item}", item=f"mcp/{entry['id']}"))
        if entry.get("url"):
            problem = static_problem(str(values.get("url", "")))
            if problem:
                raise PackageError(msg("Address refused: {reason}", reason=problem))
        try:                                       # every non-secret value it needs is there
            build_config(entry["id"], values, "ask", secrets_from_file=True)
        except ValueError as exc:
            raise PackageError(exc.args[0]) from exc

    def requires(self, content):
        data = _json_object(content)
        entry = catalog_entry(str(data.get("template") or "")) or {}
        values = data.get("values") or {}
        needs = _empty_requires()
        needs["permissions"] = set(entry.get("permissions") or [])
        if entry.get("network") and entry["network"] != "none":
            needs["network"].add(str(values.get("url") or entry["network"]))
        if entry.get("command"):
            needs["tools"].add(str(entry["command"]))
        for field in entry.get("fields") or []:
            if field.get("kind") == "path" and values.get(field["key"]):
                needs["files"].add(str(values[field["key"]]))
        return needs

    def target(self, services: UserExtensions, user_id, name):
        return msg("connectors (added disabled)")

    def exists(self, services: UserExtensions, user_id, name):
        return name in services.mcp_config.merged_with(services.settings.mcp_servers)

    async def install(self, services: UserExtensions, user_id, name, content, description, package):
        if not MCP_NAME_PATTERN.match(name):
            raise PackageError(msg("Invalid item: {item}", item=f"mcp/{name}"))
        self.validate(content)
        data = _json_object(content)
        services.mcp_config.add(name, {"template": data["template"], "values": data.get("values") or {},
                                       "permission": "ask", "enabled": False, "package": package})
        return name


def _json_object(content: str) -> dict[str, Any]:
    try:
        data = json.loads(content)
    except ValueError as exc:
        raise PackageError(msg("Invalid item: {item}", item="json")) from exc
    if not isinstance(data, dict):
        raise PackageError(msg("Invalid item: {item}", item="json"))
    return data


def _template_values(entry: dict[str, Any], config: dict[str, Any]) -> dict[str, str]:
    """The values typed for a catalog entry, read back from the configuration built with them (positional)."""
    values: dict[str, str] = {}

    def match(template: str, actual: Any) -> None:
        # "{url}" or a template around its placeholders ("{url}/api/v4/mcp"); export() keeps only non-secret fields
        pattern = re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>.*)", re.escape(template or ""))
        found = re.fullmatch(pattern, actual) if isinstance(actual, str) and "(?P<" in pattern else None
        if found:
            values.update(found.groupdict())

    for template, actual in zip(entry.get("args") or [], config.get("args") or []):
        match(template, actual)
    for key, template in (entry.get("env") or {}).items():
        match(template, (config.get("env") or {}).get(key))
    for key, template in (entry.get("headers") or {}).items():
        match(template, (config.get("headers") or {}).get(key))
    if entry.get("url"):
        match(entry["url"], config.get("url"))
    for key in ("client_id",):
        if (config.get("oauth") or {}).get(key):
            values[key] = config["oauth"][key]
    return values


# Folders of the folder kinds. Agents: the cross-tool .agents/agents folder of the home (read by the agent library);
# recipes: data/recipes (listed by the Library's Recipes tab). Prompts are the installing user's saved prompts.
HANDLERS: dict[str, KindHandler] = {
    "agent": FolderHandler("agent", ".md", lambda services: Path.home() / ".agents" / "agents"),
    "recipe": FolderHandler("recipe", ".yaml", lambda services: _data_dir(services) / "recipes"),
    "prompt": SavedPromptHandler(),
    "skill": SkillHandler(),
    "mcp": McpHandler(),
    "skill_folder": SkillFolderHandler(),
}

# Commands and hooks travel as a plugin of the package (its hooks run only after the owner's approval there)
from engine.integrations.packages.plugin_items import CommandHandler, HookHandler  # noqa: E402

HANDLERS.update(command=CommandHandler(), hook=HookHandler())
