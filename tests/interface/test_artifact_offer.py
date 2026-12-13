"""
"Keep in the Showcase" under a long answer (interface/js/components/artifact_offer.js), in node with a fake client: the
button appears only for a saved, long answer of a chat that is not read-only while the config allows it; it is a
labelled button; a click asks the engine once (busy meanwhile) and opens the artifact it names; a failure is said.
"""

from __future__ import annotations

from tests.interface.test_terminal_panel import needs_node, run_node


@needs_node
def test_the_offer_shows_for_long_answers_and_opens_the_artifact():
    out = run_node(r"""
const { artifactOfferButton, offerable, OFFER_MIN_CHARS } = await import("__JS__/components/artifact_offer.js");
const long = "x".repeat(OFFER_MIN_CHARS);
const calls = [], opened = [], toasts = [];
const client = { async request(path, options = {}) { calls.push({ path, method: options.method }); return { artifact_id: "art7" }; } };
const base = { config: { artifact_answer_offer: true }, conversationId: "chat 1", readOnly: false,
  open: (c, id) => opened.push(id), toast: (text, o) => toasts.push({ text, error: o?.error }) };
const none = {
  short: artifactOfferButton(client, "m1", "short", base),
  unsaved: artifactOfferButton(client, null, long, base),
  off: artifactOfferButton(client, "m1", long, { ...base, config: { artifact_answer_offer: false } }),
  readOnly: artifactOfferButton(client, "m1", long, { ...base, readOnly: true }),
  noChat: artifactOfferButton(client, "m1", long, { ...base, conversationId: null }),
};
const button = artifactOfferButton(client, "m/1", long, base);
const label = button.getAttribute("aria-label"), type = button.getAttribute("type");
const clicking = button.dispatch("click");
const busy = button.disabled && button.getAttribute("aria-busy") === "true";
await clicking; await tick();
const failing = { async request() { throw new Error("boom"); } };
const broken = artifactOfferButton(failing, "m2", long, base);
await broken.dispatch("click"); await tick();
console.log(JSON.stringify({ none: Object.values(none).map((value) => value === null), label, type, busy, calls, opened,
  toasts, after: button.disabled, lines: offerable(Array(30).fill("a").join("\n")), unknownConfig:
  artifactOfferButton(client, "m1", long, { ...base, config: undefined }) !== null }));
""")
    assert out["none"] == [True] * 5
    assert out["label"] == "Keep in the Showcase" and out["type"] == "button" and out["busy"] is True
    assert out["calls"] == [{"path": "/api/conversations/chat%201/messages/m%2F1/artifact", "method": "POST"}]
    assert out["opened"] == ["art7"] and out["after"] is False
    assert out["toasts"] == [{"text": "The answer could not go to the Showcase: boom", "error": True}]
    assert out["lines"] is True and out["unknownConfig"] is True
