"""
Why no language server answered a code_navigation request (F106).

  server_note(target, root, context)   one short clause ("no python language server installed (known: pyright, ...)"),
                                       "" when a server was not expected (no server language in the path)

A jedi / ast / text / linter answer carries it, so a fallback (or an empty list) is never mistaken for the answer of a
precise server. Never starts a server: only the manager's state and the executables on disk are looked at.
"""

from __future__ import annotations

from pathlib import Path

from engine.tools.framework.base import ToolContext
from engine.core.service_views import SettingsView

KNOWN_SHOWN = 3


def manager_of(context: ToolContext):
    """The language-server manager of the context's settings (one place reads the container: code_navigation's too)."""
    from engine.coding.lsp import get_manager

    services: SettingsView = context.services
    return get_manager(services.settings)


def server_note(target: Path, root: Path, context: ToolContext) -> str:
    from engine.coding.lsp.servers import candidates, detect_languages, language_for_path

    if not (context.computer_access and not context.restricted):
        return "language servers are not used in this chat (no computer access)"
    manager = manager_of(context)
    if not manager.enabled:
        return "language servers are off (agent.lsp_enabled)"
    if target.is_file():
        language = language_for_path(target, manager.custom)
    else:
        counts = detect_languages(root, manager.custom)
        language = max(counts, key=counts.get) if counts else None
    if not language:
        return "no language server for this file type" if target.is_file() else ""
    if not manager.available(root, language):
        known = ", ".join(spec.name for spec in candidates(language, manager.custom)[:KNOWN_SHOWN])
        return f"no {language} language server installed" + (f" (known: {known})" if known else "")
    error = manager.last_error(root, language)
    return f"the {language} language server gave no answer" + (f": {error[:120]}" if error else "")
