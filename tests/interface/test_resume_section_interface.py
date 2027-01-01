"""
"What is missing and how to resume" (interface/js/components/resume_section.js, launch report point 6), in node with
a minimal fake DOM: the section names what is missing, Continue sends the exact message in the same chat (only on the
chat's last turn), and the delivery report shows it with a "not finished" badge even with no file changed.
"""

from __future__ import annotations

from tests.interface.test_intent_card import needs_node, run_node

RESUME = """{ status: "step_limit", reason: "step_limit", detail: "I reached the limit of 8 steps", latest: true,
  requirements: [{ id: "2", text: "test sub()", status: "unmet" }], todos: [{ id: "3", text: "update the docs", status: "pending" }],
  failing: { kind: "test", command: "python -m pytest -q", failing: ["tests/test_calc.py::test_sub"], output: "" },
  denied: [{ tool: "run_shell", arguments: '{"command": "git push"}' }], pending: [],
  next_step: { action: "allow_and_continue", message: "Continue from where you stopped. First make the failing tests pass." } }"""


@needs_node
def test_the_section_names_what_is_missing_and_continue_sends_the_message():
    out = run_node("""
const { renderResumeSection } = await import("__JS__/components/resume_section.js");
const { renderDeliveryReport } = await import("__JS__/components/run_view.js");
const resume = %s;
const sent = [];
const section = renderResumeSection(resume, { send: (text) => sent.push(text) });
const buttons = walk(section).filter((n) => n.tagName === "button");
buttons[0].click();
const older = renderResumeSection({ ...resume, latest: false }, { send: (text) => sent.push(text) });
const olderButtons = walk(older).filter((n) => n.tagName === "button").map((n) => n.textContent);
const card = renderDeliveryReport({ kind: "delivery_report", files: [], tests: { status: "not_run" }, resume, run_id: "r1" },
  { onChoice: (text) => sent.push(text) });
console.log(JSON.stringify({ text: section.textContent, buttons: buttons.map((n) => n.textContent), disabled: buttons[0].disabled,
  sent, olderButtons, none: renderResumeSection(null),
  cardText: card.textContent }));
""" % RESUME)
    text = out["text"]
    assert text.startswith("What is missing and how to resume")
    for part in ("step limit reached", "I reached the limit of 8 steps", "2. test sub()", "update the docs",
                 "tests/test_calc.py::test_sub", "run_shell", "git push", "Next step"):
        assert part in text
    assert out["buttons"] == ["Continue", "Copy"] and out["disabled"] is True
    assert out["olderButtons"] == ["Copy"] and out["none"] is None
    assert out["sent"] == ["Continue from where you stopped. First make the failing tests pass."]
    assert "not finished" in out["cardText"] and "What is missing and how to resume" in out["cardText"]
