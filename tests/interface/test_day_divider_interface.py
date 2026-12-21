"""
The line between two days of the web chat (the owner, 2026-11-21: "the line that marks the end of one day and the start
of the next, with the date, the weekday and the time"): interface/js/components/chat_view.js draws it with the shared
interface/js/utils/day_divider.js (the VS Code panel uses a byte-identical copy, tests/clients/test_shared_day_divider.py)
  - a stored chat: one line before the first message of every new local day, never before the first message;
  - a long chat drawn in parts: the day that changes exactly where the older turns start is not missed nor doubled;
  - live: a message sent on a later day than the last one shown gets the line; the redraw of the finished turn keeps one.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

SETUP = """
FakeNode.prototype.insertBefore = function (node, ref) {
  // a fragment brings its children, in their order
  const nodes = node.tagName === "#FRAGMENT" ? [...node.children] : [node];
  for (const item of nodes) {
    const child = this._adopt(item);
    const index = ref ? this.children.indexOf(ref) : -1;
    if (index < 0) this.children.push(child); else this.children.splice(index, 0, child);
  }
  return node;
};
document.createDocumentFragment = () => new FakeNode("#fragment");
Object.defineProperty(FakeNode.prototype, "previousSibling", { get() {
  const siblings = this.parentNode ? this.parentNode.children : []; return siblings[siblings.indexOf(this) - 1] || null; } });
Object.defineProperty(FakeNode.prototype, "nextSibling", { get() {
  const siblings = this.parentNode ? this.parentNode.children : []; return siblings[siblings.indexOf(this) + 1] || null; } });
Object.defineProperty(FakeNode.prototype, "previousElementSibling", { get() { return this.previousSibling; } });
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
mount("chat-scroll"); mount("chat-column"); mount("home-starters");
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ currentConversationId: "c1", projects: [], profiles: [], preferences: {} });
const { ChatView } = await import("__JS__/components/chat_view.js");
const { currentLocale } = await import("__JS__/i18n/index.js");
const Days = globalThis.CarlEgidDayDivider;
const noop = () => {};
const view = new ChatView({ client: { withToken: (u) => u, variants: async () => null }, onOpenCanvas: noop,
  onOpenPreview: noop, onImageClick: noop, onRegenerate: noop, onSpeak: noop }, { onSuggestion: noop, onEditMessage: noop });
const column = document.getElementById("chat-column");
const lines = () => column.children.filter((n) => n.classList.contains("day-divider"));
const at = (day, hour, minute) => new Date(2026, 10, day, hour, minute).toISOString();
const label = (iso) => Days.dayLabel(iso, currentLocale());
"""


@needs_node
def test_javascript_syntax():
    for name in ("utils/day_divider.js", "components/chat_view.js"):
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr


@needs_node
def test_a_stored_chat_gets_one_line_per_new_day():
    out = run_node(SETUP + """
view.renderMessages([
  { id: "u1", role: "user", content: "hello", created_at: at(20, 23, 50) },
  { id: "a1", role: "assistant", content: "hi", created_at: at(20, 23, 51) },
  { id: "u2", role: "user", content: "morning", created_at: at(21, 6, 11) },
  { id: "a2", role: "assistant", content: "good morning", created_at: at(21, 6, 12) },
  { id: "u3", role: "user", content: "a long job", created_at: at(21, 23, 59) },
  { id: "a3", role: "assistant", content: "done", created_at: at(22, 0, 4) },
]);
const found = lines();
const after = found.map((line) => column.children[column.children.indexOf(line) + 1]);
console.log(JSON.stringify({
  texts: found.map((line) => line.textContent), expected: [label(at(21, 6, 11)), label(at(22, 0, 4))],
  roles: found.map((line) => [line.getAttribute("role"), line.getAttribute("aria-label") === line.textContent]),
  firstIsUser: after[0].classList.contains("turn-user"), secondIsAnswer: after[1].classList.contains("turn-assistant"),
  italian: Days.dayLabel(at(21, 6, 11), "it-IT"),
}));
""")
    assert out["texts"] == out["expected"]
    assert out["roles"] == [["separator", True], ["separator", True]]
    assert out["firstIsUser"] and out["secondIsAnswer"]          # the answer past midnight: the line above its turn
    assert out["italian"] == "sabato 21 novembre 2026 · 06:11"


@needs_node
def test_a_long_chat_drawn_in_parts_keeps_the_line_where_the_parts_meet():
    out = run_node(SETUP + """
const { EAGER_MESSAGES } = await import("__JS__/components/chat_view.js");
const messages = [];
const cut = 100 - EAGER_MESSAGES;                  // where the latest turns start (an even index: a user message)
for (let i = 0; i < 100; i++) {
  messages.push({ id: `m${i}`, role: i % 2 ? "assistant" : "user", content: `m${i}`, created_at: i < cut ? at(20, 10, 0) : at(21, 9, i % 60) });
}
view.renderMessages(messages);
const early = lines().length;
await view.drawn;
await tick(); await tick();
const found = lines();
const next = column.children[column.children.indexOf(found[0]) + 1];
console.log(JSON.stringify({ early, count: found.length, text: found[0].textContent, expected: label(at(21, 9, cut % 60)),
  nextIsUser: next.classList.contains("turn-user"), firstLatest: next.getAttribute("data-message-id") === `m${cut}` }));
""")
    assert out["early"] == 1                    # the latest turns are drawn first: the line is already there
    assert out["count"] == 1 and out["text"] == out["expected"] and out["nextIsUser"] and out["firstLatest"]


@needs_node
def test_live_a_message_on_a_new_day_gets_the_line_and_the_redraw_keeps_one():
    out = run_node(SETUP + """
const yesterday = new Date(Date.now() - 36 * 3600 * 1000).toISOString();
view.renderMessages([{ id: "u1", role: "user", content: "x", created_at: yesterday },
  { id: "a1", role: "assistant", content: "y", created_at: yesterday }]);
const before = lines().length;
const user = view.appendUserTurn({ content: "and today" });
view.appendAssistantTurn();
const live = lines().length;
const now = new Date().toISOString();
view.renderMessages([{ id: "u2", role: "user", content: "and today", created_at: now },
  { id: "a2", role: "assistant", content: "ok", created_at: now }], { replaceFrom: user.root });
const redrawn = lines().length;
view.appendUserTurn({ content: "again today" });
const sameDay = lines().length;
view.showWelcome();
view.appendUserTurn({ content: "a new chat" });
console.log(JSON.stringify({ before, live, redrawn, sameDay, fresh: lines().length }));
""")
    assert out == {"before": 0, "live": 1, "redrawn": 1, "sameDay": 1, "fresh": 0}
