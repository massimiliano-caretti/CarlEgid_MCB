"""The HAConfigTool tool."""

from __future__ import annotations

import json

from engine.domains.everyday.homeassistant import yaml_io
from engine.domains.everyday.homeassistant.access import load_home
from engine.tools.framework.base import ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.homeassistant.tools.common import (
    HATool,
    KINDS,
    MAX_OUTPUT,
    _config_id,
    _items,
    _new_id,
    _parse_yaml,
    validate,
)
from engine.core.service_views import SettingsView


class HAConfigTool(HATool):
    name = "ha_config"
    read_only = True
    owner_tool = True
    description = ("Home Assistant automations / scripts / scenes, read only: list, get (YAML), draft (Home "
                   "Assistant's validation + diff against the current version, nothing written), backups (the "
                   "versions CarlEgid backed up before its writes), check (Home Assistant's config check). To save, "
                   "delete or restore: ha_config_write.")
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=True)
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["list", "get", "draft", "backups", "check"], "description": "What to do"},
        "kind": {"type": "string", "enum": list(KINDS), "default": "automation", "description": "The kind of item"},
        "item": {"type": "string", "description": "id, entity id or name"},
        "yaml": {"type": "string", "description": "draft: the proposed YAML of ONE item"}}, "required": ["action"]}

    async def act(self, client, session, arguments, context):
        action, kind = str(arguments.get("action")), str(arguments.get("kind") or "automation")
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)}")
        if action == "check":
            result = await client.check_config()
            return ToolResult(f"Home Assistant config check: {json.dumps(result, ensure_ascii=False)[:4000]}")
        home = await load_home(client)
        if action == "list":
            lines = [f"{len(_items(home, kind))} {kind}s:"]
            for e in _items(home, kind):
                extra = f", last triggered {e.attributes.get('last_triggered')}" if e.attributes.get("last_triggered") else ""
                lines.append(f"- {e.entity_id} \"{e.name}\" id={e.attributes.get('id', '')} state={e.state}{extra}")
            return ToolResult(truncate("\n".join(lines), MAX_OUTPUT))
        identifier, entity_id = _config_id(home, kind, str(arguments.get("item") or ""))
        if action == "backups":
            services: SettingsView = context.services
            backups = yaml_io.backups_of(services.settings.paths.data_dir, kind, identifier)
            return ToolResult("\n".join([f"{len(backups)} backups of {kind} {identifier}:"] + [f"- {p.name}" for p in backups]))
        current = await client.config_item(kind, identifier) if identifier else None
        if action == "get":
            if current is None:
                return ToolResult.failure(f"no {kind} \"{arguments.get('item')}\" (created in YAML files the editor "
                                          "API cannot read? use ha_files on the YAML file)")
            return ToolResult(f"{kind} {identifier} ({entity_id}):\n```yaml\n{yaml_io.dumps(current)}```")
        if action == "draft":
            config = _parse_yaml(arguments.get("yaml"))
            problems = await validate(client, kind, config)
            diff = yaml_io.diff(current, config, f"{kind} {identifier or _new_id(kind, config, '')}")
            lines = ["VALID for Home Assistant" if not problems else "NOT VALID: " + "; ".join(problems),
                     "new item" if current is None else f"replaces {kind} {identifier}",
                     f"```diff\n{diff or '(no change)'}\n```", "Nothing was written: ha_config_write saves it after the "
                     "user's confirmation."]
            return ToolResult(truncate("\n".join(lines), MAX_OUTPUT))
        raise ValueError(f"unknown action {action}")
