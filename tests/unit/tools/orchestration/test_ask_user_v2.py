"""
ask_user v2 (engine/tools/orchestration/ask_user.py):

  - the recommended option is moved first and marked; one description per option; multi_select; the extra questions
    capped; out-of-range or junk values ignored; the legacy fields (`choices`) stay the first question's labels;
  - through the real ChatRunner (two turns): the stored "choices" card carries `questions`, the turn ends on the
    question, the next message (the answer) is a normal turn;
  - the web card (interface/js/components/choice_card.js): the badge, the descriptions, "Other" on every question, one
    click sends for a single question, a form with "Send answers" for several.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from types import SimpleNamespace

import pytest

from engine.tools.orchestration.ask_user import AskUserTool, clean_question


def _run(arguments):
    return asyncio.run(AskUserTool().run(arguments, SimpleNamespace(services=SimpleNamespace(settings=None))))


def test_the_recommended_option_comes_first_with_its_description():
    result = _run({"question": "Which database?", "options": ["SQLite", "PostgreSQL", "MySQL"],
                   "details": ["One file, no server", "A server, more features"], "recommended": 2})
    (question,) = result.choice_questions
    assert result.choices == ["PostgreSQL", "SQLite", "MySQL"] and question["recommended"] == 0
    assert [o["description"] for o in question["options"]] == ["A server, more features", "One file, no server", ""]
    assert result.end_turn and result.output == "Which database?" and question["multi"] is False


def test_junk_values_are_ignored_and_extra_questions_capped():
    assert clean_question({"question": "Q?", "options": ["A", "B"], "recommended": 9})["recommended"] is None
    assert clean_question({"question": "Q?", "options": ["A", "B"], "recommended": "x"})["recommended"] is None
    assert clean_question({"question": "Q?", "options": ["A", "B"], "recommended": "1"})["recommended"] == 0
    assert clean_question({"question": "Q?", "options": ["A"], "multi_select": True})["multi"] is False
    assert clean_question({"question": "  "}) is None
    more = [{"question": f"Q{n}?", "options": ["yes", "no"], "multi_select": "true"} for n in range(6)] + ["junk"]
    result = _run({"question": "First?", "options": ["A", "B"], "more_questions": more})
    assert len(result.choice_questions) == 4 and result.choice_questions[1]["multi"] is True
    assert result.output.splitlines() == ["1. First?", "2. Q0?", "3. Q1?", "4. Q2?"]
    plain = _run({"question": "What is the project's name?"})                       # free text: no card, as before
    assert plain.choices is None and plain.choice_questions is None and plain.end_turn


def test_chat_turn_stores_the_full_card_and_the_answer_is_a_normal_turn(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_agents_turns import new_chat, setup
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("read_file", "ask_user")]

    services.tool_selector.select = select
    conversation = new_chat(services, project)
    fake.scripts = [call("ask_user", question="Which layout?", options=["Grid", "List"], recommended=2,
                         details=["Cards side by side", "One per row"])]

    def turn(message):
        return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                                    model=MODEL, language="en"))))
    turn("build the page layout")
    cards = [a for m in services.conversations.list_messages(conversation["id"]) for a in m.get("attachments") or []
             if a.get("kind") == "choices"]
    assert cards and cards[-1]["options"] == ["List", "Grid"]
    (question,) = cards[-1]["questions"]
    assert question["recommended"] == 0 and question["options"][0] == {"label": "List", "description": "One per row",
                                                                         "preview": ""}
    assert services.conversations.list_messages(conversation["id"])[-1]["content"] == "Which layout?"
    fake.scripts = []
    turn("List")                                                                    # the click on the card
    messages = services.conversations.list_messages(conversation["id"])
    answer = [m["content"] for m in messages].index("List")
    assert messages[answer]["role"] == "user" and messages[answer + 1]["role"] == "assistant"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_web_card_badge_descriptions_other_and_the_answer_text():
    from tests.interface.test_intent_card import run_node

    out = run_node("""
const { renderAttachment } = await import("__JS__/components/turn_views.js");
const sent = [];
const one = renderAttachment({ kind: "choices", options: ["List", "Grid"], questions: [{ question: "Layout?", header: "",
  options: [{ label: "List", description: "<b>one per row</b>", preview: "" }, { label: "Grid", description: "", preview: "" }],
  recommended: 0, multi: false }] }, {}, null, null, (text) => sent.push(text));
const buttons = walk(one).filter((n) => n.tagName === "button");
buttons[0].click(); buttons[1].click();                          // the card answers once
const many = renderAttachment({ kind: "choices", options: ["A", "B"], questions: [
  { question: "Size?", options: [{ label: "A" }, { label: "B" }], recommended: null, multi: false },
  { question: "Extras?", options: [{ label: "x" }, { label: "y" }], recommended: null, multi: true }] }, {}, null, null,
  (text) => sent.push(text));
const manyButtons = walk(many).filter((n) => n.tagName === "button");
const send = manyButtons[manyButtons.length - 1];
const before = send.disabled;
manyButtons[1].click(); manyButtons[2].click(); manyButtons[3].click(); send.click();
console.log(JSON.stringify({ cls: one.className, badges: byClass(one, "choice-badge").map((n) => n.textContent),
  descriptions: byClass(one, "choice-description").map((n) => n.textContent),
  others: walk(many).filter((n) => n.tagName === "input").length, html: walk(one).filter((n) => n._html !== undefined).length,
  before, sent }));
""")
    assert out["cls"] == "choice-card answered" and out["badges"] == ["Recommended"]
    assert out["descriptions"] == ["<b>one per row</b>"] and out["html"] == 0        # text, never HTML
    assert out["others"] == 2 and out["before"] is True
    assert out["sent"] == ["List", "Size? → B\nExtras? → x, y"]
