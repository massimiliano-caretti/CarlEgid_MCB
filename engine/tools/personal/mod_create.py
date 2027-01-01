"""
mod_create (RG-9, the owner's OK 2026-12-15): CarlEgid drafts an interface mod from a chat request, with the mods'
own manifest and validation (engine/assistant/interface_mods/store.py): a theme of design tokens, a panel beside the
chat, a "/" command or a status-line segment. The draft is saved NOT enabled, under a name no other mod has (an
existing mod is never replaced), and shown in the chat as a card (kind "interface_mod", interface_mods_card.js) with
the same preview as Settings > Mods: nothing on the page changes until the owner enables it there or in the card.

A mod never changes the chat bar: a theme naming the message box's own tokens (--cmp-*) or a mod whose title or
command names the chat bar is refused with that reason (the interface pins the box's look besides,
interface_mods_theme.js).

Registered only with interface.mods on (register_mod_tool, when the chat runner starts) and offered only through
the keywords of a mod request (engine/agents/tool_choice/tool_selector/request_words.py): off, the registry, the tool
selection and the prompts stay exactly as before. Owner only, like the mods' routes.
"""

from __future__ import annotations

import re

from engine.core.ids import new_id
from engine.core.service_views import ToolCatalogue
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

TOOL_NAME = "mod_create"
CARD_KIND = "interface_mod"
KINDS = ("theme", "panel", "command", "status")
VERSION = "1.0"
MAX_TITLE = 80
CHAT_BAR = re.compile(r"--cmp-|\bchat[ -]?bar\b|\bchat composer\b|\bcomposer (bar|box|area)\b|\bmessage box\b|"
                      r"\bbarra (della |di |delle )?chat\b|\bcasella (del |di |dei )?messagg|\bbarra dei messaggi\b")
MAIN_TOKENS = ("--bg-app, --bg-sidebar, --bg-elevated, --bg-input, --bg-user-bubble, --text, --text-soft, "
               "--text-muted, --accent, --on-accent")
REFUSED_CHAT_BAR = ("Refused: a mod never changes the chat bar (the message box and its tokens --cmp-*). Offer a "
                    "theme of the page's other tokens, a panel beside the chat, a / command or a status segment.")


def slug(title: str, kind: str) -> str:
    """A mod's name from its title: lower-case letters, digits and dashes (store.NAME), else the kind."""
    text = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:36].strip("-")
    return text if text and text[0].isalnum() else kind


def free_name(taken: set[str], base: str) -> str:
    """`base`, else base-2, base-3...: a draft never replaces an existing mod (nor an enabled one)."""
    if base not in taken:
        return base
    return next(f"{base}-{number}" for number in range(2, 1000) if f"{base}-{number}" not in taken)


def theme_css(content: str) -> str:
    """The tokens as the theme kind reads them: one per line or separated by ";", with or without ":root { }"."""
    text = content.strip()
    return text if "{" in text else re.sub(r"\s*\n\s*", ";", text)


def manifest(kind: str, name: str, title: str, content: str, command: str) -> tuple[dict, str, str]:
    """(the manifest, a theme's css, a panel's html) of the store's format."""
    record = {"name": name, "kind": kind, "version": VERSION, "title": title}
    if kind == "panel":
        record["reads"] = ["todos"] if "todos" in content else []
        return record, "", content
    if kind == "theme":
        return record, theme_css(content), ""
    if kind == "command":
        record["command"] = command or (name if name[0].isalpha() else f"m-{name}")[:30].rstrip("-")
    record["template"] = content
    return record, "", ""


def draft_card(mod: dict) -> dict:
    """The chat card of the draft: the interface reads the mod's state when it draws it (a reloaded chat too)."""
    return {"id": new_id(), "kind": CARD_KIND, "name": CARD_KIND, "mod": mod["name"], "mod_kind": mod["kind"],
            "title": mod["title"]}


class ModCreateTool(Tool):
    name = TOOL_NAME
    group = "interface"
    keyword_only = True
    owner_only = True
    saves_beyond_chat = True
    description = ("Drafts an interface mod (theme, panel beside the chat, / command or status-line segment), saved "
                   "off: the owner previews and enables it. Never the chat bar.")
    input_schema = {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": list(KINDS), "description": "status = a top-bar line"},
            "title": {"type": "string", "description": "Short title"},
            "content": {"type": "string", "description": "theme: '--token: #rrggbb' lines (--bg-app, --text, "
                                                         "--accent...); panel: HTML reading carlegid.db.list"
                                                         "(\"todos\"); command/status: template with {placeholders}"},
            "command": {"type": "string", "description": "command: its name, no /"},
        },
        "required": ["kind", "title", "content"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        import asyncio

        from engine.assistant.interface_mods import store
        from engine.core.service_views import SettingsView

        services: SettingsView = context.services
        settings = services.settings
        if not store.on(settings):
            return ToolResult.failure("Interface mods are off (interface.mods in the settings): nothing was saved.")
        kind = str(arguments.get("kind") or "")
        title = " ".join(str(arguments.get("title") or "").split())[:MAX_TITLE]
        content = str(arguments.get("content") or "")
        command = str(arguments.get("command") or "").strip().lstrip("/").lower()
        if kind not in KINDS:
            return ToolResult.failure(f"kind: one of {', '.join(KINDS)}", "invalid_input")
        if not title or not content.strip():
            return ToolResult.failure("A mod needs its title and its content.", "invalid_input")
        if CHAT_BAR.search(" ".join((title.lower(), command, content.lower() if kind == "theme" else ""))):
            return ToolResult.failure(REFUSED_CHAT_BAR, "refused")
        try:
            saved = await asyncio.to_thread(self._save, settings, context.user_id, kind, title, content, command)
        except ValueError as error:
            hint = f" The theme's main tokens: {MAIN_TOKENS}." if kind == "theme" else ""
            return ToolResult.failure(f"The mod was not saved: {error}.{hint}", "invalid_input")
        where = f" Its command: /{saved['command']}." if kind == "command" else ""
        return ToolResult(f'Draft saved: the {kind} "{saved["title"]}" ({saved["name"]}), NOT enabled: nothing on the '
                          f"page has changed.{where} The owner previews it in the card below or in Settings > Mods "
                          "and enables it with one click. Do not say it is applied.", cards=[draft_card(saved)])

    @staticmethod
    def _save(settings, user_id: str | None, kind: str, title: str, content: str, command: str) -> dict:
        from engine.assistant.interface_mods import store

        taken = {mod["name"] for mod in store.listing(settings, user_id)}
        if store.folder(settings, user_id).is_dir():          # a folder the listing skips is never replaced either
            taken |= {path.name for path in store.folder(settings, user_id).iterdir()}
        name = free_name(taken, slug(title, kind))
        record, css, html = manifest(kind, name, title, content, command)
        return store.save(settings, user_id, record, css, html)


def register_mod_tool(services: ToolCatalogue) -> bool:
    """Adds mod_create to the registry when interface.mods is on (once). True when registered."""
    from engine.assistant.interface_mods import store

    if not store.on(services.settings):
        return False
    if services.tools.get(TOOL_NAME) is None:
        services.tools.register(ModCreateTool())
    return True
