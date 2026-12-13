"""
A page's own Save with optimistic concurrency (interface/js/components/artifact_conflict.js), run in node with a fake
bridge: the save carries the version the page was loaded with; a merged answer loads the frame again; a 409 asks the
user (Keep mine saves again with force, Take theirs reloads and saves nothing, Cancel saves nothing); a save without
any version is sent as before and a 409 then is not turned into a question.
"""

from __future__ import annotations

from tests.interface.test_terminal_panel import needs_node, run_node

SETUP = r"""
const { baseFor, publishFromPage } = await import("__JS__/components/artifact_conflict.js");
const make = (answers) => {
  const bridge = { artifactId: "art1", baseVersion: 4, calls: [], notices: [],
    onNotice(method) { this.notices.push(method); },
    async call(path, options) {
      this.calls.push({ path, body: options && options.body });
      const next = answers.shift();
      if (next instanceof Error) throw next;
      return next;
    } };
  return bridge;
};
const conflict = () => Object.assign(new Error("overlap"), { status: 409 });
const later = () => new Promise((resolve) => setTimeout(resolve, 5));
"""


@needs_node
def test_the_save_carries_its_base_and_a_merge_reloads_the_frame():
    out = run_node(SETUP + r"""
const plain = make([{ version: 5 }]);
const first = await publishFromPage(plain, { files: { "a.md": "x" }, label: "Edited" });
const merged = make([{ version: 7, merged_with: 6 }]);
await publishFromPage(merged, { files: { "a.md": "y" } });
await later();
const own = make([{ version: 9 }]);
await publishFromPage(own, { files: {}, base_version: 2 });
console.log(JSON.stringify({ body: plain.calls[0].body, path: plain.calls[0].path, first, base: plain.baseVersion,
  reloadPlain: plain.notices, reloadMerged: merged.notices, ownBase: own.calls[0].body.base_version,
  remembered: baseFor({ id: "art1", current_version: 3 }), newer: baseFor({ id: "art1", current_version: 12 }),
  none: baseFor({ id: "other" }) }));
""")
    assert out["path"] == "/api/artifacts/art1/runtime/publish"
    assert out["body"] == {"files": {"a.md": "x"}, "label": "Edited", "base_version": 4}
    assert out["first"] == {"version": 5} and out["base"] == 5
    assert out["reloadPlain"] == [] and out["reloadMerged"] == ["reload"]
    assert out["ownBase"] == 2
    assert out["remembered"] == 9 and out["newer"] == 12 and out["none"] is None


@needs_node
def test_a_conflict_asks_keep_mine_take_theirs_or_cancel():
    out = run_node(SETUP + r"""
const keep = make([conflict(), { version: 8 }]);
const kept = await publishFromPage(keep, { files: { "a.md": "mine" } }, async () => "mine");
const take = make([conflict()]);
let tookError = "";
try { await publishFromPage(take, { files: { "a.md": "mine" } }, async () => "theirs"); } catch (error) { tookError = error.message; }
await later();
const cancel = make([conflict()]);
let cancelled = "";
try { await publishFromPage(cancel, { files: {} }, async () => null); } catch (error) { cancelled = error.message; }
const legacy = make([conflict()]);
legacy.baseVersion = null;
let asked = false, legacyError = "";
try { await publishFromPage(legacy, { files: {} }, async () => { asked = true; return "mine"; }); } catch (error) { legacyError = error.message; }
console.log(JSON.stringify({ kept, keepBodies: keep.calls.map((c) => c.body), takeNotices: take.notices,
  takeCalls: take.calls.length, tookError, cancelled, cancelNotices: cancel.notices, asked, legacyError,
  legacyBody: legacy.calls[0].body }));
""")
    assert out["kept"] == {"version": 8}
    assert out["keepBodies"][0] == {"files": {"a.md": "mine"}, "label": "", "base_version": 4}
    assert out["keepBodies"][1] == {"files": {"a.md": "mine"}, "label": "", "base_version": 4, "force": True}
    assert out["takeNotices"] == ["reload"] and out["takeCalls"] == 1 and out["tookError"] == "overlap"
    assert out["cancelled"] == "overlap" and out["cancelNotices"] == []
    assert out["asked"] is False and out["legacyError"] == "overlap" and "base_version" not in out["legacyBody"]
