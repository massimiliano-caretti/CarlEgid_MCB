"""
UNS-25: the Cache cleanup page (interface/js/components/cache_cleanup_page.js, cache_cleanup_view.js) in node with the
fake DOM and engine client of test_artifacts_interface.py: nothing of it loads at start-up; one GET of the catalog,
then the sizes stream (no polling), drawn as events come; caches ticked, protected items never tickable; freeing asks
the plan, shows it, and sends the free only after "Move to the Trash" with the plan's token (never on Cancel); the
stream closes with the page; the entry is in More for the owner and every other page closes on it.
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
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const ITEM = (fields) => ({ group: "caches", title: "File caches", what: "Made again", note: "", mode: "whole", chosen: true,
  path: "/data/cache", exists: true, protected: "", last: null, ...fields });
const CATALOG = { busy: "", trash_days: 30, items: [ITEM({ id: "data:cache" }),
  ITEM({ id: "data:logs", group: "logs", title: "Engine logs", chosen: false, path: "/data/logs" }),
  ITEM({ id: "hf:hub", group: "protected", title: "Hugging Face models", chosen: false, mode: "info",
         protected: "Models are never freed here", path: "/home/x/.cache/huggingface/hub" })] };
const PLAN = { token: "T1", expires_in_s: 600, moves: 1, items: [{ id: "data:cache", paths: ["/data/cache"], bytes: 2048 }], refused: [] };
const follows = [];
const follow = (client, onEvent, signal) => new Promise((resolve) => {
  const entry = { onEvent, signal, ended: false };
  follows.push(entry);
  signal.addEventListener("abort", () => { entry.ended = true; resolve(); });
});
const text = (root) => walk(root).map((n) => n.textContent).join(" ");
const boxes = (root) => walk(root).filter((n) => n.tagName === "input" && n.attrs.type === "checkbox" || n.type === "checkbox");
"""


def run_page(script: str) -> dict:
    return run_node(PAGE_SETUP + script)


@needs_node
def test_lazy_one_catalog_then_the_stream_and_the_ticks():
    out = run_page("""
const client = fakeClient({ "/api/cache-cleanup": CATALOG });
const before = head.children.length;
const { openCacheCleanupPage } = await import("__JS__/components/cache_cleanup_page.js");
const afterImport = head.children.length;
const page = await openCacheCleanupPage(client, { follow });
const root = walk(document.body).find((n) => n.className.includes("cache-cleanup-page"));
const measuring = text(root).includes("Measuring...");
follows[0].onEvent({ type: "size", id: "data:cache", bytes: 2048, files: 3, exists: true });
follows[0].onEvent({ type: "done", ms: 12.4 });
await wait(200);
const drawn = text(root);
const flag = (n, name) => Boolean(n[name]) || name in n.attrs;     // a property in a browser, an attribute here
const checks = boxes(root).map((n) => ({ checked: flag(n, "checked"), disabled: flag(n, "disabled") }));
page.close();
console.log(JSON.stringify({ before, afterImport, styles: head.children.map((n) => n.attrs.href), calls: client.calls.map((c) => c.path),
  measuring, sized: drawn.includes("2.0 KB in 3 files"), done: drawn.includes("Measured in 12 ms"),
  summary: drawn.includes("2.0 KB can be freed, 2.0 KB chosen"), checks, ended: follows[0].ended,
  open: document.body.classList.contains("cache-cleanup-page-open") }));
""")
    assert out["before"] == 0 and out["afterImport"] == 0 and out["styles"] == ["css/cache_cleanup_page.css"]
    assert out["calls"] == ["/api/cache-cleanup"]                         # one GET, then only the stream
    assert out["measuring"] and out["sized"] and out["done"] and out["summary"]
    assert out["checks"] == [{"checked": True, "disabled": False}, {"checked": False, "disabled": False},
                             {"checked": False, "disabled": True}]
    assert out["ended"] and out["open"] is False


@needs_node
def test_freeing_needs_the_confirmation_and_sends_the_plans_token():
    out = run_page("""
const client = fakeClient({ "/api/cache-cleanup/plan": PLAN,
  "/api/cache-cleanup/free": { moved: [{ item: "data:cache" }], failed: [], bytes: 2048, stopped: "", left: 0 },
  "/api/cache-cleanup": CATALOG });
const answers = [false, true];
const shown = [];
const confirm = async (plan, byId, days) => { shown.push({ token: plan.token, days, title: byId.get("data:cache").title }); return answers.shift(); };
const { openCacheCleanupPage } = await import("__JS__/components/cache_cleanup_page.js");
const page = await openCacheCleanupPage(client, { follow, confirm });
const root = walk(document.body).find((n) => n.className.includes("cache-cleanup-page"));
const free = buttonsNamed(root, "Move the chosen to the Trash...")[0];
await free.click(); await wait(5);
const afterCancel = client.calls.map((c) => c.path);
await free.click(); await wait(5);
const calls = client.calls.map((c) => ({ path: c.path, body: c.body }));
page.close();
console.log(JSON.stringify({ shown, afterCancel, calls, remeasured: follows.length }));
""")
    assert out["shown"][0] == {"token": "T1", "days": 30, "title": "File caches"}
    assert out["afterCancel"] == ["/api/cache-cleanup", "/api/cache-cleanup/plan"]        # Cancel frees nothing
    assert {"path": "/api/cache-cleanup/plan", "body": {"items": ["data:cache"]}} in out["calls"]
    assert out["calls"][-1] == {"path": "/api/cache-cleanup/free", "body": {"token": "T1"}}
    assert out["remeasured"] == 2                                          # measured again after freeing


@needs_node
def test_busy_disables_freeing():
    out = run_page("""
const client = fakeClient({ "/api/cache-cleanup": { ...CATALOG, busy: "A chat turn is running: try again when it ends" } });
const { openCacheCleanupPage } = await import("__JS__/components/cache_cleanup_page.js");
const page = await openCacheCleanupPage(client, { follow });
const root = walk(document.body).find((n) => n.className.includes("cache-cleanup-page"));
const free = buttonsNamed(root, "Move the chosen to the Trash...")[0];
const said = text(root).includes("A chat turn is running");
page.close();
console.log(JSON.stringify({ disabled: Boolean(free.disabled) || "disabled" in free.attrs, said }));
""")
    assert out["disabled"] and out["said"]


def test_the_entry_and_the_other_pages_close_on_it():
    index = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert 'id="open-cache-cleanup" hidden' in index
    shell = (ROOT / "interface" / "js" / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert 'import("./cache_cleanup_page.js")' in shell and "startCacheCleanupEntry(sidebar);" in shell
    assert "cache_cleanup" not in (ROOT / "interface" / "js" / "main.js").read_text(encoding="utf-8")
    for name in ("training", "model_arena", "api_monitor", "data_builder", "gallery", "media_studio"):
        source = (ROOT / "interface" / "js" / "components" / f"{name}_page.js").read_text(encoding="utf-8")
        assert "#open-cache-cleanup" in re.search(r'const LEAVING = "([^"]*)"', source).group(1), name
