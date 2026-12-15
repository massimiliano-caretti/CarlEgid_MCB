"use strict";

// GRK-02: the tour of a change in the VS Code delivery card (lib/tour_view.js through lib/render.js): one closed step
// per group whose body holds exactly its hunks (each opening the file at its line), its tests and its own diff; a
// superseded tour says so; no tour, the card as before.

const test = require("node:test");
const assert = require("node:assert/strict");
const { tourHtml } = require("../lib/tour_view");
const R = require("../lib/render");
const L = require("../lib/l10n");

const TOUR = {
  id: "tour-1", superseded_by: null, truncated: false,
  repos: [{ root: "/w/p", name: "p", git: true, base: "1111111aaaa", head: "2222222bbbb" }],
  groups: [
    { id: "g1", kind: "dependency", file_kind: "code", folder: "pkg", anchor: "pkg/core.py", files: ["pkg/core.py", "pkg/api.py"],
      hunks: [{ file: "pkg/core.py", new: [1, 2], added: 1, removed: 1, symbol: "compute_total" },
        { file: "pkg/api.py", new: [3, 3], added: 1, removed: 1, symbol: "handler" }],
      added: 2, removed: 2, more_tests: 0, checks: [],
      diff: "--- a/pkg/core.py\n+++ b/pkg/core.py\n@@ -1,2 +1,2 @@\n-old\n+new<b>",
      tests: [{ test: "tests/test_core.py", reason: "named after pkg/core.py", status: "failed" }] },
    { id: "g2", kind: "files", file_kind: "docs", folder: "", anchor: "README.md", files: ["README.md"],
      hunks: [{ file: "README.md", new: [1, 3], added: 2, removed: 0, symbol: "" }], added: 2, removed: 0,
      more_tests: 0, checks: [], tests: [], diff: "--- a/README.md\n+++ b/README.md\n@@ -1 +1,3 @@\n+Tax" },
  ],
};

const steps = (html) => html.split('<details class="tour-group"').slice(1);

test("every step holds its own hunks, tests and diff", () => {
  const html = tourHtml(TOUR);
  const [first, second] = steps(html);
  assert.match(html, /base 1111111a → head 2222222b/);
  assert.match(first, /pkg\/core\.py and 1 linked file/);
  assert.match(first, /data-action="open-file" data-path="pkg\/api\.py" data-line="3">pkg\/api\.py:3-5</);
  assert.match(first, /✗ <code>tests\/test_core\.py<\/code> fails/);
  assert.ok(first.includes("+new&lt;b&gt;") && !first.includes("README"));
  assert.match(second, /Documentation in \./);
  assert.ok(second.includes("No test covers these files") && second.includes("+Tax") && !second.includes("pkg/"));
});

test("a superseded tour says so, translated; no tour leaves the card as before", () => {
  const it = L.translator("it");
  const html = tourHtml({ ...TOUR, superseded_by: { id: "tour-2", head: "3333333cccc" } }, it);
  assert.match(html, /class="delivery-tour superseded"/);
  assert.ok(html.includes("Una consegna più recente ha sostituito questo tour (head 3333333c)"));
  assert.equal(tourHtml(null), "");
  const plain = R.renderDeliveryCard({ files: [], tests: {} });
  assert.ok(!plain.includes("delivery-tour"));
  assert.ok(R.renderDeliveryCard({ files: [], tests: {}, tour: TOUR }).includes('data-tour-id="tour-1"'));
});
