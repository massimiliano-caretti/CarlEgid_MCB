"""
What the owner reads before a plugin is installed or its hooks / MCP servers are approved: every command, agent and
skill with its description (a file that cannot be used is listed with its problem), every hook with its event,
matcher and EXACT command line, every MCP server with its command line or address and the names of its variables.
Read from the files only: nothing of the plugin runs here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.storage.plugins import manifest as plugin_manifest
from engine.storage.plugins.manifest import PluginError

MAX_ROWS = 200


def _commands(root: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    from engine.agents.custom import file_commands

    folders = [(path, file_commands.SOURCE_PLUGIN, manifest["name"])
               for path in plugin_manifest.component_paths(root, manifest, "commands")]
    commands, errors = file_commands.read_folders(folders)
    rows = [{"name": c.name, "description": c.description, "problem": ""} for c in commands]
    return (rows + [{"name": Path(e["path"]).stem, "description": "", "problem": e["error"]} for e in errors])[:MAX_ROWS]


def _agents(root: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    from engine.agents.custom.definition import SOURCE_PLUGIN, AgentFileError, parse_agent_file

    rows: list[dict[str, Any]] = []
    for folder in plugin_manifest.component_paths(root, manifest, "agents"):
        files = sorted(folder.glob("*.md")) if folder.is_dir() else [folder] if folder.suffix == ".md" else []
        for file in files[:MAX_ROWS]:
            try:
                agent = parse_agent_file(file.read_text(encoding="utf-8", errors="replace"), source=SOURCE_PLUGIN,
                                         path=str(file), fallback_name=file.stem)
                rows.append({"name": f"{manifest['name']}:{agent.name}", "description": agent.description,
                             "problem": ""})
            except (AgentFileError, OSError) as exc:
                rows.append({"name": file.stem, "description": "", "problem": str(exc)})
    return rows[:MAX_ROWS]


def _skills(root: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    from engine.memory.agent_skills import SKILL_FILE, SOURCE_PLUGIN, SkillFileError, parse_skill_file

    rows: list[dict[str, Any]] = []
    for folder in plugin_manifest.component_paths(root, manifest, "skills"):
        for file in sorted(folder.glob(f"*/{SKILL_FILE}"))[:MAX_ROWS] if folder.is_dir() else []:
            try:
                skill = parse_skill_file(file.read_text(encoding="utf-8", errors="replace"), source=SOURCE_PLUGIN,
                                         path=str(file), fallback_name=file.parent.name)
                rows.append({"name": f"{manifest['name']}:{skill.name}", "description": skill.description,
                             "problem": ""})
            except (SkillFileError, OSError) as exc:
                rows.append({"name": file.parent.name, "description": "", "problem": str(exc)})
    return rows[:MAX_ROWS]


def _hooks(block: dict[str, Any]) -> list[dict[str, Any]]:
    """Every command hook as written (the event and matcher of Claude Code, the exact command line)."""
    rows: list[dict[str, Any]] = []
    for event, groups in block.items():
        for group in groups:
            entries = group.get("hooks") if isinstance(group.get("hooks"), list) else []
            for entry in entries:
                if isinstance(entry, dict):
                    rows.append({"event": event, "matcher": str(group.get("matcher") or ""),
                                 "type": str(entry.get("type") or "command"), "command": str(entry.get("command") or ""),
                                 "timeout": entry.get("timeout") if isinstance(entry.get("timeout"), int) else None})
    return rows[:MAX_ROWS]


def preview(root: Path) -> dict[str, Any]:
    """The preview of a plugin folder; PluginError when the folder or its manifest cannot be used at all."""
    from engine.integrations.plugins.mcp_servers import describe

    root = Path(root)
    digest = plugin_manifest.digest(root)              # refuses symbolic links, special files, oversized trees
    manifest = plugin_manifest.read_manifest(root)
    problems: list[str] = []
    try:
        hooks = _hooks(plugin_manifest.hooks_block(root, manifest))
    except PluginError as exc:
        hooks, problems = [], problems + [str(exc)]
    try:
        servers = [describe(name, raw) for name, raw in plugin_manifest.mcp_block(root, manifest).items()][:MAX_ROWS]
    except PluginError as exc:
        servers, problems = [], problems + [str(exc)]
    return {**{key: manifest.get(key, "") for key in ("name", "version", "description", "author", "homepage",
                                                       "license")},
            "digest": digest, "commands": _commands(root, manifest), "agents": _agents(root, manifest),
            "skills": _skills(root, manifest), "hooks": hooks, "mcp_servers": servers, "problems": problems}
