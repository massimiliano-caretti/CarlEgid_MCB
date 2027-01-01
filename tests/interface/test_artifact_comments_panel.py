"""
The comments panel (interface/js/components/artifact_comments_panel.js), in node with a fake client:
  - a comment naming "@CarlEgid" is sent as addressed to CarlEgid (like the ticked box); Ctrl+Enter sends a box;
  - while CarlEgid answers the panel says so in its live region and asks again, then shows the reply with "Changed in
    version N · Show", which moves the viewer to that version; a change not made says why;
  - every box is labelled, the threads are a labelled list, the panel a named region.
"""

from __future__ import annotations

from tests.interface.test_terminal_panel import needs_node, run_node


@needs_node
def test_a_comment_for_carlegid_shows_the_answer_and_its_version():
    out = run_node(r"""
const events = [];
globalThis.CustomEvent = class { constructor(type, init) { this.type = type; this.detail = init?.detail; } };
window.dispatchEvent = (event) => events.push({ type: event.type, detail: event.detail });
const { mountCommentsPanel, mentionsCarlEgid } = await import("__JS__/components/artifact_comments_panel.js");
const question = { id: "c1", author_name: "Ada", author_kind: "user", body: "@CarlEgid title 2027", to_assistant: true, created_at: "" };
const answer = { id: "c2", author_name: "CarlEgid", author_kind: "assistant", body: "Done.", to_assistant: false, created_at: "", version: 3, problem: "" };
const missed = { id: "c3", author_name: "CarlEgid", author_kind: "assistant", body: "Sorry.", to_assistant: false, created_at: "", version: null, problem: "the old text is not in index.html" };
const pages = [[], [{ id: "t1", anchor: { selector: "#title" }, resolved: false, answering: true, comments: [question] }],
  [{ id: "t1", anchor: { selector: "#title" }, resolved: false, answering: false, comments: [question, answer, missed] }]];
const posts = [];
const client = { async request(path, options = {}) {
  if (options.method === "POST") { posts.push({ path, body: options.body }); return {}; }
  return pages.length > 1 ? pages.shift() : pages[0];
} };
const slot = new FakeNode("aside");
mountCommentsPanel(slot, { client, artifactId: "art1", pollMs: 5 });
await tick();
const region = slot.children[0];
const status = byClass(slot, "artifact-comments-status")[0];
const empty = status.textContent;
const [input] = byClass(slot, "artifact-comments-input");
input.value = "@CarlEgid make the title 2027";
await input.dispatch("keydown", { key: "Enter", ctrlKey: true });
await tick();
const answering = status.textContent;
const busy = byClass(slot, "artifact-comments-answering").length;
await new Promise((resolve) => setTimeout(resolve, 40));
const change = byClass(slot, "artifact-comment-change")[0];
const show = byTag(change, "button")[0];
await show.click();
const boxes = byTag(slot, "textarea").map((box) => box.attrs["aria-label"]);
console.log(JSON.stringify({ empty, answering, busy, after: status.textContent, posts, cleared: input.value,
  change: change.textContent, showLabel: show.attrs["aria-label"], events,
  problem: byClass(slot, "artifact-comment-problem")[0].textContent,
  region: [region.attrs.role, region.attrs["aria-label"]], list: byClass(slot, "artifact-comments-list")[0].attrs.role,
  thread: byClass(slot, "artifact-comments-thread")[0].attrs["aria-label"], boxes,
  live: status.attrs["aria-live"], mention: [mentionsCarlEgid("hi @carlegid"), mentionsCarlEgid("x@carlegid.it"), mentionsCarlEgid("CarlEgid")] }));
""")
    assert out["empty"] == "No comments yet" and out["answering"] == "CarlEgid is answering…" and out["busy"] == 1
    assert out["posts"] == [{"path": "/api/artifacts/art1/runtime/comments",
                             "body": {"body": "@CarlEgid make the title 2027", "to_assistant": True}}]
    assert out["cleared"] == "" and out["after"] == ""
    assert out["change"].startswith("Changed in version 3") and out["showLabel"] == "Show version 3"
    assert out["events"] == [{"type": "carlegid:artifact-reload", "detail": {"artifact": {"id": "art1"}, "version": 3}}]
    assert out["problem"] == "The change could not be made: the old text is not in index.html"
    assert out["region"] == ["region", "Comments"] and out["list"] == "list" and out["live"] == "polite"
    assert out["thread"] == "Comment on #title" and out["boxes"] == ["Reply", "Write a comment"]
    assert out["mention"] == [True, False, False]
