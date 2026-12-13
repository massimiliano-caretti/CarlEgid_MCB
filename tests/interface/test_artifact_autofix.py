"""
The one-click Fix of a page's runtime error (interface/js/components/artifact_autofix.js), run in node with a fake
client and fake pages: the button only where the fix applies; a fix that removes the error says so; the same error
asks again with the next attempt and stops at the engine's max_attempts; another error and a refusal go back to the
error bar; while a fix runs the page's errors go to the fix, not to the bar.
"""

from __future__ import annotations

from tests.interface.test_terminal_panel import needs_node, run_node

SETUP = r"""
const { mountAutoFix, sameError } = await import("__JS__/components/artifact_autofix.js");
const make = (answers, pageErrors, kind = "page", role = "editor") => {
  const anchor = new FakeNode("div");
  anchor.after = (node) => { anchor.next = node; };
  const record = { id: "art1", kind, role, is_owner: false };
  const log = { bodies: [], loaded: [], shown: [] };
  const client = { async request(path, options) {
    log.bodies.push({ path, body: options.body });
    const next = answers.shift();
    if (next instanceof Error) throw next;
    return next;
  } };
  const fixer = mountAutoFix({ client, anchor, artifact: () => record, wait: 20,
    latest: async (version) => { log.loaded.push(version); const error = pageErrors.shift();
      if (error) setTimeout(() => fixer.observe(error), 5); },
    onError: (error) => { log.shown.push(fixer.observe(error) ? "swallowed" : error.message); } });
  return { fixer, log, anchor, status: () => anchor.next };
};
const run = async (made, error) => {
  await made.fixer.button(error).click();
  return { ...made.log, status: made.status().textContent, hidden: made.status().hidden, tone: made.status().className };
};
"""


@needs_node
def test_the_button_only_where_the_fix_applies_and_a_fixed_error_says_so():
    out = run_node(SETUP + r"""
const error = { message: "ReferenceError: total is not defined", where: "index.html:12:5" };
const fixed = await run(make([{ ok: true, version: 3, max_attempts: 2, changed: "index.html: line 12 changed" }], [null]), error);
console.log(JSON.stringify({ fixed,
  doc: make([], [], "document").fixer.button(error), viewer: make([], [], "page", "viewer").fixer.button(error),
  same: sameError({ message: "Uncaught TypeError: a is null at line 12" }, { message: "TypeError: a is null at line 40" }),
  other: sameError({ message: "a is null" }, { message: "b is null" }), empty: sameError({ message: "" }, { message: "" }) }));
""")
    fixed = out["fixed"]
    assert fixed["bodies"] == [{"path": "/api/artifacts/art1/fix",
                                "body": {"error": "ReferenceError: total is not defined", "where": "index.html:12:5", "attempt": 1}}]
    assert fixed["loaded"] == [3] and fixed["shown"] == [] and fixed["hidden"] is False
    assert "Fixed in version 3" in fixed["status"] and "line 12 changed" in fixed["status"] and "done" in fixed["tone"]
    assert out["doc"] is None and out["viewer"] is None
    assert out["same"] is True and out["other"] is False and out["empty"] is False


@needs_node
def test_the_same_error_asks_again_up_to_the_limit_and_other_outcomes_go_back_to_the_bar():
    out = run_node(SETUP + r"""
const error = { message: "TypeError: rows is undefined (line 4)" };
const again = { message: "TypeError: rows is undefined (line 9)" };
const ok = (version) => ({ ok: true, version, max_attempts: 2, changed: "" });
const still = await run(make([ok(3), ok(4)], [again, again]), error);
const second = await run(make([ok(3), ok(4)], [again, null]), error);
const other = await run(make([ok(5)], [{ message: "SyntaxError: unexpected token" }]), error);
const refused = await run(make([{ ok: false, attempt: 1, max_attempts: 2, message: "The one-click fix is off in the settings",
  message_key: "The one-click fix is off in the settings" }], []), error);
const failed = await run(make([Object.assign(new Error("Engine unreachable"), { status: 0 })], []), error);
console.log(JSON.stringify({ still, second, other, refused, failed }));
""")
    still = out["still"]
    assert [b["body"]["attempt"] for b in still["bodies"]] == [1, 2] and still["loaded"] == [3, 4]
    assert still["bodies"][1]["body"]["error"] == "TypeError: rows is undefined (line 9)"
    assert "still there after 2 attempts" in still["status"] and still["shown"] == ["TypeError: rows is undefined (line 9)"]
    assert out["second"]["loaded"] == [3, 4] and "Fixed in version 4" in out["second"]["status"] and out["second"]["shown"] == []
    assert "another one" in out["other"]["status"] and out["other"]["shown"] == ["SyntaxError: unexpected token"]
    assert out["refused"]["status"].startswith("Not fixed: The one-click fix is off") and out["refused"]["loaded"] == []
    assert out["refused"]["shown"] == ["TypeError: rows is undefined (line 4)"]
    assert out["failed"]["status"].startswith("Not fixed: Engine unreachable") and "failed" in out["failed"]["tone"]
