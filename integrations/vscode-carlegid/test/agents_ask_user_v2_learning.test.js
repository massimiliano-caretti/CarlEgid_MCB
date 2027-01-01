"use strict";

// ask_user v2 (questions with header, recommended option, descriptions, previews, "Other...", multiple choice) and
// the learning cards of the chat panel: "Learned: ..." with Undo (memory_learned) and "Make this a rule?" (proposal).

const test = require("node:test");
const assert = require("node:assert/strict");
const R = require("../lib/render");

const single = {
  kind: "choices", options: ["Grid", "List"],
  questions: [{ question: "Which layout?", header: "Layout", recommended: 0, multi: false, options: [
    { label: "Grid", description: "Cards in columns", preview: "<div class=grid>" },
    { label: "List", description: "", preview: "" }] }],
};

test("without questions the legacy chips are unchanged", () => {
  const html = R.renderAttachment({ kind: "choices", options: ["Grid", "List"] });
  assert.ok(html.includes('data-action="suggestion"') && html.includes('data-text="Grid"'));
  assert.ok(!html.includes("choice-card") && !html.includes("choice-other"));
});

test("one single-choice question: options send at once, the recommended one is marked, Other has its own Send", () => {
  const html = R.renderAttachment(single, (text) => (text === "Recommended" ? "Consigliata" : text));
  assert.ok(html.includes("choice-card instant"));
  assert.ok(html.includes('data-action="choice-pick" data-text="Grid"') && html.includes('data-text="List"'));
  assert.equal((html.match(/choice-badge/g) || []).length, 1);
  assert.ok(html.includes("Consigliata"));
  assert.ok(html.indexOf("choice-badge") < html.indexOf('data-text="List"'), "the badge is on the recommended option");
  assert.ok(html.includes("Cards in columns") && html.includes("choice-header") && html.includes("Layout"));
  assert.ok(html.includes("&lt;div class=grid&gt;") && !html.includes("<div class=grid>"));
  assert.ok(html.includes("choice-other-input") && html.includes('data-action="choice-other-send"'));
  assert.ok(!html.includes('data-action="choices-send"'));
});

test("several questions or multiple choice: a form with toggles and one Send answers button, disabled at first", () => {
  const html = R.renderAttachment({ kind: "choices", options: [], questions: [
    { question: "Which layout?", options: ["Grid", "List"], recommended: 1 },
    { question: "Which extras?", multi: true, options: [{ label: "Dark mode" }, { label: "Search" }] }] });
  assert.ok(html.includes("choice-card form"));
  assert.ok(!html.includes('data-action="choice-pick"'));
  assert.equal((html.match(/data-action="choice-toggle"/g) || []).length, 4);
  assert.ok(html.includes('data-label="Search" data-multi="1"') && html.includes('data-label="Grid" data-multi="0"'));
  assert.ok(/data-action="choices-send" disabled/.test(html));
  assert.equal((html.match(/choice-other-input/g) || []).length, 2);
  assert.ok(!html.includes('data-action="choice-other-send"'));
});

test("questions are normalised: at most 4, at most 5 options, an out-of-range recommendation dropped, text escaped", () => {
  const many = Array.from({ length: 6 }, (_, i) => ({ question: `Q${i}`, options: ["a", "b", "c", "d", "e", "f"], recommended: 9 }));
  const questions = R.choiceQuestions({ questions: many });
  assert.equal(questions.length, 4);
  assert.equal(questions[0].options.length, 5);
  assert.equal(questions[0].recommended, null);
  const html = R.renderAttachment({ kind: "choices", questions: [{ question: "<b>x</b>?", options: ['"q"'] }] });
  assert.ok(html.includes("&lt;b&gt;x&lt;/b&gt;?") && html.includes("&quot;q&quot;"));
});

test("the answers of a form: one line per question, sent only when every question is answered", () => {
  const answers = [{ question: "Which layout?", answers: ["Grid"] }, { question: "Which extras?", answers: ["Dark mode", "a sidebar"] }];
  assert.equal(R.choiceAnswerText(answers), "Which layout? → Grid\nWhich extras? → Dark mode, a sidebar");
  assert.equal(R.choicesReady(answers), true);
  assert.equal(R.choicesReady([{ question: "Q", answers: [] }, ...answers]), false);
  assert.equal(R.choicesReady([{ question: "Q", answers: ["  "] }]), false);
  assert.equal(R.choicesReady([]), false);
});

test("memory_learned: Learned with an Undo button carrying the memory", () => {
  const html = R.renderLearnedNotice({ memory_id: "m1", rule: "Write <tests>", created: true }, (text, params) => R.fill(`Imparato: {rule}`, params));
  assert.ok(html.includes("Imparato: Write &lt;tests&gt;"));
  assert.ok(html.includes('data-action="memory-undo"') && html.includes('data-memory="m1"'));
  assert.equal(R.renderLearnedNotice({ rule: "no id" }), "");
});

test("proposal card: Save / Dismiss while pending, then its state", () => {
  const card = { kind: "proposal", proposal_id: "p1", proposal_kind: "rule", text: "Always run the tests", why: "asked twice" };
  const pending = R.renderAttachment(card);
  assert.ok(pending.includes("Make this a rule?") && pending.includes("Always run the tests") && pending.includes("asked twice"));
  assert.ok(pending.includes('data-decision="confirm"') && pending.includes('data-decision="dismiss"') && pending.includes('data-proposal="p1"'));
  const saved = R.renderAttachment({ ...card, status: "confirmed" });
  assert.ok(saved.includes("Rule saved") && !saved.includes("data-decision"));
  assert.ok(R.renderAttachment({ ...card, status: "missing" }).includes("no longer available"));
  assert.ok(R.renderAttachment({ ...card, proposal_kind: "skill", code: "print(1)" }).includes("Save as a skill"));
  assert.equal(R.renderAttachment({ kind: "proposal" }), "");
});

// ---------------------------------------------------------------------------
// The extension's side (lib/learning_actions.js) with a fake engine client
// ---------------------------------------------------------------------------

const { learningMessage } = require("../lib/learning_actions");

function fakeClient(answers = {}) {
  const calls = [];
  return { calls, async request(path, options = {}) {
    calls.push([options.method || "GET", path, options.body]);
    const answer = answers[`${options.method || "GET"} ${path}`];
    if (answer instanceof Error) throw answer;
    return answer === undefined ? null : answer;
  } };
}

test("Undo of a new rule deletes it; of a merged rule restores its previous text", async () => {
  const posted = [];
  const client = fakeClient();
  await learningMessage(client, (m) => posted.push(m), (x) => x, { type: "memoryUndo", memory_id: "m1", created: true });
  await learningMessage(client, (m) => posted.push(m), (x) => x, { type: "memoryUndo", memory_id: "m2", created: false,
    previous: { description: "old", content: "old text" } });
  assert.deepEqual(client.calls[0], ["DELETE", "/api/memory/m1", undefined]);
  assert.deepEqual(client.calls[1], ["PATCH", "/api/memory/m2", { description: "old", content: "old text", type: "feedback" }]);
  assert.deepEqual(posted, [{ type: "memoryUndone", memory_id: "m1", ok: true }, { type: "memoryUndone", memory_id: "m2", ok: true }]);
});

test("proposal Save posts confirm then sends the state; a missing proposal is null; other messages are ignored", async () => {
  const posted = [];
  const gone = Object.assign(new Error("not found"), { status: 404 });
  const client = fakeClient({ "GET /api/proposals/p1": { id: "p1", status: "confirmed" }, "GET /api/proposals/p2": gone });
  await learningMessage(client, (m) => posted.push(m), (x) => x, { type: "proposal", action: "confirm", id: "p1" });
  await learningMessage(client, (m) => posted.push(m), (x) => x, { type: "proposal", action: "state", id: "p2" });
  assert.deepEqual(client.calls.slice(0, 2), [["POST", "/api/proposals/p1/confirm", {}], ["GET", "/api/proposals/p1", undefined]]);
  assert.deepEqual(posted, [{ type: "proposalState", id: "p1", proposal: { id: "p1", status: "confirmed" } },
    { type: "proposalState", id: "p2", proposal: null }]);
  assert.equal(learningMessage(client, () => {}, (x) => x, { type: "somethingElse" }), undefined);
  await learningMessage(client, () => {}, (x) => x, { type: "proposal", action: "delete", id: "p1" });
  assert.equal(client.calls.length, 3, "an unknown action calls nothing");
});
