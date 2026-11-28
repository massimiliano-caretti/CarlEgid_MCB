"""Response contracts of Settings > Plugins (engine/api/routes/integrations/plugins.py): never a secret value."""

from __future__ import annotations

from typing import Any, Optional

from engine.api.contracts import Contract


class PluginItem(Contract):
    """A command, agent or skill of a plugin (problem: why the file cannot be used, "" = fine)."""

    name: str
    description: str
    problem: str


class PluginHook(Contract):
    event: str                   # Claude Code's event name (PreToolUse, Stop...)
    matcher: str
    command: str                 # the exact command line
    timeout: Optional[int] = None


class PluginServer(Contract):
    name: str
    transport: str               # stdio | http | sse
    command: str
    args: list[str]
    url: str
    env: list[str]               # the variable NAMES only
    headers: list[str]           # the header NAMES only


class PluginContents(Contract):
    commands: list[PluginItem]
    agents: list[PluginItem]
    skills: list[PluginItem]
    hooks: list[PluginHook]
    mcp_servers: list[PluginServer]


class PluginPreview(PluginContents):
    name: str
    version: str
    description: str
    author: str
    digest: str                  # what the confirmation repeats
    problems: list[str]
    installed: Optional[dict[str, Any]] = None


class PluginPreviewAnswer(Contract):
    preview_id: str
    preview: PluginPreview


class PluginRow(PluginContents):
    name: str
    version: str
    description: str
    source: dict[str, Any]
    enabled: bool
    status: str                  # active | disabled | changed | missing
    digest: str
    hooks_approved: bool
    mcp_approved: bool
    problem: str


class PluginList(Contract):
    plugins: list[PluginRow]


class MarketplaceEntry(Contract):
    name: str
    description: str
    version: str
    problem: str


class MarketplaceListing(Contract):
    name: str
    description: str
    location: str
    plugins: list[MarketplaceEntry]
