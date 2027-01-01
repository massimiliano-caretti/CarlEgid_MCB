"""
RG-9 (second slice) in headless Chromium on the real index.html (skipped without a browser; the engine's own page and
policy for the panel, made by engine/assistant/interface_mods/panel.py and serving.py, are served by a route):
  - an enabled panel mod renders in its own column beside the chat, in an iframe sandboxed "allow-scripts" (an opaque
    origin), and reads today's to-do items through the AppliCE bridge (carlegid.db.list("todos")); a write, ask and
    anything it did not declare are refused, the interface's page is out of its reach;
  - an enabled command mod shows in the "/" menu's list of the message box and sends its expanded template;
  - the chat bar is the same: its markup and every computed style of its area are identical before and after enabling
    a panel and a command, its message box keeps its width and height and stays centred (only what follows the chat's
    narrower column is left out of the comparison: the full-width footer's own size and the px value the centred
    boxes' "margin: auto" resolves to).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.interface.test_appearance_browser import _open, site  # noqa: F401  (the module's browser fixture)

pytest.importorskip("playwright.sync_api")

PAGE = """<!doctype html><html><head><title>Today</title></head><body><h1>Today</h1><ul id="list"></ul>
<script>
const today = new Date().toISOString().slice(0, 10);
carlegid.db.list("todos").then((answer) => {
  for (const doc of answer.documents) {
    if (doc.data.due && doc.data.due > today) continue;
    const li = document.createElement("li"); li.textContent = doc.data.title; list.append(li);
  }
  document.body.dataset.ready = "1";
});
</script></body></html>"""
COMPOSER = """() => { const area = document.querySelector(".composer-area"); const out = [];
  const sized = new Set(["width", "height", "inline-size", "block-size", "transform-origin", "perspective-origin"]);
  const centred = new Set(["margin-left", "margin-right", "margin-inline-start", "margin-inline-end"]);
  for (const node of [area, ...area.querySelectorAll("*")]) { const s = getComputedStyle(node); const row = [];
    // a box centred by "margin: auto": its margins resolve to px from the column's width, the rest is compared
    const auto = Math.abs(parseFloat(s.marginLeft) - parseFloat(s.marginRight)) < 0.5 && parseFloat(s.marginLeft) > 0;
    for (const name of Array.from(s)) {
      if ((node === area && sized.has(name)) || (auto && centred.has(name))) continue;
      row.push(name + ":" + s.getPropertyValue(name)); }
    out.push((auto ? "centred;" : "") + row.join(";")); }
  const box = document.querySelector(".composer").getBoundingClientRect(), column = area.getBoundingClientRect();
  const own = getComputedStyle(area), left = column.left + parseFloat(own.paddingLeft);
  const right = column.right - parseFloat(own.paddingRight);           // the area's content box (the porthole's band)
  return { styles: out.join("\\n"), html: area.outerHTML, box: [box.width, box.height],
           centred: Math.abs((box.left - left) - (right - box.right)) < 1 }; }"""
APPLY = """async ([view, documents]) => {
  const calls = [];
  const client = { url: (path) => location.origin + path, request: async (path) => { calls.push(path);
    if (path.endsWith("/data/todos")) return { documents, next: null };
    throw new Error("not here"); } };
  window.__calls = calls;
  const { applyMods } = await import("/js/components/interface_mods_apply.js");
  await applyMods(client, view);
  const frame = document.querySelector("#mod-panels iframe.mod-panel-frame");
  return { sandbox: frame?.getAttribute("sandbox"), inComposer: !!document.querySelector(".composer-area #mod-panels"),
           column: document.getElementById("mod-panels")?.parentElement?.id || "" };
}"""
PROBE = """async () => {
  const refused = async (call) => { try { await call(); return "answered"; } catch (error) { return error.status || error.message; } };
  let parentDocument = "reached";
  try { void parent.document.body; } catch (_) { parentDocument = "blocked"; }
  return { origin: window.origin, parentDocument, items: [...document.querySelectorAll("li")].map((li) => li.textContent),
    write: await refused(() => carlegid.db.set("todos", "a1", { title: "x" })),
    ask: await refused(() => carlegid.ask("hello")), other: await refused(() => carlegid.db.list("notes")),
    capabilities: await carlegid.capabilities() };
}"""
SLASH = """async () => {
  const { appState } = await import("/js/state/app_state.js");
  const entriesOf = appState.get("modCommands") || (() => []);       // what slash_commands.js adds to the menu
  const sent = [];
  const entries = entriesOf(["help", "new"], (text) => sent.push(text));
  entries[0]?.run("the notes");
  const clash = entriesOf(["standup"], () => {});
  return { ids: entries.map((entry) => entry.id), sent, clash: clash.length };
}"""


def _panel_files(tmp_path):
    from engine.assistant.artifacts import serving
    from engine.assistant.interface_mods import panel, store

    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path), interface=SimpleNamespace(mods=True))
    store.save(settings, None, {"name": "today", "kind": "panel", "version": "1.0", "title": "Today's to-dos",
                                "reads": ["todos"]}, html=PAGE)
    frame_url = panel.frame_path(settings, None, "today")
    html, scope = panel.page(settings, frame_url.removeprefix("/a/_mod/"))
    return frame_url, html, scope, serving


def test_a_panel_renders_sandboxed_and_the_chat_bar_stays_the_same(site, tmp_path):  # noqa: F811
    frame_url, html, scope, serving = _panel_files(tmp_path)
    context, page = _open(site, {"theme": "dark"}, width=1600)
    try:
        origin = page.evaluate("location.origin")
        policy = serving.content_security_policy(origin, scope, "127.0.0.1", False, sandboxed=True)
        page.route("**/a/_mod/**", lambda route: route.fulfill(status=200, body=html, headers={
            "Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": policy}))
        page.wait_for_selector("#home-starters button", state="attached")    # drawn with the empty chat, later on a slow PC
        before = page.evaluate(COMPOSER)
        mods = [{"name": "today", "kind": "panel", "version": "1.0", "title": "Today's to-dos", "description": "",
                 "enabled": True, "tokens": {}, "reads": ["todos"], "frame_url": frame_url},
                {"name": "standup", "kind": "command", "version": "1", "title": "Stand-up", "description": "",
                 "enabled": True, "tokens": {}, "command": "standup",
                 "template": "Stand-up for {date} in {language}: {selection}"}]
        documents = [{"collection": "todos", "id": "a1", "data": {"title": "Water the plants", "due": None}},
                     {"collection": "todos", "id": "a2", "data": {"title": "Pay the rent", "due": "2000-01-01"}},
                     {"collection": "todos", "id": "a3", "data": {"title": "Next year", "due": "2999-01-01"}}]
        shown = page.evaluate(APPLY, [{"on": True, "mods": mods, "theme": None, "tokens": []}, documents])
        assert shown == {"sandbox": "allow-scripts", "inComposer": False, "column": "app"}
        page.wait_for_timeout(300)
        for _ in range(200):                                   # the frame is there before its page: a slow PC shows it
            if any("/a/_mod/" in frame.url for frame in page.frames):
                break
            page.wait_for_timeout(50)
        frame = next(frame for frame in page.frames if "/a/_mod/" in frame.url)
        frame.wait_for_selector("body[data-ready='1']", timeout=5000)
        probe = frame.evaluate(PROBE)
        assert probe["origin"] == "null" and probe["parentDocument"] == "blocked"           # opaque, out of reach
        assert probe["items"] == ["Water the plants", "Pay the rent"]                         # today's, not next year's
        assert probe["write"] == 403 and probe["ask"] == 403 and probe["other"] == 403
        assert probe["capabilities"]["reads"] == ["todos"]
        assert page.evaluate("window.__calls") == ["/api/interface-mods/today/data/todos"]
        after = page.evaluate(COMPOSER)
        assert after["html"] == before["html"] and after["box"] == before["box"] and after["centred"]
        assert after["styles"] == before["styles"]
        slash = page.evaluate(SLASH)
        assert slash["ids"] == ["standup"] and slash["clash"] == 0                            # a built-in name wins
        assert slash["sent"][0].startswith("Stand-up for 20") and slash["sent"][0].endswith(": the notes")
        box = page.locator("#composer textarea").first                                       # the real "/" menu
        box.click()
        box.type("/stand")
        page.wait_for_timeout(200)
        assert "/standup" in page.evaluate("document.querySelector('.slash-menu')?.innerText || ''")
        box.press("Escape")
        box.fill("")
        page.evaluate("""async () => { const { applyMods } = await import("/js/components/interface_mods_apply.js");
          await applyMods({ url: (p) => p, request: async () => ({}) }, { on: false }); }""")
        assert page.evaluate("document.getElementById('mod-panels')") is None                # off: the column goes
        assert page.evaluate(SLASH)["ids"] == []                                               # and the commands
    finally:
        context.close()


SETTINGS = """async ([frameUrl]) => {
  const { renderModsSettings } = await import("/js/components/interface_mods_settings.js");
  const mods = [{ name: "standup", kind: "command", version: "1", title: "Stand-up", description: "", enabled: false,
                  tokens: {}, command: "standup", template: "Stand-up for {date}" },
                { name: "today", kind: "panel", version: "1.0", title: "Today", description: "", enabled: false,
                  tokens: {}, reads: ["todos"], frame_url: frameUrl }];
  const calls = [];
  const client = { url: (path) => location.origin + path, request: async (path, options = {}) => {
    calls.push(`${options.method || "GET"} ${path}`); if (path.endsWith("/data/todos")) return { documents: [], next: null };
    return { on: true, mods, theme: null, tokens: [] }; } };
  const place = document.createElement("div"); document.body.append(place);
  await renderModsSettings(place, client);
  const items = [...place.querySelectorAll(".mods-item")];
  const command = items[0].innerText;
  items[1].querySelectorAll(".mods-item-actions button")[1].click();                    // Preview
  const shown = () => items[1].querySelector(".mods-panel-preview iframe");              // 110-190 ms on a busy computer
  for (let i = 0; i < 250 && !shown(); i += 1) await new Promise((done) => setTimeout(done, 20));
  const frame = shown();
  const kind = place.querySelector(".mods-kind-choice"); kind.value = "command"; kind.dispatchEvent(new Event("change"));
  return { command, sandbox: frame?.getAttribute("sandbox"), panels: !!document.getElementById("mod-panels"),
           template: place.querySelector(".mods-css").placeholder, calls };
}"""


def test_settings_previews_a_panel_in_its_sandbox_and_shows_a_command(site, tmp_path):  # noqa: F811
    frame_url, html, scope, serving = _panel_files(tmp_path)
    context, page = _open(site, {"theme": "dark"})
    try:
        page.route("**/a/_mod/**", lambda route: route.fulfill(status=200, body=html, headers={
            "Content-Type": "text/html; charset=utf-8",
            "Content-Security-Policy": serving.content_security_policy("http://127.0.0.1", scope, "127.0.0.1", False)}))
        state = page.evaluate(SETTINGS, [frame_url])
        assert "/standup" in state["command"] and "Stand-up for {date}" in state["command"]
        assert state["sandbox"] == "allow-scripts" and state["panels"] is False               # a preview, not enabled
        assert "{selection}" in state["template"] and state["calls"][0] == "GET /api/interface-mods"
    finally:
        context.close()
