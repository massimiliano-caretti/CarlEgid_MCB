"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");

test("Keep with a note: the CodeLens asks for the note and sends it with the acceptance", async () => {
  const fake = createFakeVscode();
  fake.vscode.CodeLens = class { constructor(range, command) { this.range = range; this.command = command; } };
  const answers = ["keep, but rename X", undefined];
  fake.vscode.window.showInputBox = async () => answers.shift();
  await withFakeVscode(fake.vscode, async () => {
    const { ReviewController } = require("../src/review");
    const posted = [];
    const app = {
      on() {}, conversationId: "c1", busy: false, t: (text) => text,
      client: {
        has: async () => true,
        request: async (url, options) => { posted.push([url, options && options.body]); return { accepted: 1, noted: true }; },
      },
    };
    const review = new ReviewController(app, { setPendingHunks() {} });
    review.refresh = async () => {};
    const hunk = { id: "h1", status: "pending", old_start: 1, old_lines: 1, new_start: 1, new_lines: 1, removed: ["a\n"], added: ["b\n"] };
    review.data = { checkpoint: { id: 3 }, files: [{ path: "/p/a.py", hunks: [hunk] }] };
    const document = { uri: { fsPath: "/p/a.py" }, lineCount: 10 };

    review.hunkNotes = false;                                     // an older engine: no lens
    assert.ok(!review.provideCodeLenses(document).some((lens) => lens.command.title.includes("note")));
    review.hunkNotes = true;
    const lens = review.provideCodeLenses(document).find((l) => l.command.title.includes("Keep with a note"));
    assert.ok(lens);
    await review.acceptHunk(...lens.command.arguments);
    assert.deepEqual(posted, [["/api/editor/changes/c1/accept",
      { path: "/p/a.py", hunk_ids: ["h1"], checkpoint: 3, note: "keep, but rename X" }]]);
    assert.deepEqual(fake.messages.at(-1), ["info", "CarlEgid reads your note at its next turn"]);
    await review.acceptHunk("/p/a.py", "h1", { note: true });    // the input box cancelled: nothing sent
    assert.equal(posted.length, 1);
    await review.acceptHunk("/p/a.py", "h1");                     // a plain Accept: as before, no note
    assert.deepEqual(posted[1][1], { path: "/p/a.py", hunk_ids: ["h1"], checkpoint: 3 });
    clearTimeout(review.refreshTimer);
  });
});
