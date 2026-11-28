"""
Package items that become a plugin of the package (engine/storage/plugins/): file commands and hooks.

  command   a Markdown command file (Claude Code's format, engine/agents/custom/file_commands.py), installed as
            data/plugins/<package>/commands/<name>.md: offered as /<package>:<name> once installed (the package
            review is the owner's confirmation, as for the other items)
  hook      a Claude Code "hooks" block ({"hooks": {"PreToolUse": [...]}}), merged into the package plugin's
            hooks/hooks.json: like any plugin's hooks they run ONLY after the owner approves them in Settings >
            Plugins for the plugin's exact files, and an install that changes them asks again
The plugin is created on the first such item (.claude-plugin/plugin.json, source "package"); a plugin of that name
that did not come from this package is never touched.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from engine.coding.verification.security.secret_scan import redact_secrets
from engine.core.i18n import msg
from engine.integrations.packages.common import (ITEM_NAME, PackageError, _data_dir, _empty_requires, _requires_of_text,
                                                 item_name)
from engine.integrations.packages.handlers import KindHandler
from engine.storage.plugins import manifest as plugin_manifest
from engine.storage.plugins import registry as plugin_registry
from engine.core.service_views import SettingsView, UserExtensions

SOURCE_PACKAGE = "package"


# --------------------------------------------------------------------------- #
# The package's plugin
# --------------------------------------------------------------------------- #

def plugin_name(package: str) -> str:
    return item_name(package)[:48].strip("-_") or "package"


def _package_plugin(services: SettingsView, package: str) -> tuple[plugin_registry.PluginRegistry, Path]:
    """The registry and folder of the package's plugin, created when missing; PackageError for another's plugin."""
    registry = plugin_registry.PluginRegistry(_data_dir(services))
    name = plugin_name(package)
    folder = registry.folder(name)
    record = registry.get(name)
    if record is not None and (record.get("source") or {}) != {"kind": SOURCE_PACKAGE, "location": package, "entry": ""}:
        raise PackageError(msg("A plugin named {name} is already installed: update it instead", name=name))
    if record is None and folder.exists():
        raise PackageError(msg("Already exists: {item}", item=str(folder)))
    manifest_file = folder / plugin_manifest.MANIFEST_FILE
    if not manifest_file.exists():
        manifest_file.parent.mkdir(parents=True, exist_ok=True)
        manifest_file.write_text(json.dumps({"name": name, "version": "1",
                                             "description": f"Commands and hooks of the package {package}"},
                                            ensure_ascii=False, indent=1), encoding="utf-8")
    return registry, folder


def _confirmed(registry: plugin_registry.PluginRegistry, folder: Path, package: str) -> None:
    """The plugin's record for its files now: enabled (the review was the confirmation), approvals kept as they were."""
    name = folder.name
    digest = plugin_manifest.digest(folder)
    record = registry.get(name)
    if record is None:
        record = plugin_registry.new_record(plugin_manifest.read_manifest(folder),
                                            {"kind": SOURCE_PACKAGE, "location": package, "entry": ""}, digest, True)
    registry.put({**record, "digest": digest, "enabled": True})


def _hooks_block(content: str) -> dict[str, Any]:
    """The Claude Code hooks block of an item (validated: known events, at least one command hook)."""
    from engine.coding.workspace.hook_protocol import CARLEGID_EVENTS

    try:
        data = json.loads(content)
    except ValueError as exc:
        raise PackageError(msg("Invalid item: {item}", item="hook")) from exc
    block = data.get("hooks") if isinstance(data, dict) and isinstance(data.get("hooks"), dict) else data
    if not isinstance(block, dict) or not block or any(event not in CARLEGID_EVENTS for event in block):
        raise PackageError(msg("Invalid item: {item}", item="hook"))
    commands = [entry.get("command") for groups in block.values() if isinstance(groups, list) for group in groups
                if isinstance(group, dict) for entry in group.get("hooks") or [] if isinstance(entry, dict)]
    if not commands or not all(isinstance(command, str) and command.strip() for command in commands):
        raise PackageError(msg("Invalid item: {item}", item="hook"))
    return block


# --------------------------------------------------------------------------- #
# The two kinds
# --------------------------------------------------------------------------- #

class CommandHandler(KindHandler):
    """The owner's home commands (~/.claude/commands, ~/.carlegid/commands) out, a package plugin's commands in."""

    kind, suffix = "command", ".md"

    @staticmethod
    def _home_commands():
        from engine.agents.custom import file_commands
        commands, _ = file_commands.discover(None, plugins=[])
        return [c for c in commands if c.source == file_commands.SOURCE_USER and ITEM_NAME.match(c.name)]

    def list(self, services: UserExtensions, user_id):
        return [{"name": c.name, "description": c.description[:300]} for c in self._home_commands()]

    def export(self, services: UserExtensions, user_id, name):
        command = next((c for c in self._home_commands() if c.name == name), None)
        if command is None:
            raise PackageError(msg("Item not found: {item}", item=f"{self.kind}/{name}"))
        text, _ = redact_secrets(Path(command.path).read_text(encoding="utf-8", errors="replace"))
        return text, command.description[:300]

    def validate(self, content):
        from engine.agents.custom.file_commands import parse_command_file
        try:
            parse_command_file(content, "item")
        except ValueError as exc:
            raise PackageError(msg("Invalid item: {item}", item=f"command ({exc})")) from exc

    def target(self, services: UserExtensions, user_id, name):
        return msg("a command of the package's plugin (Settings > Plugins)")

    async def install(self, services: UserExtensions, user_id, name, content, description, package):
        self.validate(content)
        registry, folder = _package_plugin(services, package)
        target = folder / "commands" / f"{name}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("x", encoding="utf-8") as handle:     # never replaces an existing file
                handle.write(content)
        except FileExistsError as exc:
            raise PackageError(msg("Already exists: {item}", item=str(target))) from exc
        _confirmed(registry, folder, package)
        return f"/{folder.name}:{name}"


class HookHandler(KindHandler):
    """Claude Code hooks shipped by a package: added to its plugin, run only after the owner's approval there."""

    kind, suffix = "hook", ".json"

    def validate(self, content):
        _hooks_block(content)

    def requires(self, content):
        needs = _empty_requires()
        block = _hooks_block(content)
        needs["permissions"] = {f"{event}: {entry.get('command')}" for event, groups in block.items()
                                for group in groups if isinstance(group, dict)
                                for entry in group.get("hooks") or [] if isinstance(entry, dict)}
        needs["tools"] = set(_requires_of_text(content)["tools"])
        return needs

    def target(self, services: UserExtensions, user_id, name):
        return msg("the hooks of the package's plugin (they run only after your approval in Settings > Plugins)")

    async def install(self, services: UserExtensions, user_id, name, content, description, package):
        block = _hooks_block(content)
        registry, folder = _package_plugin(services, package)
        file = folder / plugin_manifest.HOOKS_FILE
        current = plugin_manifest.hooks_block(folder, {}) if file.exists() else {}
        for event, groups in block.items():
            current.setdefault(event, []).extend(group for group in groups if isinstance(group, dict))
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps({"hooks": current}, ensure_ascii=False, indent=1), encoding="utf-8")
        _confirmed(registry, folder, package)
        return f"{folder.name} ({plugin_manifest.HOOKS_FILE})"
