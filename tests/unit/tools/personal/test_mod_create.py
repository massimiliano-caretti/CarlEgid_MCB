"""
mod_create (RG-9, engine/tools/personal/mod_create.py): CarlEgid drafts an interface mod from a chat request.

  - a theme, a panel, a command and a status segment are saved with the mods' own manifest and validation, NOT
    enabled, with a chat card; a second draft of the same title gets a new name, an existing (enabled) mod is never
    replaced or switched on;
  - anything naming the chat bar is refused (its --cmp-* tokens, a title naming it); a bad token or a low contrast
    comes back with the reason and the theme's main tokens;
  - off (interface.mods false) the tool is not registered and refuses at run time; on, it is offered only through
    the keywords of a mod request (Italian and English), never as a semantic extra, never in the default tool set;
  - strict validation of the real calls, and the description lint finds nothing.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.assistant.interface_mods import store
from engine.tools.framework.arguments import check_arguments
from engine.tools.personal.mod_create import CARD_KIND, ModCreateTool, free_name, register_mod_tool, slug
from tests.unit.tools.framework.test_tool_descriptions import _catalogue_args, findings_of

GREEN = "--bg-app: #000000\n--bg-sidebar: #000000\n--text: #39ff14\n--text-soft: #39ff14\n--accent: #39ff14\n" \
        "--on-accent: #000000"
PANEL = '<ul id="list"></ul><script>carlegid.db.list("todos").then((r) => r.documents.forEach((d) => ' \
        'list.append(Object.assign(document.createElement("li"), {textContent: d.data.title}))))</script>'


def _context(tmp_path, on=True):
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path), interface=SimpleNamespace(mods=on))
    return SimpleNamespace(conversation_id="c1", user_id=None, services=SimpleNamespace(settings=settings))


def _run(context, **arguments):
    return asyncio.run(ModCreateTool().run(arguments, context))


def test_a_theme_is_a_draft_with_a_card_and_never_enabled(tmp_path):
    context = _context(tmp_path)
    result = _run(context, kind="theme", title="Green, high contrast", content=GREEN)
    assert result.ok and "NOT enabled" in result.output, result.output
    [mod] = store.listing(context.services.settings, None)
    assert (mod["name"], mod["kind"], mod["enabled"]) == ("green-high-contrast", "theme", False)
    assert mod["tokens"]["--text"] == "#39ff14" and store.enabled_theme(context.services.settings, None) is None
    assert result.cards == [{**result.cards[0], "kind": CARD_KIND, "mod": "green-high-contrast", "mod_kind": "theme",
                             "title": "Green, high contrast"}]
    store.set_enabled(context.services.settings, None, "green-high-contrast", True)
    again = _run(context, kind="theme", title="Green, high contrast", content=":root { --text: #00ff00 }")
    assert again.ok and again.cards[0]["mod"] == "green-high-contrast-2"
    mods = {mod["name"]: mod for mod in store.listing(context.services.settings, None)}
    assert mods["green-high-contrast"]["enabled"] and mods["green-high-contrast"]["tokens"]["--text"] == "#39ff14"
    assert mods["green-high-contrast-2"]["enabled"] is False                   # the enabled one untouched


def test_a_panel_a_command_and_a_status_segment(tmp_path):
    context = _context(tmp_path)
    assert _run(context, kind="panel", title="Today's to-dos", content=PANEL).ok
    assert _run(context, kind="command", title="Stand-up", content="My stand-up for {date}: {selection}",
                command="/standup").ok
    assert _run(context, kind="status", title="Model and time", content="{model} · {time}").ok
    mods = {mod["name"]: mod for mod in store.listing(context.services.settings, None)}
    assert mods["today-s-to-dos"]["reads"] == ["todos"] and not mods["today-s-to-dos"]["enabled"]
    assert (store.folder(context.services.settings, None) / "today-s-to-dos" / "panel.html").read_text() == PANEL
    assert mods["stand-up"]["command"] == "standup" and mods["model-and-time"]["template"] == "{model} · {time}"
    assert not any(mod["enabled"] for mod in mods.values())
    clash = _run(context, kind="command", title="Other", content="Hello {selection}", command="standup")
    assert not clash.ok and "already the command" in clash.output
    builtin = _run(context, kind="command", title="Help me", content="Hello", command="help")
    assert not builtin.ok and "built-in" in builtin.output


@pytest.mark.parametrize("arguments", [
    {"kind": "theme", "title": "Dark box", "content": "--cmp-bg: #000000"},
    {"kind": "theme", "title": "Green chat bar", "content": "--text: #39ff14"},
    {"kind": "panel", "title": "Barra della chat nuova", "content": "<p>x</p>"},
    {"kind": "status", "title": "Line", "content": "{model}", "command": "chat-bar"},
])
def test_anything_naming_the_chat_bar_is_refused(tmp_path, arguments):
    context = _context(tmp_path)
    result = _run(context, **arguments)
    assert not result.ok and "never changes the chat bar" in result.output
    assert store.listing(context.services.settings, None) == []


def test_bad_tokens_low_contrast_and_the_switch_off(tmp_path):
    context = _context(tmp_path)
    made_up = _run(context, kind="theme", title="X", content="--made-up: #000000")
    assert not made_up.ok and "not one of the interface's design tokens" in made_up.output
    assert "--bg-app" in made_up.output and "--on-accent" in made_up.output          # the main tokens to retry with
    low = _run(context, kind="theme", title="Grey", content="--text: #202020")
    assert not low.ok and "contrast" in low.output
    off = _run(_context(tmp_path, on=False), kind="theme", title="Green", content=GREEN)
    assert not off.ok and "interface.mods" in off.output
    assert store.listing(context.services.settings, None) == []


def test_names_slug_and_free():
    assert slug("Green, high contrast!", "theme") == "green-high-contrast" and slug("???", "panel") == "panel"
    assert len(slug("x" * 80, "theme")) <= 36
    assert free_name({"a", "a-2"}, "a") == "a-3" and free_name(set(), "a") == "a"


def test_registered_only_with_the_switch_on():
    class Registry(dict):
        def get(self, name):
            return dict.get(self, name)

        def register(self, tool):
            self[tool.name] = tool

    off = SimpleNamespace(settings=SimpleNamespace(interface=SimpleNamespace(mods=False)), tools=Registry())
    assert register_mod_tool(off) is False and off.tools == {}
    on = SimpleNamespace(settings=SimpleNamespace(interface=SimpleNamespace(mods=True)), tools=Registry())
    assert register_mod_tool(on) and register_mod_tool(on) and list(on.tools) == ["mod_create"]


@pytest.mark.parametrize("request_text", [
    "Make me a green high-contrast theme", "Fammi un tema verde ad alto contrasto", "a panel with today's to-dos",
    "Crea un pannello con le cose da fare di oggi", "add a status line with the model and the time",
    "aggiungi una barra di stato", "create a slash command for my stand-up", "crea un comando slash",
    "write an interface mod", "una mod per l'interfaccia"])
def test_a_mod_request_offers_it_only_while_registered(request_text):
    from engine.agents.tool_choice.tool_selector import ToolSelector, keyword_tool_names

    lowered = request_text.lower()
    assert "mod_create" not in keyword_tool_names(lowered)          # an optional keyword tool: only when registered
    on = ToolSelector(SimpleNamespace(get=lambda name: ModCreateTool() if name == "mod_create" else None), None, "e")
    off = ToolSelector(SimpleNamespace(get=lambda name: None), None, "e")
    assert on.optional_keyword_tools(lowered) == ["mod_create"]
    assert off.optional_keyword_tools(lowered) == []


@pytest.mark.parametrize("request_text", [
    "Scrivi un tema su Dante", "the main theme of the book is love", "explain panel data regression",
    "fix the bug in parser.py", "what's the weather tomorrow?", "Read notes.txt and summarise it"])
def test_other_requests_never_see_it(request_text):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    on = ToolSelector(SimpleNamespace(get=lambda name: ModCreateTool() if name == "mod_create" else None), None, "e")
    assert on.optional_keyword_tools(request_text.lower()) == []


def test_never_in_the_default_tools_or_a_semantic_extra():
    from engine.agents.tool_choice.tool_selector import CODING_TOOLS, CORE_TOOLS, KEYWORD_ONLY_TOOLS
    from engine.tools.framework.catalogue import TOOLS

    assert "mod_create" in KEYWORD_ONLY_TOOLS and ModCreateTool.keyword_only and ModCreateTool.owner_only
    assert "mod_create" not in CORE_TOOLS and "mod_create" not in CODING_TOOLS
    assert not [spec for _, spec in TOOLS if "mod_create" in spec]


def test_strict_validation_policy_and_lint():
    from engine.core.settings import get_settings

    tool = ModCreateTool()
    real = {"kind": "theme", "title": "Green", "content": GREEN}
    assert not check_arguments(real, tool.definition().input_schema, strict=True, tool=tool).violations
    assert check_arguments({**real, "kind": "widget"}, tool.definition().input_schema, strict=True, tool=tool).violations
    assert findings_of(tool.definition(), _catalogue_args(tool)) == set()
    assert get_settings().agent.permissions["mod_create"] == "auto"     # a draft changes nothing until enabled
