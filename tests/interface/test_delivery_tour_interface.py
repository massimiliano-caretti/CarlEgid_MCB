"""
GRK-02: the tour of a change in the delivery report card (interface/js/components/delivery_tour.js), in node with the
minimal fake DOM: one closed step per group, a step opens exactly its hunks, tests and diff (built on first opening),
Next walks the steps one at a time, a superseded tour says so, and a report without a tour is as before.
"""

from __future__ import annotations

import json

from tests.interface.test_artifacts_interface import needs_node, run_node

TOUR = {
    "id": "tour-1", "superseded_by": None, "supersedes": [], "truncated": False,
    "repos": [{"root": "/w/p", "name": "p", "git": True, "base": "1111111aaaa", "head": "2222222bbbb"}],
    "groups": [
        {"id": "g1", "kind": "dependency", "file_kind": "code", "folder": "pkg", "anchor": "pkg/core.py",
         "files": ["pkg/core.py", "pkg/api.py"], "links": [{"from": "pkg/api.py", "to": "pkg/core.py", "via": "import", "name": ""}],
         "hunks": [{"file": "pkg/core.py", "old": [1, 2], "new": [1, 2], "added": 1, "removed": 1, "symbol": "compute_total"},
                   {"file": "pkg/api.py", "old": [3, 3], "new": [3, 3], "added": 1, "removed": 1, "symbol": "handler"}],
         "added": 2, "removed": 2, "truncated": False, "more_tests": 0, "checks": [],
         "diff": "--- a/pkg/core.py\n+++ b/pkg/core.py\n@@ -1,2 +1,2 @@\n-old\n+new\n--- a/pkg/api.py\n+++ b/pkg/api.py\n@@ -3,3 +3,3 @@\n-a\n+b",
         "tests": [{"test": "tests/test_core.py", "reason": "named after pkg/core.py", "status": "failed"}]},
        {"id": "g2", "kind": "files", "file_kind": "docs", "folder": "", "anchor": "README.md", "files": ["README.md"],
         "links": [], "hunks": [{"file": "README.md", "old": [1, 1], "new": [1, 3], "added": 2, "removed": 0, "symbol": ""}],
         "added": 2, "removed": 0, "truncated": False, "more_tests": 0, "checks": [], "tests": [],
         "diff": "--- a/README.md\n+++ b/README.md\n@@ -1 +1,3 @@\n # Demo\n+\n+Tax"},
    ],
}


@needs_node
def test_each_step_opens_its_own_hunks_tests_and_diff():
    out = run_node("""
const { renderTour } = await import("__JS__/components/delivery_tour.js");
const { renderDeliveryReport } = await import("__JS__/components/run_view.js");
const tour = %s;
const root = renderTour(tour);
const steps = byClass(root, "tour-group");
const closed = steps.map((s) => s.children.length);
const open = async (n) => { steps[n].open = true; await steps[n].dispatch("toggle"); };
await open(0);
const first = steps[0].textContent;
const firstDiff = byClass(steps[0], "diff-line").map((n) => n.textContent);
await open(1);
const second = steps[1].textContent;
await open(1);
const next = buttonsNamed(root, "Next")[0];
await next.click();
const superseded = renderTour({ ...tour, superseded_by: { id: "tour-2", head: "3333333cccc" } });
const card = renderDeliveryReport({ kind: "delivery_report", files: [{ path: "README.md", added: 2, removed: 0 }], tests: { status: "passed" } });
console.log(JSON.stringify({ closed, first, firstDiff, second, bodies: byClass(steps[1], "tour-body").length,
  summary: steps[0].children[0].textContent, commits: byClass(root, "tour-commits")[0].textContent,
  openAfterNext: steps.map((s) => Boolean(s.open)), counter: byClass(root, "tour-counter")[0].textContent,
  superseded: byClass(superseded, "tour-superseded").map((n) => n.textContent), none: renderTour(null),
  plain: byClass(card, "delivery-tour").length }));
""" % json.dumps(TOUR))
    assert out["closed"] == [1, 1]                                          # closed: only the summary, nothing built
    assert "pkg/core.py and 1 linked file" in out["summary"] and "1 test covers it" in out["summary"]
    assert "1 failing" in out["summary"]
    assert "pkg/core.py:1-2" in out["first"] and "pkg/api.py:3-5" in out["first"] and "README.md" not in out["first"]
    assert "tests/test_core.py" in out["first"] and "fails" in out["first"] and "pkg/api.py imports pkg/core.py" in out["first"]
    assert out["firstDiff"] == ["--- a/pkg/core.py", "+++ b/pkg/core.py", "@@ -1,2 +1,2 @@", "-old", "+new",
                                "--- a/pkg/api.py", "+++ b/pkg/api.py", "@@ -3,3 +3,3 @@", "-a", "+b"]
    assert "README.md:1-3" in out["second"] and "No test covers these files" in out["second"] and "pkg/" not in out["second"]
    assert out["bodies"] == 1                                               # built once, however often it opens
    assert out["commits"] == "base 1111111a → head 2222222b"
    assert out["openAfterNext"] == [False, True]                           # the last step stays the open one
    assert out["counter"].startswith("Step ")
    assert out["superseded"] == ["A newer delivery replaced this tour (head 3333333c)"]
    assert out["none"] is None and out["plain"] == 0
