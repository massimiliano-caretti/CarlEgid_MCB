"""Response contracts of the interface mods (engine/api/routes/system/interface_mods.py, RG-9)."""

from __future__ import annotations

from engine.api.contracts import Contract


class InterfaceMod(Contract):
    """One mod of the account (engine/assistant/interface_mods/store.py)."""

    name: str
    kind: str                          # "theme" (the only kind for now)
    version: str
    title: str
    description: str
    enabled: bool
    updated_at: str | None = None
    tokens: dict[str, str]             # a theme's design tokens: {"--bg-app": "#0b1f12", ...}


class InterfaceModsView(Contract):
    """The account's mods and the enabled theme's tokens (None without one)."""

    on: bool                           # interface.mods: false = nothing is applied and nothing can be saved
    mods: list[InterfaceMod]
    theme: dict[str, str] | None
    tokens: list[str]                  # the design tokens a theme may set
