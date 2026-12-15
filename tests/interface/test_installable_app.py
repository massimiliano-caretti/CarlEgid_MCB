"""
The installable app (RG-11): the interface's manifest (shortcuts in the browser's language, the share target only with
interface.share_target on), the interface server's answer to a share that reached it without the service worker
(dropped, redirected), the main worker's share inbox (kept in the browser, at most five, older than a day dropped,
its cache kept across updates), the share card's text and its signed-in rule, and the worker of an AppliCE installed
as an app (only its own address and the public libraries, a saved copy labelled as such with its headers unchanged).
"""

from __future__ import annotations

import importlib.util
import json
import threading
import urllib.error
import urllib.request
from functools import partial
from pathlib import Path

from tests.interface.test_interface_hardening import INTERFACE, needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
APP_WORKER = ROOT / "engine" / "assistant" / "artifacts" / "app_shell" / "worker.js"

# A Cache Storage in memory (Map of URL -> Response), enough for the workers
FAKE_CACHES = """
const stores = new Map();
const store = (name) => {
  if (!stores.has(name)) {
    const entries = new Map();
    const key = (request) => (typeof request === "string" ? new URL(request, "http://127.0.0.1:8781").href : request.url);
    stores.set(name, { entries,
      put: async (request, response) => { entries.set(key(request), response); },
      match: async (request) => { const found = entries.get(key(request)); return found ? found.clone() : undefined; },
      keys: async () => [...entries.keys()].map((url) => ({ url })),
      delete: async (request) => entries.delete(key(request)) });
  }
  return stores.get(name);
};
globalThis.caches = { open: async (name) => store(name), keys: async () => [...stores.keys()],
  delete: async (name) => stores.delete(name) };
"""


def _module():
    spec = importlib.util.spec_from_file_location("serve_interface_rg11", INTERFACE / "serve_interface.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_manifest_shortcuts_in_the_browsers_language_and_the_share_target_only_when_on():
    import sys
    sys.path.insert(0, str(INTERFACE))
    import pwa_manifest

    plain = json.loads(pwa_manifest.manifest(False))
    assert [(item["name"], item["url"]) for item in plain["shortcuts"]] == [
        ("New chat", "/#/command/new"), ("To do for you", "/#/command/todo"), ("Showcase", "/#/artifacts")]
    assert "share_target" not in plain
    italian = json.loads(pwa_manifest.manifest(True, "it-IT,it;q=0.9,en;q=0.8"))
    assert [item["name"] for item in italian["shortcuts"]] == ["Nuova chat", "Da fare per te", "Vetrina"]
    assert italian["lang"] == "it" and italian["share_target"]["action"] == "/share-target"
    assert italian["share_target"]["method"] == "POST" and italian["share_target"]["enctype"] == "multipart/form-data"
    assert pwa_manifest.language("xx, en") == "en" and pwa_manifest.language(None) == "en"
    # every shortcut opens an address the interface handles: a hash command of main.js or the Showcase's own
    main = (INTERFACE / "js" / "main.js").read_text(encoding="utf-8")
    assert '"new", "todo"]' in main and "startInstallableApp(" in main and "registerAppWorker();" in main


def test_the_server_sends_the_manifest_and_drops_a_share_without_the_worker():
    module = _module()
    handler = partial(module.InterfaceRequestHandler, engine_port=1, scheme="http", host_check=True, share_target=True)
    server = module.InterfaceServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    try:
        with urllib.request.urlopen(urllib.request.Request(f"{base}/manifest.webmanifest",
                                                           headers={"Accept-Language": "it"}), timeout=10) as answer:
            assert answer.headers["Content-Type"] == "application/manifest+json"
            assert json.loads(answer.read())["share_target"]["action"] == "/share-target"
        with urllib.request.urlopen(f"{base}/runtime-config.json", timeout=10) as answer:
            assert json.loads(answer.read())["share_target"] is True
        request = urllib.request.Request(f"{base}/share-target", data=b"--x\r\nsecret\r\n--x--", method="POST",
                                         headers={"Content-Type": "multipart/form-data; boundary=x"})
        try:
            urllib.request.build_opener(NoRedirect).open(request, timeout=10)
            raise AssertionError("a redirect was expected")
        except urllib.error.HTTPError as error:
            assert error.code == 303 and error.headers["Location"] == "/#/share/unavailable"
    finally:
        server.shutdown()


@needs_node
def test_the_main_worker_keeps_a_share_in_the_browser_and_opens_its_card():
    worker = (INTERFACE / "service-worker.js").as_posix()
    out = run_node(FAKE_CACHES + """
import { readFileSync } from "node:fs";
const handlers = {};
globalThis.self = { location: { origin: "http://127.0.0.1:8781" }, addEventListener: (name, fn) => { handlers[name] = fn; },
  clients: { claim() {} } };
globalThis.fetch = async () => { throw new Error("no network"); };
new Function(readFileSync("__WORKER__", "utf-8"))();
const share = async (form) => {
  let answer;
  handlers.fetch({ request: new Request("http://127.0.0.1:8781/share-target", { method: "POST", body: form }),
    respondWith: (promise) => { answer = promise; } });
  return answer;
};
const form = new FormData();
form.append("title", "A page"); form.append("text", "Look at this"); form.append("url", "https://example.org/x");
form.append("files", new File(["hello"], "note.txt", { type: "text/plain" }));
const answer = await share(form);
const inbox = await caches.open("carlegid-share-inbox");
const keys = (await inbox.keys()).map((k) => new URL(k.url).pathname);
const id = keys[0].split("/")[2];
const meta = await (await inbox.match(`/share-inbox/${id}/meta`)).json();
const file = await (await inbox.match(`/share-inbox/${id}/file/0`)).text();
for (let n = 0; n < 6; n++) { const more = new FormData(); more.append("text", `n${n}`); await share(more); }
const ids = new Set((await inbox.keys()).map((k) => new URL(k.url).pathname.split("/")[2]));
await caches.open("carlegid-interface-v19");
let activated; handlers.activate({ waitUntil: (p) => { activated = p; } }); await activated;
console.log(JSON.stringify({ status: answer.status, location: answer.headers.get("location"), id, keys, meta, file,
  kept: ids.size, firstKept: ids.has(id), caches: await caches.keys() }));
""".replace("__WORKER__", worker))
    assert out["status"] == 303 and out["location"] == f"http://127.0.0.1:8781/#/share/{out['id']}"
    assert sorted(out["keys"]) == [f"/share-inbox/{out['id']}/file/0", f"/share-inbox/{out['id']}/meta"]
    assert out["meta"]["title"] == "A page" and out["meta"]["url"] == "https://example.org/x"
    assert out["meta"]["files"] == [{"name": "note.txt", "type": "text/plain", "size": 5}] and out["file"] == "hello"
    assert out["kept"] == 5 and not out["firstKept"]                    # at most five, the oldest dropped first
    assert "carlegid-share-inbox" in out["caches"] and "carlegid-interface-v19" not in out["caches"]


@needs_node
def test_the_share_card_text_and_who_may_receive_it():
    out = run_node("""
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
const { sharedText, mayReceive } = await import("__JS__/components/share_inbox.js");
const { appState } = await import("__JS__/state/app_state.js");
const { SHARE_HASH_PATTERN } = await import("__JS__/components/installable_app.js");
const text = sharedText({ title: "Page", text: "Look https://example.org/x", url: "https://example.org/x" });
const before = mayReceive();
appState.set({ config: { access: { owner: false } }, user: null });
const visitor = mayReceive();
appState.set({ user: { id: "u1" } });
const member = mayReceive();
appState.set({ config: { access: { owner: true } }, user: null });
const owner = mayReceive();
const hashes = ["#/share/lz1abc-x9k2", "#/share/unavailable", "#/share/../x", "#/share/"].map((h) => SHARE_HASH_PATTERN.test(h));
console.log(JSON.stringify({ text, before, visitor, member, owner, hashes }));
""")
    assert out["text"] == "Page\nLook https://example.org/x"                # the link already in the text: once
    assert (out["before"], out["visitor"], out["member"], out["owner"]) == (False, False, True, True)
    assert out["hashes"] == [True, True, False, False]


APP_HARNESS = FAKE_CACHES + """
import { readFileSync } from "node:fs";
const handlers = {};
const ORIGIN = "http://127.0.0.1:8782";
const PREFIX = "/a/abc/@k1/";
globalThis.self = { location: { origin: ORIGIN }, addEventListener: (name, fn) => { handlers[name] = fn; },
  clients: { claim: async () => {} }, skipWaiting: async () => {} };
let online = true;
const fetched = [];
globalThis.fetch = async (request) => {
  const url = typeof request === "string" ? request : request.url;
  fetched.push(new URL(url).pathname);
  if (!online) throw new TypeError("offline");
  const page = new Response("<html><body class=x><h1>Hi</h1></body></html>", { status: 200, headers: {
    "content-type": "text/html; charset=utf-8", "content-security-policy": "sandbox allow-scripts; default-src 'none'",
    "date": "Mon, 14 Dec 2026 10:00:00 GMT", "content-length": "44", "etag": '"e"' } });
  Object.defineProperty(page, "type", { value: "basic" });
  return page;
};
const config = { prefix: PREFIX, cache: "carlegid-applice-1", files: [PREFIX, PREFIX + "app.js", "/a/_vendor/react.js",
  "/a/other/@k2/", "/api/conversations"], maxBytes: 1000, lang: "en",
  texts: { offline: "Saved copy from {date}: <offline>", unknown: "an unknown time" } };
new Function(readFileSync("__WORKER__", "utf-8").replace("__CARLEGID_APP_CONFIG__", JSON.stringify(config)))();
let installed; handlers.install({ waitUntil: (p) => { installed = p; } }); await installed;
const kept = (await (await caches.open("carlegid-applice-1")).keys()).map((k) => new URL(k.url).pathname).sort();
const answered = [];
for (const path of [PREFIX, PREFIX + "app.js?x=1", PREFIX + "v/2/", PREFIX + "_app/", "/a/_vendor/react.js",
                    "/a/other/@k2/", "http://evil.example/a/abc/@k1/"]) {
  const url = path.startsWith("http") ? path : ORIGIN + path;
  handlers.fetch({ request: new Request(url), respondWith: () => { answered.push(path); } });
}
online = false;
let offline;
handlers.fetch({ request: { url: ORIGIN + PREFIX, method: "GET", mode: "navigate", headers: new Headers() },
  respondWith: (p) => { offline = p; } });
const saved = await offline;
console.log(JSON.stringify({ kept, answered, html: await saved.text(), csp: saved.headers.get("content-security-policy"),
  length: saved.headers.get("content-length"), etag: saved.headers.get("etag") }));
"""


@needs_node
def test_the_applice_worker_keeps_only_its_own_files_and_labels_a_saved_copy():
    out = run_node(APP_HARNESS.replace("__WORKER__", APP_WORKER.as_posix()))
    assert out["kept"] == ["/a/_vendor/react.js", "/a/abc/@k1/", "/a/abc/@k1/app.js"]   # never another AppliCE, never /api/
    assert out["answered"] == ["/a/abc/@k1/", "/a/abc/@k1/app.js?x=1", "/a/_vendor/react.js"]
    assert out["csp"] == "sandbox allow-scripts; default-src 'none'"                     # the policy as the engine sent it
    assert out["length"] is None and out["etag"] is None
    html = out["html"]
    assert html.startswith("<html><body class=x><div role=\"status\" data-carlegid-offline=\"1\"")
    assert "Saved copy from " in html and "&lt;offline&gt;" in html and "<h1>Hi</h1>" in html
