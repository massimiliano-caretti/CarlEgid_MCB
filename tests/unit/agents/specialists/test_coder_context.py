"""
Project context of the delegated coder (engine/agents/specialists/coder_context.py, through the real specialist runner
with the scripted model):

  - a coder run on a project with CarlEgid.md sees its notes (labelled as in the main loop), the coding method with
    the EDIT step naming the edit tools of its model's format, and the repo map;
  - a project without CarlEgid.md gets exactly the sections the main loop would build (project_notes_section, the
    "no CarlEgid.md yet" line, the map), nothing else;
  - agent.coder_project_context off = the role prompt and the workspace only, byte for byte as before; another
    specialist (researcher) never gets the sections;
  - the MAIN loop's prompts are byte-identical with the setting on and off (it only shapes sub-runs).
"""

from __future__ import annotations

import asyncio

from engine.agents.prompts.prompts import CODING_MODE, build_specialist_prompt, labelled, project_rules_label
from engine.agents.specialists.specialists import SPECIALISTS
from engine.coding.workspace.project import project_notes_section
from tests.unit.agents.chat.test_agents_turns import first_request, new_chat, setup, stable, turn
from tests.unit.agents.chat.test_workflow_examples import MODEL

NOTES = "# Project notes\n\n## Conventions\n- four-space indentation, f-strings, pathlib everywhere\n\n## Commands\n- tests: pytest -q\n"


def _context(services, project):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation(model=MODEL)
    return ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                       project_root=project)


def _coder_prompt(context, fake, seen, task="add a median() function to calc.py"):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    fake.scripts = [{"message": {"content": "Done."}, "done": True}]
    start = len(seen)
    outcome = asyncio.run(run_specialist_outcome("coder", task, context))
    assert outcome.report == "Done."
    return first_request(seen, start)["messages"][0]["content"]


def test_coder_sees_the_project_notes_the_coding_method_and_the_map(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    (project / "CarlEgid.md").write_text(NOTES, encoding="utf-8")
    context = _context(services, project)
    system = _coder_prompt(context, fake, seen)
    role = build_specialist_prompt(SPECIALISTS["coder"].role_prompt, context.workspace)
    assert system.startswith(role + "\n\n## Coding mode")                 # the role prompt first, as before
    assert "## Coding mode (active for this request)" in system
    assert f"## Open code project: {project} [project rules: CarlEgid.md]" in system     # labelled as in the main loop
    assert "### Project notes (CarlEgid.md) - follow them" in system
    assert "four-space indentation, f-strings, pathlib everywhere" in system
    assert "## Project map (main files and symbols; the most relevant first)" in system and "calc.py" in system
    # The 4B scripted model has the block edit format: the EDIT step names edit_file alone (no multi_edit)
    assert "3. EDIT with edit_file:" in system and "edit_file / multi_edit" not in system
    # Order: method, then the notes, then the map (the main loop's order)
    assert system.index("## Coding mode") < system.index("### Project notes") < system.index("## Project map")


def test_project_without_notes_gets_the_main_loop_sections_and_off_is_the_role_prompt(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context = _context(services, project)
    system = _coder_prompt(context, fake, seen)
    notes = project_notes_section(project)
    assert labelled(notes, project_rules_label(notes)) in system          # exactly what a main-loop coding turn gets
    assert "There is no CarlEgid.md file yet" in system and "[project profile, detected]" in system
    assert "## Project map" in system
    assert CODING_MODE.splitlines()[1] in system                          # the method text itself, unchanged
    # Off: the role prompt and the workspace only, byte for byte
    services.settings.agent.coder_project_context = False
    plain = _coder_prompt(context, fake, seen)
    assert plain == system.split("\n\n## Coding mode", 1)[0] == build_specialist_prompt(SPECIALISTS["coder"].role_prompt,
                                                                                         context.workspace)
    assert "## Coding mode" not in plain and "Project notes" not in plain and "## Project map" not in plain
    services.settings.agent.coder_project_context = True
    # Another specialist never gets the coding sections
    from engine.agents.specialists.specialist_runner import run_specialist_outcome
    fake.scripts = [{"message": {"content": "Found."}, "done": True}]
    start = len(seen)
    asyncio.run(run_specialist_outcome("researcher", "find the docs", _context(services, project)))
    researcher = first_request(seen, start)["messages"][0]["content"]
    assert "## Coding mode" not in researcher and "## Project map" not in researcher


def test_main_loop_prompts_are_byte_identical_with_the_setting_on_and_off(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    (project / "CarlEgid.md").write_text(NOTES, encoding="utf-8")
    message = "fix the bug in calc.py: average() crashes on an empty list"
    on_chat = new_chat(services, project)
    turn(services, runner, fake, on_chat, message)
    on = first_request(seen, 0)
    services.settings.agent.coder_project_context = False
    start = len(seen)
    off_chat = new_chat(services, project)
    turn(services, runner, fake, off_chat, message)
    off = first_request(seen, start)
    ids = (on_chat["id"], off_chat["id"])
    assert stable(on["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)
    assert on["tools"] == off["tools"] and "## Coding mode" in on["messages"][0]["content"]
