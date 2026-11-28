"""
Previews in ask_user (agent.ask_user_previews, off by default):

  - off: the turn's ask_user schema is byte-identical to the registry's, and a `previews` argument is ignored;
  - on: ask_user gets an optional `previews` list; each preview is capped (lines, characters), aligned with the
    options, and saved on the "choices" attachment; no preview at all -> the attachment is as before;
  - through the real ChatRunner (two turns): off then on, the schema sent to the model and the stored card.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.tools.orchestration import turn_control as meta_tools
from engine.tools.orchestration.turn_control import AskUserTool, clean_previews, with_previews


def settings(on: bool):
    return SimpleNamespace(agent=SimpleNamespace(ask_user_previews=on))


def context(on: bool):
    return SimpleNamespace(services=SimpleNamespace(settings=settings(on)))


def test_off_leaves_the_schema_and_the_result_unchanged():
    tool = AskUserTool()
    tools = [tool]
    assert with_previews(tools, settings(False)) is tools
    arguments = {"question": "Which one?", "options": ["A", "B"], "previews": ["a = 1", "b = 2"]}
    result = asyncio.run(tool.run(arguments, context(False)))
    assert result.choices == ["A", "B"] and result.choice_previews is None


def test_on_adds_the_parameter_and_caps_the_previews():
    tool = AskUserTool()
    before = json.dumps(tool.schema(), sort_keys=True)
    extended = with_previews([tool], settings(True))[0]
    assert "previews" in extended.schema()["function"]["parameters"]["properties"]
    assert json.dumps(tool.schema(), sort_keys=True) == before                  # the registry's tool is untouched
    long = "\n".join(f"line {n}" for n in range(30))
    result = asyncio.run(extended.run({"question": "Q?", "options": ["A", "B", "C"], "previews": [long, "x" * 2000]},
                                      context(True)))
    assert len(result.choice_previews) == 3 and result.choice_previews[2] == ""
    assert result.choice_previews[0].splitlines()[-1] == "..."
    assert len(result.choice_previews[0].splitlines()) == meta_tools.MAX_PREVIEW_LINES + 1
    assert len(result.choice_previews[1]) == meta_tools.MAX_PREVIEW_CHARS
    assert clean_previews(["", "  "], 2) is None and clean_previews("not a list", 2) is None


def test_chat_turns_off_then_on(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_agents_turns import new_chat, setup
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("read_file", "ask_user")]

    services.tool_selector.select = select

    def ask(conversation, previews):
        fake.scripts = [call("ask_user", question="Which layout?", options=["Grid", "List"], previews=previews)]
        start = len(seen)
        asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"],
                                                             message="build the page layout", model=MODEL,
                                                             language="en"))))
        schemas = [s for s in json.loads(seen[start]["schemas"]) if s["function"]["name"] == "ask_user"]
        cards = [a for m in services.conversations.list_messages(conversation["id"]) for a in m.get("attachments") or []
                 if a.get("kind") == "choices"]
        return schemas, cards

    services.settings.agent.ask_user_previews = False
    schemas, cards = ask(new_chat(services, project), ["[ ][ ]", "----"])
    assert schemas == [services.tools.get("ask_user").schema()]                  # byte-identical when off
    assert cards and "previews" not in cards[-1] and cards[-1]["options"] == ["Grid", "List"]
    services.settings.agent.ask_user_previews = True
    schemas, cards = ask(new_chat(services, project), ["[ ][ ]", "----"])
    assert "previews" in schemas[0]["function"]["parameters"]["properties"]
    assert cards[-1]["previews"] == ["[ ][ ]", "----"]


def test_web_card_shows_each_preview_under_its_button():
    import shutil

    import pytest

    if shutil.which("node") is None:
        pytest.skip("node not available")
    from tests.interface.test_intent_card import run_node

    out = run_node("""
const { renderAttachment } = await import("__JS__/components/turn_views.js");
const sent = [];
const plain = renderAttachment({ kind: "choices", options: ["Grid", "List"] }, {}, null, null, (o) => sent.push(o));
const rich = renderAttachment({ kind: "choices", options: ["Grid", "List"], previews: ["<b>[ ][ ]</b>", ""] }, {}, null,
  null, (o) => sent.push(o));
const buttons = walk(rich).filter((n) => n.tagName === "button");
buttons[0].click();
console.log(JSON.stringify({ plainCls: plain.className, plainPre: walk(plain).filter((n) => n.tagName === "pre").length,
  richCls: rich.className, pres: walk(rich).filter((n) => n.tagName === "pre").map((n) => n.textContent),
  html: walk(rich).filter((n) => n._html !== undefined).length, options: rich.children.length, sent }));
""")
    assert "with-previews" not in out["plainCls"] and out["plainPre"] == 0          # no previews: as before
    assert "with-previews" in out["richCls"] and out["options"] == 2
    assert out["pres"] == ["<b>[ ][ ]</b>"] and out["html"] == 0                   # text, never HTML
    assert out["sent"] == ["Grid"]
