"""
The Live checks page (interface/js/components/live_checks_page.js, live_checks_view.js) in node with the fake DOM and
engine client of test_artifacts_interface.py: nothing of it loads at start-up; one GET draws the areas and the rows;
a row whose need is missing is greyed out with the reason (still answerable); a click on an answer sends it at once
(pressed, counted), a second click clears it, a refused answer is put back; the filters and the search; the keys
answer the focused row; "Open" goes to the item's place; "Copy results" copies the Markdown export; the entry is in
More > System for the owner and every other page closes on it.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
PAGE_SETUP = r"""
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
document.body.contains = function (node) { return walk(this).includes(node); };
FakeNode.prototype.contains = function (node) { return walk(this).includes(node); };
FakeNode.prototype.blur = function () {};
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const ITEM = (id, area, needs = [], fields = {}) => ({ id, area, route: "#/training", needs,
  title: { en: `Try ${id}`, it: `Prova ${id}` }, steps: { en: ["Open it", "Press “Start”"], it: ["Aprilo", "Premi “Avvia”"] },
  expected: { en: "It runs", it: "Funziona" }, ...fields });
const VIEW = { version: "G:001.0692", areas: [{ id: "chat", title: { en: "Chat" } }, { id: "media", title: { en: "Media" } },
  { id: "empty", title: { en: "Nothing here" } }],
  needs: { chat_model: { detect: "ollama", available: true, reason: "", label: { en: "a chat model" } },
           comfyui: { detect: "comfyui", available: false, reason: "ComfyUI does not answer", label: { en: "ComfyUI running" } },
           microphone: { detect: "audioinput", available: null, reason: "", label: { en: "a microphone" } } },
  items: [ITEM("UNS-13", "chat", ["chat_model"]), ITEM("F060", "chat", [], { title: { en: "Search the history" } }),
          ITEM("UNS-11.music", "media", ["comfyui"]), ITEM("T20", "media", ["microphone"])],
  answers: { F060: { state: "works", note: "fine", at: "2026-12-14T10:00:00Z", version: "G:001.0691" } } };
const text = (root) => walk(root).map((n) => n.textContent).join(" ");
const page = () => walk(document.body).find((n) => n.className.split(" ").includes("live-checks-page"));
const row = (id) => walk(page()).find((n) => n.tagName === "article" && n.attrs["data-id"] === id);
const pressed = (id) => walk(row(id)).filter((n) => n.attrs["aria-pressed"] === "true").map((n) => n.className);
const visible = () => walk(page()).filter((n) => n.tagName === "article" && !n.hidden
  && !(n.parentNode && n.parentNode.hidden)).map((n) => n.attrs["data-id"]);
const filterCount = (id) => walk(page()).find((n) => n.attrs["data-filter"] === id).children[1].textContent;
const noDevices = async () => new Set(["videoinput"]);           // a camera, no microphone
"""


def run_page(script: str) -> dict:
    return run_node(PAGE_SETUP + script)


@needs_node
def test_lazy_one_get_areas_rows_and_the_unavailable_ones():
    out = run_page("""
const client = fakeClient({ "/api/live-checks": VIEW });
const before = head.children.length;
const { openLiveChecksPage } = await import("__JS__/components/live_checks_page.js");
const afterImport = head.children.length;
const shown = await openLiveChecksPage(client, { kinds: noDevices });
const root = page();
const areas = walk(root).filter((n) => n.className === "live-checks-area-title").map((n) => n.textContent);
const music = row("UNS-11.music");
const mic = row("T20");
const out = { before, afterImport, styles: head.children.map((n) => n.attrs.href), calls: client.calls.map((c) => c.path),
  areas, rows: walk(root).filter((n) => n.tagName === "article").length,
  musicClass: music.className, musicSays: text(music), micClass: mic.className, micSays: text(mic),
  works: pressed("F060"), summary: text(root).includes("1 of 4 checked"), version: text(root).includes("G:001.0692"),
  banner: text(walk(root).find((n) => n.className === "live-checks-banner")),
  steps: walk(row("UNS-13")).filter((n) => n.tagName === "li").map((n) => n.textContent),
  note: walk(row("F060")).find((n) => n.tagName === "input").value, counts: ["all", "todo", "done", "unavailable"].map(filterCount),
  open: document.body.classList.contains("live-checks-page-open") };
shown.close();
out.closed = !document.body.classList.contains("live-checks-page-open");
console.log(JSON.stringify(out));
""")
    assert out["before"] == 0 and out["afterImport"] == 0 and out["styles"] == ["css/live_checks_page.css"]
    assert out["calls"] == ["/api/live-checks"]
    assert out["areas"] == ["Chat", "Media"] and out["rows"] == 4                      # an area without items is left out
    assert "unavailable" in out["musicClass"] and "ComfyUI running (ComfyUI does not answer)" in out["musicSays"]
    assert "unavailable" in out["micClass"] and "No microphone found in this browser" in out["micSays"]
    assert out["works"] == ["live-check-choice works"] and out["note"] == "fine"
    assert out["summary"] and out["version"] and "ComfyUI does not answer" in out["banner"]
    assert out["steps"] == ["Open it", "Press “Start”"]
    assert out["counts"] == ["4", "3", "1", "2"]
    assert out["open"] and out["closed"]


@needs_node
def test_answers_are_sent_at_once_cleared_and_put_back_when_refused():
    out = run_page("""
let refuse = false;
const client = fakeClient({ "/api/live-checks/": (path, options) => {
  if (refuse) throw new Error("engine down");
  return { id: decodeURIComponent(path.split("/").pop()), ...options.body, at: "2026-12-14T11:00:00Z", version: "G:001.0692" }; },
  "/api/live-checks": VIEW });
const { openLiveChecksPage } = await import("__JS__/components/live_checks_page.js");
const shown = await openLiveChecksPage(client, { kinds: noDevices });
const fails = walk(row("UNS-13")).find((n) => n.className === "live-check-choice fails");
walk(row("UNS-13")).find((n) => n.tagName === "input").value = "nothing happened";
await fails.click(); await wait(5);
const afterFail = { pressed: pressed("UNS-13"), cls: row("UNS-13").className, failsCount: filterCount("fails") };
await fails.click(); await wait(5);
const afterClear = pressed("UNS-13");
refuse = true;
await walk(row("T20")).find((n) => n.className === "live-check-choice works").click(); await wait(5);
const afterRefused = pressed("T20");
const puts = client.calls.filter((c) => c.method === "PUT").map((c) => ({ path: c.path, body: c.body }));
shown.close();
console.log(JSON.stringify({ afterFail, afterClear, afterRefused, puts,
  toast: text(toasts).includes("The answer was not saved: engine down") }));
""")
    assert out["afterFail"] == {"pressed": ["live-check-choice fails"], "cls": "live-check fails", "failsCount": "1"}
    assert out["puts"][0] == {"path": "/api/live-checks/UNS-13", "body": {"state": "fails", "note": "nothing happened"}}
    assert out["puts"][1]["body"]["state"] == "" and out["afterClear"] == []
    assert out["puts"][2]["path"] == "/api/live-checks/T20" and out["afterRefused"] == [] and out["toast"]


@needs_node
def test_filters_search_keys_open_and_copy():
    out = run_page("""
const client = fakeClient({ "/api/live-checks/": (path, options) => ({ id: "UNS-13", ...options.body }), "/api/live-checks": VIEW });
const fetched = [];
globalThis.fetch = async (url, options) => { fetched.push({ url, auth: options.headers.Authorization });
  return { ok: true, text: async () => "# CarlEgid live checks" }; };
const went = [];
const { openLiveChecksPage } = await import("__JS__/components/live_checks_page.js");
const shown = await openLiveChecksPage(client, { kinds: noDevices, go: (route) => went.push(route) });
const root = page();
const filter = (id) => walk(root).find((n) => n.attrs["data-filter"] === id).click();
await filter("done"); const done = visible();
await filter("unavailable"); const unavailable = visible();
await filter("todo"); const todo = visible();
await filter("all");
const search = walk(root).find((n) => n.className === "live-checks-search");
search.value = "HISTORY"; await search.dispatch("input"); const found = visible();
const empty = walk(root).find((n) => n.className === "live-checks-empty").hidden;
search.value = "nothing-like-this"; await search.dispatch("input");
const none = { rows: visible(), empty: walk(root).find((n) => n.className === "live-checks-empty").hidden };
search.value = ""; await search.dispatch("input");
// the keys act on the focused row
const target = row("UNS-13");
await target.dispatch("focusin");
document.activeElement = target;
await root.dispatch("keydown", { key: "1", target });
await wait(5);
const keyed = pressed("UNS-13");
await root.dispatch("keydown", { key: "o", target });
await walk(row("T20")).find((n) => n.className === "live-check-go").click();
await buttonsNamed(root, "Copy results")[0].click(); await wait(5);
shown.close();
console.log(JSON.stringify({ done, unavailable, todo, found, empty, none, keyed, went, fetched, copied }));
""")
    assert out["done"] == ["F060"] and out["unavailable"] == ["UNS-11.music", "T20"]
    assert out["todo"] == ["UNS-13", "UNS-11.music", "T20"]
    assert out["found"] == ["F060"] and out["empty"] is True
    assert out["none"] == {"rows": [], "empty": False}
    assert out["keyed"] == ["live-check-choice works"]
    assert out["went"] == ["#/training", "#/training"]
    assert out["fetched"] == [{"url": "http://engine/api/live-checks/export?format=markdown", "auth": "Bearer SESSION-SECRET"}]
    assert out["copied"] == ["# CarlEgid live checks"]


@needs_node
def test_place_names_and_settings_routes():
    out = run_page("""
const { placeName, ENTRIES } = await import("__JS__/components/live_checks_view.js");
const entry = new FakeNode("button"); entry.append(Object.assign(new FakeNode("span"), { _text: "Training" }));
byId["open-training"] = entry;
console.log(JSON.stringify({ training: placeName("#/training"), settings: placeName("settings:Packages"),
  unknown: placeName("#/nowhere"), entries: Object.keys(ENTRIES).length }));
""")
    assert out["training"] == "Training" and out["settings"] == "Settings › Packages"
    assert out["unknown"] == "#/nowhere" and out["entries"] >= 15


def test_the_entry_and_the_other_pages_close_on_it():
    index = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert 'id="open-live-checks" hidden' in index
    assert index.index('id="open-cache-cleanup"') < index.index('id="open-live-checks"') < index.index('id="open-admin"')
    shell = (ROOT / "interface" / "js" / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert 'import("./live_checks_page.js")' in shell and "startLiveChecksEntry(sidebar);" in shell
    assert 'hash: "#/live-checks"' in shell
    assert "live_checks" not in (ROOT / "interface" / "js" / "main.js").read_text(encoding="utf-8")
    for name in ("training", "model_arena", "api_monitor", "data_builder", "gallery", "media_studio", "model_hub",
                 "cache_cleanup", "team_channels", "metrics"):
        source = (ROOT / "interface" / "js" / "components" / f"{name}_page.js").read_text(encoding="utf-8")
        assert "#open-live-checks" in re.search(r'const LEAVING = "([^"]*)"', source).group(1), name
