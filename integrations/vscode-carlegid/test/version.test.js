"use strict";

// CarlEgid's version ("G:001.0001") against the one the extension was built for: shown, and an older extension says so.

const test = require("node:test");
const assert = require("node:assert/strict");

const V = require("../lib/version");

test("versions are compared numerically, major then minor", () => {
  assert.deepEqual(V.parse("G:001.0001"), { major: 1, minor: 1 });
  assert.equal(V.parse("1.2"), null);
  assert.equal(V.compare("G:001.0009", "G:001.0010"), -1);                // numbers, not text
  assert.equal(V.compare("G:002.0000", "G:001.9999"), 1);
  assert.equal(V.compare("G:001.0001", "g:1.1"), 0);
  assert.equal(V.compare("G:001.0001", "nonsense"), null);
  assert.ok(V.olderThanEngine("G:001.0002", "G:001.0001"));
  assert.ok(!V.olderThanEngine("G:001.0001", "G:001.0001") && !V.olderThanEngine("G:001.0000", "G:001.0001"));
  assert.ok(!V.olderThanEngine("", "G:001.0001"));                         // unknown: never a warning
});

test("the engine's version, and nothing for an engine without /api/version", async () => {
  const answering = { request: async () => ({ version: "G:001.0002" }) };
  assert.equal(await V.engineVersion(answering), "G:001.0002");
  const older = { request: async () => { const error = new Error("Not Found"); error.status = 404; throw error; } };
  assert.equal(await V.engineVersion(older), "");
  const odd = { request: async () => ({ version: "beta" }) };
  assert.equal(await V.engineVersion(odd), "");
  const down = { request: async () => { const error = new Error("unreachable"); error.status = 0; throw error; } };
  await assert.rejects(V.engineVersion(down));
});

test("the default model is qwen3.5:9b; a model chosen in the panel wins, an old saved 'auto' does not", async () => {
  const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const context = fakeContext();
    await context.workspaceState.update("carlegid.turnOptions", { model: "auto", effort: "deep" });   // before 0.17.0
    const app = new CarlEgidApp(context);
    assert.equal(app.options().model, "qwen3.5:9b");
    assert.equal((await app.setOptions({ planMode: true })).model, "qwen3.5:9b");   // another option: model kept default
    assert.equal((await app.setOptions({ model: "auto" })).model, "auto");          // chosen: CarlEgid chooses
    assert.equal((await app.setOptions({ model: "gemma4:12b" })).model, "gemma4:12b");
  });
});

test("the panel speaks the system's language when VS Code is in English, and a setting wins", () => {
  const { chosenLanguage } = require("../lib/l10n");
  assert.equal(chosenLanguage("auto", "en", { LANG: "it_IT.UTF-8" }), "it");
  assert.equal(chosenLanguage("auto", "de", { LANG: "it_IT.UTF-8" }), "de");
  assert.equal(chosenLanguage("en", "en", { LANG: "it_IT.UTF-8" }), "en");
  assert.equal(chosenLanguage("auto", "en", { LANG: "C.UTF-8" }), "en");
  assert.equal(chosenLanguage(undefined, "en", {}), "en");
});
