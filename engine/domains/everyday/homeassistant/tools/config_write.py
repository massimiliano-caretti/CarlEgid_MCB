"""The HAConfigWriteTool tool."""

from __future__ import annotations

import json

from engine.domains.everyday.homeassistant import safety, yaml_io
from engine.domains.everyday.homeassistant.access import load_home
from engine.domains.everyday.homeassistant.config import options
from engine.tools.framework.base import PermissionPlan, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.homeassistant.tools.common import (
    HATool,
    KINDS,
    _config_id,
    _new_id,
    _parse_yaml,
    audit,
    confirm,
    validate,
)
from engine.core.service_views import SettingsView


class HAConfigWriteTool(HATool):
    name = "ha_config_write"
    read_only = False
    owner_tool = True
    description = ("Home Assistant: save / delete an automation, script or scene, or restore one of CarlEgid's backups "
                   "of it. The YAML is validated by Home Assistant, the diff (or the item to delete) is confirmed by "
                   "the user in a dialog, the previous version is backed up by CarlEgid, Home Assistant's config check "
                   "runs after a write. Needs a user who can confirm (refused in unattended runs). Saving with the id "
                   "of an existing item replaces it. To read or draft first: ha_config.")
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True)
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["save", "delete", "restore"], "description": "What to do"},
        "kind": {"type": "string", "enum": list(KINDS), "description": "The kind of item"},
        "item": {"type": "string", "description": "id / entity id / name; empty = new item"},
        "yaml": {"type": "string", "description": "save: the complete YAML of ONE item"},
        "backup": {"type": "string", "description": "restore: backup file name (ha_config action=backups); omitted: "
                                                    "the latest"}},
        "required": ["action", "kind"]}

    def permission_plan(self, arguments, context):
        return PermissionPlan(confirms_itself=True)    # the diff is confirmed in the tool's own dialog

    async def act(self, client, session, arguments, context):
        if not context.interactive:
            return ToolResult.failure("Changing Home Assistant's configuration needs the user's confirmation; nobody "
                                      "can confirm in this run. Nothing was written.")
        action, kind = str(arguments.get("action")), str(arguments.get("kind"))
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)}")
        services: SettingsView = context.services
        data_dir = services.settings.paths.data_dir
        home = await load_home(client)
        identifier, entity_id = _config_id(home, kind, str(arguments.get("item") or ""))
        current = await client.config_item(kind, identifier) if identifier else None
        if action == "delete":
            if current is None:
                return ToolResult.failure(f"no {kind} \"{arguments.get('item')}\": nothing to delete")
            details = {"kind": kind, "id": identifier, "action": "delete"}
            if not await confirm(context, self.name, arguments, f"Delete {kind} {identifier} ({entity_id}) from Home "
                                 f"Assistant:\n{yaml_io.dumps(current)}", "A backup is kept by CarlEgid.", details):
                audit(context, self.name, details, "denied", "the user did not confirm")
                return ToolResult.failure("The user did NOT confirm. Nothing was deleted.")
            backup = yaml_io.backup_version(data_dir, kind, identifier, current)
            await client.delete_config_item(kind, identifier)
            audit(context, self.name, details, "ok", f"deleted, backup {backup.name}")
            return ToolResult(f"Deleted {kind} {identifier}. Backup of the removed version: {backup}")
        if action == "restore":
            backups = yaml_io.backups_of(data_dir, kind, identifier)
            wanted = str(arguments.get("backup") or "")
            chosen = next((p for p in backups if p.name == wanted), None) if wanted else (backups[0] if backups else None)
            if chosen is None:
                return ToolResult.failure(f"no backup {wanted or ''} of {kind} {identifier}".replace("  ", " "))
            config = yaml_io.loads(chosen.read_text(encoding="utf-8"))
        else:
            config = _parse_yaml(arguments.get("yaml"))
        if not identifier:
            identifier = _new_id(kind, config, "")
            # a "new" item whose id already exists (a script alias, an automation id copied in the YAML) REPLACES
            # that item: read it, so the diff shows the replacement and the previous version is backed up
            current = await client.config_item(kind, identifier)
        if kind == "automation":
            config.setdefault("id", identifier)
        problems = await validate(client, kind, config)
        if problems:
            return ToolResult.failure("Home Assistant says the configuration is NOT valid: " + "; ".join(problems)
                                      + ". Nothing was written.")
        diff = yaml_io.diff(current, config, f"{kind} {identifier}")
        if not diff:
            return ToolResult("No change: the configuration is already the same. Nothing was written.")
        states = {e.entity_id: {"attributes": e.attributes, "state": e.state} for e in home.entities.values()}
        critical = safety.config_reason(config, states, options(services.settings).critical_entities)
        details = {"kind": kind, "id": identifier, "action": action, "diff": diff[:20000], "critical": critical}
        warning = " ".join(filter(None, (
            f"It acts on security- or safety-relevant entities: {critical}." if critical else "",
            "The previous version is backed up by CarlEgid." if current is not None else "")))
        if not await confirm(context, self.name, arguments, f"Write {kind} {identifier} to Home Assistant:\n{diff}",
                             warning, details):
            audit(context, self.name, {k: v for k, v in details.items() if k != "diff"}, "denied", "not confirmed")
            return ToolResult.failure("The user did NOT confirm. Nothing was written.")
        backup = yaml_io.backup_version(data_dir, kind, identifier, current) if current is not None else None
        await client.save_config_item(kind, identifier, config)
        check = await client.check_config()
        audit(context, self.name, {k: v for k, v in details.items() if k != "diff"}, "ok",
              f"written; config check {check.get('result') if isinstance(check, dict) else check}")
        lines = [f"Written: {kind} {identifier} (Home Assistant reloads it by itself)."]
        if backup:
            lines.append(f"Backup of the previous version: {backup}")
        valid = isinstance(check, dict) and check.get("result") == "valid"
        lines.append("Home Assistant config check: valid" if valid else
                     f"Home Assistant config check FAILED: {json.dumps(check, ensure_ascii=False)[:2000]}. Tell the "
                     "user; offer to restore the backup (action restore).")
        return ToolResult("\n".join(lines))
