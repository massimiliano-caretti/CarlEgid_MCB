"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const R = require("../lib/render");

test("activity line as in the web interface", () => {
  const activity = { phase: "thinking", elapsed_s: 34.2, output_tokens: 1234, context_used: 9800, num_ctx: 16384 };
  assert.equal(R.activityLine(activity), "✻ Thinking… 34s · ↓ 1.2k tokens · 9.8k/16k");
  assert.equal(R.statusText(activity, undefined, 2), "Thinking… 36s · ↓1.2k · 9.8k/16k");
  assert.equal(R.activityLine({ phase: "tool:run_tests", tool: "run_tests", elapsed_s: 125, label: "tests/" }),
    "✻ Running run_tests… 2m 05s — tests/");
  assert.equal(R.activityParts({ phase: "verifying", detail: "tests", progress: { done: 3, total: 7 } }).phase, "Verifying: tests 3/7…");
  assert.equal(R.contextLevel(15800, 16384), "danger");
  assert.equal(R.contextLevel(14000, 16384), "warning");
  assert.equal(R.formatTokens(2500000), "2.5M");
  assert.equal(R.turnFooter({ elapsed_s: 34, output_tokens: 2100, tokens_per_s: 12.3, effort: { requested: "auto", effort: "deep" } }),
    "34s · 2.1k tokens · 12 t/s · Auto: deep");
});

test("translator is applied to the phase and the units", () => {
  const t = (text, params) => R.fill({ "Thinking…": "Sto pensando…", "{count} tokens": "{count} token" }[text] || text, params);
  assert.equal(R.activityLine({ phase: "thinking", elapsed_s: 1, output_tokens: 5 }, t), "✻ Sto pensando… 1s · ↓ 5 token");
});

test("everything from the engine or the model is escaped", () => {
  const evil = "<img src=x onerror=alert(1)>";
  const html = [
    R.renderPlanCard({ id: "p", message_id: "m", text: `# ${evil}\n1. ${evil}`, status: "pending" }),
    R.renderVerificationCard({ status: "issues", tests: { ran: true, passed: 1, failed: 1, after_last_change: true },
      findings: [{ file: `a"${evil}.py`, line: 3, message: evil }] }),
    R.renderDeliveryCard({ files: [{ path: evil, added: 1, removed: 0 }], tests: { status: "passed" }, limits: [{ text: evil }] }),
    R.renderPermission({ request_id: `r"${evil}`, tool: evil, summary: evil, warning: evil }),
    R.markdownLite(`text ${evil}\n\`\`\`html\n${evil}\n\`\`\``),
  ].join("");
  assert.ok(!html.includes("<img"), html);
  assert.ok(html.includes("&lt;img"));
});

test("plan card actions follow the status", () => {
  const pending = R.renderPlanCard({ id: "p1", message_id: "m1", text: "1. read\n2. change", status: "pending" });
  for (const action of ["plan-approve", "plan-edit", "plan-discard"]) assert.ok(pending.includes(`data-action="${action}"`));
  assert.ok(pending.includes('data-message="m1"') && pending.includes('data-attachment="p1"'));
  const discarded = R.renderPlanCard({ id: "p1", message_id: "m1", text: "x", status: "discarded" });
  assert.ok(discarded.includes("plan-restore") && !discarded.includes("plan-approve"));
  assert.ok(R.renderPlanCard({ id: "p1", message_id: "m1", text: "x", status: "approved" }).includes("Run again"));
  assert.deepEqual(R.planSteps("Goal\n1. Read the code\n  - check **tests**\n2) Change it"),
    [{ text: "Read the code", level: 0 }, { text: "check tests", level: 1 }, { text: "Change it", level: 0 }]);
});

test("permission cards offer only explicit decisions; destructive ones only confirm or deny", () => {
  const decisions = (html) => [...html.matchAll(/data-decision="([^"]+)"/g)].map((m) => m[1]);
  const normal = R.renderPermission({ request_id: "r1", tool: "run_shell", summary: "ls", folder: "/p" });
  assert.deepEqual(decisions(normal), ["deny", "allow_always", "allow_folder", "allow_once"]);
  const impact = R.renderPermission({ request_id: "r2", tool: "run_shell", summary: "pip install x",
    impact: { packages: ["x"], grants: ["allow_command", "allow_turn", "allow_hour"] } });
  assert.deepEqual(decisions(impact), ["deny", "allow_always", "allow_turn", "allow_hour", "allow_command"]);
  assert.ok(impact.includes("<code>x</code>"));
  const destructive = R.renderPermission({ request_id: "r3", tool: "run_shell", summary: "rm -rf build",
    destructive: { items: [{ title: "Deletes build/", command: "rm -rf build", lines: ["build/a"] }] } });
  assert.deepEqual(decisions(destructive), ["deny", "confirm_destructive"]);
});

test("verification and delivery cards summarize the evidence", () => {
  const card = R.renderVerificationCard({ status: "ok", level: "standard",
    tests: { ran: true, passed: 12, failed: 0, after_last_change: true, regressions: [] },
    static: { problems: [{ file: "a.py", line: 4, code: "F401", message: "unused import" }] },
    security: { sast: [], secrets: [{ allowed: true }], dependencies: [] }, review: { ran: true, summary: "Looks fine" } });
  assert.ok(card.includes("12 passed") && card.includes("Verified") && card.includes("1 new problems"));
  assert.ok(card.includes('data-action="open-file" data-path="a.py" data-line="4"'));
  assert.ok(card.includes("nothing found") && card.includes("Looks fine"));
  assert.ok(R.renderVerificationCard({ tests: { ran: false } }).includes("Tests not run"));
  const report = R.renderDeliveryCard({ files: [{ path: "hello.py", added: 2, removed: 0, new: true }],
    tests: { status: "not_run" }, undo: { checkpoint: 3 }, try: [{ kind: "run", command: "python hello.py" }] });
  assert.ok(report.includes('data-action="undo-turn" data-checkpoint="3"') && report.includes("+2"));
  assert.ok(report.includes('data-action="open-diff" data-path="hello.py"'));
  assert.equal(R.renderAttachment({ kind: "unknown" }), "");
  assert.ok(R.renderAttachment({ kind: "todos", items: [{ text: "a", status: "completed" }] }).includes("✓"));
  assert.ok(R.renderAttachment({ kind: "suggestions", options: ["Add tests"] }).includes('data-text="Add tests"'));
});

test("rich answers: tables, quotes, rules, links, file paths and code blocks with their bar", () => {
  const html = R.markdownLite([
    "| File | Lines |", "|---|---:|", "| `calc.py` | 12 |", "| x | |", "",
    "> a quote", "", "---", "",
    "See [the docs](https://example.org/a?b=1&c=2) and `src/app/calc.py:42`, not `x = 1` or `1.5`.", "",
    "```python", "print('<b>')", "```",
  ].join("\n"), (text) => ({ Copy: "Copia", "Open in editor": "Apri nell'editor" }[text] || text));
  assert.ok(html.includes("<table><thead><tr><th>File</th><th>Lines</th></tr></thead><tbody>"));
  assert.ok(html.includes("<td>x</td><td></td>"));
  assert.ok(html.includes("<blockquote>a quote</blockquote>") && html.includes("<hr>"));
  assert.ok(html.includes('data-action="open-link" data-href="https://example.org/a?b=1&amp;c=2"'));
  assert.ok(html.includes('data-action="open-file" data-path="src/app/calc.py" data-line="42"'));
  assert.ok(html.includes('data-path="calc.py" data-line="1"'));
  assert.ok(html.includes("<code>x = 1</code>") && html.includes("<code>1.5</code>"));
  assert.ok(html.includes('data-action="copy-code">Copia<') && html.includes('data-language="python">Apri nell&#39;editor<') || html.includes("Apri nell"));
  assert.ok(html.includes("print(&#39;&lt;b&gt;&#39;)") || html.includes("print('&lt;b&gt;')"));
  assert.ok(!/<b>/.test(html));
  assert.ok(!R.markdownLite("[x](javascript:alert(1))").includes("data-action"));
});

test("the context ring: share of the context in use, with the warning levels", () => {
  assert.equal(R.contextFraction(0, 16384), null);
  assert.equal(R.contextFraction(8192, 0), null);
  assert.equal(R.contextFraction(8192, 16384), 0.5);
  assert.equal(R.contextFraction(20000, 16384), 1);
  const parts = R.activityParts({ phase: "thinking", context_used: 15800, num_ctx: 16384 });
  assert.ok(parts.fraction > 0.95 && parts.level === "danger" && parts.context === "15.8k/16k");
});

test("files of the chat are chips that open beside the chat; images show their thumbnail", () => {
  const image = R.renderAttachment({ id: "f1", kind: "image", mime: "image/png", name: "shot.png", path: "/w/PYTHON CODE/shot.png" },
    undefined, { fileUrl: (id) => `http://127.0.0.1:8770/api/files/${id}` });
  assert.ok(image.includes('data-action="open-attachment"') && image.includes('data-path="/w/PYTHON CODE/shot.png"'));
  assert.ok(image.includes('<img class="file-thumb" src="http://127.0.0.1:8770/api/files/f1"'));
  const doc = R.renderAttachment({ id: "f2", kind: "document", mime: "application/pdf", name: "a\"b.pdf", path: "/w/a.pdf" });
  assert.ok(doc.includes('data-action="open-attachment"') && !doc.includes("<img") && doc.includes("a&quot;b.pdf"));
  assert.equal(R.renderAttachment({ kind: "unknown" }), "");
});
