"use strict";
// The owner, 2026-11-21: the line that marks the end of one day and the start of the next, with the weekday, the
// date and the time (lib/day_divider.js, a byte-identical copy of the browser's interface/js/utils/day_divider.js).
// Between two messages on different local days of a stored chat, and before a message sent live after midnight.

const test = require("node:test");
const assert = require("node:assert/strict");
const Days = require("../lib/day_divider");
const { WEBVIEW_SCRIPTS } = require("../lib/webview_scripts");
const { loadWebview } = require("./support_webview");

const at = (day, hour, minute) => new Date(2026, 10, day, hour, minute).toISOString();   // local times, November

test("the label: weekday, date and time in the UI's language", () => {
  assert.equal(Days.dayLabel(at(21, 6, 11), "it"), "sabato 21 novembre 2026 · 06:11");
  assert.match(Days.dayLabel(at(21, 6, 11), "en"), /^Saturday, November 21, 2026 · 06:11/);
  assert.match(Days.dayLabel(at(21, 6, 11), "not a locale!"), /2026/, "an unknown locale falls back to the system's");
  assert.equal(Days.dayLabel("not a date", "it"), "");
  assert.equal(Days.dayKey(at(21, 0, 1)), "2026-11-21");
});

test("the tracker: a line only where the local day changes", () => {
  const days = new Days.DayTracker();
  assert.equal(days.next(at(20, 23, 50)), null, "the first message of a chat");
  assert.equal(days.next(at(20, 23, 59)), null, "the same day");
  assert.equal(days.next(null), null, "no time: nothing, the previous day stays");
  assert.equal(days.next(at(21, 6, 11)).toISOString(), at(21, 6, 11));
  assert.equal(days.next(at(21, 7, 0)), null);
  days.reset(at(19, 12, 0));
  assert.ok(days.next(at(21, 8, 0)));
});

test("the webview loads the shared module before its chat scripts", () => {
  const names = WEBVIEW_SCRIPTS.map(([folder, name]) => `${folder}/${name}`);
  assert.ok(names.indexOf("lib/day_divider.js") >= 0 && names.indexOf("lib/day_divider.js") < names.indexOf("media/chat_base.js"));
});

const dividers = (chat) => chat.log.children.filter((node) => node.classes.has("day-divider"));

test("a stored chat over two days: one line, before the first message of the new day", () => {
  const chat = loadWebview({ lang: "it" });
  chat.post({ type: "history", conversationId: "c1", messages: [
    { id: "u1", role: "user", content: "ciao", created_at: at(20, 23, 50) },
    { id: "a1", role: "assistant", content: "ciao!", created_at: at(20, 23, 51) },
    { id: "u2", role: "user", content: "buongiorno", created_at: at(21, 6, 11) },
    { id: "a2", role: "assistant", content: "buongiorno!", created_at: at(21, 6, 12) },
  ] });
  const lines = dividers(chat);
  assert.equal(lines.length, 1);
  assert.equal(lines[0].textContent, "sabato 21 novembre 2026 · 06:11");
  assert.equal(lines[0].getAttribute("role"), "separator");
  assert.equal(lines[0].getAttribute("aria-label"), lines[0].textContent);
  const index = chat.log.children.indexOf(lines[0]);
  const next = chat.log.children.slice(index + 1).find((node) => node.classes.has("message"));
  assert.equal(next.dataset.messageId, "u2");
  // Drawn again (another chat opened): its first message opens no line
  chat.post({ type: "history", conversationId: "c2", messages: [{ id: "u9", role: "user", content: "x", created_at: at(22, 9, 0) }] });
  assert.equal(dividers(chat).length, 0);
});

test("an answer written after midnight gets the line above its turn", () => {
  const chat = loadWebview({ lang: "it" });
  chat.post({ type: "history", conversationId: "c1", messages: [
    { id: "u1", role: "user", content: "a long job", created_at: at(20, 23, 58) },
    { id: "a1", role: "assistant", content: "done", created_at: at(21, 0, 3) },
  ] });
  const lines = dividers(chat);
  assert.equal(lines.length, 1);
  assert.match(lines[0].textContent, /^sabato 21 novembre 2026 · 00:03$/);
  const after = chat.log.children[chat.log.children.indexOf(lines[0]) + 1];
  assert.ok(after.classes.has("assistant"));
});

test("live: a message sent on a later day than the last one drawn gets the line", () => {
  const chat = loadWebview({ lang: "it" });
  const yesterday = new Date(Date.now() - 36 * 3600 * 1000).toISOString();
  chat.post({ type: "history", conversationId: "c1", messages: [{ id: "u1", role: "user", content: "x", created_at: yesterday }] });
  assert.equal(dividers(chat).length, 0);
  chat.post({ type: "user", text: "and today" });
  assert.equal(dividers(chat).length, 1);
  assert.equal(dividers(chat)[0].textContent.split(" · ")[0], Days.dayLabel(new Date(), "it").split(" · ")[0]);
  chat.post({ type: "user", text: "again today", interjection: true });
  assert.equal(dividers(chat).length, 1, "the same day: no second line");
});
