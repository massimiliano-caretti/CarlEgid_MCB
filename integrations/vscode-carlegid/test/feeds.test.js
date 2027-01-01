"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const F = require("../lib/feeds");

const CARD = {
  kind: "verification", status: "issues",
  static: { problems: [{ tool: "ruff", file: "app.py", line: 3, code: "F401", message: "unused import", severity: "warning" }] },
  security: { sast: [{ tool: "bandit", rule: "B602", file: "app.py", line: 9, severity: "high", message: "shell=True", blocking: true }],
    secrets: [{ rule: "aws", description: "AWS key", file: "conf.py", line: 2, masked: "AKIA****", allowed: false },
      { rule: "x", file: "ok.py", line: 1, allowed: true }] },
  findings: [{ severity: "medium", message: "division by zero", file: "calc.py", line: 7, source: "reviewer" },
    { severity: "low", message: "no location" }],
  mutation: { surviving: [{ file: "calc.py", line: 8, operator: "AOR", mutation: "+ -> -" }] },
  uncovered: ["calc.py:10-12"],
  tests: { failing: ["tests/test_calc.py::test_div"], regressions: ["tests/test_calc.py::test_add"], pre_existing: [] },
  red_green: [{ test: "tests/test_calc.py::test_new", status: "proven" }], flaky: [],
};

test("diagnostics from a verification card (same rules as the engine feed)", () => {
  const rows = F.diagnosticsFromCard(CARD, "/proj");
  const brief = rows.map((r) => [r.relative, r.line, r.severity, r.source]);
  assert.deepEqual(brief, [
    ["app.py", 3, "warning", "CarlEgid ruff"],
    ["app.py", 9, "error", "CarlEgid security bandit"],
    ["conf.py", 2, "error", "CarlEgid security"],
    ["calc.py", 7, "warning", "CarlEgid review"],
    ["calc.py", 8, "information", "CarlEgid mutation"],
    ["calc.py", 10, "hint", "CarlEgid coverage"],
  ]);
  assert.equal(rows[0].file, "/proj/app.py");
  assert.equal(F.groupByFile(rows).get("/proj/calc.py").length, 3);
  assert.deepEqual([F.severityIndex("error"), F.severityIndex("hint"), F.severityIndex("??")], [0, 3, 2]);
});

test("the latest coding turn decides: a later turn without a card clears, chat turns are skipped", () => {
  const messages = [
    { id: "u1", role: "user", content: "fix it" },
    { id: "a1", role: "assistant", content: "done", attachments: [CARD] },
    { id: "u2", role: "user", content: "explain" },
    { id: "a2", role: "assistant", content: "it does...", attachments: [{ kind: "suggestions" }] },
  ];
  assert.equal(F.latestVerification(messages).messageId, "a1");
  messages.push({ id: "u3", role: "user", content: "change more" },
    { id: "a3", role: "assistant", content: "", attachments: [{ kind: "delivery_report", files: [] }] });
  assert.deepEqual(F.latestVerification(messages), { card: null, messageId: null });
});

test("test ids and the Testing tree", () => {
  assert.deepEqual(F.splitTestId("tests/test_a.py::TestX::test_y[1]"), { file: "tests/test_a.py", names: ["TestX", "test_y[1]"] });
  assert.deepEqual(F.splitTestId("src/a.test.ts > suite > works"), { file: "src/a.test.ts", names: ["suite", "works"] });
  assert.deepEqual(F.splitTestId("TestFoo"), { file: null, names: ["TestFoo"] });
  const evidence = F.evidenceFromCard(CARD, "/proj");
  const tree = F.testTree(evidence);
  assert.equal(tree[0].label, "tests/test_calc.py");
  assert.equal(tree[0].path, "/proj/tests/test_calc.py");
  const byId = Object.fromEntries(tree[0].children.map((c) => [c.testId, c]));
  assert.equal(byId["tests/test_calc.py::test_div"].status, "failed");
  assert.deepEqual(byId["tests/test_calc.py::test_add"].flags, ["regression"]);
  assert.deepEqual(byId["tests/test_calc.py::test_new"].flags, ["proven"]);
  const other = F.testTree({ tests: [{ id: "TestGo", names: ["TestGo"], status: "passed" }] }, "Other tests");
  assert.equal(other[0].label, "Other tests");
});
