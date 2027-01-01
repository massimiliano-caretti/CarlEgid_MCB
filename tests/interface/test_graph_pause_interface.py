"""
A script graph's pause in the web interface (PC-6.2): interface/js/components/graph_pause_watch.js, graph_pause_card.js
and graph_pause_schema.js, in node with the fake DOM and engine client of test_artifacts_interface.py.

  - nothing of it loads at start-up: the app shell (itself loaded on demand) starts the watcher, the card, its style
    and its strings load only when a pause waits; neither file touches the chat bar;
  - show: the card names the graph, the step, the chat (which it opens), the question, the expiry, the state (long
    values clipped, shown whole on request), and a form for the editable keys only; a second pause comes folded;
  - approve with edits: a wrong value is marked and nothing is sent; the right ones go through the permission
    endpoint as allow_once with {"edits"} holding only the changed keys; reject asks a reason first and sends deny;
  - withdraw: a pause the engine no longer lists leaves the dock; one already gone when answered leaves with a note;
  - the form's checks give the same verdict as the SDK's own (carlegid_sdk/graph_state.py) on the same values.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Literal, Optional, TypedDict

from tests.interface.test_artifacts_interface import needs_node, run_node
from tests.interface.test_research_plan_card import module_graph

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "interface" / "js"
FILES = ("graph_pause_watch.js", "graph_pause_card.js", "graph_pause_schema.js")

PAUSE = """{ request_id: "r1", conversation_id: "c1", chat_title: "Release notes", graph: "review", node: "draft_plan",
  when: "before", question: "Approve the plan?", expires_in_s: 570,
  state: { topic: "0757", plan: "x".repeat(400), tries: 1, mode: "fast", meta: { a: 1 } },
  editable: ["plan", "tries", "mode", "meta"],
  types: { plan: { type: "string" }, tries: { type: "integer" }, mode: { enum: ["fast", "deep"] },
           meta: { type: "object", properties: { a: { type: "integer" } }, required: ["a"], additionalProperties: false } } }"""

WATCH = r"""
const watch = await import("__JS__/components/graph_pause_watch.js");
let pending = [__PAUSE__];
const client = fakeClient({ "/api/graphs/pending": () => ({ pauses: pending }), "/api/permissions/": () => answer() });
let answer = () => ({ ok: true });
client.resolvePermission = (id, decision, content) => client.request(`/api/permissions/${id}`, { method: "POST", body: { decision, content } });
const opened = [];
const settle = async () => { for (let i = 0; i < 30; i += 1) await tick(); };
watch.startGraphPauses({ client, handlers: { onSelect: (id) => opened.push(id) } });
await settle();
const dock = document.body.children.find((n) => n.id === "graph-pause-dock");
const cards = () => byClass(dock, "gp-card");
const card = cards()[0];
const field = (key) => walk(card).find((n) => n.className.includes("gp-field") && n.textContent.startsWith(key));
const input = (key) => walk(field(key)).find((n) => ["input", "textarea", "select"].includes(n.tagName));
const posts = () => client.calls.filter((c) => c.method === "POST");
""".replace("__PAUSE__", PAUSE)


def test_nothing_loads_at_start_up_and_the_chat_bar_is_untouched():
    assert not [name for name in module_graph() if "graph_pause" in name]
    shell = (JS / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert 'from "./graph_pause_watch.js"' in shell and "startGraphPauses(sidebar)" in shell
    watch = (JS / "components" / "graph_pause_watch.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./graph_pause_card\.js"\)', watch) and 'from "./graph_pause_card' not in watch
    assert 'href: "css/graph_pause.css"' in watch and (ROOT / "interface" / "css" / "graph_pause.css").is_file()
    for name in FILES:
        source = (JS / "components" / name).read_text(encoding="utf-8")
        assert source.startswith("// @ts-check")
        # the chat bar is only measured (the dock ends above it), never changed
        assert re.findall(r"composer[^;]*", source.lower()) == (
            ['composer-area")?.getboundingclientrect?.()'] if name == "graph_pause_watch.js" else [])
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "graph_pause" / "it.json").read_text(encoding="utf-8"))
    assert page["Graph paused"] == "Grafo in pausa" and not set(page) & set(start_up)
    assert "⏸️ A graph waits for your decision: {graph}" in start_up          # the bell's notice (the engine's)


@needs_node
def test_the_card_shows_the_pause_and_a_second_one_comes_folded():
    out = run_node(WATCH + """
const text = card.textContent;
const before = text.includes("… 120 more characters");
await buttonsNamed(card, "Show the whole value")[0].click();
const whole = walk(card).some((n) => n.tagName === "code" && n.textContent === "x".repeat(400));
await walk(card).find((n) => n.className.includes("gp-chat")).click();
pending = [pending[0], { ...pending[0], request_id: "r2", graph: "second", when: "after", types: {} }];
await watch.refreshGraphPauses(); await settle();
const second = cards()[1];
console.log(JSON.stringify({ hidden: dock.hidden, label: dock.attrs["aria-label"], text, before, whole, opened,
  fields: byClass(card, "gp-field").map((n) => n.children[0].textContent), count: cards().length,
  folded: second.className.includes("collapsed"), secondBody: byClass(second, "gp-body")[0].hidden,
  secondStep: second.textContent.includes("After step draft_plan"), polls: client.calls.filter((c) => c.method === "GET").length }));
process.exit(0);
""")
    assert out["hidden"] is False and out["label"] == "Graph pauses waiting for you"
    for part in ("Graph paused", "review", "Before step draft_plan", "Release notes", "Expires in 9 min",
                 "Approve the plan?", "Current state", "5 keys", "Your changes",
                 "This answer covers this pause only: nothing is remembered."):
        assert part in out["text"], part
    assert out["before"] is True and out["whole"] is True and out["opened"] == ["c1"]
    assert out["fields"] == ["plantext", "triesa whole number", 'modeone of "fast", "deep"', "metaan object"]
    assert out["count"] == 2 and out["folded"] is True and out["secondBody"] is True and out["secondStep"] is True


@needs_node
def test_approve_marks_a_wrong_value_then_sends_only_the_changed_keys():
    out = run_node(WATCH + """
input("tries").value = "1.5";
input("meta").value = '{"a": 1, "b": 2}';
await buttonsNamed(card, "Approve")[0].click(); await tick();
const refused = { posts: posts().length, errors: byClass(card, "gp-error").filter((n) => !n.hidden).map((n) => n.textContent),
  invalid: input("tries").attrs["aria-invalid"], status: byClass(card, "gp-status")[0].textContent };
input("tries").value = "3"; input("meta").value = '{"a": 2}'; input("plan").value = "short plan"; input("mode").value = "1";
pending = [];
await buttonsNamed(card, "Approve")[0].click(); await settle();
const settled = { cls: card.className, status: byClass(card, "gp-status")[0].textContent };
await new Promise((resolve) => setTimeout(resolve, 1500)); await settle();
console.log(JSON.stringify({ refused, sent: posts(), settled, left: cards().length, hidden: dock.hidden }));
process.exit(0);
""")
    assert out["refused"]["posts"] == 0 and out["refused"]["invalid"] == "true"
    assert out["refused"]["errors"] == ["tries: expected a whole number", "meta.b: not a key of this object"]
    assert out["refused"]["status"] == "Fix the highlighted values first."
    assert out["sent"] == [{"path": "/api/permissions/r1", "method": "POST", "body": {
        "decision": "allow_once", "content": {"edits": {"plan": "short plan", "tries": 3, "mode": "deep", "meta": {"a": 2}}}}}]
    assert "settled" in out["settled"]["cls"] and "approved" in out["settled"]["cls"]
    assert out["settled"]["status"] == "Pause approved" and out["left"] == 0 and out["hidden"] is True


@needs_node
def test_an_untouched_approval_sends_no_edits_and_reject_asks_its_reason_first():
    out = run_node(WATCH + """
await buttonsNamed(card, "Reject…")[0].click();
const asking = { reason: !byClass(card, "gp-reject")[0].hidden, approveHidden: buttonsNamed(card, "Approve")[0].hidden, posts: posts().length };
await card.dispatch("keydown", { key: "Escape" });
const back = { reason: byClass(card, "gp-reject")[0].hidden, rejectShown: !buttonsNamed(card, "Reject…")[0].hidden };
await buttonsNamed(card, "Reject…")[0].click();
walk(card).find((n) => (n.attrs.id || "").endsWith("-reason")).value = "  too risky  ";
await buttonsNamed(card, "Confirm rejection")[0].click(); await settle();
const rejected = { sent: posts().slice(-1)[0], cls: card.className, status: byClass(card, "gp-status")[0].textContent };
console.log(JSON.stringify({ asking, back, rejected }));
process.exit(0);
""")
    assert out["asking"] == {"reason": True, "approveHidden": True, "posts": 0}
    assert out["back"] == {"reason": True, "rejectShown": True}
    assert out["rejected"]["sent"]["body"] == {"decision": "deny", "content": {"reason": "too risky"}}
    assert "rejected" in out["rejected"]["cls"] and out["rejected"]["status"] == "Pause rejected"

    untouched = run_node(WATCH + """
await buttonsNamed(card, "Approve")[0].click(); await settle();
console.log(JSON.stringify(posts()[0].body)); process.exit(0);
""")
    assert untouched == {"decision": "allow_once", "content": {"edits": {}}}


@needs_node
def test_a_withdrawn_pause_leaves_and_one_gone_when_answered_says_so():
    out = run_node(WATCH + """
pending = [];
await watch.refreshGraphPauses(); await settle();
const withdrawn = { left: cards().length, hidden: dock.hidden };
pending = [{ ...__PAUSE__, request_id: "r3" }];
await watch.refreshGraphPauses(); await settle();
pending = [];                                       // answered elsewhere meanwhile: the engine lists it no more
answer = () => { const error = new Error("Permission request not found or already decided"); error.status = 404; throw error; };
await buttonsNamed(cards()[0], "Approve")[0].click(); await settle();
await new Promise((resolve) => setTimeout(resolve, 1500)); await settle();
console.log(JSON.stringify({ withdrawn, toasts: toasts.textContent, after: cards().length }));
process.exit(0);
""".replace("__PAUSE__", PAUSE))
    assert out["withdrawn"] == {"left": 0, "hidden": True}
    assert "This pause is no longer waiting." in out["toasts"] and out["after"] == 0


# --------------------------------------------------------------------------- #
# The form checks as the SDK checks
# --------------------------------------------------------------------------- #

class Inner(TypedDict):
    path: str
    lines: int


ANNOTATIONS: list[Any] = [str, int, float, bool, type(None), Any, list[int], dict[str, float], Optional[str],
                          Literal["a", 1, True], Inner, list[Inner], int | list[str]]
VALUES: list[Any] = ["x", "", 1, -3, 1.5, True, False, None, [1, 2], [1, "a"], [], {"a": 1.0}, {"a": "b"}, {},
                     {"path": "p", "lines": 1}, {"path": "p"}, {"path": "p", "lines": 1, "x": 0},
                     [{"path": "p", "lines": 2}], [{"path": 3, "lines": 2}], "a", ["s"]]


@needs_node
def test_the_form_gives_the_same_verdict_as_the_sdk():
    sys.path.insert(0, str(ROOT / "integrations" / "python-client"))
    from carlegid_sdk.graph_state import _value_problems, json_schema

    cases = [{"schema": json_schema(annotation), "value": value} for annotation in ANNOTATIONS for value in VALUES]
    expected = [not _value_problems(value, annotation, "k") for annotation in ANNOTATIONS for value in VALUES]
    got = run_node(f"""
const {{ schemaProblems }} = await import("__JS__/components/graph_pause_schema.js");
const cases = {json.dumps(cases)};
console.log(JSON.stringify(cases.map((c) => schemaProblems(c.value, c.schema, "k").length === 0)));
""")
    wrong = [(case, ok) for case, ok, js in zip(cases, expected, got) if ok != js]
    assert not wrong, wrong[:5]
    assert sum(expected) > 20 and not all(expected)
