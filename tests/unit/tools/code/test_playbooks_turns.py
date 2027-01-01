"""
Domain playbooks and result checks through the real ChatRunner (multi-turn, scripted model, run_python mocked):

  - unrelated turns before and after a domain turn send prompts byte-identical to the same chat with the feature off;
  - in the astrophysics turn the method guide is in the turn note, byte-identical in every request of the turn, and
    the system prompt does not change between its requests;
  - with agent.domain_checks on, a printed quantity without units adds one step note; off = no note;
  - "reproducible notebook" writes a new .ipynb in the chat's outputs folder and attaches it.
"""

from __future__ import annotations

import asyncio
import json
import re

from engine.storage.temporary_chat import chat_folder
from engine.tools.framework.base import ToolResult
from tests.unit.agents.chat.test_agents_turns import stable, this_turn
from tests.unit.agents.chat.test_workflow_examples import MODEL, call, runner_with_small_model

ASTRO_REQUEST = ("Compute the distance of this star from its parallax of 2 mas (astrophysics) and give me a "
                 "reproducible notebook")
SCRIPT = "p = 0.002\nprint('distance:', 1 / p)\n"


def setup(services, tmp_path, monkeypatch):
    from engine.domains.framework import playbooks as domain_playbooks
    from engine.tools.code.execution import RunPythonTool

    runner, fake, _ = runner_with_small_model(services, tmp_path, enabled=False)
    seen: list[list[dict]] = []
    stream = fake.chat_stream

    def chat_stream(model, messages, tools=None, *args, **kwargs):
        seen.append([dict(m) for m in messages])
        return stream(model, messages, tools, *args, **kwargs)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("read_file", "run_python")]

    async def run(self, arguments, context):
        return ToolResult(output="distance: 500.0\n")

    services.ollama.chat_stream = chat_stream
    services.tool_selector.select = select
    services.permissions.set_policy("run_python", "auto")
    monkeypatch.setattr(RunPythonTool, "run", run)
    monkeypatch.setattr(domain_playbooks, "available", lambda python: frozenset({"py:astropy", "py:nbformat"}))
    return runner, fake, seen


def turn(runner, fake, conversation_id, message, scripts=()):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    fake.scripts = list(scripts) + [{"message": {"content": "Done."}, "done": True}]
    return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation_id, message=message, model=MODEL, language="en"))))


def requests_of(seen, start):
    """The model requests of one turn (the side analysis question left out)."""
    return [m for m in seen[start:] if not str(m[-1].get("content") or "").startswith("[Before using the tools]")]


def text_of(messages, *ids):
    return stable(json.dumps(messages, sort_keys=True, ensure_ascii=False), *ids)


def scenario(services, runner, fake, seen):
    """Three turns in one chat: unrelated, astrophysics (one script), unrelated. Returns the requests per turn."""
    conversation = services.conversations.create_conversation(model=MODEL)
    cid = conversation["id"]
    per_turn, events = [], []
    for message, scripts in (("hello, how are you today?", ()),
                             (ASTRO_REQUEST, (call("run_python", code=SCRIPT, filename="distance.py"),)),
                             ("thanks, and what is the capital of France?", ())):
        start = len(seen)
        events.append(turn(runner, fake, cid, message, scripts))
        per_turn.append(requests_of(seen, start))
    return cid, per_turn, events


def test_unrelated_turns_identical_and_domain_turn_stable(services, tmp_path, monkeypatch):
    runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_playbooks = False
    off_id, off, _ = scenario(services, runner, fake, seen)
    services.settings.agent.domain_playbooks = True
    on_id, on, events = scenario(services, runner, fake, seen)
    ids = (off_id, on_id)
    # unrelated turns: byte-identical to the feature off. The first turn entirely; after the domain turn the history
    # legitimately differs (the notebook attached to its answer), so the system prompt and the turn's own request
    # with its note are compared
    assert [text_of(r, *ids) for r in on[0]] == [text_of(r, *ids) for r in off[0]]
    assert [text_of(r[0], *ids) for r in on[2]] == [text_of(r[0], *ids) for r in off[2]]
    # the larger domain turn compacts the window, the note with the day's Calendar line leaves it, so this note has it
    # again (transcripts.calendar_in_window): the one line allowed to differ

    def no_calendar(messages):
        return re.sub(r"- Calendar \(read weekdays[^\\]*\\n", "", text_of(messages, *ids))

    assert "- Calendar (read weekdays" in text_of(on[2][0][-1], *ids)
    assert [no_calendar(r[-1]) for r in on[2]] == [no_calendar(r[-1]) for r in off[2]]
    assert "## Method guide" not in json.dumps([this_turn(r, "capital of France") for r in on[2]])
    assert "## Method guide" not in json.dumps(off[1])
    # the domain turn: guide in the turn note, the same bytes in every request; the system prompt unchanged
    domain = on[1]
    assert len(domain) >= 2
    notes = [next(m["content"] for m in request if "## Method guide: astrophysics" in str(m.get("content")))
             for request in domain]
    assert len(set(notes)) == 1 and "astropy.units" in notes[0] and "photometry with photutils" in notes[0]   # physics.md
    assert "reproducible notebook" in notes[0]
    assert len({request[0]["content"] for request in domain}) == 1
    assert "## Method guide" not in domain[0][0]["content"]                       # never in the stable prompt
    assert stable(domain[0][0]["content"], *ids) == stable(off[1][0][0]["content"], *ids)
    # notebook: a new file in the chat's outputs folder, attached to the answer
    outputs = chat_folder(services.settings.paths.workspace_dir, on_id, "workspace") / "outputs"
    notebook = outputs / "reproducible_analysis.ipynb"
    assert notebook.is_file()
    cells = json.loads(notebook.read_text(encoding="utf-8"))["cells"]
    assert "".join(cells[1]["source"]) == SCRIPT.rstrip()
    assert any(e.get("type") == "attachment" and e.get("file", {}).get("name") == notebook.name for e in events[1])
    off_outputs = chat_folder(services.settings.paths.workspace_dir, off_id, "workspace") / "outputs"
    assert not (off_outputs / "reproducible_analysis.ipynb").exists()             # feature off: no notebook
    # checks are off by default: no step note
    assert "Result check" not in json.dumps(domain)


def test_checks_on_add_one_note_after_the_script(services, tmp_path, monkeypatch):
    runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_checks = True
    _, per_turn, _ = scenario(services, runner, fake, seen)
    domain = per_turn[1]
    after_script = json.dumps(domain[-1])
    assert "Result check: astrophysical quantities are printed without units" in after_script
    assert "Result check" not in json.dumps(domain[0])                             # before the script: nothing
    assert all("Result check" not in json.dumps(r) for r in per_turn[0])


def test_checks_only_turn_has_no_guide_in_the_prompt(services, tmp_path, monkeypatch):
    runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_playbooks = False
    services.settings.agent.domain_checks = True
    _, per_turn, _ = scenario(services, runner, fake, seen)
    assert "## Method guide" not in json.dumps(per_turn[1])
    assert "Result check" in json.dumps(per_turn[1][-1])
