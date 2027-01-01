"""
EV-10 in the interface (node with the small fake DOM of test_review_interface.py): Settings' "Setup check" card
(components/setup_check.js, GET /api/system/setup-check):

  - the facts in one line of chips (an unknown one said "unknown"), the things to do first, each row with its state as
    data-state, a pill with an icon hidden from screen readers AND a word, the reason with the measured figures;
  - "Apply" posts only that row's id; a value set by hand shows "your choice" and has no Apply button; a download is a
    command to copy, marked "needs the Internet" while WEB is red; a value that applies at the next start says so;
  - what is fine folds into "Fine as it is (n)"; Skip folds the card into one line and "Show" brings it back; Reset
    asks first; an action refused (409) is said in a toast and the card is read again; Settings mounts it through
    Health for the owner, loaded when it opens; the chat composer is not touched; every changed script parses.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

CHANGED_JS = ["components/setup_check.js", "components/health_settings.js", "components/settings_panel.js"]

CARD = """
const row = (id, state, reason, extra = {}) => ({ id, state, reason, params: {}, setting: "", current: null, value: null,
  command: "", restart: false, internet: false, origin: "", ...extra });
const card = { skipped: false, skipped_at: null, applied: 1,
  counts: { suggest: 3, unknown: 1, yours: 1, info: 1, applied: 1, ok: 1 },
  facts: { gpu: { available: false }, ram: { total_mb: 7800 }, cpus: 4, read_at: 1797600000, web_blocked: true,
           ollama: { reachable: true, installed: ["qwen3:1.7b"] } },
  rows: [
    row("hardware", "info", "cpu_only", { params: { seconds: 90 } }),
    row("ollama", "ok", "answers", { params: { count: 1 } }),
    row("chat_model", "suggest", "not_installed", { setting: "router.fast_model", current: "qwen3.5:4b", value: "qwen3:1.7b",
      command: "ollama pull qwen3.5:4b", internet: true, origin: "default",
      params: { model: "qwen3.5:4b", alternative: "qwen3:1.7b", download: "qwen3.5:4b" } }),
    row("keep_alive", "suggest", "low_ram", { setting: "ollama.keep_alive", current: "30m", value: "5m", restart: true,
      params: { ram_gb: 7.6, keep_alive: "30m" } }),
    row("coding_model", "yours", "too_big", { setting: "router.agent_model", current: "qwen3-coder:30b", origin: "yours",
      params: { model: "qwen3-coder:30b", size_mb: 19456, budget_mb: 5752 } }),
    row("embedding_model", "applied", "installed", { params: { model: "bge-m3" } }),
    row("ollama_tuning", "unknown", "not_readable"),
    row("disk", "suggest", "low", { params: { free_gb: 9, total_gb: 500 } }),
  ] };
"""

SCRIPT = CARD + """
mount("dialog-layer");
const { renderSetupCheck } = await import("__JS__/components/setup_check.js");
const posts = [];
let refuse = false;
const client = { request: async (path, options = {}) => {
  if (options.method === "POST") {
    posts.push([path, options.body || null]);
    if (refuse) throw new Error("This recommendation is no longer open: check again.");
    if (path.endsWith("/skip")) return options.body.skip ? { skipped: true, applied: 1, facts: {}, rows: [], counts: {} } : card;
    if (path.endsWith("/reset")) return { ...card, applied: 0, removed: ["router.fast_model"] };
    return { ...card, written: "router.fast_model", restart: false };
  }
  posts.push([path, null]);
  return card; } };
const place = document.createElement("div");
renderSetupCheck(place, client);
await tick(); await tick(); await tick();
const view = place.children[2].children[0];
const rows = () => walk(place).filter((n) => n._cls.has("setup-row"));
const byId = (id) => rows().find((n) => n.getAttribute("data-id") === id);
const textOf = (node, cls) => walk(node).filter((n) => n._cls.has(cls)).map((n) => n.textContent);
const chat = byId("chat_model");
const pill = chat.children[0].children[0];
const out = {
  title: place.children[0].textContent, busy: place.children[2].getAttribute("aria-busy"),
  facts: textOf(view, "setup-facts")[0], summary: textOf(view, "setup-summary")[0],
  order: walk(view.children[2]).filter((n) => n._cls.has("setup-row")).map((n) => n.getAttribute("data-state")),
  fine: walk(view).filter((n) => n.tagName === "SUMMARY").map((n) => n.textContent),
  iconHidden: pill.children[0].getAttribute("aria-hidden"), pill: pill.textContent,
  chatText: textOf(chat, "setup-text")[0], chatCommand: textOf(chat, "setup-command")[0],
  keepText: byId("keep_alive").textContent, coding: byId("coding_model").textContent,
  codingButtons: walk(byId("coding_model")).filter((n) => n.tagName === "BUTTON").map((n) => n.textContent),
  unknown: byId("ollama_tuning").textContent, hardware: textOf(byId("hardware"), "setup-text")[0],
  stylesheet: document.head.children.some((n) => n.getAttribute("href") === "css/setup_check.css"),
  footer: textOf(view, "setup-footer")[0],
};
buttonWithText(chat, "Apply qwen3:1.7b").click();
await tick(); await tick();
buttonWithText(place, "Reset").click();
const layer = document.getElementById("dialog-layer");
out.confirmText = layer.textContent;
out.postsBeforeConfirm = posts.length;
buttonWithText(layer, "Reset").click();
await tick(); await tick();
buttonWithText(place, "Skip").click();
await tick(); await tick();
out.skipped = place.children[2].textContent;
buttonWithText(place, "Show the setup check").click();
await tick(); await tick();
refuse = true;
buttonWithText(byId("keep_alive"), "Apply 5m").click();
await tick(); await tick(); await tick();
out.afterRefusal = rows().length;
out.posts = posts;
const failed = document.createElement("div");
renderSetupCheck(failed, { request: async () => { throw new Error("owner only"); } });
await tick(); await tick(); await tick();
out.failed = failed.children[2].children[0].textContent;
console.log(JSON.stringify(out));
"""


def test_javascript_syntax():
    for name in CHANGED_JS:
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)


def test_settings_mounts_the_card_through_health_for_the_owner_and_leaves_the_composer_alone():
    settings = (JS / "components" / "settings_panel.js").read_text(encoding="utf-8")
    assert "if (owner) renderHealthSettings(body, this.client, { setupCheck: true });" in settings
    health = (JS / "components" / "health_settings.js").read_text(encoding="utf-8")
    assert 'import("./setup_check.js")' in health and "import { renderSetupCheck" not in health
    assert "setup" not in (JS / "components" / "composer.js").read_text(encoding="utf-8").lower()


@needs_node
def test_the_card_explains_each_row_and_writes_only_on_a_click():
    out = run_node(SCRIPT)
    assert out["title"] == "Setup check" and out["busy"] is None and out["stylesheet"] is True
    assert out["facts"] == "No NVIDIA GPURAM 7.6 GB4 CPUsOllama: 1 modelsWEB red"
    assert out["summary"] == "3 things to do"
    assert out["order"] == ["suggest", "suggest", "suggest", "unknown", "yours", "info"]
    assert out["fine"] == ["Fine as it is (2)"]
    assert out["iconHidden"] == "true" and out["pill"] == "→to do"
    assert out["chatText"] == ("qwen3.5:4b is not installed. qwen3:1.7b is installed and runs well here: you can use it "
                               "now.")
    assert out["chatCommand"].startswith("Or download qwen3.5:4b:ollama pull qwen3.5:4b") \
        and out["chatCommand"].endswith("needs the Internet")
    assert "7.6 GB of RAM" in out["keepText"] and "Applies at the next start." in out["keepText"]
    assert "Your choice (qwen3-coder:30b), kept as it is." in out["coding"] and "19.0 GB of weights" in out["coding"]
    assert out["codingButtons"] == []                                # a value set by hand: no Apply
    assert "unknown" in out["unknown"] and "the CPU reads in 90 s" in out["hardware"]
    assert "Nothing is downloaded, no GPU job, no model used." in out["footer"]
    assert "set yourself stay" in out["confirmText"] and out["postsBeforeConfirm"] == 2   # the dialog alone posts nothing
    assert out["skipped"].startswith("Skipped: nothing was changed.")
    assert out["afterRefusal"] == 8                                  # refused: said, then the card read again
    assert out["posts"] == [["/api/system/setup-check", None],
                            ["/api/system/setup-check/apply", {"id": "chat_model"}],
                            ["/api/system/setup-check/reset", None],
                            ["/api/system/setup-check/skip", {"skip": True}],
                            ["/api/system/setup-check/skip", {"skip": False}],
                            ["/api/system/setup-check/apply", {"id": "keep_alive"}],
                            ["/api/system/setup-check", None]]
    assert out["failed"] == "owner only"
