// Node tests of page_content.js: the request body sent to /api/browser/ask, the readable-text extraction
// (run against a fake document) and the reading of the tab only through activeTab + scripting.
// Run: node --test integrations/browser-carlegid/test

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const page = require(path.join(__dirname, "..", "page_content.js"));

const SETTINGS = { language: "auto" };

test("without page text the body is exactly the one of before", () => {
  const body = page.buildAskBody({ action: "page_question", question: "Who wrote it?", page_title: "A post",
    page_url: "https://blog.example/p" }, SETTINGS, "it", "c1");
  assert.deepEqual(body, {
    action: "page_question", text: "", question: "Who wrote it?", page_title: "A post", page_url: "https://blog.example/p",
    link_url: "", image_url: "", language: null, fallback_language: "it", conversation_id: null,
  });
  assert.equal("page_text" in body, false);
  assert.equal("page_image_data" in body, false);
});

test("page text, kind and capture go in the body, capped", () => {
  const long = "x".repeat(page.MAX_PAGE_CHARS + 50);
  const body = page.buildAskBody({ action: "summarize_page", page_url: "https://a.example", page_text: long,
    page_text_kind: "weird", page_image_data: "data:image/jpeg;base64,AAAA" }, { language: "fr" }, "en", null);
  assert.equal(body.page_text.length, page.MAX_PAGE_CHARS);
  assert.equal(body.page_text_kind, "page");
  assert.equal(body.page_image_data, "data:image/jpeg;base64,AAAA");
  assert.equal(body.language, "fr");
  const selection = page.buildAskBody({ action: "page_question", question: "q", page_text: "chosen", page_text_kind: "selection" },
    SETTINGS, "en", null);
  assert.equal(selection.page_text_kind, "selection");
});

test("a capture without page text is never sent", () => {
  const body = page.buildAskBody({ action: "page_question", question: "q", page_image_data: "data:image/png;base64,AA" },
    SETTINGS, "en", null);
  assert.equal("page_image_data" in body, false);
});

test("follow-ups keep the chat id", () => {
  const body = page.buildAskBody({ action: "followup", question: "And why?" }, SETTINGS, "en", "chat-9");
  assert.equal(body.conversation_id, "chat-9");
});

function withFakePage(selection, nodes, run) {
  const saved = { window: globalThis.window, document: globalThis.document };
  globalThis.window = { getSelection: () => selection };
  globalThis.document = { body: nodes.body, querySelector: () => nodes.main || null };
  try { return run(); } finally {
    globalThis.window = saved.window;
    globalThis.document = saved.document;
  }
}

test("the selection wins over the page", () => {
  const result = withFakePage("  the chosen   words ", { body: { innerText: "whole page" } },
    () => page.readablePageText(1000));
  assert.deepEqual(result, { kind: "selection", text: "the chosen words", truncated: false });
});

test("readable text of the main part, tidied and capped", () => {
  const article = { innerText: "Title\n\n\n\n  First   paragraph \t\n" + "word ".repeat(100) };
  const result = withFakePage("", { body: { innerText: "menu\nTitle\nFirst paragraph" }, main: article },
    () => page.readablePageText(60));
  assert.equal(result.kind, "page");
  assert.equal(result.truncated, true);
  assert.equal(result.text.length, 60);
  assert.ok(result.text.startsWith("Title\n\nFirst paragraph\nword"));
});

test("an almost empty main part falls back to the whole page", () => {
  const result = withFakePage("", { body: { innerText: "Body text " + "b".repeat(300) }, main: { innerText: "tiny" } },
    () => page.readablePageText(10000));
  assert.ok(result.text.startsWith("Body text"));
});

test("the tab is read with scripting on the given tab only, and a protected page gives nothing", async () => {
  const calls = [];
  const api = {
    scripting: { executeScript: async (details) => { calls.push(details); return [{ result: { kind: "page", text: "Hello" } }]; } },
    tabs: { captureVisibleTab: async (windowId, options) => { calls.push({ windowId, options }); return "data:image/jpeg;base64,BB"; } },
  };
  const content = await page.readPageContent(api, { id: 7, windowId: 3 }, { screenshot: false });
  assert.deepEqual(content, { page_text: "Hello", page_text_kind: "page" });
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0].target, { tabId: 7 });
  assert.equal(calls[0].func, page.readablePageText);
  assert.deepEqual(calls[0].args, [page.MAX_PAGE_CHARS]);

  const withCapture = await page.readPageContent(api, { id: 7, windowId: 3 }, { screenshot: true });
  assert.equal(withCapture.page_image_data, "data:image/jpeg;base64,BB");
  assert.equal(calls[2].windowId, 3);

  const refused = { scripting: { executeScript: async () => { throw new Error("Cannot access a chrome:// URL"); } }, tabs: {} };
  assert.deepEqual(await page.readPageContent(refused, { id: 1, windowId: 1 }, { screenshot: true }), {});
  assert.deepEqual(await page.readPageContent({ tabs: {} }, { id: 1 }, {}), {});        // no scripting permission
});
