"""
RG-9 mod_create end to end (skipped without a browser): the real engine (create_app with interface.mods on, a fake
model) and headless Chromium on the real index.html, the engine's routes answered through page.route:

  - "Make me a green high-contrast theme": the real tool selection offers mod_create (keywords), the fake model calls
    it, the turn saves a DRAFT (not enabled: the page's tokens are the same) and its chat card; the card, drawn by
    turn_views.js from the stored message (as a reloaded chat), previews the theme; one click on Enable applies it to
    the page, and the chat bar keeps every colour of its area;
  - "A panel with today's to-dos": the same turn for a panel; Settings > Mods lists the draft with its Enable; the
    card's Enable puts it in its column beside the chat, sandboxed, showing the account's real open to-do item read
    through the engine's route.
"""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from tests.interface.test_appearance_browser import _open, site  # noqa: F401  (the module's browser fixture)
from tests.interface.test_interface_mods_browser import COMPOSER as COLOURS, SETTLED
from tests.interface.test_interface_mods_panels_browser import COMPOSER
from tests.unit.agents.runs.test_crash_resume import MODEL, offline, tool_call_chunk

pytest.importorskip("playwright.sync_api")

THEME = {"kind": "theme", "title": "Green, high contrast",
         "content": "--bg-app: #000000\n--bg-sidebar: #000000\n--bg-elevated: #0a0a0a\n--text: #39ff14\n"
                    "--text-soft: #39ff14\n--accent: #39ff14\n--on-accent: #000000"}
PANEL = {"kind": "panel", "title": "Today's to-dos", "content": """<h1>Today</h1><ul id="list"></ul><script>
carlegid.db.list("todos").then((answer) => { for (const doc of answer.documents) {
  const li = document.createElement("li"); li.textContent = doc.data.title; list.append(li); }
  document.body.dataset.ready = "1"; });
</script>"""}
FORWARDED = ("/api/interface-mods", "/a/_mod/")
CARD = """async ([attachment]) => {
  const { EngineClient } = await import("/js/api/engine_client.js");
  const { renderAttachment } = await import("/js/components/turn_views.js");
  const client = new EngineClient(location.origin);
  window.__client = client;
  const node = renderAttachment(attachment, client);
  (document.querySelector("#messages") || document.body).append(node);
  for (let i = 0; i < 50 && !node.querySelector(".mod-draft-actions button"); i += 1) await new Promise((r) => setTimeout(r, 50));
  return { badge: node.querySelector(".mod-draft-badge")?.textContent, title: node.querySelector("strong")?.textContent,
           preview: !!node.querySelector(".mods-preview, .mods-panel-preview, .mod-draft-panel"),
           hint: !!node.querySelector(".mod-draft-hint"), button: node.querySelector(".mod-draft-actions button")?.textContent };
}"""
CLICK = """async ([title]) => {
  const card = [...document.querySelectorAll(".mod-draft-card")].find((node) => node.querySelector("strong")?.textContent === title);
  card.querySelector(".mod-draft-actions button").click();
  for (let i = 0; i < 60 && !card.classList.contains("enabled"); i += 1) await new Promise((r) => setTimeout(r, 50));
  return { enabled: card.classList.contains("enabled"), button: card.querySelector(".mod-draft-actions button")?.textContent };
}"""
TOKENS = """() => { const css = getComputedStyle(document.documentElement);
  return { bg: css.getPropertyValue("--bg-app").trim(), text: css.getPropertyValue("--text").trim() }; }"""
SETTINGS = """async () => {
  const { renderModsSettings } = await import("/js/components/interface_mods_settings.js");
  const place = document.createElement("div"); document.body.append(place);
  await renderModsSettings(place, window.__client);
  const rows = [...place.querySelectorAll(".mods-item")].map((item) => [item.querySelector("strong").textContent,
    item.classList.contains("enabled"), item.querySelector(".mods-item-actions button").textContent]);
  place.remove();
  return rows;
}"""


def _forward(api):
    """page.route handler: the request answered by the real engine (its own URL, so the engine sees the page's host)."""
    def handle(route):
        request = route.request
        answer = api.request(request.method, request.url, content=request.post_data_buffer,
                             headers={"content-type": request.headers.get("content-type", "application/json")},
                             follow_redirects=False)
        headers = {key: value for key, value in answer.headers.items()
                   if key.lower() not in ("content-length", "content-encoding", "transfer-encoding")}
        route.fulfill(status=answer.status_code, body=answer.content, headers=headers)
    return handle


def _turn(api, offered, text):
    response = api.post("/api/chat", json={"message": text, "model": MODEL, "effort": "fast", "language": "en",
                                           "verification": "off"})
    assert response.status_code == 200, response.text
    assert '"type": "error"' not in response.text, response.text[-2000:]
    assert "mod_create" in offered[-1], offered                            # offered by the real keyword selection
    chat = next(line for line in response.text.splitlines() if '"conversation_id"' in line)
    chat_id = chat.split('"conversation_id": "', 1)[1].split('"', 1)[0]
    stored = api.get(f"/api/conversations/{chat_id}").json()
    cards = [file for message in stored["messages"] for file in message.get("attachments") or []
             if file.get("kind") == "interface_mod"]
    assert len(cards) == 1, stored["messages"]
    return cards[0]


@pytest.fixture()
def engine(isolated_settings):
    from engine.main import create_app

    isolated_settings.interface.mods = True
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as api:
        services = api.app.state.services
        assert services.tools.get("mod_create") is not None                 # registered: interface.mods is on
        selector = services.tool_selector.select
        scripted = offline(services, [[tool_call_chunk("mod_create", THEME)],
                                      [{"message": {"content": "A draft is ready: enable it when you like."}, "done": True}],
                                      [tool_call_chunk("mod_create", PANEL)],
                                      [{"message": {"content": "The panel's draft is ready."}, "done": True}]])
        services.tool_selector.select = selector                            # the real selection (keywords)
        offered: list[list[str]] = []

        def recording(model, messages, tools=None, think=None, options=None):
            offered.append([tool["function"]["name"] for tool in tools or []])
            return scripted(model, messages, tools=tools, think=think, options=options)
        services.ollama.chat_stream = recording
        yield api, services, offered


def test_a_chat_turn_drafts_a_theme_and_a_panel_the_owner_enables_them(site, engine):  # noqa: F811
    from engine.memory.user_actions.store import user_action_store

    api, services, offered = engine
    user_action_store(services).create(None, "Water the plants", why="they are dry")
    theme_card = _turn(api, offered, "Make me a green high-contrast theme")
    assert theme_card["mod"] == "green-high-contrast" and theme_card["mod_kind"] == "theme"
    panel_card = _turn(api, offered, "A panel with today's to-dos, please")
    assert panel_card["mod"] == "today-s-to-dos"
    assert not any(mod["enabled"] for mod in api.get("/api/interface-mods").json()["mods"])     # drafts only

    context, page = _open(site, {"theme": "dark", "language": "en"}, width=1600)
    try:
        for prefix in FORWARDED:
            page.route(f"**{prefix}**", _forward(api))
        page.wait_for_function(SETTLED)
        before, composer, colours = page.evaluate(TOKENS), page.evaluate(COMPOSER), page.evaluate(COLOURS)
        shown = page.evaluate(CARD, [theme_card])
        assert shown == {"badge": "Draft", "title": "Green, high contrast", "preview": True, "hint": True,
                         "button": "Enable"}
        assert page.evaluate(TOKENS) == before and before["bg"] != "#000000"     # a draft changes nothing
        assert page.evaluate(CLICK, ["Green, high contrast"]) == {"enabled": True, "button": "Disable"}
        assert page.evaluate(TOKENS) == {"bg": "#000000", "text": "#39ff14"}      # the theme is on the page
        page.wait_for_function(SETTLED)
        assert page.evaluate(COLOURS)["composer"] == colours["composer"]          # the chat bar keeps its look

        assert page.evaluate(CARD, [panel_card])["button"] == "Enable"
        assert page.evaluate(SETTINGS) == [["Green, high contrast", True, "Disable"],
                                           ["Today's to-dos", False, "Enable"]]          # the draft in Settings too
        assert page.evaluate("document.getElementById('mod-panels')") is None
        assert page.evaluate(CLICK, ["Today's to-dos"])["enabled"] is True
        page.wait_for_selector("#mod-panels iframe.mod-panel-frame", timeout=5000)
        assert page.evaluate("document.querySelector('#mod-panels iframe').getAttribute('sandbox')") == "allow-scripts"
        frame = next(frame for frame in page.frames if "/a/_mod/" in frame.url)
        frame.wait_for_selector("body[data-ready='1']", timeout=5000)
        shown_items = frame.evaluate("[...document.querySelectorAll('li')].map((li) => li.textContent)")
        open_items = [item["title"] for item in user_action_store(services).list(None)]
        assert "Water the plants" in shown_items and sorted(shown_items) == sorted(open_items)   # the engine's own list
        assert urlsplit(frame.url).path.startswith("/a/_mod/owner/today-s-to-dos/@")
        final = page.evaluate(COMPOSER)                                             # beside the chat, never in it
        assert final["html"] == composer["html"] and final["box"] == composer["box"] and final["centred"]
    finally:
        context.close()
