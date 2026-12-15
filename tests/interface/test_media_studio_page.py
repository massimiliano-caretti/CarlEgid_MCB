"""
UNS-11: the Media studio page (interface/js/components/media_studio_page.js, _actions.js, _forms.js, _view.js) in
node with the fake DOM and engine client of test_artifacts_interface.py: one catalogue when it opens, then the
engine's stream (no polling, closed while hidden and when it closes); the tabs and actions; a filled form calls the
operation of its choices (a saved voice: speak_with_voice); a required field is named; what is missing is said and
the owner is offered the one-time speech model download through its consent dialog; a finished job's files join the
gallery and an unchanged job keeps its node (a player keeps playing); temporary mode asks for a temporary studio and
ends it when the page closes; the More entry is shown to every account; More > Media > Audio, Translation and Video
open it on their tab (#/media-studio/<tab>) or switch the open page to it, and every opener is told when it closes;
nothing of it loads at start-up.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
PAGE_SETUP = r"""
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const READY = (id, tab, extra = {}) => ({ id, tab, tool: "t", gpu: "", files: [], available: true, missing: [], consent: "", ...extra });
const CATALOG = (fields = {}) => ({ chat: { id: "studio1", temporary: false }, owner: true,
  operations: [READY("speak", "audio"), READY("speak_voice", "audio"), READY("clone", "audio"),
    READY("transcribe", "audio", { missing: [{ text: "The speech recognition model is not on this computer" }], consent: "speech_model" }),
    READY("subtitles", "audio", { missing: [{ text: "The speech recognition model is not on this computer" }], consent: "speech_model" }),
    READY("video_generate", "video", { available: false }), READY("translate_status", "translate")],
  voices: { standard: ["paola"], saved: ["mine"] }, files: [{ id: "f1", name: "talk.wav", kind: "audio", url: "/api/files/f1" }],
  jobs: [], limits: { tts_max_chars: null }, ...fields });
const follows = [];
const follow = (client, onJobs, signal) => new Promise((resolve) => {
  const entry = { onJobs, signal, ended: false };
  follows.push(entry);
  signal.addEventListener("abort", () => { entry.ended = true; resolve(); });
});
function studioClient(catalog) {
  const client = fakeClient({ "/api/media-studio/catalog": catalog,
    "/api/media-studio/run": (path, options) => ({ job: { id: `j${client.calls.length}`, operation: options.body.operation,
      tab: "audio", chat_id: "studio1", state: "waiting", status: {}, started: 1, files: [], text: "" } }) });
  client.fileUrl = (file, download) => `http://engine${file.url}${download ? "?download=true" : ""}`;
  client.uploadFile = async (chat, file) => ({ id: "f9", name: file.name, kind: "audio", url: "/api/files/f9" });
  client.downloadSpeechModel = async () => { client.calls.push({ path: "download", method: "POST" }); return { ok: true }; };
  return client;
}
const text = (root) => walk(root).map((n) => n.textContent).join(" ");
const named = (root, name) => walk(root).find((n) => n.attrs?.name === name);
const pageRoot = () => walk(document.body).find((n) => n.className.includes("media-studio-page"));
"""


def run_page(script: str) -> dict:
    return run_node(PAGE_SETUP + script)


@needs_node
def test_one_catalogue_then_the_stream_closed_while_hidden_or_closed():
    out = run_page("""
const client = studioClient(CATALOG());
const before = head.children.length;
const { openMediaStudioPage } = await import("__JS__/components/media_studio_page.js");
const afterImport = head.children.length;
const page = await openMediaStudioPage(client, { follow });
const styles = head.children.map((n) => n.attrs.href);
document.hidden = true; document.dispatchEvent({ type: "visibilitychange" });
const hiddenEnded = follows[0].ended;
document.hidden = false; document.dispatchEvent({ type: "visibilitychange" });
const open = document.body.classList.contains("media-studio-page-open");
page.close();
await wait(5);
console.log(JSON.stringify({ before, afterImport, styles, hiddenEnded, follows: follows.length, closed: follows[1].ended, open,
  calls: client.calls.map((c) => `${c.method} ${c.path}`), after: document.body.classList.contains("media-studio-page-open") }));
""")
    assert out["before"] == 0 and out["afterImport"] == 0 and out["styles"] == ["css/media_studio_page.css"]
    assert out["calls"] == ["GET /api/media-studio/catalog?temporary=false&language=en"]
    assert out["hiddenEnded"] and out["follows"] == 2 and out["closed"] and out["open"] and out["after"] is False


@needs_node
def test_tabs_actions_and_the_operation_a_filled_form_calls():
    out = run_page("""
const client = studioClient(CATALOG());
const { openMediaStudioPage } = await import("__JS__/components/media_studio_page.js");
const page = await openMediaStudioPage(client, { follow });
const root = pageRoot();
const chips = byClass(root, "media-studio-chip").map((n) => n.textContent);
const form = walk(root).find((n) => n.tagName === "form");
await form.dispatch("submit");
const required = text(byClass(root, "media-studio-error")[0]);
named(root, "text").value = "Good morning";
await form.dispatch("submit");
const voice = named(root, "voice");
voice.value = "saved:mine"; await voice.dispatch("change");
const languageShown = !named(root, "language").parentNode.hidden;
await form.dispatch("submit");
await buttonsNamed(root, "Video")[0].click();
const videoChips = byClass(root, "media-studio-chip").map((n) => n.textContent);
const blocked = text(root).includes("Not available for this account or with these settings");
const startDisabled = buttonsNamed(root, "Start")[0].disabled;
await buttonsNamed(root, "Translate")[0].click();
page.close();
const runs = client.calls.filter((c) => c.path === "/api/media-studio/run").map((c) => c.body);
console.log(JSON.stringify({ chips, required, languageShown, videoChips, blocked, startDisabled, runs }));
""")
    assert out["chips"] == ["Speak", "Clone a voice", "Music", "Transcribe", "Edit", "Separate", "Convert"]
    assert out["required"] == "Fill in: Text"
    assert out["videoChips"] == ["Generate", "Extend", "Soundtrack", "Resolution", "Subtitles"]
    assert out["blocked"] and out["startDisabled"] and out["languageShown"]
    speak, saved, status = out["runs"]
    assert speak == {"operation": "speak", "args": {"text": "Good morning", "format": "mp3"}, "files": {},
                     "chat_id": "studio1", "language": "en"}
    assert saved["operation"] == "speak_voice" and saved["args"]["voice"] == "mine" and saved["args"]["text"] == "Good morning"
    assert status["operation"] == "translate_status"                 # the Translate tab asks which engines are here


@needs_node
def test_what_is_missing_and_the_owners_speech_model_consent():
    out = run_page("""
const client = studioClient(CATALOG());
const { openMediaStudioPage } = await import("__JS__/components/media_studio_page.js");
const page = await openMediaStudioPage(client, { follow });
const root = pageRoot();
await buttonsNamed(root, "Transcribe")[0].click();
const missing = text(byClass(root, "media-studio-ready")[0]);
const asked = buttonsNamed(root, "Allow the one-time download")[0].click();
await tick();
const dialogText = text(layer);
await buttonsNamed(layer, "Download")[0].click();
await asked;
await wait(5);
const options = walk(named(root, "file")).filter((n) => n.tagName === "option").map((n) => n.textContent);
page.close();
console.log(JSON.stringify({ missing, dialogText, options, calls: client.calls.map((c) => c.path) }));
""")
    assert "Missing here: The speech recognition model is not on this computer" in out["missing"]
    assert "Download the speech recognition model?" in out["dialogText"]
    assert "download" in out["calls"] and out["calls"].count("/api/media-studio/catalog?temporary=false&language=en") == 2
    assert out["options"] == ["Choose a file", "talk.wav"]


@needs_node
def test_finished_files_join_the_gallery_and_unchanged_jobs_keep_their_node():
    out = run_page("""
const client = studioClient(CATALOG());
const { openMediaStudioPage } = await import("__JS__/components/media_studio_page.js");
const page = await openMediaStudioPage(client, { follow });
const root = pageRoot();
const job = { id: "j1", operation: "speak", tab: "audio", chat_id: "studio1", state: "done", status: {}, started: 1, finished: 3,
  text: "Audio created: hello.mp3", files: [{ id: "f2", name: "hello.mp3", kind: "audio", url: "/api/files/f2" }] };
follows[0].onJobs([job]);
const first = byClass(root, "media-studio-job")[0];
follows[0].onJobs([job, { ...job, id: "j0", operation: "translate_status", text: '{"argos": {"installed": true, "directions": ["it-en"]}}' }]);
const same = byClass(root, "media-studio-job")[0] === first;
const players = walk(root).filter((n) => n.tagName === "audio").map((n) => [n.attrs.src || n.src, n.attrs.preload || n.preload]);
const gallery = byClass(root, "media-studio-file-name").map((n) => n.textContent);
const jobs = byClass(root, "media-studio-job").length;
await buttonsNamed(root, "Translate")[0].click();
const engines = text(byClass(root, "media-studio-engines")[0]);
page.close();
console.log(JSON.stringify({ same, players, gallery, jobs, engines }));
""")
    assert out["same"] and out["jobs"] == 1                           # the engines check is never a result
    assert out["gallery"].count("hello.mp3") == 2 and "talk.wav" in out["gallery"]
    assert ["http://engine/api/files/f2?token=SESSION-SECRET", "none"] in out["players"]
    assert "Argos Translate: it-en" in out["engines"]


@needs_node
def test_temporary_mode_asks_for_a_temporary_studio_and_ends_it():
    out = run_page("""
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ temporaryChat: true });
const client = studioClient(CATALOG({ chat: { id: "temp1", temporary: true } }));
const { openMediaStudioPage } = await import("__JS__/components/media_studio_page.js");
const page = await openMediaStudioPage(client, { follow });
const note = text(pageRoot());
page.close();
console.log(JSON.stringify({ note: note.includes("Temporary: nothing made here is kept"), calls: client.calls.map((c) => `${c.method} ${c.path}`) }));
""")
    assert out["note"]
    assert out["calls"] == ["GET /api/media-studio/catalog?temporary=true&language=en", "DELETE /api/media-studio/temporary/temp1"]


@needs_node
def test_a_tab_entry_opens_the_page_on_its_tab_and_switches_the_open_page():
    out = run_page("""
const client = studioClient(CATALOG());
const addresses = [];
globalThis.history = { replaceState: (_s, _t, url) => { addresses.push(url); location.hash = url.slice(url.indexOf("#")); } };
location.hash = "#/media-studio/video";
const { openMediaStudioPage, PAGE_HASH } = await import("__JS__/components/media_studio_page.js");
const closed = [];
const page = await openMediaStudioPage(client, { follow, tab: "video", onClose: () => closed.push("video") });
const root = pageRoot();
const selected = () => byClass(root, "media-studio-tab").filter((n) => n.className.includes("selected")).map((n) => n.textContent);
const first = selected();
const chips = byClass(root, "media-studio-chip").map((n) => n.textContent);
const same = await openMediaStudioPage(client, { follow, tab: "translate", onClose: () => closed.push("translate") });
const switched = selected();
page.showTab("audio");
const again = selected();
await buttonsNamed(root, "Video")[0].click();
const clicked = [selected(), location.hash];
page.showTab("nonsense");
const hashes = ["#/media-studio", "#/media-studio/audio", "#/media-studio/translate/", "#/media-studio/other", "#/model-hub"]
  .map((hash) => PAGE_HASH.test(hash));
page.close();
console.log(JSON.stringify({ first, chips, same: same === page, switched, again, clicked, after: selected(), hashes, closed,
  catalogs: client.calls.filter((c) => c.path.startsWith("/api/media-studio/catalog")).length }));
""")
    assert out["first"] == ["Video"] and out["chips"] == ["Generate", "Extend", "Soundtrack", "Resolution", "Subtitles"]
    assert out["same"] and out["switched"] == ["Translate"] and out["again"] == ["Audio"]
    assert out["clicked"] == [["Video"], "#/media-studio/video"]          # the address follows the tab
    assert out["hashes"] == [True, True, True, False, False]
    assert sorted(out["closed"]) == ["translate", "video"] and out["catalogs"] == 1


def test_the_media_group_entries_open_the_studio_on_their_tab():
    html = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    media = html[html.index('id="more-group-media"'):html.index('id="more-group-models"')]
    for entry in ("open-gallery", "open-media-studio", "open-media-audio", "open-media-translate", "open-media-video"):
        assert f'id="{entry}"' in media, entry
    for entry in ("open-media-audio", "open-media-translate", "open-media-video"):
        assert f'id="{entry}" data-feature="media" hidden' in html, entry
    shell = (ROOT / "interface" / "js" / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert '["open-media-audio", "audio"], ["open-media-translate", "translate"], ["open-media-video", "video"]' in shell
    own = (ROOT / "interface" / "js" / "components" / "media_studio_page.js").read_text(encoding="utf-8")
    leaving = re.search(r'const LEAVING = "([^"]*)"', own).group(1)
    assert "#open-media-" not in leaving                                 # its own tabs switch the tab, never close it
    for other in ("training_page", "model_arena_page", "api_monitor_page", "data_builder_page", "gallery_page",
                  "model_hub_page", "cache_cleanup_page"):
        source = (ROOT / "interface" / "js" / "components" / f"{other}.js").read_text(encoding="utf-8")
        leaving = re.search(r'const LEAVING = "([^"]*)"', source).group(1)
        assert all(f"#open-media-{tab}" in leaving for tab in ("audio", "translate", "video")), other


def test_nothing_of_the_page_loads_at_start_up_and_every_account_sees_the_entry():
    import importlib.util

    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "media_studio_" in name]
    html = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert "media_studio_page" not in html and 'id="open-media-studio" data-feature="media" hidden' in html
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "media_studio" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up) and "Media studio" in start_up
    shell = (ROOT / "interface" / "js" / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert re.search(r'id: "open-media-studio", hash: "#/media-studio", everyone: true', shell)
    for other in ("training_page", "model_arena_page", "api_monitor_page"):
        assert "#open-media-studio" in (ROOT / "interface" / "js" / "components" / f"{other}.js").read_text(encoding="utf-8")
