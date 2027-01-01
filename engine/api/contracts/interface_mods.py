"""Response contracts of the interface mods (engine/api/routes/system/interface_mods.py, RG-9)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class InterfaceMod(Contract):
    """One mod of the account (engine/assistant/interface_mods/store.py)."""

    name: str
    kind: str                          # "theme", "panel", "command" or "status" (a status-line segment)
    version: str
    title: str
    description: str
    enabled: bool
    updated_at: str | None = None
    tokens: dict[str, str]             # a theme's design tokens: {"--bg-app": "#0b1f12", ...}
    reads: list[str] | None = None     # a panel: the data it reads ("todos")
    frame_url: str | None = None       # a panel: its page's address (/a/_mod/<account>/<name>/@<key>/)
    command: str | None = None         # a command: its name in the "/" menu
    template: str | None = None        # a command: the prompt template ({selection}, {date}, {language}); a status
                                       # segment: its line ({model}, {context}, {time}... status.py VALUES)


class InterfaceModsView(Contract):
    """The account's mods and the enabled theme's tokens (None without one)."""

    on: bool                           # interface.mods: false = nothing is applied and nothing can be saved
    mods: list[InterfaceMod]
    theme: dict[str, str] | None
    tokens: list[str]                  # the design tokens a theme may set


class PanelData(Contract):
    """What a panel reads through window.carlegid.db.list (interface_mods_bridge.js): read only."""

    documents: list[dict[str, Any]]    # {collection, id, data: {title, details, priority, due, due_ts, status, ...}}
    next: str | None = None
