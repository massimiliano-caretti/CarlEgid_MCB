"""
Inline comments on diffs (T47, interface/js/components/review_comments.js), in node with a minimal fake DOM:
  - a diff rendered with { commentable } (arena_card.js renderDiff): a click on a line opens the editor under it,
    "Comment" keeps {path, line, text} with the line of the new file and the repository prefix; Cancel keeps nothing;
  - the delivery report's / review dialog's repositories (run_view.js renderRepositories): one diff per repository
    with its branch and status, comments carry the repository's prefix;
  - sending (composer.js submit): the pending comments go as ONE "review_comments" card with the message, then the
    list is empty; the composer shows them as chips meanwhile;
  - reload: a stored user message with the card (as the engine saved it) shows the chips again.
"""

from __future__ import annotations

from tests.interface.test_intent_card import needs_node, run_node

DIFF = "\\n".join(["--- a/calc.py", "+++ b/calc.py", "@@ -1,3 +1,4 @@", " def add(a, b):", "-    return a + b",
                   "+    return b + a", "+", " # end"])


@needs_node
def test_click_a_diff_line_comment_and_cancel():
    out = run_node("""
const { renderDiff } = await import("__JS__/components/arena_card.js");
const comments = await import("__JS__/components/review_comments.js");
const seen = [];
comments.onReviewCommentsChange((list) => seen.push(list.length));
const pre = renderDiff("%s", { commentable: { prefix: "" } });
const lines = pre.children.filter((n) => n.className.includes("diff-line"));
const commentable = lines.filter((n) => n.className.includes("diff-commentable")).map((n) => n.textContent);
lines[5].click();                                     // "+    return b + a"
const editor = byClass(pre, "diff-comment-editor")[0];
const area = walk(editor).find((n) => n.tagName === "textarea");
area.value = "  swap them back  ";
walk(editor).filter((n) => n.tagName === "button")[0].click();      // Comment
lines[7].click();                                     // " # end": opened, then cancelled
const second = byClass(pre, "diff-comment-editor")[0];
walk(second).filter((n) => n.tagName === "button")[1].click();      // Cancel
lines[4].click();                                     // removed line: the line where it was in the new file
const third = byClass(pre, "diff-comment-editor")[0];
walk(third).find((n) => n.tagName === "textarea").value = "why removed?";
walk(third).filter((n) => n.tagName === "button")[0].click();
const saved = byClass(pre, "diff-comment").map((n) => n.textContent);
const plain = renderDiff("%s");
console.log(JSON.stringify({ commentable, saved, pending: comments.pendingReviewComments(), seen,
  editorsLeft: byClass(pre, "diff-comment-editor").length,
  plain: plain.children.filter((n) => n.className.includes("diff-commentable")).length }));
""" % (DIFF, DIFF))
    assert out["commentable"] == [" def add(a, b):", "-    return a + b", "+    return b + a", "+", " # end"]
    assert out["pending"] == [{"path": "calc.py", "line": 2, "text": "swap them back"},
                              {"path": "calc.py", "line": 2, "text": "why removed?"}]
    assert out["saved"] == ["calc.py:2: swap them back", "calc.py:2: why removed?"]
    assert out["seen"] == [1, 2] and out["editorsLeft"] == 0
    assert out["plain"] == 0                                    # without { commentable } nothing changes


@needs_node
def test_repositories_send_one_card_and_reload_shows_the_chips():
    out = run_node("""
globalThis.window.matchMedia = () => ({ matches: false });
const { renderRepositories } = await import("__JS__/components/run_view.js");
const comments = await import("__JS__/components/review_comments.js");
const { Composer } = await import("__JS__/components/composer.js");
const { UserTurnView } = await import("__JS__/components/turn_views.js");
const repos = [
  { root: "/w/app", name: "app", git: true, project: true, branch: "main", prefix: "",
    status: { staged: 0, modified: 1, untracked: 0 }, files: ["calc.py"], added: 1, removed: 1, diff: "%s" },
  { root: "/w/libfoo", name: "libfoo", git: true, project: false, branch: "feature/x", prefix: "/w/libfoo/",
    status: { staged: 0, modified: 1, untracked: 1 }, files: ["util.py"], added: 1, removed: 1,
    diff: "--- a/util.py\\n+++ b/util.py\\n@@ -1 +1 @@\\n-X = 1\\n+X = 2" },
];
const rows = renderRepositories(repos);
const host = document.createElement("div");
host.append(...rows);
const summaries = byClass(host, "delivery-repo").map((n) => n.children[0].textContent);
const lineOf = (repo, text) => walk(byClass(host, "delivery-repo")[repo]).find((n) => n.className.includes("diff-line") && n.textContent === text);
for (const [repo, text, comment] of [[0, "+    return b + a", "keep the old order"], [1, "+X = 2", "make it 3"]]) {
  const line = lineOf(repo, text);
  line.click();
  const editor = byClass(line.parentNode, "diff-comment-editor")[0];
  walk(editor).find((n) => n.tagName === "textarea").value = comment;
  walk(editor).filter((n) => n.tagName === "button")[0].click();
}
// The composer: chips while they wait, then ONE card with the message
const sent = [];
const row = document.createElement("div");
const box = { readOnly: false, resolvingMentions: false, textarea: { value: "See my comments" }, attachments: [], cards: [],
  handlers: { onSend: (payload) => sent.push(payload) }, attachmentRow: row, editMessageId: null,
  slashMenu: { close() {} }, mentionMenu: { close() {} }, fileMenu: { close() {} }, vim: { reset() {} },
  releasePreview() {}, cancelEditing() {}, autosize() {}, updateButtons() {}, renderAttachments() { Composer.prototype.renderAttachments.call(this); } };
box.renderAttachments();
const chipsWaiting = byClass(row, "review-comment-chip").map((n) => n.children[1].children[0].textContent);
await Composer.prototype.submit.call(box);
const afterSend = comments.pendingReviewComments().length;
// Reload: the user message as the engine stored it (id, name, block text, no path)
const card = { ...sent[0].cards[0], id: "rc1", name: "review_comments", text: "[Review comments]\\n- calc.py:2: keep" };
const view = new UserTurnView({ id: "m1", role: "user", content: "See my comments", attachments: [card] }, { client: {} });
const chips = byClass(view.root, "review-comment-chip").map((n) => n.textContent);
console.log(JSON.stringify({ summaries, chipsWaiting, sent: sent.map((p) => ({ text: p.text, cards: p.cards })), afterSend,
  chips, hint: rows[0].textContent }));
""" % DIFF)
    assert "main" in out["summaries"][0] and "0 staged, 1 modified, 0 untracked" in out["summaries"][0]
    assert "feature/x" in out["summaries"][1] and "1 untracked" in out["summaries"][1]
    assert out["chipsWaiting"] == ["calc.py:2", "/w/libfoo/util.py:1"]
    assert out["sent"] == [{"text": "See my comments", "cards": [{"kind": "review_comments", "comments": [
        {"path": "calc.py", "line": 2, "text": "keep the old order"},
        {"path": "/w/libfoo/util.py", "line": 1, "text": "make it 3"}]}]}]
    assert out["afterSend"] == 0
    assert out["chips"] == ["✎calc.py:2keep the old order", "✎/w/libfoo/util.py:1make it 3"]
    assert "comment" in out["hint"]
