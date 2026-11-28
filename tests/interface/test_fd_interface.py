"""
Wave 2 (F-D): web interface.

  - actions that call the engine without error handling: a failure became an unhandled rejection and no message
    (share link revoke, project leave / delete / remove member, documents sync / interval / update / remove,
    canvas version restore, code project close, account sign-out of devices, skill delete, scheduled task
    pause / delete, calendar / contact delete): now a toast, and the dialog is not closed as if it worked;
  - previews: javascript: / data: addresses never become an iframe or a link;
  - automation editor: a "new feed item" automation is edited as such (it was saved with schedule_type "");
  - races: live commentary turned off while its settings load, wake word / voice input stopped while the
    microphone permission is pending, overlapping engine status polls;
  - accessibility: the close button of a canvas tab is a real button (not inside another button), the chat menu
    of the sidebar has menu roles and closes with Escape.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

INTERFACE = Path(__file__).resolve().parents[2] / "interface"
CHANGED_JS = ["components/share_dialog.js", "components/projects_bar.js", "components/documents_panel.js",
              "components/canvas_document.js", "components/code_project.js", "components/account_panel.js",
              "components/memory_panel.js", "components/activity_panel.js", "components/preview_renderer.js",
              "components/automation_dialog.js", "components/camera_mode.js", "components/wake_word.js",
              "components/voice_input.js", "components/code_canvas.js", "components/sidebar.js", "main.js"]

# Collects unhandled rejections and the toasts shown
PRELUDE = """
let unhandled = [];
process.on("unhandledRejection", (error) => { unhandled.push(String(error && error.message || error)); });
const toasts = () => document.getElementById("toast-layer").children.map((n) => n.textContent);
const fail = async () => { throw new Error("engine down"); };
globalThis.location = { origin: "http://x", pathname: "/", search: "", hash: "" };
"""


def node(script: str) -> dict:
    return run_node(PRELUDE + script)


def test_javascript_syntax():
    for name in CHANGED_JS:
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)


# --------------------------------------------------------------------------- #
# Engine failures are shown, never unhandled
# --------------------------------------------------------------------------- #

@needs_node
def test_share_link_revoke_failure_is_shown_and_the_link_stays():
    out = node("""
const { openShareDialog } = await import("__JS__/components/share_dialog.js");
const client = { shareLink: async () => ({ token: "abcdefghijklmnop" }), deleteShareLink: fail };
await openShareDialog(client, { id: "c1" });
const layer = document.getElementById("dialog-layer");
buttonWithText(layer, "Revoke the link").click();
await tick(); await tick();
console.log(JSON.stringify({ unhandled, toasts: toasts(), stillShared: Boolean(buttonWithText(layer, "Copy the link")) }));
""")
    assert out == {"unhandled": [], "toasts": ["engine down"], "stillShared": True}


@needs_node
def test_project_delete_and_member_removal_failures_are_shown():
    out = node("""
for (const id of ["project-list", "project-banner"]) mount(id);
const { ProjectsBar } = await import("__JS__/components/projects_bar.js");
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ user: { id: 7 }, config: { access: { owner: true } } });
let left = 0;
const client = { deleteProject: fail, removeProjectMember: fail, projects: async () => [],
  projectMembers: async () => [{ id: 3, display_name: "Ann", username: "ann" }],
  projectMemory: async () => ({ entries: [] }), permissionRules: async () => [], projectHooks: async () => ({}) };
const bar = new ProjectsBar(client, { onLeave: () => { left += 1; }, onEnter() {} });
bar.edit({ id: "p1", name: "P", instructions: "" });
await tick(); await tick();
const layer = document.getElementById("dialog-layer");
const remove = walk(layer).find((n) => n.tagName === "BUTTON" && n.getAttribute("title") === "Remove");
remove.click();
await tick(); await tick();
const { confirmDialog } = await import("__JS__/components/dialog.js");
buttonWithText(layer, "Delete project").click();
await tick();
const confirm = walk(layer).filter((n) => n.tagName === "BUTTON" && n.textContent === "Delete").pop();
confirm.click();
await tick(); await tick();
// leaving a shared project
bar.showSharedProject({ id: "p2", name: "S", owner_name: "Bob", shared: true });
buttonWithText(layer, "Leave the project").click();
await tick(); await tick();
console.log(JSON.stringify({ unhandled, toasts: toasts(), left }));
""")
    assert out["unhandled"] == []
    assert out["toasts"] == ["engine down", "engine down", "engine down"]
    assert out["left"] == 0                                    # a failed delete / leave does not leave the project


@needs_node
def test_documents_sync_update_and_remove_failures_are_shown():
    out = node("""
const { DocumentsPanel } = await import("__JS__/components/documents_panel.js");
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ config: { access: { owner: true } } });
const client = { knowledgeCollections: async () => [], knowledgeStatus: fail,
  knowledgeSources: async () => [{ id: 1, path: "/docs", status: "ready", file_count: 1, chunk_count: 1, sync_enabled: 1 }],
  updateKnowledgeSource: fail, reindexKnowledgeSource: fail, removeKnowledgeSource: fail };
const panel = new DocumentsPanel(client);
panel.open();
for (let i = 0; i < 5; i += 1) await tick();
clearInterval(panel.timer);
const layer = document.getElementById("dialog-layer");
walk(layer).find((n) => n.tagName === "BUTTON" && n.textContent === "Sync").click();
const interval = walk(layer).find((n) => n.tagName === "SELECT" && n.getAttribute("title") === "Refresh interval");
interval.value = "6";
interval.dispatchEvent({ type: "change" });
buttonWithText(layer, "Update").click();
walk(layer).find((n) => n.tagName === "BUTTON" && n.getAttribute("title") === "Remove").click();
for (let i = 0; i < 4; i += 1) await tick();
console.log(JSON.stringify({ unhandled, toasts: toasts() }));
""")
    assert out == {"unhandled": [], "toasts": ["engine down"] * 4}


@needs_node
def test_canvas_version_restore_failure_is_shown():
    out = node("""
const { CanvasDocumentView } = await import("__JS__/components/canvas_document.js");
const client = { canvasDocument: async () => ({ id: "d", title: "T", content: "new\\n", version: 2, versions: [] }),
  canvasVersion: async () => ({ content: "old\\n" }), restoreCanvasVersion: fail, saveCanvasDocument: async () => ({}) };
const view = new CanvasDocumentView({ document_id: "d" }, client);
await tick(); await tick();
view.saveNow = async () => {};
await view.showVersion(1);
buttonWithText(view.root, "Restore this version").click();
await tick(); await tick();
console.log(JSON.stringify({ unhandled, toasts: toasts(), mode: view.mode }));
""")
    assert out == {"unhandled": [], "toasts": ["engine down"], "mode": "version"}


@needs_node
def test_code_project_close_failure_is_shown():
    out = node("""
mount("code-project", "button");
const { CodeProject } = await import("__JS__/components/code_project.js");
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ currentConversation: { id: "c1", code_folder: "/p" }, config: { access: { owner: true } } });
const client = { updateConversation: fail, checkpoints: async () => [], projectKnowledge: async () => ({}),
  instructionsLint: async () => ({}), gitState: async () => ({}) };
const project = new CodeProject(client, async () => "c1");
project.open();
await tick(); await tick();
const layer = document.getElementById("dialog-layer");
buttonWithText(layer, "Close project").click();
await tick(); await tick();
console.log(JSON.stringify({ unhandled, toasts: toasts() }));
""")
    assert "engine down" not in out["unhandled"]          # (other sections of the fake dialog may complain)
    assert out["toasts"] == ["engine down"]


@needs_node
def test_account_device_sign_out_failures_are_shown():
    out = node("""
const { AccountPanel } = await import("__JS__/components/account_panel.js");
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ user: { id: 1, totp_enabled: false } });
const client = { sessions: async () => [{ id: "s1", current: false, user_agent: "x", created_at: new Date().toISOString(),
  last_seen_at: new Date().toISOString() }, { id: "s0", current: true, user_agent: "y", created_at: new Date().toISOString(),
  last_seen_at: new Date().toISOString() }], revokeSession: fail, revokeOtherSessions: fail };
const panel = Object.create(AccountPanel.prototype);
panel.client = client;
const section = document.createElement("div");
await panel.renderSecurity(section);
await tick();
buttonWithText(section, "Sign out").click();
buttonWithText(section, "Sign out all the other devices").click();
await tick(); await tick();
console.log(JSON.stringify({ unhandled, toasts: toasts() }));
""")
    assert out == {"unhandled": [], "toasts": ["engine down", "engine down"]}


@needs_node
def test_skill_delete_failure_is_shown():
    out = node("""
const { MemoryPanel } = await import("__JS__/components/memory_panel.js");
const client = { skills: async () => [{ id: 1, name: "s", code: "x", use_count: 1 }], deleteSkill: fail, request: async () => ({ folders: [], invalid: [] }) };   // the skills editor lists the skill folders (UNS-15)
const panel = new MemoryPanel(client);
panel.currentTab = "skills";
const body = document.createElement("div");
await panel.renderSkills(body, document.createElement("div"), "skills");
await tick();
walk(body).find((n) => n.tagName === "BUTTON" && n.getAttribute("title") === "Delete").click();
await tick(); await tick();
console.log(JSON.stringify({ unhandled, toasts: toasts() }));
""")
    assert out == {"unhandled": [], "toasts": ["engine down"]}


@needs_node
def test_task_pause_delete_and_calendar_delete_failures_are_shown():
    out = node("""
mount("toolbar");
const { ActivityPanel } = await import("__JS__/components/activity_panel.js");
const client = { tasks: async () => [{ id: 1, title: "t", kind: "task", prompt: "p", enabled: true, schedule_type: "manual", schedule: {} }],
  toggleTask: fail, deleteTask: fail, deleteCalendarEvent: fail, deleteContact: fail,
  calendarEvents: async () => [{ id: 2, title: "e", start_at: new Date().toISOString(), source: "local" }],
  contacts: async () => [{ id: 3, name: "n" }] };
const panel = new ActivityPanel(client, () => {});
const body = document.createElement("div");
await panel.renderTasks(body, document.createElement("div"));
buttonWithText(body, "Pause").click();
walk(body).find((n) => n.tagName === "BUTTON" && n.getAttribute("title") === "Delete").click();
const calendar = document.createElement("div");
await panel.renderCalendar(calendar);
walk(calendar).filter((n) => n.tagName === "BUTTON" && n.getAttribute("title") === "Delete").forEach((b) => b.click());
for (let i = 0; i < 4; i += 1) await tick();
console.log(JSON.stringify({ unhandled, toasts: toasts() }));
""")
    assert out == {"unhandled": [], "toasts": ["engine down"] * 4}


# --------------------------------------------------------------------------- #
# Previews: only http(s) addresses
# --------------------------------------------------------------------------- #

@needs_node
def test_preview_never_frames_or_links_a_javascript_address():
    out = node("""
const { renderPreview } = await import("__JS__/components/preview_renderer.js");
const client = { withToken: (u) => u, url: (u) => u };
const bad = "javascript:alert(document.cookie)";
const nodes = [
  renderPreview({ preview_kind: "video_embed", embed_url: bad, source_url: bad, title: "v" }, client, () => {}),
  renderPreview({ preview_kind: "video_file", video_url: "data:video/mp4;base64,AAAA", source_url: bad, title: "f" }, client, () => {}),
  renderPreview({ preview_kind: "link", source_url: bad, title: "l" }, client, () => {}),
];
const good = renderPreview({ preview_kind: "video_embed", embed_url: "https://www.youtube-nocookie.com/embed/x", title: "ok" }, client, () => {});
const unsafe = nodes.flatMap((n) => walk(n)).filter((n) => ["IFRAME", "VIDEO", "A"].includes(n.tagName));
console.log(JSON.stringify({ unsafe: unsafe.length, good: walk(good).filter((n) => n.tagName === "IFRAME").length }));
""")
    assert out == {"unsafe": 0, "good": 1}


# --------------------------------------------------------------------------- #
# Automation editor: feed trigger
# --------------------------------------------------------------------------- #

@needs_node
def test_feed_automation_is_edited_as_a_feed_automation():
    out = node("""
const { openAutomationEditor } = await import("__JS__/components/automation_dialog.js");
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ config: { access: { owner: true } } });
let saved = null;
const task = { id: 5, title: "News", skill_id: 9, parameters: [], schedule_type: "event", allowed_tools: [], delivery: "notification",
  schedule: { event: "feed", url: "https://example.org/rss", contains: "release", check_minutes: 30 } };
const client = { automation: async () => ({ task, skill: { id: 9, name: "s", code: "do it" }, owner: true }),
  automationTools: async () => [], tools: async () => [],
  updateAutomation: async (id, data) => { saved = data; return { title: "News" }; } };
await openAutomationEditor(client, 5, {});
await tick(); await tick();
const layer = document.getElementById("dialog-layer");
const select = walk(layer).find((n) => n.tagName === "SELECT" && n.children.some((o) => o.value === "manual"));
const hasFeed = select.children.some((o) => o.value === "event:feed");
buttonWithText(layer, "Save").click();
await tick(); await tick();
console.log(JSON.stringify({ hasFeed, saved: saved && { type: saved.schedule_type, schedule: saved.schedule } }));
""")
    assert out["hasFeed"] is True
    assert out["saved"] == {"type": "event", "schedule": {"event": "feed", "url": "https://example.org/rss", "contains": "release"}}


def test_feed_trigger_is_saved_as_a_feed_event():
    source = (JS / "components" / "automation_dialog.js").read_text(encoding="utf-8")
    assert '"event:feed": { event: "feed", url: feedUrl.value.trim(), contains: feedContains.value.trim() }' in source
    assert '["event:feed", mark(' in source


# --------------------------------------------------------------------------- #
# Races
# --------------------------------------------------------------------------- #

@needs_node
def test_live_commentary_turned_off_while_loading_starts_no_timer():
    out = node("""
const { CameraMode } = await import("__JS__/components/camera_mode.js");
const slow = deferred();
const camera = Object.create(CameraMode.prototype);
Object.assign(camera, { client: { request: () => slow.p }, commentary: false, updateIndicators() {}, sceneSignature: () => null });
Object.defineProperty(camera, "active", { get: () => true });
const on = camera.setCommentary(true, { silent: true });
camera.setCommentary(false, { silent: true });
slow.resolve({ commentary_min_interval_s: 10, commentary_inactivity_s: 180 });
await on;
console.log(JSON.stringify({ timer: camera.commentaryTimer !== null && camera.commentaryTimer !== undefined, commentary: camera.commentary }));
clearInterval(camera.commentaryTimer);
""")
    assert out == {"timer": False, "commentary": False}


@needs_node
def test_wake_word_stopped_while_the_microphone_is_asked_releases_it():
    out = node("""
const { WakeWordListener } = await import("__JS__/components/wake_word.js");
const permission = deferred();
let stopped = 0, sockets = 0, contexts = 0;
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = { mediaDevices: { getUserMedia: () => permission.p } };
globalThis.AudioContext = class { constructor() { contexts += 1; this.audioWorklet = { addModule: async () => {} }; } close() {} createMediaStreamSource() { return { connect() {} }; } };
globalThis.AudioWorkletNode = class { constructor() { this.port = {}; } disconnect() {} };
globalThis.WebSocket = class { constructor() { sockets += 1; } close() {} };
const listener = new WakeWordListener({ withToken: (u) => u, baseUrl: "http://x" }, () => {});
const starting = listener.start();
listener.stop();
permission.resolve({ getTracks: () => [{ stop: () => { stopped += 1; } }] });
await starting;
console.log(JSON.stringify({ stopped, sockets, contexts, active: listener.active, stream: listener.stream ?? null }));
""")
    assert out == {"stopped": 1, "sockets": 0, "contexts": 0, "active": False, "stream": None}


@needs_node
def test_voice_input_stopped_during_the_permission_prompt_records_nothing():
    out = node("""
const { VoiceInput } = await import("__JS__/components/voice_input.js");
const permission = deferred();
let recordings = 0, released = 0;
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = { mediaDevices: { getUserMedia: () => permission.p } };
globalThis.MediaRecorder = class { constructor() { this.state = "inactive"; this.mimeType = ""; } static isTypeSupported() { return true; }
  addEventListener() {} start() { recordings += 1; this.state = "recording"; } stop() { this.state = "inactive"; } };
globalThis.EventTarget = class { dispatchEvent() {} addEventListener() {} };
const voice = new VoiceInput({});
const listening = voice.listen({ autoStop: true });
voice.stop();
permission.resolve({ getTracks: () => [{ stop: () => { released += 1; } }] });
const text = await listening;
console.log(JSON.stringify({ text, recordings, released }));
""")
    assert out == {"text": "", "recordings": 0, "released": 1}


@needs_node
def test_engine_status_keeps_the_latest_poll():
    source = (JS / "main.js").read_text(encoding="utf-8")
    start = source.index("// Polls can overlap")
    end = source.index("\n}\n", source.index("async function monitorEngine")) + 3
    out = node(f"""
const t = (text, params = {{}}) => text.replace(/\\{{(\\w+)\\}}/g, (_, k) => String(params[k]));
const tEngine = (text) => text, contextCostText = () => "";
const status = mount("engine-status");
const label = document.createElement("span");
label.matches = (s) => s === ".label";
status.append(label);
status.querySelector = () => label;
{source[start:end]}
const answers = [deferred(), deferred()];
let call = 0;
const client = {{ health: () => answers[call++].p, resources: async () => {{ throw new Error("x"); }} }};
const first = monitorEngine(client);
const second = monitorEngine(client);
answers[1].resolve({{ ollama: true, comfyui: false }});
await second;
answers[0].reject(new Error("timeout"));
await first;
console.log(JSON.stringify({{ state: status.className, text: label.textContent }}));
""")
    assert out["state"] == "engine-status ok"
    assert out["text"].startswith("Engine running")


# --------------------------------------------------------------------------- #
# Accessibility
# --------------------------------------------------------------------------- #

@needs_node
def test_canvas_tab_close_is_a_real_button_outside_the_tab_button():
    out = node("""
mount("canvas", "aside");
const { CodeCanvas } = await import("__JS__/components/code_canvas.js");
const canvas = new CodeCanvas({}, () => {});
canvas.render = () => {};
["def a(): pass", "def b(): pass"].forEach((code) => canvas.open(code, "python"));
const tabs = canvas.renderTabs();
const closes = walk(tabs).filter((n) => n._cls.has("canvas-tab-close"));
const nested = walk(tabs).filter((n) => n.tagName === "BUTTON" && walk(n).slice(1).some((c) => c.tagName === "BUTTON"));
closes[0].click();
console.log(JSON.stringify({ tags: closes.map((n) => n.tagName), labels: closes.map((n) => n.getAttribute("aria-label")),
  nested: nested.length, left: canvas.tabs.length }));
""")
    assert out == {"tags": ["BUTTON", "BUTTON"], "labels": ["Close tab", "Close tab"], "nested": 0, "left": 1}


@needs_node
def test_sidebar_chat_menu_has_roles_and_closes_with_escape():
    out = node("""
for (const id of ["conversation-list", "chat-search", "new-chat", "sidebar-close", "sidebar-open", "show-archived", "app"]) mount(id);
const { Sidebar } = await import("__JS__/components/sidebar.js");
const sidebar = new Sidebar({ conversations: async () => [] }, { onSelect() {}, onNewChat() {}, onDeleted() {}, onShare() {} });
const anchor = document.createElement("button");
anchor.getBoundingClientRect = () => ({ bottom: 0, left: 0, right: 0 });
globalThis.innerHeight = 800;
let focused = false;
anchor.focus = () => { focused = true; };
sidebar.openItemMenu({ id: "c1", title: "t" }, anchor, document.createElement("div"));
const menu = document.body.children.find((n) => n._cls.has("context-menu"));
const roles = { menu: menu.getAttribute("role"), items: menu.children.every((b) => b.getAttribute("role") === "menuitem"),
  expanded: anchor.getAttribute("aria-expanded") };
menu.dispatchEvent({ type: "keydown", key: "Escape" });
console.log(JSON.stringify({ ...roles, closed: !menu.isConnected, focused, after: anchor.getAttribute("aria-expanded") }));
""")
    assert out == {"menu": "menu", "items": True, "expanded": "true", "closed": True, "focused": True, "after": "false"}


def test_new_strings_are_translated():
    import json

    keys = ["When a news feed (RSS) has a new item", "Feed address", "Optional: only items that contain this text"]
    for code in ("it", "fr", "es", "de", "pt", "ru", "zh", "ja"):
        path = INTERFACE / "i18n" / f"{code}.json"
        text = path.read_text(encoding="utf-8")
        catalog = json.loads(text)
        assert text.endswith("\n") and text.count("\n") == 1, code           # one-line JSON, trailing newline
        for key in keys:
            assert catalog.get(key), (code, key)
    assert re.search(r"\.canvas-tab-close\s*\{[^}]*border: 0", (INTERFACE / "css" / "canvas.css").read_text(encoding="utf-8"))
