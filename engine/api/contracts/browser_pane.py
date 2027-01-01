"""Answer of the browser pane's routes (engine/api/routes/integrations/browser_pane.py, UNS-26): what the pane reads."""

from __future__ import annotations

from engine.api.contracts import Contract


class BrowserPaneState(Contract):
    """The chat's browser as the pane shows it: page, who holds it, whether it can run here, its steps."""

    open: bool
    held: bool
    visible: bool
    url: str
    title: str
    enabled: bool
    available: bool
    reason: str
    note: str
    web_blocked: bool
    temporary: bool
    steps: list[dict]
    current: dict | None = None
