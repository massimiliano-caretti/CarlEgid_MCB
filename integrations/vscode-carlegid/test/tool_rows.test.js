"use strict";

/** Tool calls as compact rows of the chat (lib/tool_rows.js): titles, diffs of the edits, results, stored chats. */

const test = require("node:test");
const assert = require("node:assert/strict");
const T = require("../lib/tool_rows");

test("each tool gets a verb and its main argument, paths relative to the workspace", () => {
  assert.deepEqual(T.title("read_file", { path: "/work/app/calc.py" }, "/work/app"), { verb: "Read", detail: "calc.py" });
  assert.deepEqual(T.title("run_shell", { command: "npm test\nnpm run lint" }), { verb: "Bash", detail: "npm test" });
  assert.deepEqual(T.title("edit_file", { path: "src/x.js", old_text: "a", new_text: "b" }), { verb: "Update", detail: "src/x.js" });
  assert.equal(T.title("update_todos", { items: [1, 2] }).detail, "");
  const unknown = T.title("my_custom_tool", { target: "thing" });
  assert.equal(unknown.verb, "My custom tool");
  assert.equal(unknown.detail, "thing");
  assert.ok(T.title("run_shell", { command: "x".repeat(400) }).detail.length <= 120);
});

test("edits show what they replace; writes show the new lines; long diffs are cut", () => {
  const lines = T.diffLines("edit_file", { old_text: "return a + b\n", new_text: "if not b:\n    return 0\nreturn a + b\n" });
  assert.deepEqual(lines, [["-", "return a + b"], ["+", "if not b:"], ["+", "    return 0"], ["+", "return a + b"]]);
  assert.deepEqual(T.diffSummary(lines), { added: 3, removed: 1 });
  const multi = T.diffLines("multi_edit", { edits: [{ old_text: "a", new_text: "b" }, { old_text: "c", new_text: "d" }] });
  assert.deepEqual(multi, [["-", "a"], ["+", "b"], ["@", "…"], ["-", "c"], ["+", "d"]]);
  assert.equal(T.diffLines("write_file", { content: "x\ny\n" }).length, 2);
  assert.deepEqual(T.diffLines("read_file", { path: "a" }), []);
  const long = T.diffLines("write_file", { content: Array.from({ length: 200 }, (_, i) => `line ${i}`).join("\n") });
  assert.equal(long.length, 61);
  assert.equal(long[60][0], "@");
});

test("results: one line under the row, the output folded and capped", () => {
  assert.equal(T.result("read_file", "a\nb\nc", true).summary, "3 lines");
  const failed = T.result("run_tests", "\nFAILED test_x - AssertionError\nmore", false);
  assert.equal(failed.summary, "FAILED test_x - AssertionError");
  const big = T.result("run_shell", Array.from({ length: 100 }, (_, i) => `out ${i}`).join("\n"), true);
  assert.equal(big.output.split("\n").length, T.MAX_OUTPUT_LINES);
  assert.equal(big.more, 100 - T.MAX_OUTPUT_LINES);
});

test("a stored chat pairs every tool call with its result", () => {
  const messages = [
    { id: "u1", role: "user", content: "fix it" },
    { id: "a1", role: "assistant", content: "", tool_calls: [
      { id: "c1", name: "read_file", arguments: { path: "calc.py" } },
      { id: "c2", function: { name: "run_tests", arguments: "{\"target\": \"tests\"}" } },
      { id: "c3", name: "run_shell", arguments: { command: "ls" } },
    ] },
    { id: "t1", role: "tool", tool_call_id: "c1", tool_name: "read_file", tool_ok: true, content: "def add(): ..." },
    { id: "t2", role: "tool", tool_call_id: "c2", tool_name: "run_tests", tool_ok: false, content: "1 failed" },
    { id: "a2", role: "assistant", content: "Done." },
  ];
  const [entry] = T.rowsFromMessages(messages);
  assert.equal(entry.messageId, "a1");
  assert.deepEqual(entry.rows.map((row) => [row.name, row.ok]), [["read_file", true], ["run_tests", false], ["run_shell", null]]);
  assert.deepEqual(entry.rows[1].args, { target: "tests" });
  assert.equal(entry.rows[0].output, "def add(): ...");
  assert.deepEqual(T.rowsFromMessages([]), []);
});

test("the text before an applied edit is rebuilt for its diff tab (null when it cannot be)", () => {
  const live = require("../lib/live_edits");
  const after = "def f():\r\n    if not x:\r\n        return 0\r\n    return 1\r\n";
  const before = live.previousText("edit_file", { old_text: "    return 1\n", new_text: "    if not x:\n        return 0\n    return 1\n" }, after);
  assert.equal(before, "def f():\r\n    return 1\r\n");                       // line endings kept
  const multi = live.previousText("multi_edit", { edits: [{ old_text: "a = 1", new_text: "a = 2" }, { old_text: "a = 2", new_text: "a = 3" }] }, "a = 3\n");
  assert.equal(multi, "a = 1\n");                                             // undone in reverse order
  assert.equal(live.previousText("write_file", { content: "x" }, "x"), null);
  assert.equal(live.previousText("edit_file", { old_text: "y", new_text: "z" }, "nothing here"), null);
  assert.equal(live.previousText("edit_file", { old_text: "y", new_text: "z" }, null), null);
  assert.equal(live.proposedText("edit_file", { old_text: "return 1", new_text: "return 2" }, "return 1\n"), "return 2\n");
});

test("the IN box shows the input of a call: the command, the code, the query, else its arguments", () => {
  assert.equal(T.inputText("run_shell", { command: "npm test", timeout: 30 }), "npm test");
  assert.equal(T.inputText("run_python", { filename: "a.py", code: "print(1)" }), "print(1)");
  assert.equal(T.inputText("web_search", { query: "ollama gpu" }), "ollama gpu");
  assert.equal(T.inputText("custom", { a: 1 }), "{\n  \"a\": 1\n}");
  assert.equal(T.inputText("custom", {}), "");
  assert.equal(T.inputText("custom", null), "");
});
