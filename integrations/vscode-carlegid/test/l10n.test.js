"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const L = require("../lib/l10n");
const R = require("../lib/render");

const ROOT = path.join(__dirname, "..");
const SOURCES = ["extension.js", ...fs.readdirSync(path.join(ROOT, "src")).map((f) => `src/${f}`), "lib/render.js", "lib/question_cards.js", "lib/delivery_lines.js", "lib/delivery_view.js", "lib/tour_view.js", "lib/tool_step_text.js", ...require("../lib/webview_scripts").CHAT_SCRIPTS.map((name) => `media/${name}`)];
const placeholders = (text) => [...String(text).matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

function literalKeys() {
  const keys = new Set();
  for (const file of SOURCES) {
    const source = fs.readFileSync(path.join(ROOT, file), "utf8");
    // t("..."), and mark("...") in lib/tool_step_text.js (its templates, translated where they are shown)
    const call = file === "lib/tool_step_text.js" ? /\bmark\(\s*"((?:[^"\\]|\\.)*)"/g : /\bt\(\s*"((?:[^"\\]|\\.)*)"/g;
    for (const match of source.matchAll(call)) keys.add(JSON.parse(`"${match[1]}"`));
  }
  // The playful words of the activity line (media/chat_status.js PLAYFUL_WORDS, shown with t(word))
  const words = fs.readFileSync(path.join(ROOT, "media", "chat_status.js"), "utf8").match(/const PLAYFUL_WORDS = \[([^\]]*)\]/);
  for (const word of JSON.parse(`[${words[1]}]`)) keys.add(word);
  return keys;
}

test("every runtime string is translated in every language with the same placeholders", () => {
  const keys = literalKeys();
  for (const value of Object.values(R.PHASE_TEXTS)) keys.add(value);
  for (const value of [...Object.values(R.AGENT_STATE_TEXTS), ...Object.values(R.AGENT_KIND_TEXTS)]) keys.add(value);
  for (const value of Object.values(require("../lib/completion").REASON_TEXTS)) keys.add(value);   // t(variable)
  for (const kind of require("../lib/mentions").KINDS) keys.add(kind.description);
  for (const value of Object.values(require("../lib/delivery_view").CHECKS)) keys.add(value);   // t(CHECKS[state])
  const tourView = require("../lib/tour_view");
  for (const value of [...Object.values(tourView.KINDS), ...Object.values(tourView.STATUS)]) keys.add(value);   // t(KINDS[kind])
  assert.ok(keys.size > 100);
  const english = JSON.parse(fs.readFileSync(path.join(ROOT, "l10n", "it.json"), "utf8"));
  for (const language of L.LANGUAGES) {
    const table = JSON.parse(fs.readFileSync(path.join(ROOT, "l10n", `${language}.json`), "utf8"));
    assert.deepEqual(Object.keys(table).sort(), Object.keys(english).sort(), `${language}: same keys as it`);
    for (const key of keys) {
      assert.ok(key in table, `${language}: missing "${key}"`);
      assert.deepEqual(placeholders(table[key]), placeholders(key), `${language}: placeholders of "${key}"`);
      assert.ok(table[key].trim(), `${language}: empty "${key}"`);
    }
  }
});

test("package.json texts are localized for the 9 languages", () => {
  const manifest = fs.readFileSync(path.join(ROOT, "package.json"), "utf8");
  const used = new Set([...manifest.matchAll(/"%([\w.]+)%"/g)].map((m) => m[1]));
  const files = ["package.nls.json", ...["it", "de", "es", "fr", "pt-br", "ru", "ja", "zh-cn"].map((l) => `package.nls.${l}.json`)];
  for (const file of files) {
    const table = JSON.parse(fs.readFileSync(path.join(ROOT, file), "utf8"));
    assert.deepEqual(Object.keys(table).sort(), [...used].sort(), file);
  }
});

test("language mapping and translator", () => {
  assert.equal(L.engineLanguage("pt-br"), "pt");
  assert.equal(L.engineLanguage("zh-cn"), "zh");
  assert.equal(L.engineLanguage("en-us"), "en");
  assert.equal(L.engineLanguage("ko"), "en");
  const t = L.translator("it");
  const running = t("Running {name}…", { name: "run_tests" });
  assert.ok(running.includes("run_tests") && running !== "Running run_tests…", running);
  assert.equal(t("Stop"), L.tableFor("it").Stop);
  assert.equal(t("Never translated {x}", { x: 1 }), "Never translated 1");
  assert.equal(L.translator("en")("Stop"), "Stop");
});
