"""
The preview of the import from Claude Code / Cursor and the confirmed write of one group (package docstring).

build_preview() reads the home folder and says, group by group, what would change: every item with its state
(new = would be written, present = already there, shown = read only). Each writable group carries a digest of
exactly what it would write; apply_group() writes a group only when the digest the owner confirmed is still the
digest of what it would write now (a file that changed in between asks for a new preview: nothing is written).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.integrations.external_import import local_settings, mcp_servers, sources
from engine.core.service_views import UserExtensions

GROUP_PERMISSIONS, GROUP_MCP, GROUP_INSTRUCTIONS = "permissions", "mcp", "instructions"
GROUP_HOOKS, GROUP_LISTED = "hooks", "listed"
WRITABLE = (GROUP_PERMISSIONS, GROUP_MCP, GROUP_INSTRUCTIONS)
NEW, PRESENT, SHOWN = "new", "present", "shown"


class ImportRefused(ValueError):
    """The group cannot be written (unknown, nothing new, a changed preview, an unsafe file)."""


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _group(group_id: str, items: list[dict], target: str = "", payload: Any = None) -> dict[str, Any]:
    new = sum(1 for item in items if item["state"] == NEW)
    writable = group_id in WRITABLE and new > 0
    return {"id": group_id, "action": "apply" if writable else "shown", "target": target, "items": items,
            "new": new, "digest": _digest(payload) if writable else ""}


# --------------------------------------------------------------------------- #
# What each group would write
# --------------------------------------------------------------------------- #

def _plan(services: UserExtensions, home: Path) -> dict[str, Any]:
    """Everything read from the home folder and what each writable group would write."""
    problems: list[str] = []
    settings = sources.claude_settings(home, problems)
    imported = sources.permission_rules(settings, problems)
    current = getattr(services.settings.agent, "permission_rules", None)
    merged = local_settings.merged_rules(current, imported)
    before = local_settings.merged_rules(current, {})
    servers, server_problems = mcp_servers.proposed_servers(home, services.mcp_config.merged_with(
        services.settings.mcp_servers))
    instructions = services.user_instructions.read()
    rules = sources.cursor_rules(home, problems)
    return {"problems": problems + server_problems, "imported": imported, "before": before, "merged": merged,
            "servers": servers, "rules": rules, "instructions": instructions,
            "new_rules": [rule for rule in rules if rule["text"] not in instructions],
            "hooks": sources.hook_rows(settings), "listed": sources.listed_entries(home)}


def _instructions_text(current: str, rules: list[dict[str, str]]) -> str:
    blocks = [f"### From Cursor rules ({rule['path']})\n{rule['text']}" for rule in rules]
    return "\n\n".join([current.rstrip(), *blocks]) if current.strip() else "\n\n".join(blocks)


def build_preview(services: UserExtensions, home: Path | None = None) -> dict[str, Any]:
    """The preview of every group (nothing is written)."""
    home = Path(home or Path.home())
    plan = _plan(services, home)
    permission_items = [{"label": f"{effect}: {rule}", "detail": "",
                         "state": PRESENT if rule in plan["before"][effect] else NEW}
                        for effect, entries in plan["imported"].items() for rule in entries]
    stored = services.mcp_config.load()
    server_items = [{"label": row["connector"], "detail": f"{row['summary']} ({row['source']})",
                     "state": PRESENT if row["exists"] else NEW,
                     "enable": mcp_servers.waiting(stored.get(row["connector"]))} for row in plan["servers"]]
    rule_items = [{"label": rule["path"], "detail": rule["text"][:300],
                   "state": NEW if rule in plan["new_rules"] else PRESENT} for rule in plan["rules"]]
    problems = list(plan["problems"])
    from engine.memory.user_instructions import MAX_INSTRUCTIONS_CHARS
    if plan["new_rules"] and len(_instructions_text(plan["instructions"], plan["new_rules"])) > MAX_INSTRUCTIONS_CHARS:
        problems.append(msg("The Cursor rules do not fit in the permanent instructions ({limit} characters): "
                            "shown only", limit=MAX_INSTRUCTIONS_CHARS))
        rule_items = [{**item, "state": SHOWN} for item in rule_items]
    groups = [
        _group(GROUP_PERMISSIONS, permission_items, str(local_settings.local_settings_path()), plan["merged"]),
        _group(GROUP_MCP, server_items, "data/mcp_servers.json",
               [row for row in plan["servers"] if not row["exists"]]),
        _group(GROUP_INSTRUCTIONS, rule_items, "INSTRUCTIONS.md", [rule["text"] for rule in plan["new_rules"]]),
        _group(GROUP_HOOKS, [{"label": hook["event"] + (f" ({hook['pattern']})" if hook["pattern"] else ""),
                              "detail": hook["command"], "state": SHOWN} for hook in plan["hooks"]]),
        _group(GROUP_LISTED, [{"label": f"{row['kind']}: {row['name']}", "detail": row["path"], "state": SHOWN}
                              for row in plan["listed"]]),
    ]
    # The chat history is not a group: it has its own preview where the owner picks the sessions (history.py)
    return {"groups": groups, "problems": [str(problem) for problem in problems], "not_done": []}


# --------------------------------------------------------------------------- #
# The confirmed write of one group
# --------------------------------------------------------------------------- #

def apply_group(services: UserExtensions, group_id: str, digest: str, home: Path | None = None) -> dict[str, Any]:
    """Writes one group exactly as previewed; returns {"group", "written"} (ImportRefused otherwise)."""
    home = Path(home or Path.home())
    preview = build_preview(services, home)
    group = next((item for item in preview["groups"] if item["id"] == group_id), None)
    if group is None or group["action"] != "apply":
        raise ImportRefused(msg("Nothing to import in this group"))
    if not digest or digest != group["digest"]:
        raise ImportRefused(msg("The files changed since the preview: look at the new preview and confirm again"))
    plan = _plan(services, home)
    if group_id == GROUP_PERMISSIONS:
        local_settings.write_permission_rules(plan["merged"])
        services.settings.agent.permission_rules = plan["merged"]          # applies from the next call
        written = [item["label"] for item in group["items"] if item["state"] == NEW]
    elif group_id == GROUP_MCP:
        written = mcp_servers.add_disabled(services.mcp_config, plan["servers"])
    else:
        services.user_instructions.write(_instructions_text(plan["instructions"], plan["new_rules"]))
        written = [rule["path"] for rule in plan["new_rules"]]
    return {"group": group_id, "written": written}
