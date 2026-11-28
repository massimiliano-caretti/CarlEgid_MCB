"use strict";

/**
 * Per-file diagnostics pushed in the editor context (src/editor_context.js, engine/coding/analysis/edit_lsp.py): the
 * files whose diagnostics changed go out soon with VS Code's errors and warnings and the hash of the saved text the
 * engine computes too; documents with unsaved changes are never pushed.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");

const ENGINE_HASH = "37ee43f2b6eb8a8c2bc708a32626b008c475acc4";   // edit_lsp.text_hash("x = 1\nmissing_a()\n")

function uri(file) {
  return { scheme: "file", fsPath: file, toString: () => `file://${file}` };
}

function setup() {
  const fake = createFakeVscode();
  fake.vscode.DiagnosticSeverity = { Error: 0, Warning: 1, Information: 2, Hint: 3 };
  const saved = uri("/w/a.py");
  const dirty = uri("/w/b.py");
  fake.vscode.workspace.textDocuments = [
    { uri: saved, isDirty: false, getText: () => "﻿x = 1\r\nmissing_a()\r\n" },
    { uri: dirty, isDirty: true, getText: () => "unsaved" },
  ];
  const diag = (line, severity, message, code) => ({ range: { start: { line } }, severity, message, code });
  fake.vscode.languages.getDiagnostics = (target) => (target ? [
    diag(1, 0, "\"missing_a\" is not defined", { value: "reportUndefinedVariable" }),
    diag(0, 1, "unused", "W1"), diag(0, 3, "a hint", undefined),
  ] : []);
  let listener = null;
  fake.vscode.languages.onDidChangeDiagnostics = (handler) => { listener = handler; return { dispose() {} }; };
  return { fake, saved, dirty, fire: (event) => listener(event) };
}

test("Editor context: a saved file's changed diagnostics are pushed soon, with the engine's text hash", async () => {
  const { fake, saved, dirty, fire } = setup();
  await withFakeVscode(fake.vscode, async () => {
    const { collectContext, textHash, watchContext } = require("../src/editor_context");
    assert.equal(textHash("x = 1\nmissing_a()\n"), ENGINE_HASH);
    const sent = [];
    const app = { workspaceFolder: () => "/w", shareContext: async () => { sent.push(collectContext(app)); return true; } };
    const disposables = watchContext(app, { setReachable() {} });
    sent.length = 0;
    fire({ uris: [dirty, saved, { scheme: "untitled", toString: () => "untitled:1" }] });
    await new Promise((done) => setTimeout(done, 400));            // the short debounce, not the 1.5 s one
    for (const item of disposables) item.dispose();
    assert.equal(sent.length, 1);
    const context = sent[0];
    assert.equal(context.pushes_file_diagnostics, true);
    assert.equal(context.file_diagnostics.length, 1);             // the dirty document is not pushed
    const [entry] = context.file_diagnostics;
    assert.equal(entry.file, "/w/a.py");
    assert.equal(entry.hash, ENGINE_HASH);
    assert.deepEqual(entry.diagnostics, [
      { line: 2, severity: "error", message: "\"missing_a\" is not defined", code: "reportUndefinedVariable" },
      { line: 1, severity: "warning", message: "unused", code: "W1" },
    ]);
    assert.deepEqual(collectContext(app).file_diagnostics, []);   // taken once
  });
});

test("Editor context: without a diagnostics change no file diagnostics are sent", async () => {
  const { fake } = setup();
  await withFakeVscode(fake.vscode, async () => {
    const { collectContext } = require("../src/editor_context");
    const context = collectContext({ workspaceFolder: () => "/w" });
    assert.deepEqual(context.file_diagnostics, []);
    assert.equal(context.pushes_file_diagnostics, true);
  });
});
